import subprocess

from django.conf import settings
from django.urls import reverse

from ventas.models import Jornada, Mesa, Pedido, Venta
from ventas.test_suites.base import SafariDemoTestCase


class SalonMovilTests(SafariDemoTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.mesero_user)
        self.mesa = Mesa.objects.create(identificador='Terraza 99', punto_venta=self.pv_central)

    def test_relevo_requiere_jornada_y_caja_local_abiertas(self):
        self.mesa.ocupar(usuario=self.cajero_user)
        datos = {'accion': 'tomar_relevo_mesa', 'mesa_id': self.mesa.pk}
        for etapa in ('sin jornada', 'sin caja'):
            with self.subTest(etapa=etapa):
                if etapa == 'sin caja':
                    Jornada.objects.create(usuario_apertura=self.cajero_user)
                respuesta = self.client.post(reverse('mesero'), datos, HTTP_ACCEPT='application/json')
                self.assertEqual(respuesta.status_code, 400)
                self.mesa.refresh_from_db()
                self.assertEqual(self.mesa.mesero_asignado_id, self.cajero_user.pk)
        self.abrir_jornada_y_caja(self.pv_central, self.cajero_user)
        self.assertTrue(self.client.post(reverse('mesero'), datos, HTTP_ACCEPT='application/json').json()['ok'])
        self.mesa.refresh_from_db()
        self.assertEqual(self.mesa.mesero_asignado_id, self.mesero_user.pk)

    def test_reocupacion_separa_pedidos_pagados_sin_cancelar_la_produccion(self):
        _, caja = self.abrir_jornada_y_caja(self.pv_central, self.cajero_user)

        def pedido_listo():
            venta = Venta.objects.create(
                caja=caja, cajero=self.cajero_user, mesa=self.mesa, modalidad='MESA',
                punto_venta=self.pv_central, estado='PAGADA', total=5000,
            )
            return Pedido.objects.create(venta=venta, estado='LISTO')

        previo = pedido_listo()
        self.mesa.ocupar(usuario=self.mesero_user)
        actual = pedido_listo()
        pantalla = self.client.get(reverse('mesero'))
        self.assertContains(pantalla, 'modal-dialog-scrollable', count=5)
        filas = pantalla.context['pedidos_mesa_activos_data'][str(self.mesa.pk)]
        self.assertEqual([fila['pedido_id'] for fila in filas], [actual.pk])
        self.assertNotIn(previo, pantalla.context['pedidos_listos'])
        delta = self.client.get(reverse('api_sincronizacion_estado')).json()
        self.assertIn(actual.pk, delta['activos_ids'])
        self.assertNotIn(previo.pk, delta['activos_ids'])
        previo.refresh_from_db()
        self.assertEqual(previo.estado, 'LISTO')

    def test_js_filtros_agotados_y_envio_sin_perder_otras_mesas(self):
        programa = r"""
        const fs = require('node:fs'), assert = require('node:assert/strict');
        const js = fs.readFileSync('static/js/mesero/mesero.js','utf8');
        const funciones = ['guardarBorradorMesaActual','retirarAgotadosDeBorradores',
            'aplicarFiltroCapacidadMesas','filtrarTextoPlatos','ejecutarEnvioComandaForm'].map(nombre => {
            const inicio = js.search(new RegExp('^(async )?function ' + nombre + '\\(', 'm'));
            assert.ok(inicio >= 0, nombre);
            return js.slice(inicio,js.indexOf('\n}',inicio)+2);
        });
        const clase = () => ({
            add(k){this[k]=true}, remove(k){this[k]=false}, toggle(k,v){this[k]=v}
        });
        const mesas = [1,2].map(id => ({dataset:{mesaCol:id},classList:clase(),
            querySelector(){return {getAttribute:()=>2,classList:clase()}}}));
        const platos = ['barra','cocina'].map(cat => ({dataset:{cat,nombre:'café'},classList:clase()}));
        const elementos = {buscadorPlatos:{value:'CAF'},sinResultadosPlatos:{classList:clase()}};
        const document = {
            querySelectorAll:s=>s==='.mesa-grid-col'?mesas:platos,
            querySelector:()=>({dataset:{filterCat:'barra'}}),getElementById:id=>elementos[id]
        };
        const mesaSeleccionada={id:1}, comensales=4, filtrarSoloCapacidadMesas=true;
        const cuentasAbiertas={1:{venta_id:8}}, carritosPorMesa={
            2:{carrito:{7:{},9:{}},notas:{9:'sal'}},3:{carrito:{9:{}},notas:{}}
        };
        let carrito={7:{id:7},9:{id:9}}, notasProductos={9:'sal'};
        const noop=()=>{}, swalToast={fire:noop}, obtenerCsrfTokenMesero=noop,
            sincronizarControlesProductoConCarrito=noop,cambiarTabMovil=noop,
            refrescarBadgesMesasSalon=noop,reproducirChimeMesero=noop,vibrarTactil=noop,
            autoSincronizarMesasMesero=noop;
        let ok=false;
        const window={location:{href:'/'}, SafariSync:{fetch:async()=>({ok,json:async()=>({ok})})}};
        const prueba = async () => {
            aplicarFiltroCapacidadMesas();
            assert.equal(mesas[0].classList['d-none'],false);
            assert.equal(mesas[1].classList['d-none'],true);
            filtrarTextoPlatos();
            assert.equal(platos[0].classList['d-none'],false);
            assert.equal(platos[1].classList['d-none'],true);
            elementos.buscadorPlatos.value='pan';
            filtrarTextoPlatos();
            assert.equal(elementos.sinResultadosPlatos.classList['d-none'],false);
            guardarBorradorMesaActual();
            cuentasAbiertas[1].venta_id=10;
            assert.ok(retirarAgotadosDeBorradores(new Set(['7'])));
            assert.equal(carritosPorMesa[1].ventaId,8);
            assert.deepEqual(Object.keys(carrito),['7']);
            assert.deepEqual(carritosPorMesa[2].notas,{});
            assert.equal(carritosPorMesa[3],undefined);
            await ejecutarEnvioComandaForm({ventaId:8});
            assert.ok(carritosPorMesa[1].carrito[7]);
            ok=true;
            await ejecutarEnvioComandaForm({ventaId:8});
            assert.equal(carritosPorMesa[1],undefined);
            assert.ok(carritosPorMesa[2].carrito[7]);
        };
        eval('(async(navigator)=>{'+funciones.join('\n')+';await ('+prueba+')()})({onLine:true})')
            .catch(e=>{console.error(e);process.exitCode=1});
        """
        resultado = subprocess.run(
            ['node', '-e', programa], cwd=settings.BASE_DIR, capture_output=True,
            text=True, encoding='utf8', timeout=15,
        )
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
