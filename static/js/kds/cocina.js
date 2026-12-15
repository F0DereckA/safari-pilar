// Actualizar reloj en vivo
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
    const STORAGE_KEY = 'safari_audio_v2_cocina';

    function emitirCampanaComanda() {
        if (window.SafariAudioAlerts) {
            return window.SafariAudioAlerts.play('cocina', STORAGE_KEY);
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
                testProfile: 'cocina',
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
let actualizandoKds = false;
let syncPendienteCocina = false;
let ultimaVersionDeltaCocina = null;
let prevColaCocina = null;
let prevActivosIdsCocina = null;
let kdsSyncTimer = null;

// Estado operativo en hora pico (anti-doble envío, notificaciones no bloqueantes, minutero y anulaciones)
let sesionExpiradaKds = false;
let fallosRedConsecutivosKds = 0;
let stockModalSyncDiferido = false;
let accionesVersionKds = 0;
let serverClockOffsetMs = 0;
let activosPreviosInicializado = false;
const activosPreviosMap = new Map();
const creadoMsPorPedido = new Map();
const pedidosAccionEnCurso = new Map();
const stockToggleEnCurso = new Set();
const pollIdleWaitersCocina = [];

function estaSesionExpiradaKds() {
    return sesionExpiradaKds;
}

function getAccionesVersionKds() {
    return accionesVersionKds;
}

function marcarStockModalDiferido(valor) {
    stockModalSyncDiferido = Boolean(valor);
}

function notificarPollTerminadoCocina() {
    while (pollIdleWaitersCocina.length > 0) {
        const resolver = pollIdleWaitersCocina.shift();
        if (typeof resolver === 'function') resolver();
    }
}

function esperarPollLibreCocina(timeoutMs = 2000) {
    if (!actualizandoKds) return Promise.resolve();
    return new Promise((resolve) => {
        const timer = setTimeout(() => resolve(), timeoutMs);
        pollIdleWaitersCocina.push(() => {
            clearTimeout(timer);
            resolve();
        });
    });
}

function mostrarToastKds({ icon = 'info', title = '', text = '', timer = 4500, showCloseButton = false } = {}) {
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

function renderizarEstadoBannerKds(tipo, mensaje, incluirBotonLogin = false) {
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

function manejarSesionExpiradaKds(mensaje) {
    const yaExpirada = sesionExpiradaKds;
    sesionExpiradaKds = true;
    clearTimeout(kdsSyncTimer);
    const msg = mensaje || 'Tu sesión expiró. Inicia sesión nuevamente para operar.';
    renderizarEstadoBannerKds('danger', msg, true);
    if (!yaExpirada) {
        mostrarToastKds({
            icon: 'warning',
            title: 'Sesión expirada',
            text: msg,
            timer: 8000,
            showCloseButton: true,
        });
    }
}

function registrarFalloRedKds() {
    fallosRedConsecutivosKds += 1;
    if (!sesionExpiradaKds && fallosRedConsecutivosKds >= 3) {
        renderizarEstadoBannerKds(
            'warning',
            'Conexión inestable con el servidor — reintentando sincronización automática...',
            false
        );
    }
}

function limpiarFalloRedKds() {
    if (fallosRedConsecutivosKds > 0) {
        fallosRedConsecutivosKds = 0;
        if (!sesionExpiradaKds) {
            renderizarEstadoBannerKds(null, '', false);
        }
    }
}

function mostrarBannerAnulacionKds(info) {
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

function capturarTarjetasActivas(contenedor) {
    const mapa = new Map();
    if (!contenedor || typeof contenedor.querySelectorAll !== 'function') return mapa;
    contenedor.querySelectorAll('[data-pedido-id]').forEach((card) => {
        const id = String(card.dataset.pedidoId || '').trim();
        if (!id) return;
        const codigo = card.dataset.codigoTicket || `COM-${id.padStart(4, '0')}`;
        const mesa = card.dataset.mesa || '';
        const estado = card.dataset.estado || '';
        const minutosBase = Number.parseInt(card.dataset.minutosBase || '0', 10) || 0;
        mapa.set(id, { id, codigo, mesa, estado, minutosBase });
    });
    return mapa;
}

function inicializarBaselineComandasKds() {
    if (typeof document === 'undefined') return;
    const actualContenedor = document.getElementById('contenedorKdsComandas');
    if (!actualContenedor) return;
    activosPreviosMap.clear();
    capturarTarjetasActivas(actualContenedor).forEach((val, key) => {
        activosPreviosMap.set(key, val);
    });
    activosPreviosInicializado = true;
}

function detectarComandasAnuladasKds(nuevoContenedor) {
    if (!nuevoContenedor || typeof nuevoContenedor.querySelectorAll !== 'function') return;

    if (!activosPreviosInicializado) {
        const actualContenedor = document.getElementById('contenedorKdsComandas');
        const base = actualContenedor && typeof actualContenedor.querySelectorAll === 'function'
            ? actualContenedor
            : nuevoContenedor;
        capturarTarjetasActivas(base).forEach((val, key) => activosPreviosMap.set(key, val));
        activosPreviosInicializado = true;
        if (base === nuevoContenedor) return;
    }

    const nuevosMap = capturarTarjetasActivas(nuevoContenedor);
    const confirmadas = new Set((nuevoContenedor.dataset?.anulados || '').split(','));
    const anuladas = [];
    for (const [id, info] of activosPreviosMap.entries()) {
        if (!nuevosMap.has(id) && confirmadas.has(id)) anuladas.push(info);
    }

    activosPreviosMap.clear();
    nuevosMap.forEach((val, key) => activosPreviosMap.set(key, val));

    if (anuladas.length > 0) {
        KdsAudio.emitirAlertaAnulacion();
        anuladas.forEach((info) => {
            const titulo = `ANULADO: #${info.codigo}`;
            const detalle = info.mesa
                ? `${info.mesa} — Verifica con caja o salón antes de continuar.`
                : 'Verifica con caja o salón antes de continuar.';
            mostrarToastKds({
                icon: 'warning',
                title: titulo,
                text: detalle,
                timer: 9000,
                showCloseButton: true,
            });
            mostrarBannerAnulacionKds(info);
        });
    }
}

function calibrarRelojServidorKds(contenedor) {
    if (!contenedor || !contenedor.dataset || !contenedor.dataset.servidorIso) return;
    const srvMs = Date.parse(contenedor.dataset.servidorIso);
    if (Number.isFinite(srvMs)) {
        serverClockOffsetMs = srvMs - Date.now();
    }
}

function recalcularMinuterosKds(esSyncDesdeServidor = false) {
    if (typeof document === 'undefined') return;
    const contenedor = document.getElementById('contenedorKdsComandas');
    if (!contenedor || typeof contenedor.querySelectorAll !== 'function') return;

    if (esSyncDesdeServidor) {
        calibrarRelojServidorKds(contenedor);
    }

    const ahoraMs = Date.now() + serverClockOffsetMs;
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
                creadoMsPorPedido.set(id, creadoMs);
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

            if (!creadoMsPorPedido.has(id)) {
                creadoMs = ahoraMs - (baseMins * 60000);
                creadoMsPorPedido.set(id, creadoMs);
            } else {
                creadoMs = creadoMsPorPedido.get(id);
                if (esSyncDesdeServidor) {
                    const trackedMins = Math.max(0, Math.floor((ahoraMs - creadoMs) / 60000));
                    if (baseMins > trackedMins || (trackedMins - baseMins) >= 2) {
                        creadoMs = ahoraMs - (baseMins * 60000);
                        creadoMsPorPedido.set(id, creadoMs);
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
        for (const id of creadoMsPorPedido.keys()) {
            if (!idsVistos.has(id)) {
                creadoMsPorPedido.delete(id);
            }
        }
    }
}

function reaplicarBloqueosEnCursoKds() {
    if (typeof document === 'undefined' || pedidosAccionEnCurso.size === 0) return;
    const contenedor = document.getElementById('contenedorKdsComandas');
    if (!contenedor || typeof contenedor.querySelectorAll !== 'function') return;

    contenedor.querySelectorAll('[data-pedido-id]').forEach((card) => {
        const id = String(card.dataset.pedidoId || '').trim();
        if (!id || !pedidosAccionEnCurso.has(id)) return;
        const btn = card.querySelector('form[data-kds-ajax="true"] button[type="submit"]');
        if (!btn) return;
        btn.disabled = true;
        btn.classList.add('disabled');
        btn.setAttribute('aria-busy', 'true');
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span><span>Procesando...</span>';
    });
}

function buildDeltaUrlCocina() {
    const params = new URLSearchParams(window.location.search);
    params.set('zona', 'COCINA');
    return '/api/sincronizacion/estado/?' + params.toString();
}

function programarSyncCocina(delayMs) {
    clearTimeout(kdsSyncTimer);
    if (typeof sesionExpiradaKds !== 'undefined' && sesionExpiradaKds) {
        return;
    }
    if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
        return;
    }
    const delay = typeof delayMs === 'number' ? delayMs : 1500;
    kdsSyncTimer = setTimeout(() => autoActualizarCocina(false), delay);
}

async function autoActualizarCocina(forzar = false) {
    if (typeof estaSesionExpiradaKds === 'function' && estaSesionExpiradaKds()) {
        return;
    }
    if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
        return;
    }
    if (actualizandoKds) {
        syncPendienteCocina = true;
        return;
    }

    actualizandoKds = true;
    const scrollActual = window.scrollY;

    try {
        let versionPendiente = null;
        const revisionLecturas = window.SafariSync.revision;
        const revisionAccion = typeof getAccionesVersionKds === 'function' ? getAccionesVersionKds() : 0;
        const deltaUrl = buildDeltaUrlCocina();
        let huboCambios = forzar;

        try {
            const fetchOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest' } };
            if (!forzar) fetchOpts.priority = 'low';
            const deltaResp = await window.SafariSync.fetch(deltaUrl, fetchOpts);
            if (deltaResp.status === 401) {
                if (typeof manejarSesionExpiradaKds === 'function') manejarSesionExpiradaKds();
                return;
            }
            if (!deltaResp.ok) throw new Error('Estado temporalmente no disponible');
            if (deltaResp.ok) {
                const delta = await deltaResp.json();
                if (window.SafariSync.checkLocalChange?.(delta)) return;
                if (delta.ok) {
                    if (typeof limpiarFalloRedKds === 'function') limpiarFalloRedKds();
                    const kpiMap = {
                        'kdsBadgePendientes': delta.pendientes,
                        'kdsBadgePreparacion': delta.preparacion,
                        'kdsBadgeListos': delta.listos,
                        'kdsBadgeCola': delta.cola_total
                    };
                    for (const [id, val] of Object.entries(kpiMap)) {
                        const el = document.getElementById(id);
                        if (el && el.innerText !== String(val)) el.innerText = String(val);
                    }

                    // Detección sonora fiable por IDs entrantes y aumento de cola
                    const actualesArr = Array.isArray(delta.activos_ids) ? delta.activos_ids : null;
                    if (prevColaCocina !== null) {
                        const hayIdNuevo = actualesArr && prevActivosIdsCocina
                            ? actualesArr.some((id) => !prevActivosIdsCocina.has(id))
                            : false;
                        if (hayIdNuevo || delta.cola_total > prevColaCocina) {
                            KdsAudio.emitirCampanaComanda();
                        }
                    }
                    if (actualesArr) {
                        prevActivosIdsCocina = new Set(actualesArr);
                    }
                    prevColaCocina = delta.cola_total;

                    if (!forzar && ultimaVersionDeltaCocina && ultimaVersionDeltaCocina === delta.version) {
                        return; // Zero overhead: el estado no ha cambiado
                    }
                    versionPendiente = delta.version;
                    huboCambios = true;
                }
            }
        } catch (e) {
            if (typeof registrarFalloRedKds === 'function') registrarFalloRedKds();
            huboCambios = forzar;
        }

        if (!huboCambios) {
            return;
        }

        const domOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest' } };
        if (!forzar) domOpts.priority = 'low';
        const resp = await window.SafariSync.fetch(window.location.href, domOpts);
        if (resp.status === 401) {
            if (typeof manejarSesionExpiradaKds === 'function') manejarSesionExpiradaKds();
            return;
        }
        if (!resp.ok) {
            if (typeof registrarFalloRedKds === 'function') registrarFalloRedKds();
            return;
        }
        const textoHtml = await resp.text();
        const parser = new DOMParser();
        const nuevoDoc = parser.parseFromString(textoHtml, 'text/html');
        if (!nuevoDoc.getElementById('contenedorKdsComandas')) {
            if (resp.redirected && typeof manejarSesionExpiradaKds === 'function') {
                manejarSesionExpiradaKds();
                return;
            }
            throw new Error('Respuesta de pantalla incompleta');
        }
        if (revisionLecturas !== window.SafariSync.revision) return;
        if (typeof getAccionesVersionKds === 'function' && revisionAccion !== getAccionesVersionKds()) {
            syncPendienteCocina = true;
            return;
        }
        window.SafariSync.reconcileReady(nuevoDoc);

        const nuevoContenedor = nuevoDoc.getElementById('contenedorKdsComandas');
        const actualContenedor = document.getElementById('contenedorKdsComandas');
        const nuevoHist = nuevoDoc.getElementById('historialEntregadosKds');
        const actualHist = document.getElementById('historialEntregadosKds');

        if (typeof detectarComandasAnuladasKds === 'function') {
            detectarComandasAnuladasKds(nuevoContenedor);
        }

        if (nuevoContenedor && actualContenedor) {
            if (nuevoContenedor.dataset?.servidorIso && actualContenedor.dataset) {
                actualContenedor.dataset.servidorIso = nuevoContenedor.dataset.servidorIso;
            }
            if (nuevoContenedor.innerHTML.trim() !== actualContenedor.innerHTML.trim()) {
                actualContenedor.innerHTML = nuevoContenedor.innerHTML;
            }
        }

        if (typeof recalcularMinuterosKds === 'function') {
            recalcularMinuterosKds(true);
        }
        if (typeof reaplicarBloqueosEnCursoKds === 'function') {
            reaplicarBloqueosEnCursoKds();
        }

        if (nuevoHist && actualHist && nuevoHist.innerHTML.trim() !== actualHist.innerHTML.trim()) {
            actualHist.innerHTML = nuevoHist.innerHTML;
        }

        const nuevoStockModal = nuevoDoc.getElementById('modalStockCocina');
        const actualStockModal = document.getElementById('modalStockCocina');
        if (nuevoStockModal && actualStockModal) {
            const nuevoBody = nuevoStockModal.querySelector?.('.modal-body');
            const actualBody = actualStockModal.querySelector?.('.modal-body');
            if (nuevoBody && actualBody && nuevoBody.innerHTML.trim() !== actualBody.innerHTML.trim()) {
                if (actualStockModal.classList?.contains?.('show')) {
                    if (typeof marcarStockModalDiferido === 'function') marcarStockModalDiferido(true);
                } else {
                    actualBody.innerHTML = nuevoBody.innerHTML;
                    if (typeof marcarStockModalDiferido === 'function') marcarStockModalDiferido(false);
                }
            }
        }

        ['kdsBadgePendientes', 'kdsBadgePreparacion', 'kdsBadgeListos', 'kdsBadgeCola'].forEach(id => {
            const nuevoEl = nuevoDoc.getElementById(id);
            const actualEl = document.getElementById(id);
            if (nuevoEl && actualEl && nuevoEl.innerText !== actualEl.innerText) {
                actualEl.innerText = nuevoEl.innerText;
            }
        });

        if (Math.abs(window.scrollY - scrollActual) < 10) {
            window.scrollTo(0, scrollActual);
        }
        if (typeof limpiarFalloRedKds === 'function') limpiarFalloRedKds();
        if (versionPendiente !== null) ultimaVersionDeltaCocina = versionPendiente;
    } catch (err) {
        if (typeof registrarFalloRedKds === 'function') registrarFalloRedKds();
    } finally {
        actualizandoKds = false;
        if (typeof notificarPollTerminadoCocina === 'function') {
            notificarPollTerminadoCocina();
        }
        if (typeof estaSesionExpiradaKds === 'function' && estaSesionExpiradaKds()) {
            return;
        }
        if (syncPendienteCocina) {
            syncPendienteCocina = false;
            programarSyncCocina(80);
        } else {
            programarSyncCocina();
        }
    }
}

// Control Táctil de Disponibilidad de Platos desde KDS Cocina (RF15)
window.toggleStockProducto = async function(productoId, btn) {
    const prodKey = String(productoId || '').trim();
    if (!prodKey) return;
    if ((btn && btn.disabled) || stockToggleEnCurso.has(prodKey)) return;

    stockToggleEnCurso.add(prodKey);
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
            manejarSesionExpiradaKds(data.error || 'Tu sesión expiró. Inicia sesión nuevamente.');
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
                    btn.innerHTML = '<i class="bi bi-slash-circle me-1"></i> Agotado en Cocina';
                }
            }
            ultimaVersionDeltaCocina = null; // Forzar sync
        } else {
            mostrarToastKds({
                icon: 'warning',
                title: 'Stock no actualizado',
                text: data.error || 'No se pudo actualizar la disponibilidad del plato.',
                timer: 4500,
            });
        }
    } catch (e) {
        console.error("Error al alternar stock de plato:", e);
        mostrarToastKds({
            icon: 'error',
            title: 'Error de conexión',
            text: 'No fue posible conectar con el servidor para cambiar la disponibilidad del plato.',
            timer: 5000,
        });
    } finally {
        stockToggleEnCurso.delete(prodKey);
        if (btn) {
            btn.disabled = false;
            btn.removeAttribute('aria-busy');
        }
    }
};

// Sincronización secuencial sin apilamiento + respuesta instantánea por BroadcastChannel
programarSyncCocina(1200);

document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
        recalcularMinuterosKds(false);
        if (!estaSesionExpiradaKds()) {
            autoActualizarCocina(false);
        }
    } else {
        clearTimeout(kdsSyncTimer);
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
        if (esEventoRelevante && !estaSesionExpiradaKds()) {
            ultimaVersionDeltaCocina = null;
            autoActualizarCocina(false);
        }
    });
}

