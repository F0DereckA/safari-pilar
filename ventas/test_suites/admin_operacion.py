from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from ventas.exportador_reportes import generar_excel_ventas, obtener_datos_reporte
from ventas.models import AlertaTraslado, Menu, OfertaTemporada, Pedido, Producto, Venta
from ventas.test_suites.base import SafariDemoTestCase
from ventas.utils import calcular_tiempos_promedio_local


class AdminOperacionTests(SafariDemoTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin_user)
        self.producto = Producto.objects.filter(activo=True).first()
        self.url = reverse('administrador_ofertas_temporada')
        self.datos = {
            'accion': 'crear', 'nombre': 'Campaña prueba de turno', 'activa': 'on',
            'fecha_inicio': timezone.localdate(), 'fecha_fin': timezone.localdate(),
            'descuento_porcentaje': '15',
        }

    def test_pausa_interna_y_productos_agotados_sobreviven_edicion(self):
        url = reverse('administrador_menus')
        pausa = Menu.objects.create(nombre=Menu.PAUSA_KDS, punto_venta=self.pv_central, activo=False)
        pausa.productos.add(self.producto)
        self.assertNotContains(self.client.get(url), Menu.PAUSA_KDS)
        for accion in ('modificar', 'toggle_estado', 'eliminar'):
            self.assertEqual(self.client.post(url, {'accion': accion, 'menu_id': pausa.pk}).status_code, 404)
        self.assertTrue(pausa.productos.filter(pk=self.producto.pk).exists())
        self.assertEqual(self.client.post(url, {'accion': 'crear', 'nombre': Menu.PAUSA_KDS}).status_code, 400)
        carta = Menu.objects.create(nombre='Menú de prueba', punto_venta=self.pv_central)
        carta.productos.add(self.producto)
        self.producto.activo = False
        self.producto.save(update_fields=['activo'])
        self.client.post(url, {'accion': 'modificar', 'menu_id': carta.pk, 'nombre': 'Carta modificada'})
        carta.refresh_from_db()
        self.assertEqual(carta.nombre, 'Carta modificada')
        self.assertTrue(carta.productos.filter(pk=self.producto.pk).exists())

    def test_editar_happy_hour_y_segunda_unidad_con_tope(self):
        self.client.post(self.url, {
            **self.datos, 'tipo_campana': 'HAPPY_HOUR', 'hora_inicio': '11:15',
            'hora_fin': '12:45', 'dias_aplicables': 'lun, MIE',
        })
        oferta = OfertaTemporada.objects.get(nombre=self.datos['nombre'])
        self.assertEqual(oferta.dias_aplicables, 'LUN,MIE')
        self.assertEqual(oferta.hora_fin.strftime('%H:%M'), '12:45')
        self.assertContains(self.client.get(self.url), 'data-hora-inicio="11:15"')
        self.client.post(self.url, {
            **self.datos, 'accion': 'editar_campana', 'oferta_id': oferta.pk,
            'tipo_campana': 'SEGUNDA_UNIDAD', 'precio_segunda_unidad': '500',
            'dias_aplicables': 'TODOS', 'hora_inicio': '', 'hora_fin': '',
        })
        oferta.refresh_from_db()
        self.assertEqual(oferta.precio_segunda_unidad, 500)
        self.assertIsNone(oferta.hora_inicio)
        self.producto.precio_base = 5000
        for cantidad, subtotal, esperado in ((1, 5000, 0), (2, 10000, 4500), (3, 15000, 4500), (4, 20000, 9000), (2, 5000, 0)):
            items = [{'producto': self.producto, 'cantidad': cantidad, 'subtotal': subtotal}]
            self.assertEqual(oferta.calcular_descuento(subtotal, items=items), esperado)
        oferta.tope_descuento_clp = 500
        self.assertEqual(oferta.calcular_descuento(10000, items=[{
            'producto': self.producto, 'cantidad': 2, 'subtotal': 10000,
        }]), 500)

    def test_rechazar_importes_no_finitos_dias_y_horas_invalidas(self):
        for invalido in (
            {'descuento_porcentaje': 'NaN'}, {'tope_descuento_clp': 'Infinity'},
            {'monto_minimo_compra': '-Infinity'}, {'dias_aplicables': 'XXX'},
            {'tipo_campana': 'SEGUNDA_UNIDAD', 'precio_segunda_unidad': 'NaN'},
            {'tipo_campana': 'HAPPY_HOUR', 'hora_inicio': '25:00'},
            {'tipo_campana': 'HAPPY_HOUR', 'hora_inicio': '10:00'},
        ):
            with self.subTest(invalido=invalido):
                self.client.post(self.url, {**self.datos, **invalido})
                self.assertFalse(OfertaTemporada.objects.filter(nombre=self.datos['nombre']).exists())

    def test_historial_busca_mas_alla_de_250_registros(self):
        AlertaTraslado.objects.bulk_create([
            AlertaTraslado(empleado=self.mesero_user, punto_venta_destino=self.pv_central, motivo=f'Turno-x-{i}')
            for i in range(251)
        ])
        pagina = self.client.get(reverse('administrador_historial'), {'tipo': 'TRASLADO', 'q': 'Turno-x-0'})
        self.assertEqual(pagina.context['total_eventos_filtrados'], 1)
        for tipo in ('MESAS', 'PRECIOS', 'CONSUMO_INTERNO', 'TICKETS'):
            self.assertContains(pagina, f'value="{tipo}"')

    def test_tiempos_omiten_anuladas_y_excel_trata_nombre_como_texto(self):
        _, caja = self.abrir_jornada_y_caja(self.pv_central, self.cajero_user, self.admin_user)
        for estado in ('PAGADA', 'ANULADA'):
            venta = Venta.objects.create(estado=estado, punto_venta=self.pv_central, caja=caja, cajero=self.cajero_user)
            Pedido.objects.create(venta=venta)
        self.assertEqual(calcular_tiempos_promedio_local(pedidos_qs=Pedido.objects.filter(venta__caja=caja))['total_pedidos'], 1)
        datos = obtener_datos_reporte('dia', fecha_str=timezone.localdate().isoformat())
        datos['nombre_local'] = '=1+1'
        libro = load_workbook(generar_excel_ventas(datos))
        self.assertEqual(libro.active['B5'].value, "'=1+1")
        libro.close()
