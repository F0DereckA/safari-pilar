import json
import secrets

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from ventas.models import (
    AlertaTraslado, Caja, Categoria, ConsumoInterno, Jornada, Mesa, OfertaTemporada,
    PerfilEmpleado, Producto, PuntoVenta, Venta,
)
from ventas.test_suites.base import SafariIsolatedTestCase


class AperturaYAnulacionTests(TestCase):
    def setUp(self):
        self.local = PuntoVenta.objects.create(nombre='Terraza')
        self.admin = User.objects.create_user(username='admin_pos')
        self.cajero = User.objects.create_user(username='caja_pos')
        for usuario, rol in [(self.admin, 'ADMINISTRADOR'), (self.cajero, 'CAJERO')]:
            PerfilEmpleado.objects.create(
                usuario=usuario, rol=rol, punto_venta_actual=self.local, debe_cambiar_clave=False
            )
        self.client.force_login(self.admin)

    def test_segunda_jornada_ambas_aperturas_respetan_al_cajero(self):
        previa = Jornada.objects.create(usuario_apertura=self.admin, estado='CERRADA')
        for usuario, fondo in [(self.admin, 12000), (self.cajero, 35000)]:
            Caja.objects.create(
                nombre=usuario.username, cajero=usuario, punto_venta=self.local, jornada=previa,
                estado='CERRADA', total_efectivo_declarado=fondo, observaciones='[TRASPASO_PENDIENTE]'
            )
        self.client.post(reverse('abrir_jornada'), {'monto_apertura': '0'})
        activa = Jornada.objects.get(estado='ABIERTA')
        self.assertEqual(activa.fecha, previa.fecha)
        self.assertEqual(activa.cajas.get(cajero=self.admin).monto_apertura, 12000)
        self.assertIn('[TRASPASO_PENDIENTE]', previa.cajas.get(cajero=self.cajero).observaciones)
        self.client.force_login(self.cajero)
        self.client.post(reverse('abrir_caja'), {'monto_apertura': '0'})
        self.assertEqual(activa.cajas.get(cajero=self.cajero).monto_apertura, 35000)
        self.assertEqual(previa.cajas.filter(observaciones='[TRASPASO_APLICADO]').count(), 2)

    def cuenta(self):
        caja = Caja.objects.create(
            nombre='Terraza', cajero=self.admin, punto_venta=self.local,
            jornada=Jornada.objects.create(usuario_apertura=self.admin)
        )
        mesa = Mesa.objects.create(
            identificador='T1', punto_venta=self.local, estado='OCUPADA', fecha_ocupacion=timezone.now(),
            mesero_asignado=self.cajero, comensales_actuales=3
        )
        return Venta.objects.create(
            caja=caja, cajero=self.admin, punto_venta=self.local, mesa=mesa, modalidad='MESA',
            estado='ABIERTA', total=8000
        )

    def test_anular_desde_mesa_retorna_al_monitor_admin(self):
        venta = self.cuenta()
        Mesa.objects.filter(pk=venta.mesa_id).update(fecha_ocupacion=timezone.now())
        monitor = reverse('administrador_pos')
        self.assertContains(self.client.get(monitor), 'Anular cuenta')
        respuesta = self.client.post(reverse('anular_venta', args=[venta.pk]), {
            'motivo_anulacion': 'Clientes retirados', 'estado_esperado': 'ABIERTA'
        })
        self.assertRedirects(respuesta, monitor)
        venta.refresh_from_db()
        self.assertEqual(venta.estado, 'ANULADA')
        self.assertEqual(venta.mesa.estado, 'HABILITADA')
        self.assertIsNone(venta.mesa.fecha_ocupacion)
        self.assertIsNone(venta.mesa.mesero_asignado)
        self.assertEqual(venta.mesa.comensales_actuales, 0)
        self.assertTrue(AlertaTraslado.objects.filter(motivo__contains='Clientes retirados').exists())

    def test_modal_abierto_antes_del_cobro_no_anula_pago(self):
        venta = self.cuenta()
        venta.estado = 'PAGADA'
        venta.save()
        self.client.post(reverse('anular_venta', args=[venta.pk]), {
            'motivo_anulacion': 'Clientes retirados', 'estado_esperado': 'ABIERTA'
        })
        venta.refresh_from_db()
        self.assertEqual(venta.estado, 'PAGADA')


