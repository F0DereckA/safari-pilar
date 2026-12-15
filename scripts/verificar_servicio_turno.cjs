// Ejecutar con node scripts/verificar_servicio_turno.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function tramo(archivo, inicio, fin) {
    const js = fs.readFileSync(path.join(__dirname, '../static/js', archivo), 'utf8');
    const desde = js.indexOf(inicio);
    const hasta = js.indexOf(fin, desde);
    assert.ok(desde >= 0 && hasta > desde, inicio);
    return js.slice(desde, hasta);
}

function comprobarCajero() {
    const tarjetas = [];
    const caja = {
        document: {
            getElementById: id => id === 'contenedorTickets' ? { appendChild: card => tarjetas.push(card.innerHTML) } : null,
            createElement: () => ({}),
        },
        estadoFiltroActual: 'activos',
        vendedorConfig: { usuarioEsAdmin: false, rutaMonitorPos: 'vendedor' },
        pedidosCajero: ['PENDIENTE', 'EN_PREPARACION', 'LISTO'].map((estadoBd, i) => ({ estadoBd, pedido_id: i + 1 })),
    };
    vm.runInNewContext(tramo('cajero/vendedor.js', 'function escapeHtml(', 'async function cambiarEstadoTicket('), caja);
    caja.renderizarTickets();
    assert.equal(tarjetas.length, 3);
    assert.doesNotMatch(tarjetas.join(''), /Marcar Listo|data-ticket-nuevo-estado="LISTO"/);
    assert.match(tarjetas[2], /data-ticket-nuevo-estado="ENTREGADO"/);
}

async function comprobarMesero() {
    const avisos = [];
    let enviado = null;
    let actualizado = false;
    const salon = {
        document: { querySelectorAll: () => [{ dataset: { readyKeys: '9:COCINA' } }] },
        window: { SafariReadyNotifier: { notifyReady: item => avisos.push(item.key) } },
        reproducirChimeMesero() {}, vibrarTactil() {},
        meseroConfig: {}, FormData, obtenerCsrfTokenMesero: () => '',
        autoSincronizarMesasMesero: forzar => { actualizado = forzar; },
        fetch: async (_, { body }) => {
            enviado = body;
            return Response.json({ ok: true, estado_global: 'EN_PREPARACION', estacion: 'COCINA' });
        },
    };
    vm.runInNewContext(
        tramo('mesero/mesero.js', 'let seenReadyKeysMesero', 'function programarSyncMesero(') +
        tramo('mesero/mesero.js', 'async function marcarPedidoServidoMesero(', 'function setComensales('),
        salon,
    );
    const delta = [{ key: '9:COCINA' }, { key: '9:BARRA' }];
    salon.procesarAlertasListosMesero(delta);
    salon.procesarAlertasListosMesero(delta);
    assert.deepEqual(avisos, ['9:BARRA']);
    await salon.marcarPedidoServidoMesero(9, 'COCINA');
    assert.equal(enviado.get('pedido_id'), '9');
    assert.equal(enviado.get('estacion'), 'COCINA');
    assert.equal(enviado.get('nuevo_estado'), 'ENTREGADO');
    assert.equal(actualizado, true);
}

comprobarCajero();
comprobarMesero().then(() => console.log('OK: permisos de caja, alerta de segunda estación y entrega parcial.'));
