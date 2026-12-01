document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('.toast-container .toast').forEach(function(el) {
        const toast = new bootstrap.Toast(el, { delay: 4000 });
        toast.show();
        setTimeout(function() {
            try { toast.hide(); } catch(e){}
        }, 4000);
    });
});

// Sincronización delta-first del panel principal de Administración (ahorra CPU en producción)
let actualizandoAdminLive = false;
let ultimaVersionDeltaAdmin = null;
let adminSyncTimer = null;

function programarSyncAdmin(delayMs) {
    clearTimeout(adminSyncTimer);
    if (document.visibilityState !== 'visible') return; // Pausar en pestaña oculta
    const delay = typeof delayMs === 'number' ? delayMs : 4000;
    adminSyncTimer = setTimeout(autoActualizarAdminLive, delay);
}

async function autoActualizarAdminLive() {
    if (actualizandoAdminLive) return;
    if (document.visibilityState !== 'visible') return;
    if (document.querySelector('.modal.show')) {
        programarSyncAdmin();
        return;
    }
    actualizandoAdminLive = true;
    const scrollPos = window.scrollY;

    try {
        let versionPendiente = null;
        const revisionLecturas = window.SafariSync.revision;
        let debeRecargarDom = false;
        try {
            const deltaResp = await window.SafariSync.fetch('/api/sincronizacion/estado/?zona=ADMIN', {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                priority: 'low',
            });
            if (!deltaResp.ok) throw new Error('Estado temporalmente no disponible');
            if (deltaResp.ok) {
                const delta = await deltaResp.json();
                if (delta.ok) {
                    if (ultimaVersionDeltaAdmin === delta.version) {
                        return; // Sin cambios reales: evitar get_locales_data() y HTML parse
                    }
                    versionPendiente = delta.version;
                    debeRecargarDom = true;
                }
            }
        } catch (_err) {
            debeRecargarDom = true;
        }

        if (!debeRecargarDom) return;

        const resp = await window.SafariSync.fetch(window.location.href, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            priority: 'low',
        });
        if (!resp.ok) return;
        const html = await resp.text();
        const parser = new DOMParser();
        const doc = parser.parseFromString(html, 'text/html');
        if (!doc.getElementById('contenedorAdminEnVivo')) throw new Error('Respuesta de pantalla incompleta');
        if (revisionLecturas !== window.SafariSync.revision) return;
        window.SafariSync.reconcileReady(doc);

        const nuevoCont = doc.getElementById('contenedorAdminEnVivo');
        const actualCont = document.getElementById('contenedorAdminEnVivo');
        if (nuevoCont && actualCont && nuevoCont.innerHTML.trim() !== actualCont.innerHTML.trim()) {
            actualCont.innerHTML = nuevoCont.innerHTML;
        }

        const nextBell = doc.getElementById('contenedorAlertasAdmin');
        const currentBell = document.getElementById('contenedorAlertasAdmin');
        if (nextBell && currentBell && !currentBell.querySelector('.dropdown-menu.show')) {
            currentBell.innerHTML = nextBell.innerHTML;
        }

        window.scrollTo(0, scrollPos);
        if (versionPendiente !== null) ultimaVersionDeltaAdmin = versionPendiente;
    } catch (e) {
        // Silencioso ante contingencias de red
    } finally {
        actualizandoAdminLive = false;
        programarSyncAdmin();
    }
}

programarSyncAdmin(4000);

document.addEventListener('visibilitychange', () => {
    clearTimeout(adminSyncTimer);
    if (document.visibilityState === 'visible') {
        autoActualizarAdminLive();
    }
});

document.addEventListener('safari:alertas-leidas', () => { ultimaVersionDeltaAdmin = null; autoActualizarAdminLive(); });
document.addEventListener('hidden.bs.dropdown', () => { ultimaVersionDeltaAdmin = null; autoActualizarAdminLive(); });

window.addEventListener('online', () => autoActualizarAdminLive());