// Modo Concentración Táctico KDS (Cocina)
function inicializarModoCondensado() {
    const STORAGE_KEY = 'safari_kds_modo_condensado';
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

async function enviarAccionKdsAjax(e, form) {
    e.preventDefault();
    const scrollPos = window.scrollY;
    const submitBtn = form.querySelector('button[type="submit"]');
    const pedidoInput = form.querySelector('input[name="pedido_id"]');
    const pedidoId = pedidoInput ? String(pedidoInput.value || '').trim() : '';

    if (
        form.dataset.kdsSubmitting === '1'
        || (submitBtn && submitBtn.disabled)
        || (pedidoId && pedidosAccionEnCurso.has(pedidoId))
    ) {
        return;
    }

    form.dataset.kdsSubmitting = '1';
    if (pedidoId) pedidosAccionEnCurso.set(pedidoId, true);
    accionesVersionKds += 1;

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
            manejarSesionExpiradaKds(data.error || 'Tu sesión expiró. Inicia sesión nuevamente.');
            return;
        }
        if (!resp.ok || (!data.ok && data.status !== 'ok')) {
            mostrarToastKds({
                icon: 'warning',
                title: 'Aviso de comanda',
                text: data.mensaje || data.error || 'No se pudo actualizar el estado del pedido.',
                timer: 5000,
            });
            ultimaVersionDeltaCocina = null;
            if (pedidoId) pedidosAccionEnCurso.delete(pedidoId);
            if (!estaSesionExpiradaKds()) {
                await esperarPollLibreCocina(1500);
                await autoActualizarCocina(true);
            }
            return;
        }

        accionExitosa = true;
        ultimaVersionDeltaCocina = null;
        if (window.SafariSyncBus) {
            window.SafariSyncBus.publish({
                type: 'pedido_estado',
                pedido_id: data.pedido_id,
                nuevo_estado: data.nuevo_estado,
                estacion: data.estacion || 'COCINA',
            });
        }
        if (actualizandoKds) {
            await esperarPollLibreCocina(2000);
        }
        // Liberar bloqueo del pedido antes de reemplazar el DOM con el nuevo estado
        if (pedidoId) pedidosAccionEnCurso.delete(pedidoId);
        await autoActualizarCocina(true);
        window.scrollTo(0, scrollPos);
    } catch (err) {
        console.error("Error AJAX KDS:", err);
        mostrarToastKds({
            icon: 'error',
            title: 'Sin conexión',
            text: 'Sin conexión con el servidor central. Intenta nuevamente en unos segundos.',
            timer: 5500,
        });
    } finally {
        if (pedidoId) pedidosAccionEnCurso.delete(pedidoId);
        delete form.dataset.kdsSubmitting;
        if (submitBtn) {
            if (!accionExitosa) {
                submitBtn.disabled = false;
                submitBtn.classList.remove('disabled');
                submitBtn.removeAttribute('aria-busy');
                submitBtn.innerHTML = originalBtnHtml;
            } else if (form.isConnected) {
                programarSyncCocina(250);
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
    inicializarBaselineComandasKds();
    recalcularMinuterosKds(true);
    setInterval(() => recalcularMinuterosKds(false), 30000);

    const contenedorComandas = document.getElementById('contenedorKdsComandas');
    if (contenedorComandas) {
        contenedorComandas.addEventListener('submit', function(e) {
            const form = e.target.closest('form[data-kds-ajax="true"]');
            if (form) {
                enviarAccionKdsAjax(e, form);
            }
        });
    }

    const modalStock = document.getElementById('modalStockCocina');
    if (modalStock) {
        modalStock.addEventListener('click', function(e) {
            const btn = e.target.closest('[data-stock-toggle-id]');
            if (btn) {
                const prodId = btn.getAttribute('data-stock-toggle-id');
                window.toggleStockProducto(prodId, btn);
            }
        });
        modalStock.addEventListener('hidden.bs.modal', function() {
            if (stockModalSyncDiferido && !estaSesionExpiradaKds()) {
                stockModalSyncDiferido = false;
                ultimaVersionDeltaCocina = null;
                autoActualizarCocina(true);
            }
        });
    }
});

document.addEventListener('safari:aviso-leido', () => autoActualizarCocina(true));
document.addEventListener('hidden.bs.dropdown', () => autoActualizarCocina(true));

window.addEventListener('online', () => {
    limpiarFalloRedKds();
    if (!estaSesionExpiradaKds()) {
        autoActualizarCocina(true);
    }
});
