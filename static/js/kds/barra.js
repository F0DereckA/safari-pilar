// Reloj en vivo
if (typeof window !== 'undefined' && window.SafariUtils && typeof window.SafariUtils.bindReloj === 'function') {
    window.SafariUtils.bindReloj('relojVivo', { mode: 'live', interval: 1000 });
} else {
    function actualizarReloj() {
        const ahora = new Date();
        const horas = String(ahora.getHours()).padStart(2, '0');
        const minutos = String(ahora.getMinutes()).padStart(2, '0');
        const segundos = String(ahora.getSeconds()).padStart(2, '0');
        const el = document.getElementById('relojVivo');
        if (el) el.innerText = `${horas}:${minutos}:${segundos}`;
    }
    setInterval(actualizarReloj, 1000);
    actualizarReloj();
}

// ==============================================================================
// Echo & Aloy: Alerta Sonora de Comandas (Motor Unificado Web Audio API)
// ==============================================================================
const KdsAudio = (() => {
    const STORAGE_KEY = 'safari_audio_v2_barra';

    function emitirCampanaComanda() {
        if (window.SafariAudioAlerts) {
            return window.SafariAudioAlerts.play('barra', STORAGE_KEY);
        }
        return false;
    }

    function emitirAlertaAnulacion() {
        if (window.SafariAudioAlerts) {
            return window.SafariAudioAlerts.play('alerta', STORAGE_KEY);
        }
        return false;
    }

    function isHabilitado() {
        if (window.SafariAudioAlerts) {
            return window.SafariAudioAlerts.isEnabled(STORAGE_KEY);
        }
        return localStorage.getItem(STORAGE_KEY) !== 'false';
    }

    function init() {
        if (window.SafariAudioAlerts) {
            window.SafariAudioAlerts.bindToggleButton({
                buttonId: 'btnToggleKdsAudio',
                storageKey: STORAGE_KEY,
                testProfile: 'barra',
                variant: 'dark-header',
            });
        }
    }

    return { init, emitirCampanaComanda, emitirAlertaAnulacion, isHabilitado };
})();

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', KdsAudio.init);
} else {
    KdsAudio.init();
}

// Sincronización Delta Liviana y Auto-actualización secuencial sin apilamiento + Bus Instantáneo
let actualizandoBarra = false;
let syncPendienteBarra = false;
let ultimaVersionDeltaBarra = null;
let prevColaBarra = null;
let prevActivosIdsBarra = null;
let barraSyncTimer = null;

// Estado operativo en hora pico (anti-doble envío, notificaciones no bloqueantes, minutero y anulaciones)
let sesionExpiradaBarra = false;
let fallosRedConsecutivosBarra = 0;
let stockModalSyncDiferidoBarra = false;
let accionesVersionBarra = 0;
let serverClockOffsetMsBarra = 0;
let activosPreviosBarraInicializado = false;
const activosPreviosBarraMap = new Map();
const creadoMsPorPedidoBarra = new Map();
const pedidosAccionEnCursoBarra = new Map();
const stockToggleEnCursoBarra = new Set();
const pollIdleWaitersBarra = [];

function estaSesionExpiradaBarra() {
    return sesionExpiradaBarra;
}

function getAccionesVersionBarra() {
    return accionesVersionBarra;
}

function marcarStockModalDiferidoBarra(valor) {
    stockModalSyncDiferidoBarra = Boolean(valor);
}

function notificarPollTerminadoBarra() {
    while (pollIdleWaitersBarra.length > 0) {
        const resolver = pollIdleWaitersBarra.shift();
        if (typeof resolver === 'function') resolver();
    }
}

function esperarPollLibreBarra(timeoutMs = 2000) {
    if (!actualizandoBarra) return Promise.resolve();
    return new Promise((resolve) => {
        const timer = setTimeout(() => resolve(), timeoutMs);
        pollIdleWaitersBarra.push(() => {
            clearTimeout(timer);
            resolve();
        });
    });
}

