import json

from django.urls import reverse

from ventas.models import Mesa, Venta
from ventas.test_suites.base import SafariDemoTestCase


class ConcurrenciaTurnoTests(SafariDemoTestCase):
    def setUp(self):
        super().setUp()
        _, self.caja = self.abrir_jornada_y_caja(self.pv_central, self.cajero_user)
        self.mesa = Mesa.objects.filter(punto_venta=self.pv_central, estado='HABILITADA').first()
        self.producto = next(iter(self.pv_central.get_productos_disponibles()))
        self.client.force_login(self.mesero_user)

    def ronda(self, venta_id):
        return self.client.post(reverse('mesero'), {
            'accion': 'enviar_comanda', 'mesa_id': self.mesa.pk, 'venta_id': venta_id,
            'items_json': json.dumps([{'id': self.producto.pk, 'cantidad': 1}]),
        }, HTTP_ACCEPT='application/json')

    def test_cobro_antes_del_envio_no_reabre_ni_contamina_la_siguiente_cuenta(self):
        primera = self.ronda(0).json()['venta_id']
        self.client.force_login(self.cajero_user)
        cobro = self.client.post(reverse('vendedor'), {
            'accion': 'cobrar_cuenta_mesa', 'mesa_id': self.mesa.pk, 'metodo_pago': 'TRANSFERENCIA',
        }, HTTP_ACCEPT='application/json')
        self.assertTrue(cobro.json()['ok'], cobro.content)
        self.assertEqual(Venta.objects.get(pk=primera).estado, 'PAGADA')
        self.client.force_login(self.mesero_user)
        tardia = self.ronda(primera)
        self.assertEqual(tardia.status_code, 409)
        self.assertTrue(tardia.json()['cuenta_cambiada'])
        self.assertFalse(Venta.objects.filter(mesa=self.mesa, estado='ABIERTA').exists())
        self.mesa.refresh_from_db()
        self.assertEqual(self.mesa.estado, 'HABILITADA')

        siguiente = Venta.objects.get(pk=self.ronda(0).json()['venta_id'])
        saldo = siguiente.total
        for referencia in (primera, 0, 'invalida'):
            with self.subTest(referencia=referencia):
                self.assertEqual(self.ronda(referencia).status_code, 409)
        siguiente.refresh_from_db()
        self.assertEqual(siguiente.total, saldo)
        self.assertEqual(siguiente.pedidos.count(), 1)
        self.assertEqual(self.ronda(siguiente.pk).json()['venta_id'], siguiente.pk)
        self.assertEqual(siguiente.pedidos.count(), 2)

    def test_cliente_antiguo_sin_referencia_no_abre_otra_cuenta(self):
        datos = {
            'accion': 'enviar_comanda', 'mesa_id': self.mesa.pk,
            'items_json': json.dumps([{'id': self.producto.pk, 'cantidad': 1}]),
        }
        for formato in ('application/json', 'text/html'):
            with self.subTest(formato=formato):
                respuesta = self.client.post(reverse('mesero'), datos, HTTP_ACCEPT=formato)
                self.assertContains(respuesta, 'Actualiza la pantalla', status_code=409)
                self.assertFalse(Venta.objects.filter(mesa=self.mesa).exists())

    def test_ultima_caja_no_cierra_con_deuda_aunque_el_mapa_indique_libre(self):
        for mesa in Mesa.objects.filter(punto_venta=self.pv_central, estado='OCUPADA'):
            mesa.liberar()
        venta = Venta.objects.create(
            caja=self.caja, cajero=self.mesero_user, punto_venta=self.pv_central,
            modalidad='MESA', mesa=self.mesa, estado='ABIERTA', total=3700,
        )
        self.client.force_login(self.cajero_user)
        datos = {'caja_id': self.caja.pk, 'billetes_10000': '5'}
        self.client.post(reverse('cerrar_caja'), datos)
        self.caja.refresh_from_db()
        self.assertEqual(self.caja.estado, 'ABIERTA')
        venta.refresh_from_db()
        self.assertEqual(venta.estado, 'ABIERTA')
        self.client.force_login(self.admin_user)
        self.client.post(reverse('anular_venta', args=[venta.pk]), {'motivo_anulacion': 'Error de comanda'})
        self.client.force_login(self.cajero_user)
        self.client.post(reverse('cerrar_caja'), datos)
        self.caja.refresh_from_db()
        self.assertEqual(self.caja.estado, 'CERRADA')
