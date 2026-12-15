import json

from django.urls import reverse
from django.utils import timezone

from ventas.models import Categoria, Mesa, Producto, PuntoImpresion, RegistroImpresion, Ticket, Venta
from ventas.test_suites.base import SafariIsolatedTestCase
from ventas.utils import enviar_a_impresora


class ImpresionTurnoTests(SafariIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.abrir_jornada_y_caja(self.pv, self.cajero_user, self.admin_user)
        self.client.force_login(self.cajero_user)
        producto = Producto.objects.create(
            nombre='Plato', precio_base=5000, categoria=Categoria.objects.create(nombre='Cocina'),
        )
        producto.puntos_venta.add(self.pv)
        self.items = json.dumps([{'id': producto.pk, 'cantidad': 1}])
        self.mesa = Mesa.objects.create(punto_venta=self.pv, identificador='Origen')
        for destino in ('COCINA', 'COMPROBANTE'):
            PuntoImpresion.objects.update_or_create(
                punto_venta=self.pv, tipo_destino=destino,
                defaults={'nombre': destino, 'estado_operativo': 'OFFLINE'},
            )

    def post(self, ruta, datos=None, args=None):
        respuesta = self.client.post(reverse(ruta, args=args), datos or {}, HTTP_ACCEPT='application/json')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return respuesta.json()

    def test_cobro_confirmado_impresora_caida_reintento_y_xml(self):
        datos = self.post('crear_ticket', {'items_json': self.items})
        self.assertTrue(datos['ok'])
        ticket = Ticket.objects.get(pk=datos['ticket_comprobante_id'])
        self.assertIn(ticket.codigo, datos['aviso_impresion'])
        self.assertEqual(ticket.venta.estado, 'PAGADA')
        fallo = self.client.post(reverse('reimprimir_ticket', args=[ticket.pk]), HTTP_ACCEPT='application/json')
        self.assertEqual(fallo.status_code, 503)
        self.assertFalse(fallo.json()['ok'])
        self.assertEqual(RegistroImpresion.objects.filter(ticket=ticket, exitoso=False).count(), 2)
        PuntoImpresion.objects.update(estado_operativo='ONLINE')
        self.assertTrue(self.post('reintentar_impresion', args=[ticket.pk])['ok'])
        self.assertEqual(Venta.objects.count(), 1)
        vista = self.client.get(reverse('ver_imprimir_ticket_digital', args=[ticket.pk]))
        self.assertContains(vista, f'&lt;FchEmis&gt;{timezone.localdate(ticket.fecha_hora)}&lt;/FchEmis&gt;')

    def test_mesero_recibe_aviso_sin_repetir_comanda_ni_cobro(self):
        self.client.force_login(self.mesero_user)
        datos = self.post('mesero', {
            'accion': 'enviar_comanda', 'venta_id': 0, 'mesa_id': self.mesa.pk, 'items_json': self.items,
        })
        comanda = Ticket.objects.get(pedido_id=datos['pedido_id'])
        self.assertIn(comanda.codigo, datos['aviso_impresion'])
        respuesta = self.client.post(reverse('mesero'), {
            'accion': 'cerrar_cuenta_mesa', 'mesa_id': self.mesa.pk, 'metodo_pago': 'DEBITO',
        }, follow=True)
        comprobante = Ticket.objects.get(venta_id=datos['venta_id'], tipo_destino='COMPROBANTE')
        self.assertContains(respuesta, f'Falló la impresión de {comprobante.codigo}')
        self.assertEqual(Venta.objects.get().estado, 'PAGADA')

    def test_abono_traslado_y_reintento_conservan_saldo_de_emision(self):
        datos = self.post('crear_ticket', {
            'items_json': self.items, 'modalidad': 'MESA', 'modo_cuenta': 'ABIERTA', 'mesa_id': self.mesa.pk,
        })
        cuenta = Venta.objects.get(pk=datos['venta_id'])
        estacion = Ticket.objects.get(venta=cuenta, tipo_destino='COCINA')
        self.assertIn(estacion.codigo, datos['aviso_impresion'])
        cobro = {'accion': 'cobrar_cuenta_mesa', 'mesa_id': self.mesa.pk,
                 'monto_pago': '1007', 'monto_propina': '10', 'metodo_pago': 'EFECTIVO'}
        parcial = self.post('vendedor', cobro)
        ticket = Ticket.objects.get(venta_id=parcial['venta_id'])
        self.assertIn(ticket.codigo, parcial['aviso_impresion'])
        self.assertIn(f'ABONO PARCIAL - Cuenta #{cuenta.pk}', ticket.contenido_impresion)
        self.assertIn('Saldo tras este abono: $3.993', ticket.contenido_impresion)
        self.post('vendedor', cobro)
        destino = Mesa.objects.create(punto_venta=self.pv, identificador='Destino')
        self.client.force_login(self.mesero_user)
        self.client.post(reverse('mesero'), {'accion': 'reasignar_mesa', 'mesa_origen_id': self.mesa.pk,
                                            'mesa_destino_id': destino.pk})
        self.assertEqual(cuenta.abonos_parciales.filter(mesa=destino).count(), 2)
        PuntoImpresion.objects.update(estado_operativo='ONLINE')
        for anterior in (estacion, ticket):
            self.assertTrue(self.post('reintentar_impresion', args=[anterior.pk])['ok'])
            anterior.refresh_from_db()
            self.assertIn('Destino', anterior.contenido_impresion)
            self.assertNotIn('Origen', anterior.contenido_impresion)
        copia = self.post('reimprimir_ticket', args=[ticket.pk])
        self.assertIn('Saldo tras este abono: $3.993', copia['contenido'])
        self.assertIn('Destino', copia['contenido'])

    def test_anulacion_bloquea_copias_y_despacho_hasta_con_instancia_obsoleta(self):
        datos = self.post('crear_ticket', {'items_json': self.items})
        ticket = Ticket.objects.get(pk=datos['ticket_comprobante_id'])
        self.client.force_login(self.admin_user)
        self.client.post(reverse('anular_venta', args=[ticket.venta_id]), {'motivo_anulacion': 'Pedido duplicado'})
        self.assertFalse(enviar_a_impresora(ticket)['exito'])
        for t in Ticket.objects.filter(venta_id=ticket.venta_id):
            for ruta in ('reimprimir_ticket', 'reintentar_impresion'):
                resp = self.client.post(reverse(ruta, args=[t.pk]), HTTP_ACCEPT='application/json')
                self.assertEqual(resp.status_code, 409)
                self.assertFalse(resp.json()['ok'])
            vista = self.client.get(reverse('ver_imprimir_ticket_digital', args=[t.pk]), {'auto_print': '1'})
            self.assertContains(vista, 'ANULADO')
            self.assertNotContains(vista, 'data-safari-action="print"')
            self.assertNotContains(vista, 'TOTAL PAGADO:')
            self.assertEqual(RegistroImpresion.objects.filter(ticket=t).count(), 1)