function mostrarToastBarra({ icon = 'info', title = '', text = '', timer = 4500, showCloseButton = false } = {}) {
    try {
        if (typeof window !== 'undefined' && window.swalToast && typeof window.swalToast.fire === 'function') {
            window.swalToast.fire({
                icon,
                title: title || text,
                text: title && text ? text : undefined,
                timer,
                showCloseButton,
            });
            return;
        }
        if (typeof window !== 'undefined' && window.Swal && typeof window.Swal.fire === 'function') {
            window.Swal.fire({
                toast: true,
                position: 'top-end',
                icon,
                title: title || text,
                text: title && text ? text : undefined,
                showConfirmButton: false,
                showCloseButton,
                timer,
                timerProgressBar: true,
                didOpen: (toastEl) => {
                    toastEl.addEventListener('mouseenter', window.Swal.stopTimer);
                    toastEl.addEventListener('mouseleave', window.Swal.resumeTimer);
                },
            });
            return;
        }
    } catch (_err) {
        // Fallback DOM Toast si SweetAlert2 falla
    }

    if (typeof document === 'undefined' || !document.body) return;
    let region = document.getElementById('kdsFallbackToastRegion');
    if (!region) {
        region = document.createElement('div');
        region.id = 'kdsFallbackToastRegion';
        region.className = 'toast-container position-fixed bottom-0 end-0 p-3 safari-session-toast';
        region.setAttribute('aria-live', 'polite');
        document.body.appendChild(region);
    }

    const toastEl = document.createElement('div');
    const bgClass = icon === 'error'
        ? 'bg-danger text-white'
        : (icon === 'warning' ? 'bg-warning text-dark' : 'bg-dark text-white');
    toastEl.className = `toast align-items-center ${bgClass} border-0 shadow-lg rounded-4`;
    toastEl.setAttribute('role', 'status');
    toastEl.setAttribute('aria-live', 'polite');
    toastEl.setAttribute('aria-atomic', 'true');
    toastEl.setAttribute('data-bs-delay', String(timer));
    toastEl.setAttribute('data-bs-autohide', 'true');

    const flexWrap = document.createElement('div');
    flexWrap.className = 'd-flex align-items-center';

    const bodyEl = document.createElement('div');
    bodyEl.className = 'toast-body fw-semibold';
    bodyEl.textContent = title && text ? `${title}: ${text}` : (title || text || '');

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = `btn-close ${icon === 'warning' ? '' : 'btn-close-white '}me-2 m-auto`;
    closeBtn.setAttribute('aria-label', 'Cerrar');
    closeBtn.addEventListener('click', () => {
        toastEl.remove();
    });

    flexWrap.appendChild(bodyEl);
    flexWrap.appendChild(closeBtn);
    toastEl.appendChild(flexWrap);
    region.appendChild(toastEl);

    if (typeof window !== 'undefined' && window.bootstrap && typeof window.bootstrap.Toast === 'function') {
        const bsToast = window.bootstrap.Toast.getOrCreateInstance(toastEl, { delay: timer, autohide: true });
        toastEl.addEventListener('hidden.bs.toast', () => toastEl.remove());
        bsToast.show();
    } else {
        toastEl.classList.add('show');
        setTimeout(() => toastEl.remove(), timer);
    }
}

function renderizarEstadoBannerBarra(tipo, mensaje, incluirBotonLogin = false) {
    if (typeof document === 'undefined') return;
    const banner = document.getElementById('kdsEstadoBanner');
    if (!banner) return;

    banner.replaceChildren();
    if (!tipo || !mensaje) {
        banner.classList.add('d-none');
        return;
    }

    const box = document.createElement('div');
    const esPeligro = tipo === 'danger';
    box.className = esPeligro
        ? 'alert alert-danger d-flex align-items-center justify-content-between flex-wrap gap-2 shadow-sm rounded-3 mb-0 py-2 px-3'
        : 'alert alert-warning d-flex align-items-center justify-content-between flex-wrap gap-2 shadow-sm rounded-3 mb-0 py-2 px-3';

    const msgWrap = document.createElement('div');
    msgWrap.className = 'd-flex align-items-center gap-2 fw-semibold';

    const icono = document.createElement('i');
    icono.className = esPeligro ? 'bi bi-shield-exclamation fs-5' : 'bi bi-wifi-off fs-5';
    icono.setAttribute('aria-hidden', 'true');

    const textoSpan = document.createElement('span');
    textoSpan.textContent = mensaje;

    msgWrap.appendChild(icono);
    msgWrap.appendChild(textoSpan);
    box.appendChild(msgWrap);

    if (incluirBotonLogin) {
        const loginLink = document.createElement('a');
        loginLink.href = '/';
        loginLink.className = 'btn btn-sm btn-dark fw-bold rounded-pill px-3';
        loginLink.textContent = 'Iniciar sesión';
        box.appendChild(loginLink);
    }

    banner.appendChild(box);
    banner.classList.remove('d-none');
}

function manejarSesionExpiradaBarra(mensaje) {
    const yaExpirada = sesionExpiradaBarra;
    sesionExpiradaBarra = true;
    clearTimeout(barraSyncTimer);
    const msg = mensaje || 'Tu sesión expiró. Inicia sesión nuevamente para operar.';
    renderizarEstadoBannerBarra('danger', msg, true);
    if (!yaExpirada) {
        mostrarToastBarra({
            icon: 'warning',
            title: 'Sesión expirada',
            text: msg,
            timer: 8000,
            showCloseButton: true,
        });
    }
}

function registrarFalloRedBarra() {
    fallosRedConsecutivosBarra += 1;
    if (!sesionExpiradaBarra && fallosRedConsecutivosBarra >= 3) {
        renderizarEstadoBannerBarra(
            'warning',
            'Conexión inestable con el servidor — reintentando sincronización automática...',
            false
        );
    }
}

function limpiarFalloRedBarra() {
    if (fallosRedConsecutivosBarra > 0) {
        fallosRedConsecutivosBarra = 0;
        if (!sesionExpiradaBarra) {
            renderizarEstadoBannerBarra(null, '', false);
        }
    }
}