class DineroPosTests(SafariIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.abrir_jornada_y_caja(self.pv, self.cajero_user, self.admin_user)
        self.client.force_login(self.cajero_user)
        self.mesa = Mesa.objects.create(punto_venta=self.pv, identificador='T1')
        self.producto = Producto.objects.create(
            nombre='Plato', precio_base=5000, categoria=Categoria.objects.create(nombre='Platos'),
            en_oferta=True, tipo_oferta='2X1',
        )
        self.producto.puntos_venta.add(self.pv)

    def ronda(self, metodo, cantidad=2):
        respuesta = self.client.post(reverse('crear_ticket'), {
            'modalidad': 'MESA', 'mesa_id': self.mesa.pk, 'modo_cuenta': 'ABIERTA',
            'metodo_pago': metodo,
            'items_json': json.dumps([{'id': self.producto.pk, 'cantidad': cantidad}]),
        }, HTTP_ACCEPT='application/json')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return Venta.objects.get(pk=respuesta.json()['venta_id'])

    def test_campana_sobre_rondas_solo_sin_requisito_de_pago(self):
        hoy = timezone.localdate()
        for medio, porcentaje in [('TODOS', 10), ('DEBITO', 30), ('EFECTIVO', 40)]:
            OfertaTemporada.objects.create(
                nombre=medio, fecha_inicio=hoy, fecha_fin=hoy, activa=True,
                producto_especifico=self.producto, medio_pago_requerido=medio,
                descuento_porcentaje=porcentaje,
            )
        cuenta = self.ronda('DEBITO')
        self.assertEqual(cuenta.total, 4500)
        self.producto.tipo_oferta = '3X2'
        self.producto.save()
        segunda = self.ronda('EFECTIVO', 3)
        self.assertEqual(segunda.pk, cuenta.pk)
        self.assertEqual(segunda.total, 13500)
        self.assertEqual(dict(OfertaTemporada.objects.values_list('nombre', 'usos_actuales')),
                         {'TODOS': 2, 'DEBITO': 0, 'EFECTIVO': 0})

    def test_anular_cuenta_abierta_exige_revertir_el_abono_una_sola_vez(self):
        cuenta = self.ronda('DEBITO')
        respuesta = self.client.post(reverse('vendedor'), {
            'accion': 'cobrar_cuenta_mesa', 'mesa_id': self.mesa.pk,
            'monto_pago': 1000, 'metodo_pago': 'DEBITO',
        }, HTTP_ACCEPT='application/json')
        self.assertTrue(respuesta.json()['ok'])
        abono = cuenta.abonos_parciales.get()
        self.client.force_login(self.admin_user)
        motivo = {'motivo_anulacion': 'Reverso de la cuenta de salón'}
        self.client.post(reverse('anular_venta', args=[cuenta.pk]), motivo)
        cuenta.refresh_from_db()
        self.assertEqual((cuenta.estado, cuenta.total, cuenta.mesa.estado), ('ABIERTA', 4000, 'OCUPADA'))
        for _ in range(2):
            self.client.post(reverse('anular_venta', args=[abono.pk]), motivo)
            cuenta.refresh_from_db()
            self.assertEqual((cuenta.total, cuenta.monto_abonado_parcial), (5000, 0))
        self.client.post(reverse('anular_venta', args=[cuenta.pk]), motivo)
        cuenta.refresh_from_db()
        self.assertEqual((cuenta.estado, cuenta.mesa.estado), ('ANULADA', 'HABILITADA'))

    def test_anulacion_despues_de_liquidar_varios_abonos(self):
        cuenta = self.ronda('EFECTIVO')
        for monto in (1000, 1500, 2500):
            respuesta = self.client.post(reverse('vendedor'), {
                'accion': 'cobrar_cuenta_mesa', 'mesa_id': self.mesa.pk,
                'monto_pago': monto, 'metodo_pago': 'DEBITO',
            }, HTTP_ACCEPT='application/json')
            self.assertTrue(respuesta.json()['ok'], respuesta.content)
        cuenta.refresh_from_db()
        self.assertEqual((cuenta.estado, cuenta.total), ('PAGADA', 2500))
        abonos = list(cuenta.abonos_parciales.all())
        self.assertEqual(len(abonos), 2)
        self.client.force_login(self.admin_user)
        self.client.post(reverse('anular_venta', args=[abonos[0].pk]),
                         {'motivo_anulacion': 'Intento previo a revertir el saldo'})
        abonos[0].refresh_from_db()
        self.assertEqual(abonos[0].estado, 'PAGADA')
        for venta in [cuenta, *abonos]:
            self.client.post(reverse('anular_venta', args=[venta.pk]),
                             {'motivo_anulacion': 'Reverso de la mesa completa'})
            venta.refresh_from_db()
            self.assertEqual(venta.estado, 'ANULADA')
        cuenta.refresh_from_db()
        self.assertEqual((cuenta.total, cuenta.monto_abonado_parcial), (2500, 2500))


class AuditoriaPersonalTests(SafariIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin_user)

    def test_desasignar_no_inventa_destino_y_aparece_en_local_origen(self):
        datos = {'accion': 'modificar', 'perfil_id': self.mesero_perfil.pk, 'local_id': '999999'}
        self.client.post(reverse('administrador_trabajadores'), datos)
        self.mesero_perfil.refresh_from_db()
        self.assertEqual(self.mesero_perfil.punto_venta_actual, self.pv)
        datos['local_id'] = 'none'
        self.client.post(reverse('administrador_trabajadores'), datos)
        self.mesero_perfil.refresh_from_db()
        self.assertIsNone(self.mesero_perfil.punto_venta_actual)
        alerta = AlertaTraslado.objects.get(empleado=self.mesero_user)
        self.assertEqual(alerta.punto_venta_origen, self.pv)
        self.assertIsNone(alerta.punto_venta_destino)
        self.assertEqual(alerta.autorizado_por, self.admin_user)
        self.assertIn('Sin Asignar', str(alerta))
        historial = self.client.get(reverse('administrador_historial'), {'tipo': 'TRASLADO', 'local': self.pv.pk})
        self.assertIn('Sin Asignar', historial.context['eventos'][0]['descripcion'])

    def test_fiado_protegido_se_liquida_sin_reactivar_al_trabajador(self):
        consumo = ConsumoInterno.objects.create(empleado=self.mesero_user, punto_venta=self.pv, total=8500)
        self.client.post(reverse('administrador_trabajadores'),
                         {'accion': 'eliminar', 'perfil_id': self.mesero_perfil.pk})
        self.mesero_user.refresh_from_db()
        self.assertFalse(self.mesero_user.is_active)
        url = reverse('administrador_consumos')
        pagina = self.client.get(url)
        self.assertContains(pagina, f'name="empleado_id" value="{self.mesero_user.pk}"')
        self.client.post(url, {'accion': 'descontar_empleado', 'empleado_id': self.mesero_user.pk})
        consumo.refresh_from_db()
        self.assertEqual(consumo.estado, 'DESCONTADO')
        self.mesero_user.refresh_from_db()
        self.assertFalse(self.mesero_user.is_active)
        self.assertNotContains(self.client.get(url), f'name="empleado_id" value="{self.mesero_user.pk}"')


class SeguridadTurnoTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("super-turno", is_superuser=True, is_staff=True)
        self.client.force_login(self.admin)
        self.local = PuntoVenta.objects.create(nombre="Salón principal")
        self.otro = PuntoVenta.objects.create(nombre="Terraza secundaria")
        self.operador = User.objects.create_user("operador-turno")
        self.perfil = PerfilEmpleado.objects.create(
            usuario=self.operador, punto_venta_actual=self.local,
            rol="MESERO", debe_cambiar_clave=False,
        )
        self.mesa = Mesa.objects.create(identificador="S1", punto_venta=self.local)

    def abrir_caja(self, usuario):
        return Caja.objects.create(
            cajero=usuario, jornada=Jornada.objects.create(usuario_apertura=self.admin),
            punto_venta=self.local, nombre="Terminal de prueba", monto_apertura=987654,
        )

    def verificar_bloqueo_rrhh(self):
        url = reverse("administrador_trabajadores")
        for cambio in (
            {"accion": "modificar", "local_id": "none"},
            {"accion": "modificar", "local_id": self.otro.pk},
            {"accion": "modificar", "rol": "BARRA", "local_id": self.local.pk},
            {"accion": "trasladar", "nuevo_local_id": self.otro.pk},
            {"accion": "desactivar"},
            {"accion": "eliminar"},
        ):
            with self.subTest(cambio=cambio):
                respuesta = self.client.post(
                    url, {"perfil_id": self.perfil.pk, "nombre": "Cambio", **cambio},
                    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                )
                self.assertEqual(respuesta.status_code, 409)
                self.assertEqual(respuesta.json()["status"], "error")
                rol = self.perfil.rol
                self.perfil.refresh_from_db()
                self.operador.refresh_from_db()
                self.assertTrue(self.operador.is_active and self.perfil.activo)
                self.assertEqual(self.perfil.rol, rol)
                self.assertEqual(self.perfil.punto_venta_actual, self.local)
                self.assertFalse(self.operador.first_name)
                self.assertFalse(AlertaTraslado.objects.filter(empleado=self.operador).exists())

    def test_caja_abierta_protege_admin_y_cajero(self):
        self.abrir_caja(self.operador)
        for rol in ("ADMINISTRADOR", "CAJERO"):
            self.perfil.rol = rol
            self.perfil.save()
            self.verificar_bloqueo_rrhh()

    def test_mesero_se_puede_trasladar_solo_despues_de_liberar(self):
        self.mesa.ocupar(usuario=self.operador)
        self.verificar_bloqueo_rrhh()
        self.mesa.liberar()
        self.client.post(reverse("administrador_trabajadores"), {
            "accion": "trasladar", "perfil_id": self.perfil.pk, "nuevo_local_id": self.otro.pk,
        })
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.punto_venta_actual, self.otro)

    def test_mesa_en_atencion_no_se_libera_ni_cambia_de_local(self):
        self.mesa.ocupar(usuario=self.operador)
        for con_cuenta in (False, True):
            if con_cuenta:
                Venta.objects.create(
                    estado="ABIERTA", mesa=self.mesa, modalidad="MESA", punto_venta=self.local,
                    cajero=self.admin, caja=self.abrir_caja(self.admin), total=5000,
                )
            for cambio in (
                {"accion": "modificar", "estado": "RESERVADA"},
                {"accion": "modificar", "estado": "HABILITADA"},
                {"accion": "modificar", "estado": "OCUPADA", "punto_venta_id": self.otro.pk},
                {"accion": "toggle_estado"},
                {"accion": "eliminar"},
            ):
                with self.subTest(con_cuenta=con_cuenta, cambio=cambio):
                    self.client.post(reverse("administrador_mesas"), {
                        "mesa_id": self.mesa.pk, "identificador": "S1", **cambio,
                    })
                    self.mesa.refresh_from_db()
                    self.assertEqual(self.mesa.punto_venta, self.local)
                    self.assertEqual(self.mesa.estado, "OCUPADA")
                    self.assertEqual(self.mesa.mesero_asignado, self.operador)

    def test_superusuario_sin_perfil_desbloquea_con_credencial_y_recupera_cifras(self):
        credencial = secrets.token_urlsafe(100)
        self.admin.set_password(credencial)
        self.admin.save()
        self.client.force_login(self.admin)
        self.abrir_caja(self.admin)
        url = reverse("api_desbloquear_pin_pos")
        monitor = reverse("administrador_pos")
        self.assertContains(self.client.get(monitor), "987654")
        self.assertTrue(self.client.post(url, {"accion": "bloquear"}).json()["bloqueado"])
        bloqueado = self.client.get(monitor)
        self.assertNotContains(bloqueado, "987654")
        self.assertNotContains(bloqueado, "btnToggleConfigPin")
        self.assertContains(bloqueado, "posLockPasswordInput")
        self.assertEqual(self.client.get(reverse("api_sincronizacion_estado")).status_code, 403)
        self.assertEqual(self.client.post(url, {"password": secrets.token_urlsafe()}).status_code, 403)
        self.assertNotContains(self.client.get(monitor), "987654")
        self.assertFalse(self.client.post(url, {"password": credencial}).json()["bloqueado"])
        self.assertContains(self.client.get(monitor), "987654")
