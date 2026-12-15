const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const js = fs.readFileSync(path.join(__dirname, '../static/js/cajero/crear_ticket.js'), 'utf8');
const fields = {};
const timers = new Set();
const product = { id: 1, nombre: 'Plato', precio_base: 5003, precio: 2000, tipo_oferta: 'SEGUNDA_1' };
const document = {
    readyState: 'loading',
    addEventListener() {},
    getElementById(id) {
        return fields[id] ??= {
            textContent: id === 'productosPosData' ? JSON.stringify({ 1: product }) : '',
            addEventListener(event, action) { this[event] = action; },
        };
    },
    createDocumentFragment() {
        return { children: [], appendChild(node) { this.children.push(node); } };
    },
    createElement() { return {}; },
};
const ctx = vm.createContext({
    window: {}, document, console,
    bootstrap: { Modal: { getOrCreateInstance: () => ({ show() {} }) } },
    setTimeout(fn) { timers.add(fn); return fn; },
    clearTimeout(fn) { timers.delete(fn); },
});
const run = code => vm.runInContext(code, ctx);
run(js);
for (const [qty, price, exempt] of [[1, 1, false], [2, 1, true], [2, 5, true], [2, 500, false]]) {
    run(`cantidades[1]=${qty}; productos[1].precio_oferta=${price};`);
    assert.equal(ctx.tieneLineaPromoMonedaFisicaPos(false), exempt);
}
run("productos[1].tipo_oferta='2X1'; convenioActivo={tipo:'CONVENIO_INSTITUCIONAL', producto_id:1, precio_convenio:3500}");
const line = ctx.calcularLineaEfectivaPos(1, 2);
assert.equal(line.subtotalEfectivo, 7000);
assert.equal(line.ahorroConvenio, 0);
assert.equal(line.ahorroPromo, 0);
ctx.abrirModalConsumoInterno();
assert.equal(fields.consumoTotalDisplay.innerText, '$10.006');

function selector(value) {
    return {
        value, options: [], innerHTML: '',
        replaceChildren(fragment) {
            this.options = fragment?.children || [];
            this.value = String(this.options[0]?.value ?? '');
        },
    };
}
const scale = fields.selectProductoBalanza = selector('1');
run('BalanzaDigital.refrescarProductos()');
assert.equal(scale.value, '1');
run("productos[1].precio_base=8000; BalanzaDigital.refrescarProductos()");
assert.match(scale.options[0].textContent, /8\.000/);
assert.equal(ctx.precioPesajePos(8000, 250), 2000);
assert.equal(ctx.precioPesajePos(100, 1), 1);
run("productos[2]={...productos[1], id:2}; delete productos[1]; BalanzaDigital.refrescarProductos()");
assert.equal(scale.value, '');

const current = selector('1');
current.options = [{ value: '1', dataset: {} }];
const next = { innerHTML: 'nuevo', options: [{ value: '1', dataset: { estado: 'RESERVADA' }, textContent: 'Mesa 1' }] };
ctx.sincronizarOpcionesSelectEnSitio(current, next);
assert.equal(current.value, '1');
assert.equal(current.options[0].dataset.estado, 'RESERVADA');
next.options = [];
assert.ok(ctx.sincronizarOpcionesSelectEnSitio(current, next).valorPerdido);
assert.equal(current.value, '');

const start = js.indexOf('const modalPosSimEl =');
const end = js.indexOf('const btnConfirmarConsumo', start);
assert.ok(start > 0 && end > start);
run(js.slice(start, end));
run('pedidoPendientePos = {}; simularTransaccionPos()');
assert.equal(timers.size, 1);
const delayed = [...timers][0];
fields.modalPosBancarioSimulado['hide.bs.modal']();
delayed();
assert.equal(timers.size, 0);
assert.equal(run('pedidoPendientePos'), null);
console.log('OK POS: redondeo, convenio, consumo interno, balanza, mesas y cancelación del cobro simulado');