function mostrarBannerAnulacionBarra(info) {
    if (typeof document === 'undefined' || !info) return;
    const contenedor = document.getElementById('kdsAnulacionesBanner');
    if (!contenedor) return;

    const existente = Array.from(contenedor.querySelectorAll('[data-anulada-id]'))
        .find((el) => el.dataset.anuladaId === String(info.id));
    if (existente) return;

    while (contenedor.children.length >= 3) {
        contenedor.firstElementChild.remove();
    }

    const item = document.createElement('div');
    item.dataset.anuladaId = String(info.id);
    item.className = 'alert alert-danger d-flex align-items-center justify-content-between flex-wrap gap-2 shadow-sm rounded-3 mb-2 py-2 px-3';

    const left = document.createElement('div');
    left.className = 'd-flex align-items-center gap-2 fw-bold';

    const icon = document.createElement('i');
    icon.className = 'bi bi-exclamation-octagon-fill fs-5';
    icon.setAttribute('aria-hidden', 'true');

    const texto = document.createElement('span');
    const mesaSuffix = info.mesa ? ` (${info.mesa})` : '';
    texto.textContent = `ANULADO: #${info.codigo}${mesaSuffix} — Detener preparación si estaba en curso.`;

    left.appendChild(icon);
    left.appendChild(texto);

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'btn-close';
    closeBtn.setAttribute('aria-label', 'Cerrar aviso');

    const removerItem = () => {
        item.remove();
        if (contenedor.children.length === 0) {
            contenedor.classList.add('d-none');
        }
    };
    closeBtn.addEventListener('click', removerItem);

    item.appendChild(left);
    item.appendChild(closeBtn);
    contenedor.appendChild(item);
    contenedor.classList.remove('d-none');

    setTimeout(() => {
        if (item.isConnected) removerItem();
    }, 45000);
}

function capturarTarjetasActivasBarra(contenedor) {
    const mapa = new Map();
    if (!contenedor || typeof contenedor.querySelectorAll !== 'function') return mapa;
    contenedor.querySelectorAll('[data-pedido-id]').forEach((card) => {
        const id = String(card.dataset.pedidoId || '').trim();
        if (!id) return;
        const codigo = card.dataset.codigoTicket || `BAR-${id.padStart(4, '0')}`;
        const mesa = card.dataset.mesa || '';
        const estado = card.dataset.estado || '';
        const minutosBase = Number.parseInt(card.dataset.minutosBase || '0', 10) || 0;
        mapa.set(id, { id, codigo, mesa, estado, minutosBase });
    });
    return mapa;
}

function inicializarBaselineComandasBarra() {
    if (typeof document === 'undefined') return;
    const actualContenedor = document.getElementById('contenedorBarraComandas');
    if (!actualContenedor) return;
    activosPreviosBarraMap.clear();
    capturarTarjetasActivasBarra(actualContenedor).forEach((val, key) => {
        activosPreviosBarraMap.set(key, val);
    });
    activosPreviosBarraInicializado = true;
}

function detectarComandasAnuladasBarra(nuevoContenedor) {
    if (!nuevoContenedor || typeof nuevoContenedor.querySelectorAll !== 'function') return;

    if (!activosPreviosBarraInicializado) {
        const actualContenedor = document.getElementById('contenedorBarraComandas');
        const base = actualContenedor && typeof actualContenedor.querySelectorAll === 'function'
            ? actualContenedor
            : nuevoContenedor;
        capturarTarjetasActivasBarra(base).forEach((val, key) => activosPreviosBarraMap.set(key, val));
        activosPreviosBarraInicializado = true;
        if (base === nuevoContenedor) return;
    }

    const nuevosMap = capturarTarjetasActivasBarra(nuevoContenedor);
    const confirmadas = new Set((nuevoContenedor.dataset?.anulados || '').split(','));
    const anuladas = [];
    for (const [id, info] of activosPreviosBarraMap.entries()) {
        if (!nuevosMap.has(id) && confirmadas.has(id)) anuladas.push(info);
    }

    activosPreviosBarraMap.clear();
    nuevosMap.forEach((val, key) => activosPreviosBarraMap.set(key, val));

    if (anuladas.length > 0) {
        KdsAudio.emitirAlertaAnulacion();
        anuladas.forEach((info) => {
            const titulo = `ANULADO: #${info.codigo}`;
            const detalle = info.mesa
                ? `${info.mesa} — Verifica con caja o salón antes de continuar.`
                : 'Verifica con caja o salón antes de continuar.';
            mostrarToastBarra({
                icon: 'warning',
                title: titulo,
                text: detalle,
                timer: 9000,
                showCloseButton: true,
            });
            mostrarBannerAnulacionBarra(info);
        });
    }
}

function calibrarRelojServidorBarra(contenedor) {
    if (!contenedor || !contenedor.dataset || !contenedor.dataset.servidorIso) return;
    const srvMs = Date.parse(contenedor.dataset.servidorIso);
    if (Number.isFinite(srvMs)) {
        serverClockOffsetMsBarra = srvMs - Date.now();
    }
}

