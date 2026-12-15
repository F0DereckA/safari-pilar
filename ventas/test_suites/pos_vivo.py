import json
import subprocess

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from ventas.models import Categoria, ConvenioHuesped, Mesa, Producto, Venta
from ventas.test_suites.base import SafariIsolatedTestCase


class PosVivoTests(SafariIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.abrir_jornada_y_caja(self.pv, self.cajero_user, self.admin_user)
        self.client.force_login(self.cajero_user)
        self.prod = Producto.objects.create(
            nombre='Plato', precio_base=5003, categoria=Categoria.objects.create(nombre='Platos'),
            en_oferta=True, tipo_oferta='SEGUNDA_1', precio_oferta=1,
        )
        self.prod.puntos_venta.add(self.pv)

    def test_redondeo_por_promocion_aplicada_en_pos_mesa_y_salon(self):
        for cantidad, segunda, esperado, exento in (
            (1, 1, 5000, False), (2, 500, 5500, False), (2, 1, 5004, True), (2, 5, 5008, True),
        ):
            with self.subTest(cantidad=cantidad, segunda=segunda):
                self.client.force_login(self.cajero_user)
                self.prod.precio_oferta = segunda
                self.prod.save()
                mesa = Mesa.objects.create(punto_venta=self.pv, identificador=f'M{cantidad}-{segunda}')
                datos = {'items_json': json.dumps([{'id': self.prod.pk, 'cantidad': cantidad}]),
                         'metodo_pago': 'EFECTIVO'}
                pos = self.client.post(reverse('crear_ticket'), datos, HTTP_ACCEPT='application/json').json()
                self.assertEqual(pos['total'], esperado)
                datos.update(modalidad='MESA', modo_cuenta='ABIERTA', mesa_id=mesa.pk)
                venta = self.client.post(reverse('crear_ticket'), datos, HTTP_ACCEPT='application/json').json()
                self.prod.precio_oferta = 500 if exento else 1
                self.prod.save()
                caja = self.client.get(reverse('vendedor')).context['mesas_salon_info']
                self.assertEqual(next(m for m in caja if m['id'] == mesa.pk)['moneda_fisica'], exento)
                self.client.force_login(self.mesero_user)
                salon = self.client.get(reverse('mesero')).context['cuentas_abiertas_data']
                self.assertEqual(salon[str(mesa.pk)]['moneda_fisica'], exento)
                self.client.post(reverse('mesero'), {
                    'accion': 'cerrar_cuenta_mesa', 'mesa_id': mesa.pk, 'metodo_pago': 'EFECTIVO',
                })
                cobro = Venta.objects.get(pk=venta['venta_id'])
                self.assertEqual((cobro.estado, cobro.total), ('PAGADA', esperado))

    def test_monitor_conserva_precio_de_cada_ronda_al_cambiar_catalogo(self):
        mesa = Mesa.objects.create(punto_venta=self.pv, identificador='Rondas')
        precios = {}
        self.prod.en_oferta = False
        for precio in (5000, 6500):
            self.prod.precio_base = precio
            self.prod.save()
            datos = self.client.post(reverse('crear_ticket'), {
                'modalidad': 'MESA', 'modo_cuenta': 'ABIERTA', 'mesa_id': mesa.pk,
                'items_json': json.dumps([{'id': self.prod.pk, 'cantidad': 1}]),
            }, HTTP_ACCEPT='application/json').json()
            venta = Venta.objects.get(pk=datos['venta_id'])
            precios[venta.pedidos.latest('pk').pk] = precio
        self.assertEqual(venta.pedidos.count(), 2)
        self.prod.precio_base = 9000
        self.prod.save()
        monitor = self.client.get(reverse('vendedor')).context['pedidos_cajero_data']
        self.assertEqual({p['pedido_id']: p['items'][0]['precio'] for p in monitor}, precios)

    def test_convenio_firmado_de_longitud_maxima(self):
        hoy = timezone.localdate()
        convenio = ConvenioHuesped.objects.create(
            codigo_qr='C' * 64, numero_cabana='1', nombre_titular='Cliente', fecha_checkin=hoy,
            fecha_checkout=hoy, tipo_beneficio='DESCUENTO_MONTO', valor_descuento=1000,
        )
        token = convenio.token_qr_firmado
        self.assertGreater(len(token), 64)
        pagina = self.client.get(reverse('crear_ticket'))
        self.assertContains(pagina, 'id="inputCodigoConvenio" class="form-control font-monospace" maxlength="128"')
        respuesta = self.client.get(reverse('api_verificar_convenio_qr'), {'codigo': token})
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.json()['ok'])

    def test_pos_vivo_js(self):
        proceso = subprocess.run(['node', 'scripts/verificar_pos_vivo.cjs'], cwd=settings.BASE_DIR,
                                 capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(proceso.returncode, 0, proceso.stderr)
