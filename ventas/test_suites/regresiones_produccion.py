import json
import subprocess
import time
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from ventas.models import (
    AlertaTraslado, Caja, Categoria, ConfiguracionBeneficioTrabajador, ConsumoInterno,
    DetallePedido, Jornada, Menu, OfertaTemporada, Pedido, PerfilEmpleado, Producto,
    ConsumoHuesped, ConvenioHuesped, Mesa, PrecioEspecial, PuntoImpresion, PuntoVenta,
    RegistroPrecioEspecial, Ticket, Venta,
)
from ventas.security import hash_dato_sensible
from ventas.test_suites.base import SafariIsolatedTestCase
from ventas.utils import liquidar_consumos_por_planilla, proteger_contingencia_operativa, registrar_consumo_interno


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

    def _venta_con_propina(self, porcentaje, monto):
        from ventas.models import DetalleVenta
        from ventas.utils import generar_contenido_comprobante_venta

        venta = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv, estado='PAGADA',
            metodo_pago='DEBITO', porcentaje_propina=porcentaje, propina=monto,
            total_sin_redondeo=7500 + monto, total=7500 + monto,
        )
        DetalleVenta.objects.create(venta=venta, producto=self.producto, cantidad=3,
                                    precio_aplicado=2500, subtotal=7500)
        comprobante = Ticket.objects.create(
            venta=venta, tipo_destino='COMPROBANTE', codigo=f'COMP-{venta.pk}',
            contenido_impresion=generar_contenido_comprobante_venta(venta),
        )
        Ticket.objects.create(venta=venta, tipo_destino='COCINA', codigo=f'COC-{venta.pk}')
        return comprobante

    def test_destinos_gestion_conservan_registro_y_local(self):
        mesa = Mesa.objects.create(punto_venta=self.pv, identificador='RutaTest', capacidad=4)
        self.client.force_login(self.admin_user)
        gestion = self.client.get(reverse('administrador_gestion'))
        perfil_id = self.cajero_user.perfil.pk
        for modulo, tipo, pk in (
            ('trabajadores', 'Trabajador', perfil_id),
            ('productos', 'Producto', self.producto.pk),
            ('mesas', 'Mesa', mesa.pk),
        ):
            with self.subTest(modulo=modulo):
                url = reverse('administrador_' + modulo)
                self.assertContains(gestion, f'href="{url}#modalCrear{tipo}"')
                self.assertContains(self.client.get(url), f'id="modalCrear{tipo}"')
                if modulo == 'mesas':
                    url += f'?local_id={self.pv.pk}'
                destino = f'modalEditar{tipo}_{pk}'
                self.assertContains(gestion, f'href="{url}#{destino}"')
                pagina = self.client.get(url)
                if modulo == 'trabajadores':
                    self.assertContains(pagina, f'id="editarPerfil_{pk}"')
                    destino = 'modalEditarTrabajador'
                self.assertContains(pagina, f'id="{destino}"')
                self.assertContains(pagina, f'data-bs-target="#{destino}"')

    def test_propina_comprobantes_local_pos_e_historial(self):
        from ventas.utils import _parsear_monto_propina_seguro

        self.assertEqual(_parsear_monto_propina_seguro('750', Decimal('7500')), (750, 0))
        casos = [(10, 750, '10%', '$750', '$8.250'), (20, 1500, '20%', '$1.500', '$9.000'),
                 (0, 0, 'Sin propina', '$0', '$7.500'), (0, 400, 'Manual', '$400', '$7.900')]
        tickets = [self._venta_con_propina(pct, monto) for pct, monto, *_ in casos]
        vendedor = self.client.get(reverse('vendedor'))
        self.client.force_login(self.admin_user)
        pos = self.client.get(reverse('administrador_pos'))
        local = self.client.get(reverse('administrador_local', args=[self.pv.pk]))
        historial = self.client.get(reverse('administrador_historial'))
        for campo in ('mdlTicketConsumo', 'mdlTicketPropina', 'mdlTicketTotal'):
            self.assertContains(local, f'id="{campo}"')
        for ticket, (pct, monto, etiqueta, importe, total) in zip(tickets, casos):
            with self.subTest(etiqueta=etiqueta):
                url = reverse('ver_imprimir_ticket_digital', args=[ticket.pk])
                digital = self.client.get(url)
                self.assertContains(digital, f'Total Pagado: {total}')
                self.assertIn('Subtotal Consumo:', ticket.contenido_impresion)
                self.assertIn(total, ticket.contenido_impresion)
                fila = next(t for t in local.context['local']['tickets_recientes'] if t['ticket_id'] == ticket.pk)
                self.assertEqual((fila['consumo'], fila['propina'], fila['porcentaje_propina'],
                                  fila['etiqueta_propina']), (7500, monto, pct, etiqueta))
                for clave, valor in [('consumo', 7500), ('propina', monto), ('porcentaje-propina', pct)]:
                    self.assertContains(local, f'data-ticket-{clave}="{valor}"')
                for pagina in (local, vendedor, pos):
                    self.assertContains(pagina, f'href="{url}"')
                    self.assertContains(pagina, total)
                    if monto:
                        self.assertContains(pagina, f'+Propina {etiqueta} ({importe})')
                        self.assertContains(pagina, 'Consumo $7.500')
                if monto:
                    self.assertIn(f'Propina {etiqueta} (Exenta IVA):', ticket.contenido_impresion)
                    self.assertContains(digital, f'Propina ({etiqueta}): +{importe}')
                    self.assertContains(historial, f'Consumo $7.500 · Propina ({etiqueta}): +{importe} · Total {total}')
                else:
                    self.assertIn('Propina: $0 (No incluida)', ticket.contenido_impresion)
                    self.assertContains(digital, 'Propina: $0 (No incluida)')
                    self.assertNotContains(digital, 'Sugerencia de Propina')

    def test_exportacion_cuatro_periodos_tres_formatos(self):
        import calendar
        import datetime
        from io import BytesIO
        from docx import Document
        from openpyxl import load_workbook
        from ventas.utils import _inicio_ultimos_15_meses

        self.client.force_login(self.admin_user)
        self._venta_con_propina(10, 750)
        hoy = timezone.localdate()
        lunes = hoy - datetime.timedelta(days=hoy.weekday())
        for rango, cantidad, columna in (
            ('dia', 1, 6), ('semana', 7, 4),
            ('mes', calendar.monthrange(hoy.year, hoy.month)[1], 4), ('15_meses', 15, 3),
        ):
            parametros = dict(tipo_rango=rango, fecha=hoy.isoformat(), mes=hoy.strftime('%Y-%m'),
                              local_id=self.pv.pk)
            for formato in ('pdf', 'excel', 'word'):
                with self.subTest(rango=rango, formato=formato):
                    respuesta = self.client.get(reverse('exportar_reporte_ventas'),
                                                {**parametros, 'formato': formato})
                    self.assertEqual(respuesta.status_code, 200)
                    if formato == 'pdf':
                        filas = respuesta.context['datos']['filas_detalle']
                        self.assertEqual(len(filas), cantidad)
                        self.assertContains(respuesta, '$8.250')
                        if rango in ('semana', 'mes'):
                            inicio = lunes if rango == 'semana' else hoy.replace(day=1)
                            for i, fila in enumerate(filas):
                                fecha = (inicio + datetime.timedelta(days=i)).strftime('%d/%m/%Y')
                                self.assertEqual(fila['fecha'], fecha)
                                self.assertContains(respuesta, fecha)
                        elif rango == '15_meses':
                            self.assertEqual(filas[0]['periodo'], _inicio_ultimos_15_meses(hoy).strftime('%Y-%m'))
                            self.assertEqual(filas[-1]['periodo'], hoy.strftime('%Y-%m'))
                            self.assertEqual(sum(f['ventas'] for f in filas), 8250)
                        continue
                    archivo = BytesIO(b''.join(respuesta.streaming_content))
                    if formato == 'excel':
                        hoja = load_workbook(archivo, data_only=True).active
                        self.assertEqual(hoja.max_row, 13 + cantidad)
                        self.assertEqual(hoja.cell(hoja.max_row, columna).value, 8250)
                    else:
                        detalle = Document(archivo).tables[3]
                        self.assertEqual(len(detalle.rows), cantidad + 1)
                        self.assertTrue(any('$8.250' in c.text for fila in detalle.rows for c in fila.cells))

    def test_propina_dashboard_pdf_excel_word(self):
        from docx import Document
        from openpyxl import load_workbook
        from ventas.exportador_reportes import obtener_datos_reporte, generar_excel_ventas, generar_word_ventas
        from ventas.utils import generar_reporte_estadistico_integral

        for pct, monto in [(10, 750), (20, 1500), (0, 0), (0, 400), (15, 1125), (10, 750)]:
            self._venta_con_propina(pct, monto)
        esperado = [('10%', 2, 1500), ('15%', 1, 1125), ('20%', 1, 1500),
                    ('Personalizada', 1, 400), ('Sin propina', 1, 0)]
        datos = obtener_datos_reporte('dia')
        for resumen in (datos, generar_reporte_estadistico_integral()['ventas']):
            self.assertEqual((resumen['total_consumo'], resumen['total_propinas']), (45000, 4525))
            self.assertEqual([(r['etiqueta'], r['cantidad'], r['monto'])
                              for r in resumen['desglose_propinas']], esperado)
        self.client.force_login(self.admin_user)
        pdf = self.client.get(reverse('exportar_reporte_ventas'), {'tipo_rango': 'dia', 'formato': 'pdf'})
        dashboard = self.client.get(reverse('administrador_dashboard'))
        for pagina in (dashboard, pdf):
            for texto in ('Total Consumo', '$45.000', 'Total Propinas', '$4.525', '$49.525'):
                self.assertContains(pagina, texto)
            for etiqueta, _, monto in esperado:
                self.assertContains(pagina, etiqueta)
                self.assertContains(pagina, f"${monto:,}".replace(',', '.'))
        hoja = load_workbook(generar_excel_ventas(datos), data_only=True)['Propinas']
        self.assertEqual((hoja['C3'].value, hoja['C4'].value, hoja['C6'].value), (45000, 4525, 49525))
        self.assertEqual(list(hoja.iter_rows(min_row=8, values_only=True)), esperado)
        tablas = Document(generar_word_ventas(datos)).tables
        meta = [fila.cells[1].text for fila in tablas[0].rows]
        for importe in ('$45.000 CLP', '$4.525 CLP', '$49.525 CLP'):
            self.assertIn(importe, meta)
        self.assertEqual([[c.text for c in fila.cells] for fila in tablas[1].rows[1:]],
                         [[e, str(n), f"${m:,}".replace(',', '.')] for e, n, m in esperado])

    def test_lectura_alerta_persistida_y_json_ok(self):
        self.client.force_login(self.admin_user)
        alerta = AlertaTraslado.objects.create(empleado=self.mesero_user, punto_venta_destino=self.pv)
        for _ in range(2):
            response = self.client.post(reverse('administrador'), {'accion': 'marcar_leida_alerta', 'alerta_id': alerta.id}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            self.assertTrue(response.json().get('ok'))
        alerta.refresh_from_db()
        self.assertTrue(alerta.leida)
        self.assertNotContains(self.client.get(reverse('administrador')), f'id="alerta-item-{alerta.id}"')

    def test_pos_institucional_resumen_payload_y_qr_desconocido(self):
        otro = Producto.objects.create(categoria=self.producto.categoria, nombre='Otro plato', precio_base=3000)
        otro.puntos_venta.add(self.pv)
        conv = PrecioEspecial.objects.create(producto=self.producto, precio=2000, codigo_convenio='COLEGIO', nombre_condicion='Colegio')
        qr = self.client.get(reverse('api_verificar_convenio_qr'), {'codigo': 'COLEGIO'}).json()
        catalogo = self.client.get(reverse('crear_ticket')).context['productos_pos_data']
        # Ejecutar ambos puntos de entrada del JS distribuido y enviar su payload real a Django.
        programa = """
            const fs = require('node:fs'), vm = require('node:vm');
            const data = JSON.parse(fs.readFileSync(0, 'utf8'));
            const elementos = new Map();
            const document = {
                readyState: 'loading', addEventListener() {}, querySelector() { return null; },
                createElement() { return {}; },
                getElementById(id) {
                    if (!elementos.has(id)) elementos.set(id, {
                        addEventListener() {}, appendChild() {},
                        classList: {
                            names: new Set(),
                            add(name) { this.names.add(name); },
                            remove(name) { this.names.delete(name); },
                            toggle(name, force = !this.names.has(name)) {
                                if (force) this.add(name);
                                else this.remove(name);
                                return this.names.has(name);
                            }
                        },
                        textContent: id === 'productosPosData' ? JSON.stringify(data.catalogo) : ''
                    });
                    return elementos.get(id);
                }
            };
            const ctx = vm.createContext({window: {}, document, data, console});
            vm.runInContext(fs.readFileSync('static/js/cajero/crear_ticket.js','utf8'), ctx);
            vm.runInContext(`
                convenioActivo = data.qr;
                cantidades[data.qr.producto_id] = 2;
                cantidades[data.otro] = 1;
                actualizarResumen();
                ejecutarDespachoTicketBackend = async pedido => console.log(JSON.stringify({
                    pedido, total: document.getElementById('totalActualDisplay').innerText,
                    reservaOculta: document.getElementById('avisoMesaReservadaPos').classList.names.has('d-none')
                }));
                procesarCobroPOS();
            `, ctx);
        """
        proceso = subprocess.run(['node', '-e', programa], cwd=settings.BASE_DIR, text=True, encoding='utf-8',
                                 input=json.dumps({'qr': qr, 'catalogo': catalogo, 'otro': otro.pk}),
                                 capture_output=True, timeout=15)
        self.assertEqual(proceso.returncode, 0, proceso.stderr)
        resultado = json.loads(proceso.stdout)
        self.assertEqual(resultado['total'], '$7.000')
        self.assertTrue(resultado['reservaOculta'])
        pedido = resultado['pedido']
        self.assertEqual(pedido['montoBonificado'], 6000)
        self.assertFalse(pedido['codigoConvenio'])
        items = {i['producto_id']: i for i in pedido['itemsPayload']}
        self.assertEqual(items[self.producto.id]['convenio_id'], conv.pk)
        self.assertNotIn('convenio_id', items[otro.pk])
        post = {'items_json': json.dumps(pedido['itemsPayload']), 'metodo_pago': 'DEBITO'}
        url = reverse('crear_ticket')
        for conflicto in ({'codigo_convenio': 'INEXISTENTE'}, {'descuento_funcionario': '1'}):
            with self.subTest(conflicto=conflicto):
                self.assertEqual(self.client.post(url, {**post, **conflicto}, HTTP_ACCEPT='application/json').status_code, 400)
        r = self.client.post(url, post, HTTP_ACCEPT='application/json').json()
        self.assertEqual(r['total'], 7000)
        self.assertTrue(Ticket.objects.filter(pk=r['ticket_comprobante_id'], venta_id=r['venta_id']).exists())

    def test_anular_restituye_cupo_y_uso_y_reporta_el_consumo_con_bonificaciones(self):
        from ventas.utils import generar_reporte_estadistico_integral
        from ventas.views import get_locales_data
        hoy = timezone.localdate()
        huesped = ConvenioHuesped.objects.create(codigo_qr='PASE-A', numero_cabana='1', nombre_titular='Titular',
            fecha_checkin=hoy, fecha_checkout=hoy, tipo_beneficio='DESCUENTO_MONTO', valor_descuento=1000)
        oferta = OfertaTemporada.objects.create(nombre='Campaña', fecha_inicio=hoy, fecha_fin=hoy, descuento_porcentaje=25, activa=True)
        post = {'items_json': json.dumps([{'id': self.producto.pk}]), 'codigo_convenio': huesped.token_qr_firmado}
        respuesta = self.client.post(reverse('crear_ticket'), post, HTTP_ACCEPT='application/json').json()
        venta = Venta.objects.get(pk=respuesta['venta_id'])
        self.assertEqual(venta.get_subtotal_consumo(), 3000)
        self.assertEqual(venta.detalles.get().subtotal, 5000)
        self.assertEqual(generar_reporte_estadistico_integral()['ranking_productos'][0]['total_recaudado'], 3000)
        self.assertEqual(get_locales_data()[self.pv.pk]['ventas_categoria'][0]['monto'], 3000)
        self.assertFalse(huesped.puede_consumir_hoy())
        self.assertEqual(ConsumoHuesped.objects.get(convenio=huesped).venta_id, venta.pk)
        oferta.refresh_from_db()
        self.assertEqual(oferta.usos_actuales, 1)
        self.client.force_login(self.admin_user)
        for _ in range(2):
            self.client.post(reverse('anular_venta', args=[venta.pk]), {'motivo_anulacion': 'Cobro duplicado'})
        oferta.refresh_from_db()
        self.assertEqual(oferta.usos_actuales, 0)
        self.assertTrue(huesped.puede_consumir_hoy())

    def test_mesero_valida_convenio_y_liquida_saldo_exacto_en_json(self):
        self.client.force_login(self.mesero_user)
        mesa = Mesa.objects.create(punto_venta=self.pv, identificador='Mesa cobro A')
        self.producto.precio_base = 5
        self.producto.save()
        def comanda(**item):
            return self.client.post(reverse('mesero'), {'accion': 'enviar_comanda', 'venta_id': 0, 'mesa_id': mesa.pk,
                'items_json': json.dumps([{'id': self.producto.pk, 'cantidad': 3, **item}])}, HTTP_ACCEPT='application/json')
        rechazo = comanda(convenio_id=99999)
        self.assertEqual(rechazo.status_code, 400)
        self.assertIn('convenio', rechazo.json()['error'])
        self.assertFalse(mesa.ventas.exists())
        self.assertTrue(comanda().json()['ok'])
        post = {'accion': 'cerrar_cuenta_mesa', 'mesa_id': mesa.pk, 'metodo_pago': 'EFECTIVO'}
        parcial = self.client.post(reverse('mesero'), {**post, 'monto_pago': '6'}, HTTP_ACCEPT='application/json').json()
        self.assertTrue(parcial['es_parcial'])
        self.assertEqual(parcial['saldo_restante'], 9)
        cobro = self.client.post(reverse('mesero'), post, HTTP_ACCEPT='application/json').json()
        self.assertEqual(cobro['total'], 9)
        venta = Venta.objects.get(pk=cobro['venta_id'])
        self.assertEqual(venta.cajero, self.caja.cajero)
        self.assertIn('Abonos parciales previos: -$6', Ticket.objects.get(venta=venta, tipo_destino='COMPROBANTE').contenido_impresion)
        from ventas.exportador_reportes import obtener_datos_reporte
        from ventas.views import get_locales_data
        resumen = get_locales_data()[self.pv.pk]
        self.assertEqual((resumen['tickets_emitidos'], resumen['total_ventas']), (1, 15))
        self.assertEqual(obtener_datos_reporte(tipo_rango='dia')['total_tickets'], 1)

    def test_revertir_abono_con_redondeo_no_incrementa_consumo_original(self):
        mesa = Mesa.objects.create(punto_venta=self.pv, identificador='Mesa con abono', estado='OCUPADA')
        madre = Venta.objects.create(caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
                                    modalidad='MESA', mesa=mesa, total=5000, estado='ABIERTA')
        resultado = self.client.post(reverse('vendedor'), {
            'accion': 'cobrar_cuenta_mesa', 'mesa_id': mesa.pk, 'monto_pago': '1007',
            'monto_propina': '10', 'metodo_pago': 'EFECTIVO'
        }, HTTP_ACCEPT='application/json').json()
        abono = Venta.objects.get(pk=resultado['venta_id'])
        self.assertEqual((abono.total_sin_redondeo, abono.total), (1017, 1020))
        self.client.force_login(self.admin_user)
        self.client.post(reverse('anular_venta', args=[abono.pk]), {'motivo_anulacion': 'Abono equivocado'})
        madre.refresh_from_db()
        self.assertEqual((madre.total, madre.total_sin_redondeo, madre.monto_abonado_parcial), (5000, 5000, 0))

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

    def test_admin_pos_nueva_jornada_con_caja_propia(self):
        self.client.force_login(self.admin_user)
        self.assertRedirects(self.client.get(reverse('crear_ticket')), reverse('administrador_pos'))
        self.client.post(reverse('abrir_caja'))
        self.assertTrue(Caja.objects.filter(jornada=self.jornada, cajero=self.admin_user, estado='ABIERTA').exists())
        Caja.objects.filter(jornada=self.jornada).update(estado='CERRADA', fecha_hora_cierre=timezone.now())
        self.client.post(reverse('cerrar_jornada'), {'jornada_id': self.jornada.pk})
        self.jornada.refresh_from_db()
        self.assertEqual(self.jornada.estado, 'CERRADA')
        self.assertContains(self.client.get(reverse('administrador')), 'Abrir otra jornada')
        self.assertRedirects(self.client.get(reverse('crear_ticket')), reverse('administrador_pos'))
        self.client.post(reverse('abrir_jornada'))
        caja = Caja.objects.get(cajero=self.admin_user, estado='ABIERTA')
        self.assertNotEqual(caja.jornada_id, self.jornada.id)
        self.assertEqual(self.client.get(reverse('crear_ticket')).status_code, 200)

    def test_admin_venta_por_carta_aplica_solo_mejor_campana(self):
        self.client.force_login(self.admin_user)
        self.client.post(reverse('abrir_caja'))
        self.producto.puntos_venta.clear()
        carta = Menu.objects.create(nombre='Verano', punto_venta=self.pv, activo=True)
        carta.productos.add(self.producto)
        hoy = timezone.localdate()
        for porcentaje in (10, 20):
            OfertaTemporada.objects.create(
                nombre=f'Verano {porcentaje}', fecha_inicio=hoy, fecha_fin=hoy,
                descuento_porcentaje=porcentaje, medio_pago_requerido='DEBITO', activa=True,
            )
        resp = self.client.post(reverse('crear_ticket'), {
            'items_json': json.dumps([{'id': self.producto.pk}]), 'metodo_pago': 'DEBITO',
        }, HTTP_ACCEPT='application/json')
        self.assertEqual(resp.status_code, 200)
        venta = Venta.objects.get(pk=resp.json()['venta_id'])
        self.assertEqual(venta.caja.cajero, self.admin_user)
        self.assertEqual(venta.get_subtotal_consumo(), 4000)
        carta.activo = False
        carta.save(update_fields=['activo'])
        self.assertFalse(self.pv.get_productos_disponibles().filter(pk=self.producto.pk).exists())

    def test_operaciones_sin_perfil_no_modifican_trabajadores(self):
        self.client.force_login(self.admin_user)
        url = reverse('administrador_trabajadores')
        perfil = self.cajero_user.perfil
        for accion in ('modificar', 'trasladar', 'activar', 'desactivar', 'eliminar'):
            with self.subTest(accion=accion):
                self.assertRedirects(self.client.post(url, {'accion': accion, 'perfil_id': ''}), url)
                respuesta = self.client.post(url, {'accion': accion, 'perfil_id': 'x'},
                                             HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(respuesta.json()['status'], 'error')
        perfil.refresh_from_db()
        self.assertTrue(perfil.activo)
        self.assertEqual(perfil.punto_venta_actual_id, self.pv.pk)

    def test_registro_invalido_ajax_conserva_formulario(self):
        self.client.force_login(self.admin_user)
        total = User.objects.count()
        resp = self.client.post(reverse('administrador_trabajadores'), {
            'accion': 'crear', 'nombre': 'Prueba', 'apellido': 'Modal', 'rol': 'CAJERO',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('contraseña', resp.json()['error'])
        self.assertEqual(User.objects.count(), total)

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

    def test_p0_seguridad_sesion_logout_brute_force_y_rls(self):
        # 1. User-Agent vacío no evade huella cuando ya existe _safari_ua_hash
        c_ua = Client(HTTP_USER_AGENT='Mozilla/5.0 Legit')
        c_ua.force_login(self.admin_user)
        s = c_ua.session
        s['_safari_last_activity'] = time.time()
        s['_safari_ua_hash'] = hash_dato_sensible('Mozilla/5.0 Legit', contexto='session-ua')
        s.save()
        self.assertEqual(c_ua.get(reverse('administrador'), HTTP_USER_AGENT='').status_code, 302)

        # 2. Admin con sesión expirada no revive su sesión visitando /barra/, pero un usuario BARRA sí conserva KDS continuo
        c_exp = Client()
        c_exp.force_login(self.admin_user)
        s_exp = c_exp.session
        s_exp['_safari_last_activity'] = time.time() - (settings.SESSION_INACTIVITY_TIMEOUT + 60)
        s_exp.save()
        self.assertEqual(c_exp.get(reverse('barra')).status_code, 302)
        self.assertEqual(c_exp.get(reverse('administrador')).status_code, 302)

        u_barra = User.objects.create_user(username='barra_p0', password='BarraSuite!2026')
        PerfilEmpleado.objects.create(
            usuario=u_barra, rol='BARRA', punto_venta_actual=self.pv, activo=True, debe_cambiar_clave=False
        )
        c_barra = Client()
        c_barra.force_login(u_barra)
        s_b = c_barra.session
        s_b['_safari_last_activity'] = time.time() - (settings.SESSION_INACTIVITY_TIMEOUT + 60)
        s_b.save()
        self.assertEqual(c_barra.get(reverse('barra')).status_code, 200)

        # 3. Login brute force rotando X-Forwarded-For con SAFARI_TRUST_PROXY=False bloquea igual en el 5to intento
        resp_bf = None
        for i in range(1, 7):
            c_bf = Client()
            resp_bf = c_bf.post(
                reverse('login'),
                {'username': 'inexistente_p0', 'password': 'mal'},
                HTTP_X_FORWARDED_FOR=f'10.0.0.{i}',
                follow=True,
            )
        self.assertContains(resp_bf, 'bloqueado')

        # 4. Logout PUT -> 405 (no 500) y GET cross-site / referer externo rechazado
        c_out = Client()
        c_out.force_login(self.cajero_user)
        self.assertEqual(c_out.put(reverse('logout')).status_code, 405)
        self.assertEqual(c_out.get(reverse('logout'), HTTP_SEC_FETCH_SITE='cross-site').status_code, 302)
        self.assertEqual(c_out.get(reverse('vendedor')).status_code, 200)
        self.assertEqual(c_out.get(reverse('logout'), HTTP_REFERER='https://evil.example/?testserver').status_code, 302)
        self.assertEqual(c_out.get(reverse('vendedor')).status_code, 200)

        # 5. IDOR sobre Ticket en cambiar_estado_pedido y bypass RLS por Menu en api_toggle_stock_producto
        venta_ajena = Venta.objects.create(caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv_secundario, total=3000, estado='ABIERTA')
        pedido_ajeno = Pedido.objects.create(venta=venta_ajena, estado='PENDIENTE')
        ticket_ajeno = Ticket.objects.create(pedido=pedido_ajeno, venta=venta_ajena, codigo='TIK-P0-AJENO', tipo_destino='COCINA', punto_venta=self.pv_secundario)

        u_cocina = User.objects.create_user(username='cocina_p0', password='CocinaSuite!2026')
        PerfilEmpleado.objects.create(
            usuario=u_cocina, rol='COCINERO', punto_venta_actual=self.pv, activo=True, debe_cambiar_clave=False
        )
        c_coc = Client()
        c_coc.force_login(u_cocina)
        r_idor = c_coc.post(
            reverse('cambiar_estado_pedido'),
            {'pedido_id': self.pedido.id, 'nuevo_estado': 'EN_PREPARACION', 'ticket_id': ticket_ajeno.id, 'estacion': 'COCINA'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_idor.status_code, 403)
        ticket_ajeno.refresh_from_db()
        self.assertEqual(ticket_ajeno.estado, 'EMITIDO')

        # Ticket propio al entregar queda en FINALIZADO (no 'ENTREGADO')
        ticket_propio = Ticket.objects.create(pedido=self.pedido, venta=self.venta, codigo='TIK-P0-PROPIO', tipo_destino='COCINA', punto_venta=self.pv)
        self.pedido.estado_cocina = 'LISTO'
        self.pedido.save(update_fields=['estado_cocina'])
        r_ok = c_coc.post(
            reverse('cambiar_estado_pedido'),
            {'pedido_id': self.pedido.id, 'nuevo_estado': 'ENTREGADO', 'ticket_id': ticket_propio.id, 'estacion': 'COCINA'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_ok.status_code, 200)
        ticket_propio.refresh_from_db()
        self.assertEqual(ticket_propio.estado, 'FINALIZADO')

        # Toggle stock RLS via Menu (producto sin puntos_venta directos)
        prod_solo_menu_2 = Producto.objects.create(nombre='Solo Menu Sec P0', categoria=self.producto.categoria, precio_base=2500, activo=True)
        menu_sec = Menu.objects.create(nombre='Menu Sec P0', punto_venta=self.pv_secundario, activo=True)
        menu_sec.productos.add(prod_solo_menu_2)
        r_stock_403 = c_coc.post(reverse('api_toggle_stock_producto'), {'producto_id': prod_solo_menu_2.id})
        self.assertEqual(r_stock_403.status_code, 403)
        prod_solo_menu_2.refresh_from_db()
        self.assertTrue(prod_solo_menu_2.activo)

    def test_p0_negocio_colaciones_balanza_mesero_y_ofertas(self):
        # 1. COLACION no entra en deuda de planilla ni se liquida, y CAJERO no puede auto-otorgarse COLACION
        with self.assertRaises(ValidationError):
            registrar_consumo_interno(
                empleado=self.cajero_user, punto_venta=self.pv,
                items=[{'id': self.producto.id, 'cantidad': 1}],
                usuario_registro=self.cajero_user, tipo_consumo='COLACION', caja=self.caja,
            )
        colacion = registrar_consumo_interno(
            empleado=self.mesero_user, punto_venta=self.pv,
            items=[{'id': self.producto.id, 'cantidad': 1}],
            usuario_registro=self.admin_user, tipo_consumo='COLACION',
        )
        self.assertEqual(self.mesero_user.perfil.total_fiado_pendiente(), Decimal('0.00'))
        self.assertEqual(liquidar_consumos_por_planilla([colacion.id], supervisor=self.admin_user), 0)
        colacion.refresh_from_db()
        self.assertEqual(colacion.estado, 'REGISTRADO')

        # 2. Balanza Digital: peso_gramos=350 (cantidad=2) sobre producto de $10.000/kg cobra $7.000 en servidor + ROUND_HALF_UP
        prod_balanza = Producto.objects.create(nombre='Carne Buffet Kg P0', categoria=self.producto.categoria, precio_base=Decimal('10000'), activo=True)
        prod_balanza.puntos_venta.add(self.pv)
        self.client.force_login(self.cajero_user)
        r_bal = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_balanza.id, 'cantidad': 2, 'peso_gramos': 350, 'precio_especial': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_bal.status_code, 200)
        venta_bal = Venta.objects.order_by('-id').first()
        self.assertEqual(venta_bal.total, Decimal('7000'))

        # 3. Catálogo de mesero preserva precio_base en PRECIO_FIJO y no pisa a $1 en SEGUNDA_1; descuentos >100% no dan negativo
        prod_seg = Producto.objects.create(
            nombre='Empanada P0', categoria=self.producto.categoria, precio_base=Decimal('2500'),
            activo=True, en_oferta=True, tipo_oferta='SEGUNDA_1', precio_oferta=Decimal('1'),
        )
        prod_seg.puntos_venta.add(self.pv)
        prod_fijo = Producto.objects.create(
            nombre='Chorrillana Fija P0', categoria=self.producto.categoria, precio_base=Decimal('5000'),
            activo=True, en_oferta=True, tipo_oferta='PRECIO_FIJO', precio_oferta=Decimal('3500'),
        )
        prod_fijo.puntos_venta.add(self.pv)
        self.client.force_login(self.mesero_user)
        resp_m = self.client.get(reverse('mesero'))
        self.assertEqual(resp_m.status_code, 200)
        cat_prods = {p['nombre']: p for p in resp_m.context['catalogo_productos']}
        self.assertIn('Empanada P0', cat_prods)
        self.assertEqual(cat_prods['Empanada P0']['precio'], 2500)
        self.assertEqual(cat_prods['Chorrillana Fija P0']['precio'], 3500)
        self.assertEqual(cat_prods['Chorrillana Fija P0']['precio_base'], 5000)

        prod_pct = Producto(nombre='Test Clamp', precio_base=Decimal('5000'), en_oferta=True, tipo_oferta='DESCUENTO_PCT', descuento_pct=Decimal('150'))
        total_pct, _, _ = prod_pct.calcular_total_promocion(1)
        self.assertEqual(total_pct, Decimal('0'))

        hoy_local = timezone.localdate()
        oferta = OfertaTemporada(
            nombre='Clamp', tipo_campana='GENERAL', descuento_porcentaje=Decimal('150'),
            fecha_inicio=hoy_local, fecha_fin=hoy_local, activa=True,
        )
        self.assertTrue(oferta.es_vigente())
        self.assertEqual(oferta.calcular_descuento(Decimal('10000')), Decimal('10000'))
        oferta_15 = OfertaTemporada(
            nombre='Dto15', tipo_campana='GENERAL', descuento_porcentaje=Decimal('15'),
            fecha_inicio=hoy_local, fecha_fin=hoy_local, activa=True,
        )
        self.assertEqual(oferta_15.calcular_descuento(Decimal('1225')), Decimal('184'))

    def test_tanda2_admin_header_dashboard_y_contratos_html_p1(self):
        from django.utils import timezone
        from ventas.models import AlertaTraslado

        alerta = AlertaTraslado.objects.create(
            empleado=self.cajero_user,
            punto_venta_origen=self.pv,
            punto_venta_destino=self.pv,
            autorizado_por=self.admin_user,
            motivo='Traslado de prueba P1 para validar fecha_hora en header',
            leida=False,
        )
        self.client.force_login(self.admin_user)

        rutas_admin = [
            reverse('administrador'),
            reverse('administrador_local', args=[self.pv.id]),
            reverse('administrador_trabajadores'),
            reverse('administrador_mesas'),
            reverse('administrador_productos'),
            reverse('administrador_menus'),
            reverse('administrador_gestion'),
            reverse('administrador_historial'),
            reverse('administrador_dashboard'),
            reverse('administrador_convenios'),
            reverse('administrador_ofertas_temporada'),
            reverse('administrador_consumos'),
        ]
        for ruta in rutas_admin:
            with self.subTest(ruta=ruta):
                resp = self.client.get(ruta)
                self.assertEqual(resp.status_code, 200)
                self.assertIn('locales', resp.context)
                self.assertIn('alertas_traslado', resp.context)
                self.assertIn('total_alertas_no_leidas', resp.context)
                self.assertIn('en_horario', resp.context)
                self.assertGreaterEqual(resp.context['total_alertas_no_leidas'], 1)
                html = resp.content.decode('utf-8')
                self.assertIn(alerta.motivo[:25], html)
                self.assertNotIn('creado_en', html)

        # Dashboard export date controls reflect dynamic current year/month (not frozen in 2026-10)
        resp_dash = self.client.get(reverse('administrador_dashboard'))
        hoy_local = timezone.localdate()
        self.assertEqual(resp_dash.context['hoy_iso'], hoy_local.isoformat())
        meses_vals = [m['valor'] for m in resp_dash.context['meses_exportacion']]
        self.assertEqual(meses_vals[0], hoy_local.strftime('%Y-%m'))
        self.assertIn(hoy_local.isoformat(), resp_dash.content.decode('utf-8'))

        # Verify key P1 HTML attributes/forms in views
        resp_prod = self.client.get(reverse('administrador_productos'))
        html_prod = resp_prod.content.decode('utf-8')
        self.assertIn('name="descuento_pct"', html_prod)
        self.assertIn('producto-fila', html_prod)

        from ventas.models import Mesa
        Mesa.objects.create(identificador='Mesa Admin Header P1', punto_venta=self.pv, estado='HABILITADA')
        resp_mesas = self.client.get(reverse('administrador_mesas'))
        self.assertIn('mesa-item', resp_mesas.content.decode('utf-8'))

        resp_gest = self.client.get(reverse('administrador_gestion'))
        self.assertIn('value="INACTIVA"', resp_gest.content.decode('utf-8'))

        resp_conv = self.client.get(reverse('administrador_convenios'))
        self.assertIn('data-bs-target="#modalNuevoPase"', resp_conv.content.decode('utf-8'))

        self.client.force_login(self.cajero_user)
        resp_vend = self.client.get(reverse('vendedor'))
        html_vend = resp_vend.content.decode('utf-8')
        self.assertEqual(html_vend.count('id="accionesTicketVendedorBox"'), 1)
        self.assertEqual(html_vend.count('id="badgesMesasSalonBox"'), 1)

        self.client.force_login(self.admin_user)
        resp_cocina = self.client.get(f"{reverse('cocina')}?local_id={self.pv.id}")
        self.assertIn('id="kdsCsrfForm"', resp_cocina.content.decode('utf-8'))
        resp_barra = self.client.get(f"{reverse('barra')}?local_id={self.pv.id}")
        self.assertIn('id="kdsCsrfForm"', resp_barra.content.decode('utf-8'))

    def test_tanda2_excel_iva_contingencia_traspaso_y_split_bill_p1(self):
        from datetime import timedelta
        from decimal import Decimal
        import openpyxl
        from django.utils import timezone
        from ventas.exportador_reportes import obtener_datos_reporte, generar_excel_ventas
        from ventas.models import Venta, DetalleVenta, Mesa, Caja, Jornada, Pedido
        from ventas.utils import (
            generar_contenido_comprobante_venta,
            proteger_contingencia_operativa,
            MAX_MINUTOS_ABANDONO_CONTINGENCIA,
        )

        # 1. Comprobante IVA exacto ($5.000 -> Neto $4.202 + IVA $798) sin alterar Venta.get_monto_neto()
        prod_5k = Producto.objects.create(
            nombre='Combo Exacto P1',
            categoria=self.producto.categoria,
            precio_base=Decimal('5000'),
            activo=True,
        )
        prod_5k.puntos_venta.add(self.pv)
        venta_5k = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='VENTA_RAPIDA', metodo_pago='DEBITO',
            total_sin_redondeo=Decimal('5000'), redondeo_ley_20956=Decimal('0'),
            total=Decimal('5000'), estado='PAGADA',
        )
        DetalleVenta.objects.create(
            venta=venta_5k, producto=prod_5k, cantidad=1,
            precio_aplicado=Decimal('5000'), subtotal=Decimal('5000'),
        )
        self.assertEqual(venta_5k.get_monto_neto(), Decimal('4201.68'))
        comp_txt = generar_contenido_comprobante_venta(venta_5k)
        self.assertIn('$4.202', comp_txt)
        self.assertIn('$798', comp_txt)

        # 2. Excel: TOTAL RECAUDADO alineado en col 6 ('dia'), col 4 ('semana'/'mes') y col 3 ('15_meses')
        hoy_str = timezone.localdate().isoformat()
        for rango, col_esperada in [('dia', 6), ('semana', 4), ('mes', 4), ('15_meses', 3)]:
            with self.subTest(rango=rango):
                datos = obtener_datos_reporte(tipo_rango=rango, fecha_str=hoy_str)
                excel_io = generar_excel_ventas(datos)
                wb = openpyxl.load_workbook(excel_io)
                ws = wb.active
                fila_tot = None
                for row in range(1, ws.max_row + 1):
                    if ws.cell(row=row, column=1).value == 'TOTAL RECAUDADO:':
                        fila_tot = row
                        break
                self.assertIsNotNone(fila_tot)
                self.assertEqual(float(ws.cell(row=fila_tot, column=col_esperada).value), float(datos['total_ventas']))

        # 3. Contingencia >= 12h (720 min) y preservación de cuentas de hoy con abono parcial (reloj determinista a las 18:00)
        from unittest.mock import patch
        self.assertGreaterEqual(MAX_MINUTOS_ABANDONO_CONTINGENCIA, 720)
        tz_scl = timezone.get_current_timezone()
        hoy_ref = timezone.localdate()
        ahora_18 = timezone.make_aware(timezone.datetime.combine(hoy_ref, timezone.datetime.min.time()).replace(hour=18), tz_scl)
        mesa_p1 = Mesa.objects.create(identificador='Mesa P1 Split', punto_venta=self.pv, estado='OCUPADA')
        v_4h = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='MESA', mesa=mesa_p1, total_sin_redondeo=Decimal('10000'),
            total=Decimal('10000'), estado='ABIERTA',
        )
        Venta.objects.filter(id=v_4h.id).update(fecha_hora=ahora_18 - timedelta(hours=4))
        with patch('django.utils.timezone.now', return_value=ahora_18):
            proteger_contingencia_operativa(usuario=self.admin_user, forzar=True)
        v_4h.refresh_from_db()
        self.assertEqual(v_4h.estado, 'ABIERTA')

        # Venta con abono parcial hoy no se anula (ni sus pedidos antiguos) aunque exceda umbral de 12h
        v_4h.monto_abonado_parcial = Decimal('4000')
        v_4h.total = Decimal('6000')
        v_4h.total_sin_redondeo = Decimal('6000')
        v_4h.save()
        ped_temprano = Pedido.objects.create(venta=v_4h, estado='PENDIENTE')
        ts_temprano = ahora_18 - timedelta(hours=13)
        Venta.objects.filter(id=v_4h.id).update(fecha_hora=ts_temprano)
        Pedido.objects.filter(id=ped_temprano.id).update(creado_en=ts_temprano, actualizado_en=ts_temprano)
        with patch('django.utils.timezone.now', return_value=ahora_18):
            proteger_contingencia_operativa(usuario=self.admin_user, forzar=True)
        v_4h.refresh_from_db()
        ped_temprano.refresh_from_db()
        self.assertEqual(v_4h.estado, 'ABIERTA')
        self.assertEqual(ped_temprano.estado, 'PENDIENTE')

        # 4. Split Bill: bloquear anular cuenta padre con abono activo; anular abono restaura saldo origen; supervisor inactivo rechazado
        v_abono = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='MESA', mesa=mesa_p1, metodo_pago='DEBITO',
            propina=Decimal('400'), porcentaje_propina=10,
            total_sin_redondeo=Decimal('4400'), total=Decimal('4400'),
            venta_origen=v_4h, estado='PAGADA',
        )
        self.client.force_login(self.admin_user)
        self.client.post(reverse('anular_venta', args=[v_4h.id]), {'motivo_anulacion': 'Intento anular padre con abono'}, follow=True)
        v_4h.refresh_from_db()
        self.assertEqual(v_4h.estado, 'ABIERTA')

        self.client.post(reverse('anular_venta', args=[v_abono.id]), {'motivo_anulacion': 'Reverso de abono parcial P1'}, follow=True)
        v_abono.refresh_from_db()
        v_4h.refresh_from_db()
        self.assertEqual(v_abono.estado, 'ANULADA')
        self.assertEqual(v_4h.monto_abonado_parcial, Decimal('0.00'))
        self.assertEqual(v_4h.total, Decimal('10000.00'))
        self.assertEqual(v_4h.total_sin_redondeo, Decimal('10000.00'))

        # No se puede anular un abono parcial si su cuenta origen ya fue cerrada (PAGADA)
        v_abono2 = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='MESA', mesa=mesa_p1, metodo_pago='DEBITO',
            propina=Decimal('0'), total_sin_redondeo=Decimal('4000'), total=Decimal('4000'),
            venta_origen=v_4h, estado='PAGADA',
        )
        v_4h.monto_abonado_parcial = Decimal('4000')
        v_4h.total = Decimal('6000')
        v_4h.estado = 'PAGADA'
        v_4h.save()
        self.client.post(reverse('anular_venta', args=[v_abono2.id]), {'motivo_anulacion': 'Intento anular abono tras cierre'}, follow=True)
        v_abono2.refresh_from_db()
        self.assertEqual(v_abono2.estado, 'PAGADA')

        # Supervisor con perfil inactivo no puede autorizar anulación
        self.admin_user.perfil.activo = False
        self.admin_user.perfil.save(update_fields=['activo'])
        self.client.force_login(self.cajero_user)
        self.client.post(
            reverse('anular_venta', args=[venta_5k.id]),
            {
                'motivo_anulacion': 'Supervisor inactivo no autorizado',
                'supervisor_username': self.admin_user.username,
                'supervisor_password': 'Password123!',
            },
            follow=True,
        )
        venta_5k.refresh_from_db()
        self.assertEqual(venta_5k.estado, 'PAGADA')
        self.admin_user.perfil.activo = True
        self.admin_user.perfil.save(update_fields=['activo'])

        # 5. [TRASPASO_PENDIENTE] se preserva si cajero abre nueva caja con monto manual > 0
        from django.contrib.auth.models import User
        from ventas.models import PerfilEmpleado
        from ventas.security import VERSION_POLITICA_ACTUAL, VERSION_TERMINOS_ACTUAL

        cajero_trasp = User.objects.create_user(username='cajero_traspaso_p1', password='Password123!', first_name='CajeroT')
        PerfilEmpleado.objects.create(
            usuario=cajero_trasp, rol='CAJERO', punto_venta_actual=self.pv,
            activo=True, debe_cambiar_clave=False,
        )
        cajero_trasp.consentimientos.create(
            acepto_privacidad=True, acepto_terminos=True,
            version_politica=VERSION_POLITICA_ACTUAL, version_terminos=VERSION_TERMINOS_ACTUAL,
        )
        jornada_ayer = Jornada.objects.create(usuario_apertura=self.admin_user, estado='CERRADA')
        Jornada.objects.filter(id=jornada_ayer.id).update(fecha=timezone.localdate() - timedelta(days=1))
        caja_ayer = Caja.objects.create(
            jornada=jornada_ayer, cajero=cajero_trasp, punto_venta=self.pv,
            nombre='Caja Ayer P1', monto_apertura=Decimal('0'),
            total_efectivo_declarado=Decimal('25000'), estado='CERRADA',
            observaciones='Corte [TRASPASO_PENDIENTE]',
        )
        self.client.force_login(cajero_trasp)
        self.client.post(reverse('abrir_caja'), {'monto_apertura': '10000'})
        caja_ayer.refresh_from_db()
        self.assertIn('[TRASPASO_PENDIENTE]', caja_ayer.observaciones)

        # Y cuando ese cajero abre su siguiente caja en nueva jornada con monto_apertura=0, consume el traspaso pendiente
        Jornada.objects.filter(id=self.jornada.id).update(estado='CERRADA')
        Jornada.objects.create(usuario_apertura=self.admin_user, estado='ABIERTA')
        self.client.post(reverse('abrir_caja'), {'monto_apertura': '0'})
        caja_ayer.refresh_from_db()
        self.assertIn('[TRASPASO_APLICADO]', caja_ayer.observaciones)

    def test_tanda3_rendimiento_prefetch_paginacion_y_tcp_post_atomic_p2(self):
        from decimal import Decimal
        from unittest.mock import patch
        from django.db import connection
        from ventas.models import Venta, Pedido, Entrega, Ticket, Mesa, PuntoImpresion
        from ventas.utils import calcular_tiempos_promedio_local, calcular_metricas_ocupacion_local

        # 1. Pedido.fecha_entregado respeta prefetch_related('entregas') con 0 queries SQL adicionales
        venta_p2 = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='VENTA_RAPIDA', metodo_pago='DEBITO', total=Decimal('3000'), estado='PAGADA',
        )
        pedidos_p2 = []
        for _ in range(5):
            ped = Pedido.objects.create(venta=venta_p2, estado='ENTREGADO')
            Entrega.objects.create(pedido=ped, usuario_entrega=self.cajero_user)
            pedidos_p2.append(ped)

        lista_prefetched = list(Pedido.objects.filter(id__in=[p.id for p in pedidos_p2]).prefetch_related('entregas'))
        with self.assertNumQueries(0):
            for p in lista_prefetched:
                _ = p.fecha_entregado

        tiempos = calcular_tiempos_promedio_local(punto_venta=self.pv)
        self.assertGreaterEqual(tiempos['total_entregados'], 5)

        # 2. calcular_metricas_ocupacion_local resuelve ocupación y duración en batch (2 queries constantes para múltiples mesas)
        for idx in range(5):
            m = Mesa.objects.create(identificador=f'Mesa Batch {idx}', punto_venta=self.pv, estado='HABILITADA')
            if idx < 2:
                Venta.objects.create(
                    caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
                    modalidad='MESA', mesa=m, total=Decimal('1000'), estado='ABIERTA',
                )
        with self.assertNumQueries(2):
            oc = calcular_metricas_ocupacion_local(punto_venta=self.pv)
        self.assertGreaterEqual(oc['mesas_ocupadas'], 2)

        # 3. menus y gestion sin count() extra en template + historial paginado (<= 50 eventos/página)
        self.client.force_login(self.admin_user)
        for i in range(55):
            Venta.objects.create(
                caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
                modalidad='VENTA_RAPIDA', metodo_pago='EFECTIVO', total=Decimal('1000'), estado='PAGADA',
            )
        resp_h1 = self.client.get(reverse('administrador_historial'))
        self.assertEqual(resp_h1.status_code, 200)
        self.assertEqual(len(resp_h1.context['eventos']), 50)
        self.assertGreaterEqual(resp_h1.context['total_eventos_filtrados'], 56)
        self.assertTrue(resp_h1.context['page_obj'].has_next())

        resp_h2 = self.client.get(f"{reverse('administrador_historial')}?page=2")
        self.assertEqual(resp_h2.status_code, 200)
        self.assertGreaterEqual(len(resp_h2.context['eventos']), 6)

        # 4. crear_ticket despacha TCP FUERA de transaction.atomic() y expone json_script válido
        PuntoImpresion.objects.update_or_create(
            punto_venta=self.pv,
            tipo_destino='COCINA',
            defaults={
                'nombre': 'Termica P2 PostAtomic',
                'tipo_conexion': 'RED',
                'direccion_ip': '127.0.0.1',
                'puerto': 9199,
                'activo': True,
            },
        )
        savepoints_durante_tcp = []
        sp_base = len(connection.savepoint_ids)

        def fake_enviar(ticket, usuario=None):
            savepoints_durante_tcp.append(len(connection.savepoint_ids))
            return {'exito': True, 'ticket': ticket, 'modo': 'RED'}

        self.client.force_login(self.cajero_user)
        resp_get_ct = self.client.get(reverse('crear_ticket'))
        self.assertEqual(resp_get_ct.status_code, 200)
        self.assertIn('productos_pos_data', resp_get_ct.context)
        self.assertIn('ofertas_pos_list', resp_get_ct.context)
        html_ct = resp_get_ct.content.decode('utf-8')
        self.assertNotIn('productos_pos_json|safe', html_ct)
        self.assertNotIn('76.543.210-K', html_ct)

        with patch('ventas.utils.enviar_a_impresora', side_effect=fake_enviar):
            resp_post_ct = self.client.post(
                reverse('crear_ticket'),
                {
                    'items_json': json.dumps([{'producto_id': self.producto.id, 'cantidad': 1}]),
                    'modalidad': 'VENTA_RAPIDA',
                    'metodo_pago': 'DEBITO',
                },
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
        self.assertEqual(resp_post_ct.status_code, 200)
        self.assertNotIn('aviso_impresion', resp_post_ct.json())
        self.assertTrue(len(savepoints_durante_tcp) >= 1)
        self.assertTrue(all(sp == sp_base for sp in savepoints_durante_tcp))

    def test_tanda3_hardening_propina_redirects_admin_y_logging_p2(self):
        from decimal import Decimal
        from unittest.mock import patch
        from django.contrib import admin
        from ventas.models import (
            ConvenioHuesped, ConsumoHuesped, OfertaTemporada,
            RegistroConsentimiento, LecturaPedidoListo, Ticket, Venta, Pedido,
        )

        # 1. Todos los modelos P2 registrados en Django Admin y RegistroConsentimiento inmutable (sin alta/edición/borrado)
        from django.test import RequestFactory
        rf_adm = RequestFactory()
        req_adm = rf_adm.get('/admin/')
        req_adm.user = self.admin_user
        for modelo in (ConvenioHuesped, ConsumoHuesped, OfertaTemporada, RegistroConsentimiento, LecturaPedidoListo):
            self.assertIn(modelo, admin.site._registry)
        consent_admin = admin.site._registry[RegistroConsentimiento]
        self.assertFalse(consent_admin.has_add_permission(req_adm))
        self.assertFalse(consent_admin.has_change_permission(req_adm))
        self.assertFalse(consent_admin.has_delete_permission(req_adm))

        # 2. exportar_reporte_ventas sanitiza tipo_rango malicioso en Content-Disposition y dashboard usa json_script
        self.client.force_login(self.admin_user)
        resp_dash_js = self.client.get(reverse('administrador_dashboard'))
        self.assertIn('id="chartDataJson"', resp_dash_js.content.decode('utf-8'))
        resp_exp = self.client.get(reverse('exportar_reporte_ventas'), {'tipo_rango': '../../evil\r\n', 'formato': 'excel'})
        self.assertEqual(resp_exp.status_code, 200)
        disp = resp_exp['Content-Disposition']
        self.assertIn('_15_meses_', disp)
        self.assertNotIn('evil', disp)

        # 3. Propina 'Infinity'/'NaN' y monto_pago='NaN' no producen HTTP 500
        hoy_local = timezone.localdate()
        OfertaTemporada.objects.create(
            nombre='Promo 100 P2', tipo_campana='GENERAL', descuento_porcentaje=Decimal('100'),
            fecha_inicio=hoy_local, fecha_fin=hoy_local, activa=True,
        )
        self.client.force_login(self.cajero_user)
        for bad_tip in ('Infinity', 'NaN', '-500'):
            resp_tip = self.client.post(
                reverse('crear_ticket'),
                {
                    'items_json': json.dumps([{'producto_id': self.producto.id, 'cantidad': 1}]),
                    'modalidad': 'VENTA_RAPIDA',
                    'metodo_pago': 'EFECTIVO',
                    'monto_propina': bad_tip,
                },
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(resp_tip.status_code, 200)
            self.assertEqual(resp_tip.json()['propina'], 0.0)

        from ventas.models import Mesa
        mesa_nan = Mesa.objects.create(identificador='Mesa NaN P2', punto_venta=self.pv, estado='OCUPADA')
        Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='MESA', mesa=mesa_nan, total=Decimal('3000'), estado='ABIERTA',
        )
        resp_nan_vend = self.client.post(
            reverse('vendedor'),
            {'accion': 'cobrar_cuenta_mesa', 'mesa_id': mesa_nan.id, 'monto_pago': 'NaN', 'metodo_pago': 'DEBITO'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_nan_vend.status_code, 200)
        self.assertTrue(resp_nan_vend.json()['ok'])

        # 3b. cerrar_cuenta_mesa con mesa_id inválido en mesero responde 400 sin HTTP 500
        self.client.force_login(self.mesero_user)
        resp_mesa_bad = self.client.post(
            reverse('mesero'),
            {'accion': 'cerrar_cuenta_mesa', 'mesa_id': 'abc', 'metodo_pago': 'DEBITO'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_mesa_bad.status_code, 400)

        # 4. reimprimir_ticket y reintentar_impresion rechazan GET en mismo local (405) y validan RLS (403) en otro local
        self.client.force_login(self.cajero_user)
        v_p2 = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='VENTA_RAPIDA', metodo_pago='DEBITO', total=Decimal('2000'), estado='PAGADA',
        )
        ped_p2 = Pedido.objects.create(venta=v_p2, estado='PENDIENTE')
        t_p2 = Ticket.objects.create(
            pedido=ped_p2, venta=v_p2, punto_venta=self.pv,
            tipo_destino='COCINA', codigo='TK-P2-405',
            contenido_impresion='TEST', estado='EMITIDO',
        )
        self.assertEqual(self.client.get(reverse('reimprimir_ticket', args=[t_p2.id])).status_code, 405)
        self.assertEqual(self.client.get(reverse('reintentar_impresion', args=[t_p2.id])).status_code, 405)
        from ventas.models import PuntoVenta
        pv2 = PuntoVenta.objects.create(nombre='Local Otro P2')
        v_otro = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=pv2,
            modalidad='VENTA_RAPIDA', metodo_pago='DEBITO', total=Decimal('1000'), estado='PAGADA',
        )
        ped_otro = Pedido.objects.create(venta=v_otro, estado='PENDIENTE')
        t_otro = Ticket.objects.create(
            pedido=ped_otro, venta=v_otro, punto_venta=pv2,
            tipo_destino='COCINA', codigo='TK-OTRO-403',
            contenido_impresion='TEST', estado='EMITIDO',
        )
        self.assertEqual(self.client.get(reverse('reintentar_impresion', args=[t_otro.id])).status_code, 403)

        # 5. cambiar_estado_pedido ignora HTTP_REFERER cross-origin (sin Open Redirect)
        self.client.force_login(self.admin_user)
        resp_est = self.client.post(
            reverse('cambiar_estado_pedido'),
            {'pedido_id': ped_p2.id, 'estado': 'EN_PREPARACION'},
            HTTP_REFERER='https://evil.example/cocina/',
        )
        self.assertEqual(resp_est.status_code, 302)
        self.assertFalse(resp_est['Location'].startswith('https://evil.example'))

        # 6. registrar_consentimiento rechaza HTTP_REFERER externo (CWE-601)
        resp_priv = self.client.post(
            reverse('registrar_consentimiento'),
            {'accion': 'guardar_cookies', 'cookies_funcionales': '1'},
            HTTP_REFERER='https://evil.example/phish',
        )
        self.assertEqual(resp_priv.status_code, 302)
        self.assertFalse(resp_priv['Location'].startswith('https://evil.example'))

        # 7. cambiar_clave_expirada rechaza clave similar al username via validate_password
        self.mesero_user.set_password('ClaveActual#2026!')
        self.mesero_user.save()
        self.client.force_login(self.mesero_user)
        resp_pw2 = self.client.post(
            reverse('cambiar_clave_expirada'),
            {
                'clave_actual': 'ClaveActual#2026!',
                'nueva_clave': f"{self.mesero_user.username.capitalize()}2026!",
                'confirmar_clave': f"{self.mesero_user.username.capitalize()}2026!",
            },
        )
        self.assertEqual(resp_pw2.status_code, 200)
        self.mesero_user.refresh_from_db()
        self.assertTrue(self.mesero_user.check_password('ClaveActual#2026!'))

        # 8. SafariErrorHandlingMiddleware registra excepción y devuelve JSON 500 en /api/
        self.client.force_login(self.admin_user)
        with patch('ventas.views._firma_estado_bd', side_effect=RuntimeError('Boom P2')), \
             self.assertLogs('ventas.middleware', level='ERROR') as cm:
            resp_500_api = self.client.get(reverse('api_sincronizacion_estado'), {'zona': 'ADMIN'})
        self.assertEqual(resp_500_api.status_code, 500)
        self.assertIn('application/json', resp_500_api['Content-Type'])
        self.assertTrue(any('Excepción no controlada' in msg for msg in cm.output))

    def test_descuento_funcionario_50_pos_sin_fiado(self):
        from decimal import Decimal
        from django.utils import timezone
        from ventas.models import Venta, DetalleVenta, RegistroPrecioEspecial, OfertaTemporada, Mesa

        # 1. POS UI oculta opción FIADO y expone Descuento Trabajador 50%
        self.client.force_login(self.cajero_user)
        resp_pos = self.client.get(reverse('crear_ticket'))
        self.assertEqual(resp_pos.status_code, 200)
        html_pos = resp_pos.content.decode('utf-8')
        self.assertIn('id="chkDescuentoFuncionario"', html_pos)
        self.assertNotIn('<option value="FIADO"', html_pos)

        # 2. Producto de $5.000 queda en $2.500 exactos para trabajador y no acumula OfertaTemporada ni cuenta ABIERTA
        prod_5k = Producto.objects.create(
            nombre='Chorrillana Funcionario',
            categoria=self.producto.categoria,
            precio_base=Decimal('5000'),
            activo=True,
        )
        prod_5k.puntos_venta.add(self.pv)
        hoy_local = timezone.localdate()
        OfertaTemporada.objects.create(
            nombre='Dto Extra No Acumulable', tipo_campana='GENERAL', descuento_porcentaje=Decimal('20'),
            fecha_inicio=hoy_local, fecha_fin=hoy_local, activa=True,
        )

        # Rechaza cuenta ABIERTA en mesa con descuento funcionario
        mesa_df = Mesa.objects.create(identificador='Mesa Func 50', punto_venta=self.pv, estado='HABILITADA')
        resp_abierta = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_5k.id, 'cantidad': 1}]),
                'modalidad': 'MESA',
                'mesa_id': mesa_df.id,
                'modo_cuenta': 'ABIERTA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_abierta.status_code, 400)

        # Pedido 1 OK: $5.000 -> $2.500 con auditoría RegistroPrecioEspecial
        resp_ok1 = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_5k.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_ok1.status_code, 200)
        data1 = resp_ok1.json()
        self.assertEqual(data1['total'], 2500.0)
        self.assertEqual(data1['descuento_funcionario'], 2500.0)
        v1 = Venta.objects.get(id=data1['venta_id'])
        det1 = DetalleVenta.objects.get(venta=v1)
        self.assertEqual(det1.precio_original, Decimal('5000'))
        self.assertEqual(det1.precio_aplicado, Decimal('2500'))
        self.assertEqual(det1.subtotal, Decimal('2500'))
        reg1 = RegistroPrecioEspecial.objects.filter(venta=v1, motivo__contains=f"[DESC_FUNCIONARIO:uid={self.mesero_user.id}]").first()
        self.assertIsNotNone(reg1)
        self.assertEqual(reg1.descuento_unitario, Decimal('2500'))
        self.assertIsNone(reg1.convenio_origen)

        # Rechaza combinar Descuento Funcionario con convenio QR de huésped
        resp_qr_conf = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_5k.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'codigo_convenio': 'CAB-DUMMY-QR',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_qr_conf.status_code, 400)

        # Balanza Digital + Funcionario: 200g de $10.000/kg (= $2.000) -> cobra 50% = $1.000 (no $5.000/kg)
        # Además producto con SEGUNDA_1 en catálogo igual aplica redondeo Ley 20.956 en efectivo (no exime por moneda $1)
        prod_bal = Producto.objects.create(
            nombre='Queso Balanza Func',
            categoria=self.producto.categoria,
            precio_base=Decimal('10000'),
            activo=True,
            en_oferta=True,
            tipo_oferta='SEGUNDA_1',
            precio_oferta=Decimal('1'),
        )
        prod_bal.puntos_venta.add(self.pv)

        # Pedido 2 OK (balanza): $2.000 -> $1.000 -> Pedido 3 rechazado 400 (tope diario = 2)
        resp_ok2 = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_bal.id, 'cantidad': 1, 'peso_gramos': 200, 'precio_especial': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_ok2.status_code, 200)
        self.assertEqual(resp_ok2.json()['total'], 1000.0)
        self.assertEqual(resp_ok2.json()['descuento_funcionario'], 1000.0)
        reg_bal = RegistroPrecioEspecial.objects.filter(venta_id=resp_ok2.json()['venta_id']).first()
        self.assertEqual(reg_bal.precio_original, Decimal('2000'))
        self.assertEqual(reg_bal.precio_aplicado, Decimal('1000'))
        self.assertEqual(reg_bal.descuento_unitario, Decimal('1000'))
        self.assertIn('Balanza: 200g', reg_bal.motivo)

        resp_tope3 = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_5k.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_tope3.status_code, 400)

        # Nombre muy largo (> 160 chars) NO trunca el tag [DESC_FUNCIONARIO:uid=...] y mantiene tope de 2 usos
        from django.contrib.auth.models import User
        from ventas.models import PerfilEmpleado
        emp_largo = User.objects.create_user(
            username='emp_nombre_largo_p3', password='Password123!',
            first_name='A' * 90, last_name='B' * 90,
        )
        PerfilEmpleado.objects.create(usuario=emp_largo, rol='MESERO', punto_venta_actual=self.pv, activo=True, debe_cambiar_clave=False)
        for _ in range(2):
            self.assertEqual(
                self.client.post(
                    reverse('crear_ticket'),
                    {
                        'items_json': json.dumps([{'producto_id': prod_5k.id, 'cantidad': 1}]),
                        'modalidad': 'VENTA_RAPIDA',
                        'metodo_pago': 'DEBITO',
                        'descuento_funcionario': '1',
                        'funcionario_id': emp_largo.id,
                    },
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                ).status_code,
                200,
            )
        self.assertEqual(
            self.client.post(
                reverse('crear_ticket'),
                {
                    'items_json': json.dumps([{'producto_id': prod_5k.id, 'cantidad': 1}]),
                    'modalidad': 'VENTA_RAPIDA',
                    'metodo_pago': 'DEBITO',
                    'descuento_funcionario': '1',
                    'funcionario_id': emp_largo.id,
                },
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            ).status_code,
            400,
        )

        # Efectivo sobre producto $5.005 (mitad $2.503) con SEGUNDA_1 en catálogo aplica redondeo Ley 20.956 ($2.500)
        prod_seg_5005 = Producto.objects.create(
            nombre='Hamburguesa Ley Func',
            categoria=self.producto.categoria,
            precio_base=Decimal('5005'),
            activo=True,
            en_oferta=True,
            tipo_oferta='SEGUNDA_1',
            precio_oferta=Decimal('1'),
        )
        prod_seg_5005.puntos_venta.add(self.pv)

        # Anular Pedido 1 libera el cupo diario del colaborador
        self.admin_user.set_password('SupFunc#2026!')
        self.admin_user.save()
        self.client.force_login(self.admin_user)
        self.client.post(reverse('anular_venta', args=[v1.id]), {'motivo_anulacion': 'Anulación libera cupo funcionario'}, follow=True)

        self.client.force_login(self.cajero_user)
        resp_ok3 = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_seg_5005.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'EFECTIVO',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_ok3.status_code, 200)
        self.assertEqual(resp_ok3.json()['total'], 2500.0)
        self.assertEqual(resp_ok3.json()['redondeo'], -3.0)

        # 3. Anti-autoaprobación del cajero: rechazado 403 sin credenciales supervisor, aprobado con credenciales Admin
        resp_self_no = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_5k.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.cajero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_self_no.status_code, 403)

        resp_self_ok = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': prod_5k.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.cajero_user.id,
                'supervisor_username': self.admin_user.username,
                'supervisor_password': 'SupFunc#2026!',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_self_ok.status_code, 200)
        self.assertEqual(resp_self_ok.json()['total'], 2500.0)

    def test_tarifa_trabajador_configurable_admin_y_por_producto(self):
        # 1. Admin visualiza y actualiza regla global (30% y tope diario 1)
        self.client.force_login(self.admin_user)
        resp_admin_get = self.client.get(reverse('administrador_productos'))
        self.assertEqual(resp_admin_get.status_code, 200)
        html_admin = resp_admin_get.content.decode('utf-8')
        self.assertIn('id="globalDescTrabPct"', html_admin)
        self.assertIn('id="globalDescTrabTope"', html_admin)

        # Validación negativa global (>100% o tope 0 no persisten)
        self.client.post(
            reverse('administrador_productos'),
            {'accion': 'configurar_beneficio_trabajador', 'porcentaje_descuento': '120', 'tope_diario_pedidos': '2'},
        )
        self.assertEqual(ConfiguracionBeneficioTrabajador.obtener_vigente().porcentaje_descuento, Decimal('50.00'))

        self.client.post(
            reverse('administrador_productos'),
            {'accion': 'configurar_beneficio_trabajador', 'porcentaje_descuento': '30', 'tope_diario_pedidos': '1'},
        )
        cfg = ConfiguracionBeneficioTrabajador.obtener_vigente()
        self.assertEqual(cfg.porcentaje_descuento, Decimal('30.00'))
        self.assertEqual(cfg.tope_diario_pedidos, 1)

        # 2. Admin crea y edita reglas por producto (PRECIO_FIJO, PORCENTAJE, GLOBAL, EXCLUIDO y Balanza PRECIO_FIJO)
        self.client.post(
            reverse('administrador_productos'),
            {
                'accion': 'crear',
                'nombre': 'Bebida Lata Trab',
                'categoria_id': self.producto.categoria.id,
                'precio_base': '2500',
                'puntos_venta': [self.pv.id],
                'activo': 'on',
                'modo_descuento_trabajador': 'PRECIO_FIJO',
                'descuento_trabajador_pct': '0',
                'precio_trabajador_fijo': '1000',
            },
        )
        bebida_fijo = Producto.objects.get(nombre='Bebida Lata Trab')
        self.assertEqual(bebida_fijo.modo_descuento_trabajador, 'PRECIO_FIJO')
        self.assertEqual(bebida_fijo.precio_trabajador_fijo, 1000)

        sandwich_pct = Producto.objects.create(
            nombre='Sandwich 20% Trab',
            categoria=self.producto.categoria,
            precio_base=Decimal('4000'),
            activo=True,
        )
        sandwich_pct.puntos_venta.add(self.pv)
        self.client.post(
            reverse('administrador_productos'),
            {
                'accion': 'modificar',
                'producto_id': sandwich_pct.id,
                'nombre': sandwich_pct.nombre,
                'categoria_id': self.producto.categoria.id,
                'precio_base': '4000',
                'puntos_venta': [self.pv.id],
                'activo': 'on',
                'modo_descuento_trabajador': 'PORCENTAJE',
                'descuento_trabajador_pct': '20',
                'precio_trabajador_fijo': '',
            },
        )
        sandwich_pct.refresh_from_db()
        self.assertEqual(sandwich_pct.modo_descuento_trabajador, 'PORCENTAJE')
        self.assertEqual(sandwich_pct.descuento_trabajador_pct, Decimal('20.00'))

        postre_global = Producto.objects.create(
            nombre='Postre Global 30%',
            categoria=self.producto.categoria,
            precio_base=Decimal('3000'),
            activo=True,
            modo_descuento_trabajador='GLOBAL',
        )
        postre_global.puntos_venta.add(self.pv)

        cafe_excluido = Producto.objects.create(
            nombre='Cafe Premium Excluido',
            categoria=self.producto.categoria,
            precio_base=Decimal('2000'),
            activo=True,
            modo_descuento_trabajador='EXCLUIDO',
        )
        cafe_excluido.puntos_venta.add(self.pv)

        balanza_fijo = Producto.objects.create(
            nombre='Queso Artesanal Kg',
            categoria=self.producto.categoria,
            precio_base=Decimal('10000'),
            activo=True,
            modo_descuento_trabajador='PRECIO_FIJO',
            precio_trabajador_fijo=6000,
        )
        balanza_fijo.puntos_venta.add(self.pv)

        # 3. Cajero ve configuración dinámica en crear_ticket GET y cobra carrito mixto
        self.client.force_login(self.cajero_user)
        html_pos = self.client.get(reverse('crear_ticket')).content.decode('utf-8')
        self.assertIn('"porcentajeDescTrabDefault": 30.00', html_pos)
        self.assertIn('"modo_desc_trab": "PRECIO_FIJO"', html_pos)
        self.assertIn('"precio_trab_fijo": 1000', html_pos)

        resp_mix = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([
                    {'producto_id': bebida_fijo.id, 'cantidad': 1},       # $2.500 -> $1.000
                    {'producto_id': sandwich_pct.id, 'cantidad': 1},      # $4.000 -> $3.200 (20%)
                    {'producto_id': postre_global.id, 'cantidad': 1},     # $3.000 -> $2.100 (30% global)
                    {'producto_id': cafe_excluido.id, 'cantidad': 1},     # $2.000 -> $2.000 (100% excluido)
                    {'producto_id': balanza_fijo.id, 'cantidad': 1, 'peso_gramos': 250},  # $2.500 -> $1.500 (6000/kg * 0.25kg)
                ]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_mix.status_code, 200)
        data_mix = resp_mix.json()
        self.assertEqual(data_mix['total'], 9800.0)
        self.assertEqual(data_mix['descuento_funcionario'], 4200.0)
        self.assertFalse(
            RegistroPrecioEspecial.objects.filter(venta_id=data_mix['venta_id'], producto=cafe_excluido).exists()
        )
        self.assertEqual(
            RegistroPrecioEspecial.objects.filter(venta_id=data_mix['venta_id'], motivo__contains=f"[DESC_FUNCIONARIO:uid={self.mesero_user.id}]").count(),
            4,
        )

        # 4. Tope diario dinámico = 1 bloquea un segundo pedido del mismo trabajador
        resp_tope = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': bebida_fijo.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_tope.status_code, 400)

        # 5. Pedido solo con producto EXCLUIDO se rechaza (400) sin gastar cupo del colaborador
        resp_solo_excl = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': cafe_excluido.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.admin_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_solo_excl.status_code, 400)
        resp_post_excl = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': bebida_fijo.id, 'cantidad': 1}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.admin_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_post_excl.status_code, 200)
        self.assertEqual(resp_post_excl.json()['total'], 1000.0)

        # 6. Balanza con cantidad=2 (2 x 250g de $10.000/kg -> base_unit $2.500, fijo $6.000/kg -> unit $1.500, subtotal $3.000)
        self.admin_user.set_password('SupBal#2026!')
        self.admin_user.save()
        cfg.tope_diario_pedidos = 5
        cfg.save()
        resp_bal2 = self.client.post(
            reverse('crear_ticket'),
            {
                'items_json': json.dumps([{'producto_id': balanza_fijo.id, 'cantidad': 2, 'peso_gramos': 250}]),
                'modalidad': 'VENTA_RAPIDA',
                'metodo_pago': 'DEBITO',
                'descuento_funcionario': '1',
                'funcionario_id': self.mesero_user.id,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_bal2.status_code, 200)
        self.assertEqual(resp_bal2.json()['total'], 3000.0)
        self.assertEqual(resp_bal2.json()['descuento_funcionario'], 2000.0)
        reg_bal2 = RegistroPrecioEspecial.objects.filter(venta_id=resp_bal2.json()['venta_id'], producto=balanza_fijo).first()
        self.assertEqual(reg_bal2.precio_original, Decimal('2500.00'))
        self.assertEqual(reg_bal2.precio_aplicado, Decimal('1500.00'))

        # 7. Tarifa global en 0% NO cae en fallback 50% en POS HTML y entradas extremas/Unicode no producen 500
        self.client.force_login(self.admin_user)
        resp_zero = self.client.post(
            reverse('administrador_productos'),
            {'accion': 'configurar_beneficio_trabajador', 'porcentaje_descuento': '0', 'tope_diario_pedidos': '2'},
        )
        self.assertEqual(resp_zero.status_code, 302)
        resp_uni = self.client.post(
            reverse('administrador_productos'),
            {'accion': 'configurar_beneficio_trabajador', 'porcentaje_descuento': '10', 'tope_diario_pedidos': '\u00b2'},
        )
        self.assertEqual(resp_uni.status_code, 302)
        resp_over = self.client.post(
            reverse('administrador_productos'),
            {
                'accion': 'modificar',
                'producto_id': bebida_fijo.id,
                'nombre': bebida_fijo.nombre,
                'categoria_id': self.producto.categoria.id,
                'precio_base': '2500',
                'puntos_venta': [self.pv.id],
                'activo': 'on',
                'modo_descuento_trabajador': 'PRECIO_FIJO',
                'precio_trabajador_fijo': '99999999999999999999',
            },
        )
        self.assertEqual(resp_over.status_code, 302)
        bebida_fijo.refresh_from_db()
        self.assertEqual(bebida_fijo.precio_trabajador_fijo, 1000)

        self.client.force_login(self.cajero_user)
        html_pos_zero = self.client.get(reverse('crear_ticket')).content.decode('utf-8')
        self.assertIn('"porcentajeDescTrabDefault": 0.00', html_pos_zero)

    def test_bloque_c_y_d_rendimiento_uniones_ui_y_oferta_temporada(self):
        import datetime as dt_mod
        hoy = timezone.localdate()

        # 1. Lock atómico cache.add en proteger_contingencia_operativa (segunda llamada no forzada retorna cached=True)
        cache.clear()
        res_1 = proteger_contingencia_operativa(usuario=self.admin_user, forzar=False)
        self.assertNotIn('cached', res_1)
        res_2 = proteger_contingencia_operativa(usuario=self.admin_user, forzar=False)
        self.assertTrue(res_2.get('cached'))

        # 2. OfertaTemporada respeta producto_especifico, categoria_aplicable, hora y dias cuando se configuran
        cat_bebidas = Categoria.objects.create(nombre='Bebidas Oferta C')
        prod_bebida = Producto.objects.create(nombre='Jugo Oferta', categoria=cat_bebidas, precio_base=Decimal('2000'), activo=True)
        prod_bebida.puntos_venta.add(self.pv)
        camp_prod = OfertaTemporada.objects.create(
            nombre='Campaña Solo Jugo',
            tipo_campana='GENERAL',
            descuento_porcentaje=Decimal('50.00'),
            fecha_inicio=hoy,
            fecha_fin=hoy,
            producto_especifico=prod_bebida,
            activa=True,
        )
        self.assertEqual(
            camp_prod.calcular_descuento(
                Decimal('7000'),
                items=[
                    {'producto': self.producto, 'subtotal': Decimal('5000')},
                    {'producto': prod_bebida, 'subtotal': Decimal('2000')},
                ],
            ),
            Decimal('1000.00'),
        )
        ahora_local = timezone.localtime()
        camp_fuera_hora = OfertaTemporada.objects.create(
            nombre='Happy Hour Pasada',
            tipo_campana='HAPPY_HOUR',
            descuento_porcentaje=Decimal('20.00'),
            fecha_inicio=hoy,
            fecha_fin=hoy,
            hora_inicio=(ahora_local - dt_mod.timedelta(hours=3)).time().replace(microsecond=0),
            hora_fin=(ahora_local - dt_mod.timedelta(hours=2)).time().replace(microsecond=0),
            activa=True,
        )
        self.assertFalse(camp_fuera_hora.es_vigente(ahora=ahora_local))

        # 3. Uniones UI de Bloque D: backup en administrador, BARRA en errores, favicon, SafariUtils, historial vivo y Ticket link
        self.client.force_login(self.admin_user)
        html_admin = self.client.get(reverse('administrador')).content.decode('utf-8')
        self.assertIn(reverse('administrador_backup'), html_admin)
        self.assertIn('safari_pilar.ico', html_admin)
        self.assertIn('safari_utils.js', html_admin)

        from ventas.views import get_locales_data
        resp_local = self.client.get(reverse('administrador_local', args=[self.pv.id]))
        self.assertEqual(resp_local.status_code, 200)
        self.assertEqual(resp_local.context['local']['id'], self.pv.id)
        self.assertEqual(list(get_locales_data(local_id_filtro=self.pv.id).keys()), [self.pv.id])

        tkt_hist = Ticket.objects.create(
            pedido=self.pedido,
            venta=self.venta,
            codigo='TIK-HIST-BLQD',
            tipo_destino='COMPROBANTE',
            punto_venta=self.pv,
            numero_reimpresiones=1,
            ultima_reimpresion_por=self.admin_user,
            fecha_hora_reimpresion=timezone.now(),
        )
        html_hist = self.client.get(reverse('administrador_historial')).content.decode('utf-8')
        self.assertIn('id="contadorHistorialEnVivo"', html_hist)
        self.assertIn('id="sinHistorialMensaje"', html_hist)
        self.assertIn(reverse('ver_imprimir_ticket_digital', args=[tkt_hist.id]), html_hist)

        html_dash = self.client.get(reverse('administrador_dashboard')).content.decode('utf-8')
        self.assertIn('data-safari-custom-sync="true"', html_dash)
        self.assertIn('id="seccionTablasInferioresDashboard"', html_dash)

        resp_xlsx = self.client.get(reverse('exportar_reporte_ventas'), {'formato': 'excel', 'tipo_rango': 'dia'})
        self.assertEqual(resp_xlsx.status_code, 200)
        xlsx_bytes = b''.join(resp_xlsx.streaming_content) if getattr(resp_xlsx, 'streaming', False) else resp_xlsx.content
        self.assertGreater(len(xlsx_bytes), 500)

        # BARRA aparece en páginas de error para usuario BARRA autenticado
        u_barra_err = User.objects.create_user(username='barra_err_d', password='BarraErr#2026')
        PerfilEmpleado.objects.create(
            usuario=u_barra_err, rol='BARRA', punto_venta_actual=self.pv, activo=True, debe_cambiar_clave=False
        )
        self.client.force_login(u_barra_err)
        for err_url_name in ('error_403', 'error_404', 'error_500'):
            html_err = self.client.get(reverse(err_url_name)).content.decode('utf-8')
            self.assertIn(reverse('barra'), html_err)

        # POS crear_ticket expone data-safari-local-id y SafariUtils
        self.client.force_login(self.cajero_user)
        html_pos_d = self.client.get(reverse('crear_ticket')).content.decode('utf-8')
        self.assertIn(f'data-safari-local-id="{self.pv.id}"', html_pos_d)
        self.assertIn('safari_utils.js', html_pos_d)

    def test_mesero_modo_app_movil_por_defecto_y_pestanas(self):
        self.client.force_login(self.mesero_user)
        resp = self.client.get(reverse('mesero'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        for marcador in (
            'safari-mesero-movil',
            'data-mobile-tab="mesas"',
            'id="meseroAppShell"',
            'id="meseroMobileNav"',
            'id="btnToggleVistaMovil"',
            'data-mobile-tab-btn="mesas"',
            'data-mobile-tab-btn="menu"',
            'data-mobile-tab-btn="comanda"',
            'id="mobileComandaBar"',
        ):
            self.assertIn(marcador, html)

        base_dir = Path(settings.BASE_DIR)
        css_txt = (base_dir / 'static' / 'css' / 'mesero' / 'mesero.css').read_text(encoding='utf-8')
        js_txt = (base_dir / 'static' / 'js' / 'mesero' / 'mesero.js').read_text(encoding='utf-8')
        self.assertIn('body.safari-mesero-movil .mesero-app-shell', css_txt)
        self.assertIn('max-width: 390px', css_txt)
        self.assertIn('844px', css_txt)
        self.assertIn('inicializarModoVistaMesero', js_txt)
        self.assertIn('cambiarTabMovil', js_txt)

    def test_flujo_vida_real_meseros_concurrencia_capacidad_reserva_y_relevo(self):
        from ventas.views import _firma_estado_bd

        mesero2 = User.objects.create_user(username='mesero_real_2', password='MeseroReal#2026', first_name='Carlos', last_name='Rojas')
        PerfilEmpleado.objects.create(usuario=mesero2, rol='MESERO', punto_venta_actual=self.pv, activo=True, debe_cambiar_clave=False)

        mesa_2 = Mesa.objects.create(identificador='M-Chica-2', punto_venta=self.pv, capacidad=2, estado='HABILITADA')
        mesa_6 = Mesa.objects.create(identificador='M-Grupo-6', punto_venta=self.pv, capacidad=6, estado='HABILITADA')
        mesa_8 = Mesa.objects.create(identificador='M-Grande-8', punto_venta=self.pv, capacidad=8, estado='HABILITADA')
        mesa_res = Mesa.objects.create(identificador='M-Reservada', punto_venta=self.pv, capacidad=4, estado='RESERVADA')

        url_mesero = reverse('mesero')
        hoy = timezone.localdate()

        # 1. Mesero 1 intenta sentar 6 personas en mesa de 2 -> exige confirmación; en mesa de 6 -> asigna responsable y comensales
        self.client.force_login(self.mesero_user)
        r_cap_mal = self.client.post(
            url_mesero,
            {'accion': 'ocupar_mesa', 'mesa_id': mesa_2.id, 'comensales': '6'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_cap_mal.status_code, 400)
        self.assertIn('capacidad para 2', r_cap_mal.json()['error'])

        # 2. Mesa RESERVADA rechaza ocupación/comanda sin confirmación explícita
        r_res_no = self.client.post(
            url_mesero,
            {'accion': 'ocupar_mesa', 'mesa_id': mesa_res.id, 'comensales': '4'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_res_no.status_code, 400)
        self.assertIn('RESERVADA', r_res_no.json()['error'])

        # 3. Mesero 1 abre Mesa 6 para 6 comensales y envía comanda
        firma_antes = _firma_estado_bd(hoy, local_id=self.pv.id)
        r_cmd1 = self.client.post(
            url_mesero,
            {
                'accion': 'enviar_comanda', 'venta_id': 0,
                'mesa_id': mesa_6.id,
                'comensales': '6',
                'items_json': json.dumps([{'id': self.producto.id, 'cantidad': 2}]),
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_cmd1.status_code, 200)
        mesa_6.refresh_from_db()
        self.assertEqual(mesa_6.estado, 'OCUPADA')
        self.assertEqual(mesa_6.mesero_asignado_id, self.mesero_user.id)
        self.assertEqual(mesa_6.comensales_actuales, 6)
        self.assertNotEqual(firma_antes, _firma_estado_bd(hoy, local_id=self.pv.id))

        # 4. Mesero 2 ve la mesa ocupada por Mesero 1 y su intervención directa sin confirmación es retenida (409)
        self.client.force_login(mesero2)
        html_m2 = self.client.get(url_mesero).content.decode('utf-8')
        for marker in ('id="mesasSalonData"', 'id="btnToggleFiltroCapacidad"', 'id="btnTomarRelevoMesa"'):
            self.assertIn(marker, html_m2)

        r_ajena = self.client.post(
            url_mesero,
            {'accion': 'enviar_comanda', 'venta_id': r_cmd1.json()['venta_id'], 'mesa_id': mesa_6.id, 'items_json': json.dumps([{'id': self.producto.id, 'cantidad': 1}])},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_ajena.status_code, 409)
        self.assertEqual(r_ajena.json().get('requiere_confirmacion'), 'otro_mesero')

        # 5. Mesero 2 colabora con confirmación -> suma ronda preservando titularidad de Mesero 1
        r_colab = self.client.post(
            url_mesero,
            {
                'accion': 'enviar_comanda', 'venta_id': r_cmd1.json()['venta_id'],
                'mesa_id': mesa_6.id,
                'modo_atencion': 'colaborar',
                'items_json': json.dumps([{'id': self.producto.id, 'cantidad': 1}]),
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_colab.status_code, 200)
        mesa_6.refresh_from_db()
        self.assertEqual(mesa_6.mesero_asignado_id, self.mesero_user.id)

        # 6. Mesero 2 toma relevo formal -> cambia responsable y registra auditoría
        firma_pre_relevo = _firma_estado_bd(hoy, local_id=self.pv.id)
        r_relevo = self.client.post(
            url_mesero,
            {'accion': 'tomar_relevo_mesa', 'mesa_id': mesa_6.id},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_relevo.status_code, 200)
        mesa_6.refresh_from_db()
        self.assertEqual(mesa_6.mesero_asignado_id, mesero2.id)
        self.assertNotEqual(firma_pre_relevo, _firma_estado_bd(hoy, local_id=self.pv.id))
        self.assertTrue(AlertaTraslado.objects.filter(motivo__startswith='[RELEVO MESA]').exists())

        # 7. Reasignar Mesa 6 (6 comensales): bloquea hacia RESERVADA o mesa chica (2 pers.); permite hacia mesa de 8 pers.
        r_tras_res = self.client.post(
            url_mesero,
            {'accion': 'reasignar_mesa', 'mesa_origen_id': mesa_6.id, 'mesa_destino_id': mesa_res.id},
            follow=True,
        )
        self.assertContains(r_tras_res, 'RESERVADA')

        r_tras_chica = self.client.post(
            url_mesero,
            {'accion': 'reasignar_mesa', 'mesa_origen_id': mesa_6.id, 'mesa_destino_id': mesa_2.id},
            follow=True,
        )
        self.assertContains(r_tras_chica, 'Capacidad insuficiente')

        r_tras_ok = self.client.post(
            url_mesero,
            {'accion': 'reasignar_mesa', 'mesa_origen_id': mesa_6.id, 'mesa_destino_id': mesa_8.id, 'motivo': 'Más espacio'},
            follow=True,
        )
        self.assertContains(r_tras_ok, 'Mesa reasignada exitosamente')
        mesa_6.refresh_from_db()
        mesa_8.refresh_from_db()
        self.assertEqual(mesa_6.estado, 'HABILITADA')
        self.assertIsNone(mesa_6.mesero_asignado_id)
        self.assertEqual(mesa_6.comensales_actuales, 0)
        self.assertEqual(mesa_8.estado, 'OCUPADA')
        self.assertEqual(mesa_8.mesero_asignado_id, mesero2.id)
        self.assertEqual(mesa_8.comensales_actuales, 6)

        # 8. Cobrar cuenta completa limpia titularidad y comensales al liberar Mesa 8
        r_cobro = self.client.post(
            url_mesero,
            {'accion': 'cerrar_cuenta_mesa', 'mesa_id': mesa_8.id, 'metodo_pago': 'EFECTIVO', 'porcentaje_propina': '0'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_cobro.status_code, 200)
        mesa_8.refresh_from_db()
        self.assertEqual(mesa_8.estado, 'HABILITADA')
        self.assertIsNone(mesa_8.mesero_asignado_id)
        self.assertEqual(mesa_8.comensales_actuales, 0)

        # 9. Confirmación explícita en RESERVADA sí permite sentar al cliente de la reserva
        r_res_ok = self.client.post(
            url_mesero,
            {'accion': 'ocupar_mesa', 'mesa_id': mesa_res.id, 'comensales': '4', 'confirmar_reserva': '1'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_res_ok.status_code, 200)
        mesa_res.refresh_from_db()
        self.assertEqual(mesa_res.estado, 'OCUPADA')
        self.assertEqual(mesa_res.mesero_asignado_id, mesero2.id)

        # 10. Marcadores JS de carrito por mesa y filtro de capacidad presentes
        js_txt = (Path(settings.BASE_DIR) / 'static' / 'js' / 'mesero' / 'mesero.js').read_text(encoding='utf-8')
        for js_sym in ('carritosPorMesa', 'aplicarFiltroCapacidadMesas', 'tomarRelevoMesa'):
            self.assertIn(js_sym, js_txt)

    def test_cierre_auditoria_tandas_multi_caja_jornada_kds_e_impresion(self):
        from unittest.mock import patch
        from ventas.utils import generar_reporte_estadistico_integral, reimprimir_ticket
        from ventas.views import get_locales_data

        # 1. Admin supervisando otro local (?local_id=) recibe es_admin=True y no es expulsado
        pv2 = PuntoVenta.objects.create(nombre='Local Supervision 2', activo=True)
        self.client.force_login(self.admin_user)
        delta_admin = self.client.get(reverse('api_sincronizacion_estado'), {'zona': 'COCINA', 'local_id': pv2.id}).json()
        self.assertTrue(delta_admin['ok'])
        self.assertTrue(delta_admin['es_admin'])
        self.assertEqual(delta_admin['perfil_local_id'], pv2.id)

        # 2. Multi-caja: cerrar Caja 1 reasigna cuenta ABIERTA a Caja 2 y permite anularla sin deadlock
        cajero2 = User.objects.create_user(username='cajero_multi_2', password='CajeroMulti#2026')
        PerfilEmpleado.objects.create(usuario=cajero2, rol='CAJERO', punto_venta_actual=self.pv, activo=True, debe_cambiar_clave=False)
        caja2 = Caja.objects.create(jornada=self.jornada, punto_venta=self.pv, cajero=cajero2, monto_apertura=Decimal('5000'), estado='ABIERTA')
        mesa_multi = Mesa.objects.create(identificador='M-MultiCaja', punto_venta=self.pv, capacidad=4, estado='OCUPADA')
        venta_ab = Venta.objects.create(
            caja=self.caja, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='MESA', mesa=mesa_multi, total=Decimal('5000'), estado='ABIERTA',
        )
        self.client.force_login(self.cajero_user)
        self.client.post(reverse('cerrar_caja'), {'caja_id': self.caja.id, 'billetes_5000': '1'})
        self.caja.refresh_from_db()
        venta_ab.refresh_from_db()
        self.assertEqual(self.caja.estado, 'CERRADA')
        self.assertEqual(venta_ab.caja_id, caja2.id)
        self.client.force_login(self.admin_user)
        r_anul_ab = self.client.post(reverse('anular_venta', args=[venta_ab.id]), {'motivo_anulacion': 'Cliente se retiró'}, follow=True)
        self.assertEqual(r_anul_ab.status_code, 200)
        venta_ab.refresh_from_db()
        self.assertEqual(venta_ab.estado, 'ANULADA')

        # 3. Segunda jornada con traspaso pendiente no duplica caja_apertura en get_locales_data()
        caja2.estado = 'CERRADA'
        caja2.total_efectivo_declarado = Decimal('5000')
        caja2.observaciones = '[TRASPASO_APLICADO] Traspaso a jornada 2'
        caja2.save(update_fields=['estado', 'total_efectivo_declarado', 'observaciones'])
        self.jornada.estado = 'CERRADA'
        self.jornada.save(update_fields=['estado'])
        jornada2 = Jornada.objects.create(usuario_apertura=self.admin_user, estado='ABIERTA')
        Caja.objects.create(
            nombre='Caja Turno 2', jornada=jornada2, punto_venta=self.pv,
            cajero=cajero2, monto_apertura=Decimal('5000'), estado='ABIERTA',
        )
        datos_loc = get_locales_data(local_id_filtro=self.pv.id)[self.pv.id]
        self.assertEqual(datos_loc['caja_apertura'], 55000)  # 50000 + 5000 (sin duplicar los 5000 traspasados)

        # 4. reimprimir_ticket con fallo TCP no infla numero_reimpresiones ni corrompe contenido
        tkt_fail = Ticket.objects.create(
            pedido=self.pedido, venta=self.venta, codigo='TIK-FAIL-REIMP',
            tipo_destino='COMPROBANTE', punto_venta=self.pv, contenido_impresion='ORIGINAL',
        )
        PuntoImpresion.objects.update_or_create(
            punto_venta=self.pv, tipo_destino='COMPROBANTE',
            defaults={'nombre': 'Imp Test Fail', 'direccion_ip': '192.0.2.99', 'puerto': 9100, 'tipo_conexion': 'RED', 'activo': True},
        )
        with patch('socket.socket') as mock_sock:
            mock_sock.return_value.connect.side_effect = OSError('Impresora caída')
            tkt_res = reimprimir_ticket(tkt_fail, usuario_solicitante=self.admin_user)
        self.assertEqual(tkt_res.estado_impresion, 'FALLO')
        tkt_fail.refresh_from_db()
        self.assertEqual(tkt_fail.numero_reimpresiones, 0)
        self.assertEqual(tkt_fail.contenido_impresion, 'ORIGINAL')

        # 5. Limite por ticket en 2X1, KDS ISO/count y filtro inválido en dashboard
        prod_2x1 = Producto.objects.create(
            nombre='Bebida 2x1 Limitada', categoria=self.producto.categoria, precio_base=Decimal('2000'),
            en_oferta=True, tipo_oferta='2X1', limite_oferta_por_ticket=1, activo=True,
        )
        tot_2x1, _, _ = prod_2x1.calcular_total_promocion(4)
        self.assertEqual(tot_2x1, Decimal('6000'))  # 1 pack 2x1 ($2000) + 2 unidades a precio base ($4000)

        rep_inv = generar_reporte_estadistico_integral(punto_venta=999999)
        self.assertEqual(rep_inv['ventas']['cantidad_ventas'], 0)
        self.assertEqual(rep_inv['ventas']['total_recaudado'], 0)

        self.pedido.estado = 'ENTREGADO'
        self.pedido.estado_cocina = 'ENTREGADO'
        self.pedido.save(update_fields=['estado', 'estado_cocina'])
        cocinero_u = User.objects.create_user(username='cocinero_audit_1', password='CocineroAudit#2026')
        PerfilEmpleado.objects.create(
            usuario=cocinero_u, rol='COCINERO', punto_venta_actual=self.pv,
            activo=True, debe_cambiar_clave=False,
        )
        self.client.force_login(cocinero_u)
        html_coc = self.client.get(reverse('cocina')).content.decode('utf-8')
        self.assertIn('data-servidor-iso="20', html_coc)
        self.assertIn('Últimos Pedidos Despachados Hoy (1)', html_coc)

        # 6. Toggle de stock en Barra/Cocina con CSRF real (FormData/POST) no debe caer en RawPostDataException
        barra_u = User.objects.create_user(username='barra_audit_1', password='BarraAudit#2026')
        PerfilEmpleado.objects.create(
            usuario=barra_u, rol='BARRA', punto_venta_actual=self.pv,
            activo=True, debe_cambiar_clave=False,
        )
        prod_barra = Producto.objects.create(
            nombre='Bebida Toggle CSRF', categoria=self.producto.categoria,
            precio_base=Decimal('1500'), destino_operativo='BARRA', activo=True,
        )
        prod_barra.puntos_venta.add(self.pv)
        c_csrf = Client(enforce_csrf_checks=True)
        c_csrf.force_login(barra_u)
        c_csrf.get(reverse('barra'))
        csrf_tok = c_csrf.cookies['csrftoken'].value
        r_toggle = c_csrf.post(
            reverse('api_toggle_stock_producto'),
            {'producto_id': str(prod_barra.id), 'local_id': str(self.pv.id), 'csrfmiddlewaretoken': csrf_tok},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_toggle.status_code, 200)
        self.assertTrue(r_toggle.json()['ok'])
        self.assertFalse(r_toggle.json()['activo'])
        self.assertIn('AGOTADO EN BARRA', r_toggle.json()['mensaje'])

        self.client.force_login(self.admin_user)
        html_hist_stk = self.client.get(reverse('administrador_historial'), {'tipo': 'STOCK'}).content.decode('utf-8')
        self.assertIn('Disponibilidad de Producto', html_hist_stk)
        self.assertIn('Bebida Toggle CSRF', html_hist_stk)
        self.assertNotIn('Reasignación de Personal', html_hist_stk)

        # 7. Comprobante con Descuento Trabajador no filtra etiqueta interna [DESC_FUNCIONARIO:uid=...] y cuadra Subtotal Lista
        from ventas.models import DetalleVenta
        from ventas.utils import generar_contenido_comprobante_venta
        v_desc = Venta.objects.create(
            caja=caja2, cajero=self.cajero_user, punto_venta=self.pv,
            modalidad='MOSTRADOR', metodo_pago='EFECTIVO',
            total_sin_redondeo=Decimal('4250'), total=Decimal('4250'), estado='PAGADA',
        )
        DetalleVenta.objects.create(
            venta=v_desc, producto=self.producto, cantidad=1,
            precio_original=Decimal('8500'), precio_aplicado=Decimal('4250'),
            subtotal=Decimal('4250'), es_precio_especial=True,
            motivo_precio_especial='[DESC_FUNCIONARIO:uid=5] Desc. Trabajador 50% (Esteban Paredes G.)',
        )
        txt_desc = generar_contenido_comprobante_venta(v_desc)
        self.assertNotIn('[DESC_FUNCIONARIO', txt_desc)
        self.assertNotIn('[[', txt_desc)
        self.assertIn('(Desc. Trabajador 50%', txt_desc)
        self.assertIn('Subtotal Lista:', txt_desc)
        self.assertIn('$8.500', txt_desc)
        self.assertIn('Descuentos / Convenios:', txt_desc)
        self.assertIn('-$4.250', txt_desc)