function recalcularMinuterosBarra(esSyncDesdeServidor = false) {
    if (typeof document === 'undefined') return;
    const contenedor = document.getElementById('contenedorBarraComandas');
    if (!contenedor || typeof contenedor.querySelectorAll !== 'function') return;

    if (esSyncDesdeServidor) {
        calibrarRelojServidorBarra(contenedor);
    }

    const ahoraMs = Date.now() + serverClockOffsetMsBarra;
    const idsVistos = new Set();

    contenedor.querySelectorAll('[data-pedido-id]').forEach((card) => {
        const id = String(card.dataset.pedidoId || '').trim();
        if (!id) return;
        idsVistos.add(id);

        let creadoMs = NaN;
        if (card.dataset.creadoIso) {
            const parsedIso = Date.parse(card.dataset.creadoIso);
            if (Number.isFinite(parsedIso)) {
                creadoMs = parsedIso;
                creadoMsPorPedidoBarra.set(id, creadoMs);
            }
        }

        if (!Number.isFinite(creadoMs)) {
            let baseMins = Number.parseInt(card.dataset.minutosBase || '', 10);
            if (!Number.isFinite(baseMins)) {
                const badgeEl = card.querySelector('.badge-tiempo');
                const match = badgeEl ? String(badgeEl.textContent || '').match(/(\d+)\s*min/) : null;
                baseMins = match ? Number.parseInt(match[1], 10) : NaN;
            }
            if (!Number.isFinite(baseMins)) return;

            if (!creadoMsPorPedidoBarra.has(id)) {
                creadoMs = ahoraMs - (baseMins * 60000);
                creadoMsPorPedidoBarra.set(id, creadoMs);
            } else {
                creadoMs = creadoMsPorPedidoBarra.get(id);
                if (esSyncDesdeServidor) {
                    const trackedMins = Math.max(0, Math.floor((ahoraMs - creadoMs) / 60000));
                    if (baseMins > trackedMins || (trackedMins - baseMins) >= 2) {
                        creadoMs = ahoraMs - (baseMins * 60000);
                        creadoMsPorPedidoBarra.set(id, creadoMs);
                    }
                }
            }
        }

        const minutos = Math.max(0, Math.floor((ahoraMs - creadoMs) / 60000));
        const tiempoBadge = card.querySelector('[data-kds-tiempo-badge], .badge-tiempo');
        const textoTiempo = card.querySelector('[data-kds-tiempo-texto]');
        const etiquetaMin = `${minutos} min`;

        if (textoTiempo) {
            if (textoTiempo.textContent !== etiquetaMin) {
                textoTiempo.textContent = etiquetaMin;
            }
        } else if (tiempoBadge) {
            tiempoBadge.textContent = etiquetaMin;
        }

        if (tiempoBadge) {
            tiempoBadge.classList.remove('badge-tiempo-normal', 'badge-tiempo-medio', 'badge-tiempo-urgente');
            if (minutos < 5) {
                tiempoBadge.classList.add('badge-tiempo-normal');
            } else if (minutos < 15) {
                tiempoBadge.classList.add('badge-tiempo-medio');
            } else {
                tiempoBadge.classList.add('badge-tiempo-urgente');
            }
        }

        const esListo = card.dataset.estado === 'LISTO' || card.classList.contains('estado-listo');
        card.classList.toggle('demorado', minutos >= 15 && !esListo);

        const rezagadoExistente = card.querySelector('[data-kds-rezagado-badge]');
        if (minutos >= 45 && !rezagadoExistente && tiempoBadge && typeof tiempoBadge.insertAdjacentElement === 'function') {
            const badgeRezagado = document.createElement('span');
            badgeRezagado.className = 'badge bg-danger text-white fw-bold';
            badgeRezagado.setAttribute('data-kds-rezagado-badge', '1');
            const iconRezagado = document.createElement('i');
            iconRezagado.className = 'bi bi-exclamation-triangle-fill me-1';
            iconRezagado.setAttribute('aria-hidden', 'true');
            badgeRezagado.appendChild(iconRezagado);
            badgeRezagado.appendChild(document.createTextNode('REZAGADO'));
            tiempoBadge.insertAdjacentElement('afterend', badgeRezagado);
        } else if (minutos < 45 && rezagadoExistente) {
            rezagadoExistente.remove();
        }
    });

    if (esSyncDesdeServidor) {
        for (const id of creadoMsPorPedidoBarra.keys()) {
            if (!idsVistos.has(id)) {
                creadoMsPorPedidoBarra.delete(id);
            }
        }
    }
}

function reaplicarBloqueosEnCursoBarra() {
    if (typeof document === 'undefined' || pedidosAccionEnCursoBarra.size === 0) return;
    const contenedor = document.getElementById('contenedorBarraComandas');
    if (!contenedor || typeof contenedor.querySelectorAll !== 'function') return;

    contenedor.querySelectorAll('[data-pedido-id]').forEach((card) => {
        const id = String(card.dataset.pedidoId || '').trim();
        if (!id || !pedidosAccionEnCursoBarra.has(id)) return;
        const btn = card.querySelector('form[data-kds-ajax="true"] button[type="submit"], form[data-barra-ajax="true"] button[type="submit"]');
        if (!btn) return;
        btn.disabled = true;
        btn.classList.add('disabled');
        btn.setAttribute('aria-busy', 'true');
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span><span>Procesando...</span>';
    });
}

