import json
from decimal import Decimal

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from ventas.models import AlertaTraslado, Caja, Categoria, ConsumoInterno, DetallePedido, Pedido, Producto, Venta
from ventas.test_suites.base import SafariIsolatedTestCase
from ventas.utils import registrar_consumo_interno


class RegresionesProduccionTests(SafariIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.jornada, self.caja = self.abrir_jornada_y_caja(self.pv, self.cajero_user, self.admin_user)
        categoria = Categoria.objects.create(nombre='Cocina regresiones')
        self.producto = Producto.objects.create(nombre='Plato prueba', categoria=categoria, precio_base=5000)
        self.producto.puntos_venta.add(self.pv)
        self.venta = Venta.objects.create(caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv, total=5000, estado='ABIERTA')
        self.pedido = Pedido.objects.create(venta=self.venta, estado='LISTO')
        DetallePedido.objects.create(pedido=self.pedido, producto=self.producto, cantidad=1)
        self.client.force_login(self.cajero_user)

    def test_lectura_alerta_persistida_y_json_ok(self):
        self.client.force_login(self.admin_user)
        alerta = AlertaTraslado.objects.create(empleado=self.mesero_user, punto_venta_destino=self.pv)
        for _ in range(2):
            response = self.client.post(reverse('administrador'), {'accion': 'marcar_leida_alerta', 'alerta_id': alerta.id}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            self.assertTrue(response.json().get('ok'))
        alerta.refresh_from_db()
        self.assertTrue(alerta.leida)
        self.assertNotContains(self.client.get(reverse('administrador')), f'id="alerta-item-{alerta.id}"')

    def test_sync_sin_cache_y_detecta_venta_anterior(self):
        url = reverse('api_sincronizacion_estado')
        Venta.objects.create(caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv, total=3000)
        before = self.client.get(url)
        self.assertIn('no-cache', before['Cache-Control'])
        self.assertEqual(before['Pragma'], 'no-cache')
        Venta.objects.filter(pk=self.venta.pk).update(estado='PAGADA')
        self.assertNotEqual(before.json()['version'], self.client.get(url).json()['version'])

    def test_ack_por_usuario_sin_entregar_y_estaciones_independientes(self):
        url = '/api/pedidos/marcar-leido/'
        before = self.client.get(reverse('api_sincronizacion_estado')).json()
        self.assertTrue(before['listos_detalle'])
        for _ in range(2):
            response = self.client.post(url, {'pedido_id': self.pedido.id, 'estacion': 'COCINA'})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()['ok'])
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, 'LISTO')
        self.assertEqual(self.client.get(reverse('api_sincronizacion_estado')).json()['listos_detalle'], [])
        misma_cuenta = Client()
        misma_cuenta.force_login(self.cajero_user)
        self.assertEqual(misma_cuenta.get(reverse('api_sincronizacion_estado')).json()['listos_detalle'], [])
        other = Client()
        other.force_login(self.mesero_user)
        self.assertTrue(other.get(reverse('api_sincronizacion_estado')).json()['listos_detalle'])
        self.client.force_login(self.mesero_user)
        self.assertEqual(self.client.post(url, {'pedido_id': self.pedido.id}).status_code, 200)
        self.assertNotContains(self.client.get(reverse('mesero')), f'data-ack-pedido="{self.pedido.id}"')

    def test_ack_cocina_no_oculta_aviso_barra(self):
        categoria = Categoria.objects.create(nombre='Barra regresiones', destino_defecto='BARRA')
        bebida = Producto.objects.create(nombre='Café de prueba', categoria=categoria, precio_base=2000, destino_operativo='BARRA')
        DetallePedido.objects.create(pedido=self.pedido, producto=bebida, cantidad=1)
        response = self.client.post('/api/pedidos/marcar-leido/', {'pedido_id': self.pedido.id, 'estacion': 'COCINA'})
        self.assertTrue(response.json()['ok'])
        avisos = self.client.get(reverse('api_sincronizacion_estado')).json()['listos_detalle']
        self.assertEqual([aviso['key'] for aviso in avisos], [f'{self.pedido.id}:BARRA'])
        self.client.post('/api/pedidos/marcar-leido/', {'pedido_id': self.pedido.id, 'estacion': 'BARRA'})
        self.assertEqual(self.client.get(reverse('api_sincronizacion_estado')).json()['listos_detalle'], [])

    def test_ack_exige_post_csrf_y_local_autorizado(self):
        url = '/api/pedidos/marcar-leido/'
        self.assertEqual(self.client.get(url).status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.cajero_user)
        self.assertEqual(strict.post(url, {'pedido_id': self.pedido.id}).status_code, 403)
        self.venta.punto_venta = self.pv_secundario
        self.venta.save(update_fields=['punto_venta'])
        self.assertEqual(self.client.post(url, {'pedido_id': self.pedido.id}).status_code, 403)

    def test_caja_cerrada_bloquea_apertura_sin_exito_falso(self):
        Caja.objects.filter(pk=self.caja.pk).update(estado='CERRADA', fecha_hora_cierre=timezone.now())
        response = self.client.post(reverse('abrir_caja'), {'monto_apertura': '1000'})
        mensajes = list(get_messages(response.wsgi_request))
        self.assertTrue(any('Administrador' in str(m) and 'cierre' in str(m) for m in mensajes))
        self.assertFalse(any(m.tags == 'success' or 'habilitada' in str(m) for m in mensajes))
        self.caja.refresh_from_db()
        self.assertEqual(self.caja.estado, 'CERRADA')
        self.assertEqual(Caja.objects.filter(jornada=self.jornada, cajero=self.cajero_user).count(), 1)

    def test_consumo_rechaza_tipo_cantidad_y_payload_invalidos(self):
        base = dict(empleado=self.mesero_user, punto_venta=self.pv, usuario_registro=self.cajero_user, caja=self.caja)
        for items, tipo in [([{'id': self.producto.id, 'cantidad': 1.5}], 'FIADO'), ([None], 'FIADO'), ([{'id': self.producto.id}], 'OTRO')]:
            with self.subTest(items=items, tipo=tipo), self.assertRaises(ValidationError):
                registrar_consumo_interno(items=items, tipo_consumo=tipo, **base)
        response = self.client.post(reverse('registrar_consumo_interno'), {'empleado_id': 'abc', 'items_json': json.dumps([{'id': self.producto.id}])}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ConsumoInterno.objects.exists())

    def test_consumo_cajero_sin_caja_y_producto_ajeno(self):
        ajeno = Producto.objects.create(nombre='Exclusivo otro local', categoria=self.producto.categoria, precio_base=1)
        ajeno.puntos_venta.add(self.pv_secundario)
        with self.assertRaises(ValidationError):
            registrar_consumo_interno(empleado=self.mesero_user, punto_venta=self.pv, items=[{'id': ajeno.id}], usuario_registro=self.cajero_user, caja=self.caja)
        self.caja.estado = 'CERRADA'
        self.caja.save(update_fields=['estado'])
        response = self.client.post(reverse('registrar_consumo_interno'), {'empleado_id': self.mesero_user.id, 'items_json': json.dumps([{'id': self.producto.id}])}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ConsumoInterno.objects.exists())

    def test_consumo_precio_bd_contabilidad_y_anulacion_idempotente(self):
        consumo = registrar_consumo_interno(empleado=self.mesero_user, punto_venta=self.pv, items=[{'id': self.producto.id, 'precio': 1}], usuario_registro=self.cajero_user, caja=self.caja)
        self.assertEqual(consumo.total, Decimal('5000'))
        self.assertEqual(Venta.objects.count(), 1)
        self.client.force_login(self.admin_user)
        for _ in range(2):
            self.client.post(reverse('administrador_consumos'), {'accion': 'anular_individual', 'consumo_id': consumo.id, 'motivo_anulacion': 'Registro duplicado'})
        self.assertEqual(AlertaTraslado.objects.filter(motivo__contains=f'[ANULACIÓN CONSUMO INTERNO #{consumo.id}]').count(), 1)

    def test_cierre_rechaza_arqueo_invalido_sin_cerrar_la_caja(self):
        for cantidad in ('abc', '-1', '1.5', '10000', '9999'):
            with self.subTest(cantidad=cantidad):
                response = self.client.post(reverse('cerrar_caja'), {'caja_id': self.caja.id, 'billetes_20000': cantidad})
                self.assertEqual(response.status_code, 302)
                self.caja.refresh_from_db()
                self.assertEqual(self.caja.estado, 'ABIERTA')
                self.assertIsNone(self.caja.fecha_hora_cierre)
                self.assertEqual(self.caja.total_efectivo_declarado, Decimal('0'))
                self.assertTrue(any(message.tags == 'error' for message in get_messages(response.wsgi_request)))

    def test_cierre_rechaza_identificador_invalido_sin_error_servidor(self):
        response = self.client.post(reverse('cerrar_caja'), {'caja_id': 'abc'})
        self.assertEqual(response.status_code, 302)
        self.caja.refresh_from_db()
        self.assertEqual(self.caja.estado, 'ABIERTA')

    def test_liquidacion_repetida_y_anulacion_posterior_no_alteran_el_consumo(self):
        consumo = registrar_consumo_interno(empleado=self.mesero_user, punto_venta=self.pv, items=[{'id': self.producto.id}], usuario_registro=self.cajero_user, caja=self.caja)
        self.client.force_login(self.admin_user)
        url = reverse('administrador_consumos')
        self.client.post(url, {'accion': 'descontar_individual', 'consumo_id': consumo.id})
        consumo.refresh_from_db()
        fecha_descuento = consumo.fecha_hora_descuento
        self.assertEqual(consumo.estado, 'DESCONTADO')
        self.assertEqual(consumo.descontado_por, self.admin_user)
        for accion in ('descontar_individual', 'anular_individual'):
            self.client.post(url, {'accion': accion, 'consumo_id': consumo.id, 'motivo_anulacion': 'Intento posterior al descuento'})
        consumo.refresh_from_db()
        self.caja.refresh_from_db()
        self.assertEqual(consumo.estado, 'DESCONTADO')
        self.assertEqual(consumo.fecha_hora_descuento, fecha_descuento)
        self.assertEqual(Venta.objects.count(), 1)
        self.assertEqual(self.caja.monto_apertura, Decimal('50000'))
        self.assertFalse(AlertaTraslado.objects.filter(motivo__contains=f'[ANULACIÓN CONSUMO INTERNO #{consumo.id}]').exists())

    def test_sync_consultas_constantes_y_scripts_unicos(self):
        from ventas.views import api_sincronizacion_estado
        def medir():
            request = RequestFactory().get('/api/sincronizacion/estado/')
            request.user = self.cajero_user
            request.session = {}
            with CaptureQueriesContext(connection) as queries:
                response = api_sincronizacion_estado(request)
            self.assertEqual(response.status_code, 200)
            return len(queries)
        inicial = medir()
        for _ in range(10):
            pedido = Pedido.objects.create(venta=self.venta, estado='LISTO')
            DetallePedido.objects.create(pedido=pedido, producto=self.producto, cantidad=1)
        final = medir()
        self.assertLessEqual(final, inicial)
        self.assertLessEqual(final, 13)
        for usuario, ruta in [(self.admin_user, 'administrador'), (self.cajero_user, 'vendedor'), (self.mesero_user, 'mesero')]:
            self.client.force_login(usuario)
            response = self.client.get(reverse(ruta))
            self.assertEqual(response.content.decode().count('src="/static/js/global/safari_sync.js'), 1)

    def test_banner_jornada_cerrada_y_alerta_cambio_local_sync(self):
        self.client.force_login(self.cajero_user)
        delta = self.client.get(reverse('api_sincronizacion_estado')).json()
        self.assertTrue(delta['ok'])
        self.assertEqual(delta['local_id'], self.pv.id)
        self.assertEqual(delta['perfil_local_id'], self.pv.id)
        self.assertEqual(delta['local_nombre'], self.pv.nombre)

        self.jornada.estado = 'CERRADA'
        self.jornada.usuario_cierre = self.admin_user
        self.jornada.save(update_fields=['estado', 'usuario_cierre'])
        self.client.force_login(self.admin_user)
        html = self.client.get(reverse('administrador')).content.decode()
        self.assertIn(f'Jornada Operativa #{self.jornada.id} Finalizada', html)
        self.assertNotIn(f'Jornada Operativa #{self.jornada.id} en Curso', html)
        self.assertNotIn('id="modalCerrarJornada"', html)

    def test_marcar_leida_alerta_en_trabajadores_acepta_todas_sin_error(self):
        AlertaTraslado.objects.create(
            empleado=self.cajero_user,
            punto_venta_origen=self.pv,
            punto_venta_destino=self.pv,
            motivo='Prueba alerta',
            autorizado_por=self.admin_user,
        )
        self.client.force_login(self.admin_user)
        resp = self.client.post(
            reverse('administrador_trabajadores'),
            {'accion': 'marcar_leida_alerta', 'alerta_id': 'todas'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        self.assertFalse(AlertaTraslado.objects.filter(leida=False).exists())
