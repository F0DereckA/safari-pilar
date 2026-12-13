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

    return { init, emitirCampanaComanda, isHabilitado };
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

function buildDeltaUrlCocina() {
    const params = new URLSearchParams(window.location.search);
    params.set('zona', 'COCINA');
    return '/api/sincronizacion/estado/?' + params.toString();
}

function programarSyncCocina(delayMs) {
    clearTimeout(kdsSyncTimer);
    if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
        return;
    }
    const delay = typeof delayMs === 'number' ? delayMs : 1500;
    kdsSyncTimer = setTimeout(() => autoActualizarCocina(false), delay);
}

async function autoActualizarCocina(forzar = false) {
    if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
        return;
    }
    if (actualizandoKds) {
        syncPendienteCocina = true;
        return;
    }
    if (!forzar && document.querySelector('.modal.show')) {
        programarSyncCocina();
        return;
    }

    actualizandoKds = true;
    const scrollActual = window.scrollY;

    try {
        let versionPendiente = null;
        const revisionLecturas = window.SafariSync.revision;
        const deltaUrl = buildDeltaUrlCocina();
        let huboCambios = forzar;

        try {
            const fetchOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest' } };
            if (!forzar) fetchOpts.priority = 'low';
            const deltaResp = await window.SafariSync.fetch(deltaUrl, fetchOpts);
            if (!deltaResp.ok) throw new Error('Estado temporalmente no disponible');
            if (deltaResp.ok) {
                const delta = await deltaResp.json();
                if (window.SafariSync.checkLocalChange?.(delta)) return;
                if (delta.ok) {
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
            huboCambios = forzar;
        }

        if (!huboCambios) {
            return;
        }

        const domOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest' } };
        if (!forzar) domOpts.priority = 'low';
        const resp = await window.SafariSync.fetch(window.location.href, domOpts);
        if (!resp.ok) {
            return;
        }
        const textoHtml = await resp.text();
        const parser = new DOMParser();
        const nuevoDoc = parser.parseFromString(textoHtml, 'text/html');
        if (!nuevoDoc.getElementById('contenedorKdsComandas')) throw new Error('Respuesta de pantalla incompleta');
        if (revisionLecturas !== window.SafariSync.revision) return;
        window.SafariSync.reconcileReady(nuevoDoc);

        const nuevoContenedor = nuevoDoc.getElementById('contenedorKdsComandas');
        const actualContenedor = document.getElementById('contenedorKdsComandas');
        if (nuevoContenedor && actualContenedor) {
            if (nuevoContenedor.innerHTML.trim() !== actualContenedor.innerHTML.trim()) {
                actualContenedor.innerHTML = nuevoContenedor.innerHTML;
            }
        }

        const nuevoHist = nuevoDoc.getElementById('historialEntregadosKds');
        const actualHist = document.getElementById('historialEntregadosKds');
        if (nuevoHist && actualHist && nuevoHist.innerHTML.trim() !== actualHist.innerHTML.trim()) {
            actualHist.innerHTML = nuevoHist.innerHTML;
        }

        const nuevoStockModal = nuevoDoc.getElementById('modalStockCocina');
        const actualStockModal = document.getElementById('modalStockCocina');
        if (nuevoStockModal && actualStockModal && !actualStockModal.classList?.contains?.('show')) {
            const nuevoBody = nuevoStockModal.querySelector?.('.modal-body');
            const actualBody = actualStockModal.querySelector?.('.modal-body');
            if (nuevoBody && actualBody && nuevoBody.innerHTML.trim() !== actualBody.innerHTML.trim()) {
                actualBody.innerHTML = nuevoBody.innerHTML;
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
        if (versionPendiente !== null) ultimaVersionDeltaCocina = versionPendiente;
    } catch (err) {
        // Silencioso ante fluctuaciones de red
    } finally {
        actualizandoKds = false;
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
    if (!productoId) return;
    if (btn) btn.disabled = true;

    try {
        const csrfEl = document.querySelector('#kdsCsrfForm [name=csrfmiddlewaretoken], [name=csrfmiddlewaretoken]');
        const csrfToken = csrfEl ? csrfEl.value : '';

        const formData = new FormData();
        formData.append('producto_id', productoId);
        formData.append('local_id', document.body.dataset.safariLocalId || '');
        if (csrfToken) formData.append('csrfmiddlewaretoken', csrfToken);

        const fetcher = (typeof window !== 'undefined' && window.SafariSync?.fetch) ? window.SafariSync.fetch : fetch;
        const resp = await fetcher('/api/kds/toggle-stock/', {
            method: 'POST',
            body: formData,
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
        });

        const ct = resp.headers.get('content-type') || '';
        const data = ct.includes('application/json') ? await resp.json() : {};

        if (resp.status === 401 || data.sesion_expirada) {
            alert(data.error || 'Tu sesión expiró. Recarga la página e inicia sesión.');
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
                    btn.className = 'btn btn-sm btn-success px-3 py-1 rounded-pill fw-bold';
                    btn.innerHTML = '<i class="bi bi-check-circle me-1"></i> Disponible';
                } else {
                    btn.className = 'btn btn-sm btn-danger px-3 py-1 rounded-pill fw-bold';
                    btn.innerHTML = '<i class="bi bi-slash-circle me-1"></i> Agotado en Cocina';
                }
            }
            ultimaVersionDeltaCocina = null; // Forzar sync
        } else {
            alert(data.error || 'No se pudo actualizar la disponibilidad del plato.');
        }
    } catch (e) {
        console.error("Error al alternar stock de plato:", e);
        alert("No fue posible conectar con el servidor para cambiar la disponibilidad del plato.");
    } finally {
        if (btn) btn.disabled = false;
    }
};

// Sincronización secuencial sin apilamiento + respuesta instantánea por BroadcastChannel
programarSyncCocina(1200);

document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
        autoActualizarCocina(false);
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
        if (esEventoRelevante) {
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
    if (submitBtn) submitBtn.disabled = true;

    const formData = new FormData(form);
    try {
        const fetcher = (typeof window !== 'undefined' && window.SafariSync?.fetch) ? window.SafariSync.fetch : fetch;
        const resp = await fetcher(form.action, {
            method: 'POST',
            body: formData,
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
        });
        const ct = resp.headers.get('content-type') || '';
        const data = ct.includes('application/json') ? await resp.json() : {};
        if (resp.status === 401 || data.sesion_expirada) {
            alert(data.error || 'Tu sesión expiró. Inicia sesión nuevamente.');
            return;
        }
        if (!resp.ok || (!data.ok && data.status !== 'ok')) {
            alert(data.mensaje || data.error || 'No se pudo actualizar el estado del pedido.');
            return;
        }
        ultimaVersionDeltaCocina = null;
        if (window.SafariSyncBus) {
            window.SafariSyncBus.publish({
                type: 'pedido_estado',
                pedido_id: data.pedido_id,
                nuevo_estado: data.nuevo_estado,
                estacion: data.estacion || 'COCINA',
            });
        }
        await autoActualizarCocina(true);
        window.scrollTo(0, scrollPos);
    } catch (err) {
        console.error("Error AJAX KDS:", err);
        alert("Sin conexión con el servidor central. Intenta nuevamente en unos segundos.");
    } finally {
        if (submitBtn) submitBtn.disabled = false;
    }
}

document.addEventListener('DOMContentLoaded', function() {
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
    }
});

document.addEventListener('safari:aviso-leido', () => autoActualizarCocina(true));
document.addEventListener('hidden.bs.dropdown', () => autoActualizarCocina(true));

window.addEventListener('online', () => autoActualizarCocina(true));