function buildDeltaUrlBarra() {
    const params = new URLSearchParams(window.location.search);
    params.set('zona', 'BARRA');
    return '/api/sincronizacion/estado/?' + params.toString();
}

function programarSyncBarra(delayMs) {
    clearTimeout(barraSyncTimer);
    if (typeof sesionExpiradaBarra !== 'undefined' && sesionExpiradaBarra) {
        return;
    }
    if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
        return;
    }
    const delay = typeof delayMs === 'number' ? delayMs : 1500;
    barraSyncTimer = setTimeout(() => autoActualizarBarra(false), delay);
}

async function autoActualizarBarra(forzar = false) {
    if (typeof estaSesionExpiradaBarra === 'function' && estaSesionExpiradaBarra()) {
        return;
    }
    if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
        return;
    }
    if (actualizandoBarra) {
        syncPendienteBarra = true;
        return;
    }

    actualizandoBarra = true;
    const scrollActual = window.scrollY;

    try {
        let versionPendiente = null;
        const revisionLecturas = window.SafariSync.revision;
        const revisionAccion = typeof getAccionesVersionBarra === 'function' ? getAccionesVersionBarra() : 0;
        const deltaUrl = buildDeltaUrlBarra();
        let huboCambios = forzar;

        try {
            const fetchOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest' } };
            if (!forzar) fetchOpts.priority = 'low';
            const deltaResp = await window.SafariSync.fetch(deltaUrl, fetchOpts);
            if (deltaResp.status === 401) {
                if (typeof manejarSesionExpiradaBarra === 'function') manejarSesionExpiradaBarra();
                return;
            }
            if (!deltaResp.ok) throw new Error('Estado temporalmente no disponible');
            if (deltaResp.ok) {
                const delta = await deltaResp.json();
                if (window.SafariSync.checkLocalChange?.(delta)) return;
                if (delta.ok) {
                    if (typeof limpiarFalloRedBarra === 'function') limpiarFalloRedBarra();
                    const kpiMap = {
                        'barraBadgePendientes': delta.pendientes,
                        'barraBadgePreparacion': delta.preparacion,
                        'barraBadgeListos': delta.listos,
                        'barraBadgeCola': delta.cola_total
                    };
                    for (const [id, val] of Object.entries(kpiMap)) {
                        const el = document.getElementById(id);
                        if (el && el.innerText !== String(val)) el.innerText = String(val);
                    }

                    const actualesArr = Array.isArray(delta.activos_ids) ? delta.activos_ids : null;
                    if (prevColaBarra !== null) {
                        const hayIdNuevo = actualesArr && prevActivosIdsBarra
                            ? actualesArr.some((id) => !prevActivosIdsBarra.has(id))
                            : false;
                        if (hayIdNuevo || delta.cola_total > prevColaBarra) {
                            KdsAudio.emitirCampanaComanda();
                        }
                    }
                    if (actualesArr) {
                        prevActivosIdsBarra = new Set(actualesArr);
                    }
                    prevColaBarra = delta.cola_total;

                    if (!forzar && ultimaVersionDeltaBarra && ultimaVersionDeltaBarra === delta.version) {
                        return;
                    }
                    versionPendiente = delta.version;
                    huboCambios = true;
                }
            }
        } catch (e) {
            if (typeof registrarFalloRedBarra === 'function') registrarFalloRedBarra();
            huboCambios = forzar;
        }

        if (!huboCambios) {
            return;
        }

        const domOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest' } };
        if (!forzar) domOpts.priority = 'low';
        const resp = await window.SafariSync.fetch(window.location.href, domOpts);
        if (resp.status === 401) {
            if (typeof manejarSesionExpiradaBarra === 'function') manejarSesionExpiradaBarra();
            return;
        }
        if (!resp.ok) {
            if (typeof registrarFalloRedBarra === 'function') registrarFalloRedBarra();
            return;
        }
        const textoHtml = await resp.text();
        const parser = new DOMParser();
        const nuevoDoc = parser.parseFromString(textoHtml, 'text/html');
        if (!nuevoDoc.getElementById('contenedorBarraComandas')) {
            if (resp.redirected && typeof manejarSesionExpiradaBarra === 'function') {
                manejarSesionExpiradaBarra();
                return;
            }
            throw new Error('Respuesta de pantalla incompleta');
        }
        if (revisionLecturas !== window.SafariSync.revision) return;
        if (typeof getAccionesVersionBarra === 'function' && revisionAccion !== getAccionesVersionBarra()) {
            syncPendienteBarra = true;
            return;
        }
        window.SafariSync.reconcileReady(nuevoDoc);

        const nuevoContenedor = nuevoDoc.getElementById('contenedorBarraComandas');
        const actualContenedor = document.getElementById('contenedorBarraComandas');
        const nuevoHist = nuevoDoc.getElementById('historialEntregadosBarra');
        const actualHist = document.getElementById('historialEntregadosBarra');

        if (typeof detectarComandasAnuladasBarra === 'function') {
            detectarComandasAnuladasBarra(nuevoContenedor);
        }

        if (nuevoContenedor && actualContenedor) {
            if (nuevoContenedor.dataset?.servidorIso && actualContenedor.dataset) {
                actualContenedor.dataset.servidorIso = nuevoContenedor.dataset.servidorIso;
            }
            if (nuevoContenedor.innerHTML.trim() !== actualContenedor.innerHTML.trim()) {
                actualContenedor.innerHTML = nuevoContenedor.innerHTML;
            }
        }

        if (typeof recalcularMinuterosBarra === 'function') {
            recalcularMinuterosBarra(true);
        }
        if (typeof reaplicarBloqueosEnCursoBarra === 'function') {
            reaplicarBloqueosEnCursoBarra();
        }

        if (nuevoHist && actualHist && nuevoHist.innerHTML.trim() !== actualHist.innerHTML.trim()) {
            actualHist.innerHTML = nuevoHist.innerHTML;
        }

        const nuevoStockModal = nuevoDoc.getElementById('modalStockBarra');
        const actualStockModal = document.getElementById('modalStockBarra');
        if (nuevoStockModal && actualStockModal) {
            const nuevoBody = nuevoStockModal.querySelector?.('.modal-body');
            const actualBody = actualStockModal.querySelector?.('.modal-body');
            if (nuevoBody && actualBody && nuevoBody.innerHTML.trim() !== actualBody.innerHTML.trim()) {
                if (actualStockModal.classList?.contains?.('show')) {
                    if (typeof marcarStockModalDiferidoBarra === 'function') marcarStockModalDiferidoBarra(true);
                } else {
                    actualBody.innerHTML = nuevoBody.innerHTML;
                    if (typeof marcarStockModalDiferidoBarra === 'function') marcarStockModalDiferidoBarra(false);
                }
            }
        }

        ['barraBadgePendientes', 'barraBadgePreparacion', 'barraBadgeListos', 'barraBadgeCola'].forEach(id => {
            const nuevoEl = nuevoDoc.getElementById(id);
            const actualEl = document.getElementById(id);
            if (nuevoEl && actualEl && nuevoEl.innerText !== actualEl.innerText) {
                actualEl.innerText = nuevoEl.innerText;
            }
        });

        if (Math.abs(window.scrollY - scrollActual) < 10) {
            window.scrollTo(0, scrollActual);
        }
        if (typeof limpiarFalloRedBarra === 'function') limpiarFalloRedBarra();
        if (versionPendiente !== null) ultimaVersionDeltaBarra = versionPendiente;
    } catch (err) {
        if (typeof registrarFalloRedBarra === 'function') registrarFalloRedBarra();
    } finally {
        actualizandoBarra = false;
        if (typeof notificarPollTerminadoBarra === 'function') {
            notificarPollTerminadoBarra();
        }
        if (typeof estaSesionExpiradaBarra === 'function' && estaSesionExpiradaBarra()) {
            return;
        }
        if (syncPendienteBarra) {
            syncPendienteBarra = false;
            programarSyncBarra(80);
        } else {
            programarSyncBarra();
        }
    }
}

