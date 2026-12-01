/* Regresión de reintentos sin DOM real: node scripts/verificar_polling_produccion.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const cases = [
    ['cajero/vendedor.js', 'autoActualizarVendedor', 'ultimaVersionDeltaCajero', 'programarSyncVendedor'],
    ['mesero/mesero.js', 'autoSincronizarMesasMesero', 'ultimaVersionDeltaMesero', 'programarSyncMesero'],
    ['kds/cocina.js', 'autoActualizarCocina', 'ultimaVersionDeltaCocina', 'programarSyncCocina'],
    ['kds/barra.js', 'autoActualizarBarra', 'ultimaVersionDeltaBarra', 'programarSyncBarra'],
    ['administrador/panel_principal.js', 'autoActualizarAdminLive', 'ultimaVersionDeltaAdmin', 'programarSyncAdmin'],
];

async function verifyPolling([file, name, versionVar, schedule]) {
    const source = fs.readFileSync(path.join(root, 'static/js', file), 'utf8').replace(/\r\n/g, '\n');
    const start = source.indexOf(`async function ${name}(`);
    const end = source.indexOf('\n}\n', start) + 2;
    const element = () => ({ innerHTML: '', innerText: '', querySelector: () => null, classList: { add() {}, remove() {} } });
    const doc = { getElementById: () => element(), querySelector: () => null, querySelectorAll: () => [], visibilityState: 'visible' };
    let htmlRequests = 0;
    let scheduled = 0;
    let failHtml = true;
    let deltaVersion = 'v1';
    let duringDelta = null;
    let readyUpdates = 0;
    const context = {
        document: doc, URLSearchParams, Set, Array, Number, String, console,
        window: { location: { href: 'http://test/screen/', search: '' }, scrollY: 0, scrollTo() {}, SafariSync: {
            revision: 0, reconcileReady() {}, async fetch(url) {
                if (url.includes('/api/')) return { ok: true, json: async () => {
                    if (duringDelta) duringDelta();
                    return { ok: true, version: deltaVersion, activos_ids: [], listos_detalle: [] };
                } };
                htmlRequests++;
                return { ok: !failHtml, text: async () => '<html></html>' };
            },
        } },
        DOMParser: class { parseFromString() { return doc; } },
        [versionVar]: null, [schedule]: () => scheduled++,
        actualizandoVendedor: false, syncPendienteVendedor: false,
        sincronizandoMesas: false, syncPendienteMesero: false,
        actualizandoKds: false, actualizandoBarra: false, syncPendienteCocina: false, syncPendienteBarra: false,
        actualizandoAdminLive: false, prevColaCocina: null, prevColaBarra: null,
        prevActivosIdsCocina: null, prevActivosIdsBarra: null,
        buildDeltaUrlCocina: () => '/api/sync', buildDeltaUrlBarra: () => '/api/sync',
        procesarAlertasListosCajero() { readyUpdates++; }, procesarAlertasListosMesero() { readyUpdates++; },
        leerPedidosDesdeScript: () => [], renderizarTickets() {}, puedeAtenderSalonMesero: () => true,
        leerJsonScriptMesero: () => ({}), meseroConfig: {}, mesaSeleccionada: null,
        refrescarBadgesMesasSalon() {}, KdsAudio: { emitirCampanaComanda() {} },
    };
    vm.createContext(context);
    vm.runInContext(source.slice(start, end), context);
    await context[name]();
    assert.equal(context[versionVar], null, `${file}: una respuesta HTML fallida no confirma la versión`);
    assert.equal(scheduled, 1, `${file}: se reprograma tras error`);
    failHtml = false;
    await context[name]();
    assert.equal(context[versionVar], 'v1', `${file}: reintenta y confirma después de actualizar DOM`);
    assert.equal(htmlRequests, 2);
    await context[name]();
    assert.equal(htmlRequests, 2, `${file}: sin cambios no vuelve a descargar HTML`);
    deltaVersion = 'v2';
    failHtml = true;
    await context[name]();
    assert.equal(context[versionVar], 'v1');
    failHtml = false;
    await context[name]();
    assert.equal(context[versionVar], 'v2');
    if (file.startsWith('cajero/') || file.startsWith('mesero/')) {
        deltaVersion = 'v3';
        const previousReadyUpdates = readyUpdates;
        const previousHtmlRequests = htmlRequests;
        duringDelta = () => { context.window.SafariSync.revision++; };
        await context[name]();
        assert.equal(readyUpdates, previousReadyUpdates, `${file}: un delta anterior a la lectura no vuelve a emitir avisos`);
        assert.equal(htmlRequests, previousHtmlRequests, `${file}: descarta el delta obsoleto antes de descargar HTML`);
        assert.equal(context[versionVar], 'v2');
        duringDelta = null;
        await context[name]();
        assert.equal(context[versionVar], 'v3', `${file}: recupera la sincronizacion tras descartar el delta atrasado`);
    }
    console.log(`OK ${file}: error, recuperación, delta estable y segundo cambio`);
}

async function verifyReadyMonitor() {
    const source = fs.readFileSync(path.join(root, 'static/js/global/safari_audio_alerts.js'), 'utf8');
    const start = source.indexOf('const SafariReadyMonitor = (() => {');
    const end = source.indexOf('\n    global.SafariAudioAlerts', start);
    const events = {};
    let scheduled;
    let items = [{ key: '1:COCINA' }];
    let duringJson = null;
    let sounds = 0;
    let toasts = 0;
    const shared = { revision: 0, fetch: async () => ({ ok: true, json: async () => {
        if (duringJson) duringJson();
        return { ok: true, listos_detalle: items };
    } }) };
    const context = {
        global: { SafariSync: shared, addEventListener() {} },
        document: { visibilityState: 'visible', addEventListener(name, fn) { events[name] = fn; } },
        SafariSyncBus: { subscribe() {} }, SafariAudioAlerts: { play() { sounds++; } },
        SafariReadyNotifier: { notifyReady() { toasts++; } },
        clearTimeout() {}, setTimeout() { scheduled?.(); return 1; },
    };
    vm.createContext(context);
    vm.runInContext(source.slice(start, end) + '\n global.monitor = SafariReadyMonitor;', context);
    const first = new Promise(resolve => { scheduled = resolve; });
    context.global.monitor.start({});
    await first;
    items = [{ key: '2:BARRA' }];
    duringJson = () => { shared.revision++; };
    const stale = new Promise(resolve => { scheduled = resolve; });
    events.visibilitychange();
    await stale;
    assert.equal(sounds, 0, 'POS secundario: descarta el delta anterior a marcar leido');
    assert.equal(toasts, 0);
    duringJson = null;
    items = [];
    const empty = new Promise(resolve => { scheduled = resolve; });
    events.visibilitychange();
    await empty;
    items = [{ key: '3:COCINA' }];
    const recovered = new Promise(resolve => { scheduled = resolve; });
    events.visibilitychange();
    await recovered;
    assert.equal(sounds, 1, 'POS secundario: sigue recibiendo pedidos nuevos');
    assert.equal(toasts, 1);
    console.log('OK POS secundario: lectura durante polling y recuperacion');
}

async function verifyAcknowledgement() {
    const source = fs.readFileSync(path.join(root, 'static/js/global/safari_sync.js'), 'utf8');
    let items;
    const makeItem = key => ({ dataset: { readyKeys: key }, remove() { items = items.filter(item => item !== this); } });
    items = [makeItem('1:COCINA'), makeItem('2:BARRA')];
    const badge = { textContent: '', classList: { toggle() {} } };
    const bell = { querySelectorAll(selector) { return selector === '[data-ready-count]' ? [badge] : items; } };
    let sent;
    let succeed = true;
    let errors = 0;
    const context = {
        window: { alert() { errors++; }, SafariSyncBus: { publish() {} } },
        document: { addEventListener() {}, dispatchEvent() {}, querySelector(selector) { return selector === '[name=csrfmiddlewaretoken]' ? { value: 'csrf-test' } : bell; }, querySelectorAll() { return items; } },
        FormData, AbortSignal, CustomEvent: class { constructor(name) { this.type = name; } },
        fetch: async (url, options) => {
            sent = { url, options };
            return { ok: succeed, json: async () => succeed ? { ok: true, claves_leidas: ['1:COCINA'] } : { ok: false, error: 'Fallo de prueba' } };
        },
    };
    vm.createContext(context);
    vm.runInContext(source, context);
    assert.equal(await context.window.SafariSync.acknowledge(1, 'COCINA'), true);
    assert.equal(sent.options.headers['X-CSRFToken'], 'csrf-test');
    assert.equal(sent.options.cache, 'no-store');
    assert.equal(items.length, 1, 'Lectura confirmada retira el aviso del DOM');
    assert.equal(badge.textContent, '1 listo');
    assert.equal(context.window.SafariSync.revision, 1);
    succeed = false;
    assert.equal(await context.window.SafariSync.acknowledge(2, 'BARRA'), false);
    assert.equal(items.length, 1, 'Un error no elimina avisos ni simula exito');
    assert.equal(context.window.SafariSync.revision, 1);
    assert.equal(errors, 1);
    console.log('OK avisos: CSRF, DOM, contador y error sin exito falso');
}

function verifyRounding() {
    const source = fs.readFileSync(path.join(root, 'static/js/cajero/crear_ticket.js'), 'utf8').replace(/\r\n/g, '\n');
    const start = source.indexOf('function calcularRedondeoChile(');
    const end = source.indexOf('\n}\n', start) + 2;
    const context = {};
    vm.createContext(context);
    vm.runInContext(source.slice(start, end), context);
    for (let digit = 0; digit <= 9; digit++) {
        const amount = 10000 + digit;
        const expected = digit <= 5 ? 10000 : 10010;
        const result = context.calcularRedondeoChile(amount, 'EFECTIVO');
        assert.equal(result.final, expected, `POS: terminacion ${digit}`);
        assert.equal(result.ajuste, expected - amount);
        assert.equal(context.calcularRedondeoChile(amount, 'DEBITO').final, amount);
        assert.equal(context.calcularRedondeoChile(amount, 'EFECTIVO', true).final, amount);
    }
    const fields = {};
    const document = {
        getElementById(id) { return fields[id] ||= { value: '', innerText: '', classList: { add() {}, remove() {} } }; },
        querySelector() { return { value: 'EFECTIVO' }; },
    };
    const waiter = fs.readFileSync(path.join(root, 'static/js/mesero/mesero.js'), 'utf8').replace(/\r\n/g, '\n');
    const waiterStart = waiter.indexOf('function actualizarTotalConRedondeo()');
    const waiterEnd = waiter.indexOf('\n}\n', waiterStart) + 2;
    const waiterContext = { document, mesaSeleccionada: { id: 1 }, cuentasAbiertas: { 1: { total: 10005 } }, meseroPctSeleccionado: 0 };
    vm.createContext(waiterContext);
    vm.runInContext(waiter.slice(waiterStart, waiterEnd), waiterContext);
    waiterContext.actualizarTotalConRedondeo();
    assert.equal(fields.modalCerrarTotal.innerText.replace(/\D/g, ''), '10000', 'Mesero: total terminado en 5 baja');
    const cashier = fs.readFileSync(path.join(root, 'static/js/cajero/vendedor.js'), 'utf8').replace(/\r\n/g, '\n');
    const cashierStart = cashier.indexOf('const recalcularDesglose = () => {');
    const cashierEnd = cashier.indexOf('\n            };', cashierStart) + '\n            };'.length;
    fields.swalMetodoPago = { value: 'EFECTIVO' };
    fields.swalMontoPago = { value: '10005' };
    const cashierContext = { document, totalNum: 10005, porcentajeSeleccionado: 0 };
    vm.createContext(cashierContext);
    vm.runInContext(cashier.slice(cashierStart, cashierEnd) + '\nrecalcularDesglose();', cashierContext);
    assert.equal(fields.swalResumenTotalFinal.innerText.replace(/\D/g, ''), '10000', 'Caja: total terminado en 5 baja');
    console.log('OK redondeo: diez terminaciones, debito, promo y cobro de mesa en Cajero/Mesero');
}

async function verifyAdminAlertControls() {
    const source = fs.readFileSync(path.join(root, 'static/js/global/safari_sync.js'), 'utf8');
    const template = fs.readFileSync(path.join(root, 'ventas/templates/ventas/administrador/include_admin_header.html'), 'utf8');
    const actualClasses = template.match(/class="([^"]*\bbtn-marcar-leida\b[^"]*)"/)[1].split(/\s+/);
    const handlers = {};
    let posts = 0;
    let items;
    const makeItem = () => ({ id: 'alerta-item-1', remove() { items = items.filter(item => item !== this); } });
    items = [makeItem()];
    const count = { textContent: '1', remove() { this.removed = true; } };
    const state = { textContent: '1 en vivo' };
    const button = { dataset: { alertaId: '1' }, disabled: false, closest(selector) {
        return selector.split(',').some(part => {
            const value = part.trim();
            return value === '[data-alerta-id]' || (value.startsWith('.') && actualClasses.includes(value.slice(1)));
        }) ? this : null;
    } };
    const bulk = { id: 'btnMarcarTodasLeidas', dataset: {}, disabled: false, remove() {}, closest(selector) { return selector.includes('#' + this.id) ? this : null; } };
    const context = {
        window: { alert(message) { throw new Error(message); } }, FormData, AbortSignal,
        CustomEvent: class { constructor(name) { this.type = name; } },
        document: {
            addEventListener(name, fn) { handlers[name] = fn; }, dispatchEvent() {},
            querySelector() { return { value: 'csrf-test' }; },
            querySelectorAll(selector) { return selector === '[id^="alerta-item-"]' ? items.slice() : []; },
            getElementById(id) {
                if (id === 'formCsrfAlertas') return { getAttribute() { return '/administrador/'; } };
                if (id === 'contenedorAlertasAdmin') return { dataset: { alertasUrl: '/administrador/' } };
                if (id === 'badgeAlertasCount') return count;
                if (id === 'badgeAlertasEstado') return state;
                if (id === 'btnMarcarTodasLeidas') return bulk;
                return items.find(item => item.id === id);
            },
        },
        fetch: async (url, options) => {
            posts++;
            assert.equal(url, '/administrador/');
            assert.equal(options.headers['X-CSRFToken'], 'csrf-test');
            return { ok: true, json: async () => ({ ok: true, pendientes: 0 }) };
        },
    };
    vm.createContext(context);
    vm.runInContext(source, context);
    handlers.click({ target: button, preventDefault() {}, stopPropagation() {} });
    await new Promise(setImmediate);
    assert.equal(posts, 1, 'El boton real del encabezado debe enviar la lectura');
    assert.equal(items.length, 0);
    assert.equal(count.removed, true);
    assert.equal(state.textContent, 'Al d\u00eda');
    items = [makeItem()];
    handlers.click({ target: bulk, preventDefault() {}, stopPropagation() {} });
    await new Promise(setImmediate);
    assert.equal(posts, 2);
    assert.equal(items.length, 0, 'Marcar todas retira tambien las filas del encabezado');
    console.log('OK campana Administrador: boton real, lectura individual, contador y lectura masiva');
}

async function verifyInternalConsumptionUI() {
    const alerts = fs.readFileSync(path.join(root, 'static/js/global/safari_alerts.js'), 'utf8');
    const source = fs.readFileSync(path.join(root, 'static/js/cajero/crear_ticket.js'), 'utf8').replace(/\r\n/g, '\n');
    const start = source.indexOf('async function confirmarConsumoInterno()');
    const end = source.indexOf('\n}\n', start) + 2;
    const notices = [];
    const fields = {
        consumoEmpleadoId: { value: '' }, consumoTipo: { value: 'FIADO' },
        consumoObservaciones: { value: 'Revision aislada' },
        btnConfirmarConsumoInterno: { disabled: false, innerHTML: '' }, modalConsumoInterno: {},
    };
    let requests = 0;
    let clears = 0;
    let mode = 'success';
    const context = {
        Swal: { mixin: () => ({ fire(options) { notices.push(options); return Promise.resolve({ isConfirmed: true }); } }) },
        document: { getElementById: id => fields[id], querySelector: () => ({ value: 'csrf-consumo' }) },
        cantidades: { 1: 1 }, productos: { 1: { nombre: 'Producto de prueba' } }, notasProductosCajero: {},
        FormData, posConfig: { urlRegistrarConsumoInterno: '/vendedor/consumo-interno/' },
        formatearMoneda: value => `$${value}`, escapeHtml: value => String(value).replace(/</g, '&lt;').replace(/>/g, '&gt;'),
        bootstrap: { Modal: { getInstance: () => ({ hide() {} }) } }, console: { error() {} },
        limpiarPedido() { clears++; context.cantidades[1] = 0; },
        async fetch(url, options) {
            requests++;
            assert.equal(url, '/vendedor/consumo-interno/');
            assert.equal(options.body.get('csrfmiddlewaretoken'), 'csrf-consumo');
            if (mode === 'network') throw new Error('Desconexion de prueba');
            return { ok: mode === 'success', json: async () => mode === 'success'
                ? { ok: true, codigo_consumo: 'FIA-0002', empleado: '<empleado>', total: 5000 }
                : { ok: false, error: 'Colaborador inactivo' } };
        },
    };
    vm.createContext(context);
    vm.runInContext(alerts, context);
    vm.runInContext(source.slice(start, end), context);
    await context.confirmarConsumoInterno();
    assert.equal(requests, 0, 'Sin colaborador no envia el consumo');
    assert.equal(notices.at(-1).icon, 'warning');
    fields.consumoEmpleadoId.value = '5';
    await context.confirmarConsumoInterno();
    assert.equal(clears, 1, 'El registro exitoso limpia el pedido una sola vez');
    assert.equal(notices.at(-1).icon, 'success', 'El resultado usa un dialogo que existe en la pagina real');
    assert.ok(!notices.at(-1).html.includes('<empleado>'), 'El nombre se presenta como texto, sin interpretar HTML');
    assert.equal(fields.btnConfirmarConsumoInterno.disabled, false);
    context.cantidades[1] = 1;
    mode = 'validation';
    await context.confirmarConsumoInterno();
    assert.equal(notices.at(-1).text, 'Colaborador inactivo');
    assert.equal(context.cantidades[1], 1, 'Un rechazo conserva el pedido');
    assert.equal(clears, 1);
    mode = 'network';
    await context.confirmarConsumoInterno();
    assert.equal(notices.at(-1).icon, 'error');
    assert.equal(context.cantidades[1], 1, 'Una desconexion conserva el pedido');
    assert.equal(fields.btnConfirmarConsumoInterno.disabled, false);
    console.log('OK consumo interno: colaborador, registro, aviso real, limpieza y recuperacion ante errores');
}

(async () => {
    for (const item of cases) await verifyPolling(item);
    await verifyReadyMonitor();
    await verifyAcknowledgement();
    verifyRounding();
    await verifyAdminAlertControls();
    await verifyInternalConsumptionUI();
})().catch(error => { console.error(error); process.exitCode = 1; });
