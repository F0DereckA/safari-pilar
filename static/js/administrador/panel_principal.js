document.addEventListener('DOMContentLoaded', function() {
    if (window.SafariUtils && typeof window.SafariUtils.initToasts === 'function') {
        window.SafariUtils.initToasts({ delay: 4000 });
        return;
    }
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

async function autoActualizarAdminLive(forzar = false) {
    if (actualizandoAdminLive) return;
    if (document.visibilityState !== 'visible') return;
    if (!forzar && document.querySelector('.modal.show')) {
        programarSyncAdmin();
        return;
    }
    actualizandoAdminLive = true;
    const scrollPos = window.scrollY;

    try {
        let versionPendiente = null;
        const revisionLecturas = window.SafariSync.revision;
        let debeRecargarDom = forzar;
        try {
            const deltaResp = await window.SafariSync.fetch('/api/sincronizacion/estado/?zona=ADMIN', {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                priority: 'low',
            });
            if (!deltaResp.ok) throw new Error('Estado temporalmente no disponible');
            if (deltaResp.ok) {
                const delta = await deltaResp.json();
                if (delta.ok) {
                    if (!forzar && ultimaVersionDeltaAdmin === delta.version) {
                        return; // Sin cambios reales: evitar get_locales_data() y HTML parse
                    }
                    versionPendiente = delta.version;
                    debeRecargarDom = true;
                }
            }
        } catch (_err) {
            debeRecargarDom = forzar;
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

        ['bannerJornadaControl', 'contenedorAdminEnVivo'].forEach(id => {
            const nuevoCont = doc.getElementById(id);
            const actualCont = document.getElementById(id);
            if (nuevoCont && actualCont && nuevoCont.innerHTML.trim() !== actualCont.innerHTML.trim()) {
                actualCont.innerHTML = nuevoCont.innerHTML;
            }
        });

        const nuevoModalCont = doc.getElementById('contenedorModalCerrarJornada');
        const actualModalCont = document.getElementById('contenedorModalCerrarJornada');
        if (nuevoModalCont && actualModalCont && !document.querySelector('.modal.show') && nuevoModalCont.innerHTML.trim() !== actualModalCont.innerHTML.trim()) {
            actualModalCont.innerHTML = nuevoModalCont.innerHTML;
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

document.addEventListener('submit', async function (event) {
    const form = event.target.closest('#modalCerrarJornada form');
    if (!form) return;
    event.preventDefault();
    const submitBtn = form.querySelector('button[type="submit"]');
    if (submitBtn) submitBtn.disabled = true;
    try {
        const resp = await window.SafariSync.fetch(form.getAttribute('action'), {
            method: 'POST',
            body: new FormData(form),
            headers: {
                'X-Requested-With': 'XMLHttpRequest',
                'Accept': 'application/json',
            },
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
            throw new Error(data.error || 'No se pudo finalizar la jornada.');
        }
        const modalEl = document.getElementById('modalCerrarJornada');
        if (modalEl && window.bootstrap?.Modal) {
            window.bootstrap.Modal.getInstance(modalEl)?.hide();
        }
        if (window.swalToast) {
            window.swalToast.fire({ icon: 'success', title: data.mensaje || 'Jornada finalizada correctamente.' });
        }
        ultimaVersionDeltaAdmin = null;
        await autoActualizarAdminLive(true);
    } catch (err) {
        if (typeof window.safariAlert === 'function') {
            window.safariAlert({ icon: 'error', title: 'No se pudo cerrar', text: err.message || 'Error al finalizar jornada.' });
        } else if (window.Swal) {
            window.Swal.fire({ icon: 'error', title: 'No se pudo cerrar', text: err.message || 'Error al finalizar jornada.' });
        }
    } finally {
        if (submitBtn) submitBtn.disabled = false;
    }
});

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