// Control Táctil de Disponibilidad de Bebidas / Tragos desde KDS Barra (RF15)
window.toggleStockProducto = async function(productoId, btn) {
    const prodKey = String(productoId || '').trim();
    if (!prodKey) return;
    if ((btn && btn.disabled) || stockToggleEnCursoBarra.has(prodKey)) return;

    stockToggleEnCursoBarra.add(prodKey);
    if (btn) {
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
    }

    try {
        const csrfEl = document.querySelector('#kdsCsrfForm [name=csrfmiddlewaretoken], [name=csrfmiddlewaretoken]');
        const csrfToken = csrfEl ? csrfEl.value : '';

        const formData = new FormData();
        formData.append('producto_id', prodKey);
        formData.append('local_id', document.body.dataset.safariLocalId || '');
        if (csrfToken) formData.append('csrfmiddlewaretoken', csrfToken);

        const fetcher = (typeof window !== 'undefined' && window.SafariSync?.fetch) ? window.SafariSync.fetch : fetch;
        const resp = await fetcher('/api/kds/toggle-stock/', {
            method: 'POST',
            body: formData,
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
        });

        const ct = resp.headers.get('content-type') || '';
        let data = {};
        if (ct.includes('application/json')) {
            try {
                data = await resp.json();
            } catch (_e) {
                data = {};
            }
        }

        if (resp.status === 401 || data.sesion_expirada) {
            manejarSesionExpiradaBarra(data.error || 'Tu sesión expiró. Inicia sesión nuevamente.');
            return;
        }

        if (resp.ok && data.ok) {
            window.SafariSyncBus?.publish({
                type: 'stock_actualizado',
                tipo: 'stock_actualizado',
                local_id: data.local_id,
                producto_id: data.producto_id,
                activo: data.activo,
            });
            if (btn) {
                if (data.activo) {
                    btn.className = 'btn btn-sm btn-success px-3 py-1 rounded-pill fw-bold mw-100';
                    btn.innerHTML = '<i class="bi bi-check-circle me-1"></i> Disponible';
                } else {
                    btn.className = 'btn btn-sm btn-danger px-3 py-1 rounded-pill fw-bold mw-100';
                    btn.innerHTML = '<i class="bi bi-slash-circle me-1"></i> Agotado en Barra';
                }
            }
            ultimaVersionDeltaBarra = null;
        } else {
            mostrarToastBarra({
                icon: 'warning',
                title: 'Stock no actualizado',
                text: data.error || 'No se pudo actualizar la disponibilidad de la bebida.',
                timer: 4500,
            });
        }
    } catch (e) {
        console.error("Error al alternar stock en barra:", e);
        mostrarToastBarra({
            icon: 'error',
            title: 'Error de conexión',
            text: 'No fue posible conectar con el servidor para cambiar la disponibilidad de la bebida.',
            timer: 5000,
        });
    } finally {
        stockToggleEnCursoBarra.delete(prodKey);
        if (btn) {
            btn.disabled = false;
            btn.removeAttribute('aria-busy');
        }
    }
};

// Sincronización secuencial sin apilamiento + respuesta instantánea por BroadcastChannel
programarSyncBarra(1200);

document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
        recalcularMinuterosBarra(false);
        if (!estaSesionExpiradaBarra()) {
            autoActualizarBarra(false);
        }
    } else {
        clearTimeout(barraSyncTimer);
    }
});

if (window.SafariSyncBus) {
    window.SafariSyncBus.subscribe((ev) => {
        if (!ev) return;
        const esEventoRelevante = ev.type === 'nueva_comanda'
            || ev.type === 'pedido_estado'
            || ev.type === 'venta_anulada'
            || ev.type === 'stock_producto'
            || ev.type === 'stock_actualizado'
            || ev.tipo === 'stock_actualizado';
        if (esEventoRelevante && !estaSesionExpiradaBarra()) {
            ultimaVersionDeltaBarra = null;
            autoActualizarBarra(false);
        }
    });
}

// Modo Concentración Táctico KDS (Barra)
function inicializarModoCondensado() {
    const STORAGE_KEY = 'safari_barra_modo_condensado';
    const btn = document.getElementById('btnToggleCondensadoKds');
    if (!btn) return;

    function aplicarEstadoConcentracion(activo) {
        document.body.classList.toggle('kds-modo-condensado', activo);
        btn.classList.toggle('active', activo);
        btn.setAttribute('aria-pressed', activo ? 'true' : 'false');

        const icono = document.getElementById('iconoModoConcentracion');
        if (icono) {
            icono.className = activo
                ? 'bi bi-arrows-angle-expand me-1'
                : 'bi bi-arrows-angle-contract me-1';
        }

        const texto = document.getElementById('textoModoConcentracion');
        if (texto) {
            texto.textContent = activo ? 'Salir Concentración' : 'Modo Concentración';
        }
    }

    let guardado = false;
    try {
        guardado = localStorage.getItem(STORAGE_KEY) === 'true';
    } catch (_err) {
        guardado = false;
    }
    aplicarEstadoConcentracion(guardado);

    btn.addEventListener('click', () => {
        const activo = !document.body.classList.contains('kds-modo-condensado');
        aplicarEstadoConcentracion(activo);
        try {
            localStorage.setItem(STORAGE_KEY, activo ? 'true' : 'false');
        } catch (_err) {
            // Ignorar si almacenamiento local está bloqueado
        }
    });

    document.addEventListener('keydown', (ev) => {
        if (ev.key !== 'Escape') return;
        if (!document.body.classList.contains('kds-modo-condensado')) return;
        if (document.querySelector('.modal.show, dialog[open]')) return;
        aplicarEstadoConcentracion(false);
        try {
            localStorage.setItem(STORAGE_KEY, 'false');
        } catch (_err) {
            // Ignorar si almacenamiento local está bloqueado
        }
    });
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', inicializarModoCondensado);
} else {
    inicializarModoCondensado();
}

// Envío AJAX táctil de cambio de estado
async function enviarAccionBarraAjax(e, form) {
    e.preventDefault();
    const scrollPos = window.scrollY;
    const submitBtn = form.querySelector('button[type="submit"]');
    const pedidoInput = form.querySelector('input[name="pedido_id"]');
    const pedidoId = pedidoInput ? String(pedidoInput.value || '').trim() : '';

    if (
        form.dataset.kdsSubmitting === '1'
        || (submitBtn && submitBtn.disabled)
        || (pedidoId && pedidosAccionEnCursoBarra.has(pedidoId))
    ) {
        return;
    }

    form.dataset.kdsSubmitting = '1';
    if (pedidoId) pedidosAccionEnCursoBarra.set(pedidoId, true);
    accionesVersionBarra += 1;

    const originalBtnHtml = submitBtn ? submitBtn.innerHTML : '';
    if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.classList.add('disabled');
        submitBtn.setAttribute('aria-busy', 'true');
        submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span><span>Procesando...</span>';
    }

    let accionExitosa = false;
    const formData = new FormData(form);
    try {
        const fetcher = (typeof window !== 'undefined' && window.SafariSync?.fetch) ? window.SafariSync.fetch : fetch;
        const resp = await fetcher(form.action, {
            method: 'POST',
            body: formData,
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
        });
        const ct = resp.headers.get('content-type') || '';
        let data = {};
        if (ct.includes('application/json')) {
            try {
                data = await resp.json();
            } catch (_e) {
                data = {};
            }
        }
        if (resp.status === 401 || data.sesion_expirada) {
            manejarSesionExpiradaBarra(data.error || 'Tu sesión expiró. Inicia sesión nuevamente.');
            return;
        }
        if (!resp.ok || (!data.ok && data.status !== 'ok')) {
            mostrarToastBarra({
                icon: 'warning',
                title: 'Aviso de comanda',
                text: data.mensaje || data.error || 'No se pudo actualizar el estado del pedido.',
                timer: 5000,
            });
            ultimaVersionDeltaBarra = null;
            if (pedidoId) pedidosAccionEnCursoBarra.delete(pedidoId);
            if (!estaSesionExpiradaBarra()) {
                await esperarPollLibreBarra(1500);
                await autoActualizarBarra(true);
            }
            return;
        }

        accionExitosa = true;
        ultimaVersionDeltaBarra = null;
        if (window.SafariSyncBus) {
            window.SafariSyncBus.publish({
                type: 'pedido_estado',
                pedido_id: data.pedido_id,
                nuevo_estado: data.nuevo_estado,
                estacion: data.estacion || 'BARRA',
            });
        }
        if (actualizandoBarra) {
            await esperarPollLibreBarra(2000);
        }
        // Liberar bloqueo del pedido antes de reemplazar el DOM con el nuevo estado
        if (pedidoId) pedidosAccionEnCursoBarra.delete(pedidoId);
        await autoActualizarBarra(true);
        window.scrollTo(0, scrollPos);
    } catch (err) {
        console.error("Error AJAX Barra:", err);
        mostrarToastBarra({
            icon: 'error',
            title: 'Sin conexión',
            text: 'Sin conexión con el servidor central. Intenta nuevamente en unos segundos.',
            timer: 5500,
        });
    } finally {
        if (pedidoId) pedidosAccionEnCursoBarra.delete(pedidoId);
        delete form.dataset.kdsSubmitting;
        if (submitBtn) {
            if (!accionExitosa) {
                submitBtn.disabled = false;
                submitBtn.classList.remove('disabled');
                submitBtn.removeAttribute('aria-busy');
                submitBtn.innerHTML = originalBtnHtml;
            } else if (form.isConnected) {
                programarSyncBarra(250);
                setTimeout(() => {
                    if (form.isConnected && submitBtn.isConnected) {
                        submitBtn.disabled = false;
                        submitBtn.classList.remove('disabled');
                        submitBtn.removeAttribute('aria-busy');
                        submitBtn.innerHTML = originalBtnHtml;
                    }
                }, 2500);
            }
        }
    }
}

document.addEventListener('DOMContentLoaded', function() {
    inicializarBaselineComandasBarra();
    recalcularMinuterosBarra(true);
    setInterval(() => recalcularMinuterosBarra(false), 30000);

    const contenedorComandas = document.getElementById('contenedorBarraComandas');
    if (contenedorComandas) {
        contenedorComandas.addEventListener('submit', function(e) {
            const form = e.target.closest('form[data-kds-ajax="true"], form[data-barra-ajax="true"]');
            if (form) {
                enviarAccionBarraAjax(e, form);
            }
        });
    }

    const modalStock = document.getElementById('modalStockBarra');
    if (modalStock) {
        modalStock.addEventListener('click', function(e) {
            const btn = e.target.closest('[data-stock-toggle-id]');
            if (btn) {
                const prodId = btn.getAttribute('data-stock-toggle-id');
                window.toggleStockProducto(prodId, btn);
            }
        });
        modalStock.addEventListener('hidden.bs.modal', function() {
            if (stockModalSyncDiferidoBarra && !estaSesionExpiradaBarra()) {
                stockModalSyncDiferidoBarra = false;
                ultimaVersionDeltaBarra = null;
                autoActualizarBarra(true);
            }
        });
    }
});

document.addEventListener('safari:aviso-leido', () => autoActualizarBarra(true));
document.addEventListener('hidden.bs.dropdown', () => autoActualizarBarra(true));

window.addEventListener('online', () => {
    limpiarFalloRedBarra();
    if (!estaSesionExpiradaBarra()) {
        autoActualizarBarra(true);
    }
});
