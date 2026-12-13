(function (global) {
    'use strict';
    const readKeys = new Set();
    const inFlight = new Set();
    let revision = 0;
    let localReloading = false;

    function checkLocalChange(delta) {
        if (localReloading || !delta || !delta.ok) return false;
        const initialLocalId = document.body?.dataset?.safariLocalId || '';
        const params = new URLSearchParams(global.location?.search || '');
        if (!initialLocalId || params.get('local_id')) return false;
        const nuevoLocalId = delta.perfil_local_id || delta.local_id;
        if (!nuevoLocalId || String(nuevoLocalId) === String(initialLocalId)) return false;
        localReloading = true;
        const nuevoNombre = delta.perfil_local_nombre || delta.local_nombre || 'otro local';
        const msg = `Fuiste reasignado al restaurante: ${nuevoNombre}. Actualizando tu pantalla...`;
        if (global.Swal) {
            global.Swal.fire({
                icon: 'info',
                title: 'Cambio de Restaurante',
                text: msg,
                timer: 2000,
                showConfirmButton: false,
                allowOutsideClick: false,
            });
        } else if (global.swalToast) {
            global.swalToast.fire({ icon: 'info', title: msg });
        } else {
            global.alert(msg);
        }
        setTimeout(() => {
            global.location.href = global.location.pathname;
        }, 1600);
        return true;
    }

    function request(url, options = {}) {
        let signal = options.signal;
        if (!signal) {
            if (typeof AbortSignal.timeout === 'function') signal = AbortSignal.timeout(12000);
            else {
                const controller = new AbortController();
                signal = controller.signal;
                setTimeout(() => controller.abort(), 12000);
            }
        }
        return fetch(url, { cache: 'no-store', credentials: 'same-origin', ...options, signal });
    }

    function csrf() {
        return document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';
    }

    function errorNotice(message) {
        if (global.swalToast) global.swalToast.fire({ icon: 'error', title: message });
        else if (global.Swal) global.Swal.fire({ icon: 'error', text: message });
        else global.alert(message);
    }

    function reconcileReady(root = document) {
        root.querySelectorAll('[data-ready-keys]').forEach(item => {
            const keys = (item.dataset.readyKeys || '').split(',').filter(Boolean);
            if (keys.length && keys.every(key => readKeys.has(key))) item.remove();
        });
        const bell = root.querySelector('#contenedorCampanaListos');
        if (!bell) return;
        const count = bell.querySelectorAll('[data-ready-keys]').length;
        bell.querySelectorAll('[data-ready-count]').forEach(badge => {
            badge.textContent = `${count} listo${count === 1 ? '' : 's'}`;
            badge.classList.toggle('d-none', count === 0);
        });
    }

    async function acknowledge(pedidoId, estacion = 'TODAS') {
        const key = `${pedidoId}:${estacion}`;
        if (inFlight.has(key)) return false;
        inFlight.add(key);
        try {
            const body = new FormData();
            body.append('pedido_id', pedidoId);
            body.append('estacion', estacion);
            const response = await request('/api/pedidos/marcar-leido/', {
                method: 'POST', body,
                headers: { 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' },
            });
            const ct = (response.headers && typeof response.headers.get === 'function')
                ? (response.headers.get('content-type') || '')
                : 'application/json';
            if (response.status === 401 || !ct.includes('application/json')) {
                throw new Error('Tu sesión expiró o el servidor respondió en formato inesperado. Recarga la página.');
            }
            const data = await response.json();
            if (!response.ok || !data.ok) throw new Error(data.error || 'No se pudo guardar la lectura. Intenta nuevamente.');
            (data.claves_leidas || []).forEach(k => readKeys.add(k));
            revision += 1;
            reconcileReady();
            document.dispatchEvent(new CustomEvent('safari:aviso-leido'));
            global.SafariSyncBus?.publish({ type: 'aviso_leido' });
            return true;
        } catch (error) {
            errorNotice(error.message || 'No se pudo guardar la lectura. Intenta nuevamente.');
            return false;
        } finally {
            inFlight.delete(key);
        }
    }

    async function readAdminAlert(button) {
        const id = button.dataset.alertaId || 'todas';
        const key = `alerta:${id}`;
        if (inFlight.has(key)) return;
        inFlight.add(key);
        button.disabled = true;
        try {
            const form = document.getElementById('formCsrfAlertas');
            const bell = document.getElementById('contenedorAlertasAdmin');
            const url = form?.getAttribute('action') || bell?.dataset.alertasUrl;
            const body = new FormData();
            body.append('accion', 'marcar_leida_alerta');
            body.append('alerta_id', id);
            const response = await request(url, { method: 'POST', body, headers: {
                'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json',
            } });
            const ct = (response.headers && typeof response.headers.get === 'function')
                ? (response.headers.get('content-type') || '')
                : 'application/json';
            if (response.status === 401 || !ct.includes('application/json')) {
                throw new Error('Tu sesión expiró o el servidor respondió en formato inesperado. Recarga la página.');
            }
            const data = await response.json();
            if (!response.ok || !data.ok) throw new Error(data.error || 'No se pudo guardar la lectura de la alerta.');
            revision += 1;
            if (id === 'todas') document.querySelectorAll('[id^="alerta-item-"]').forEach(item => item.remove());
            else document.getElementById(`alerta-item-${id}`)?.remove();
            const count = document.getElementById('badgeAlertasCount');
            if (count && data.pendientes) count.textContent = data.pendientes;
            else count?.remove();
            const state = document.getElementById('badgeAlertasEstado');
            if (state) state.textContent = data.pendientes ? `${data.pendientes} en vivo` : 'Al día';
            if (!data.pendientes) document.getElementById('btnMarcarTodasLeidas')?.remove();
            document.dispatchEvent(new CustomEvent('safari:alertas-leidas'));
        } catch (error) {
            errorNotice(error.message || 'No se pudo guardar la lectura de la alerta.');
        } finally {
            inFlight.delete(key);
            button.disabled = false;
        }
    }

    document.addEventListener('click', event => {
        const adminButton = event.target.closest('[data-alerta-id], #btnMarcarTodasLeidas');
        if (adminButton) {
            event.preventDefault();
            event.stopPropagation();
            readAdminAlert(adminButton);
            return;
        }
        const readyButton = event.target.closest('[data-ack-pedido]');
        if (readyButton) {
            event.preventDefault();
            event.stopPropagation();
            readyButton.disabled = true;
            acknowledge(readyButton.dataset.ackPedido).finally(() => { readyButton.disabled = false; });
        }
    });

    // Las páginas administrativas secundarias mantienen viva la campana sin reemplazar formularios.
    document.addEventListener('DOMContentLoaded', () => {
        if (
            !document.getElementById('contenedorAlertasAdmin')
            || document.getElementById('contenedorAdminEnVivo')
            || document.getElementById('contenedorDashboardKPIs')
            || document.querySelector?.('[data-safari-custom-sync="true"]')
        ) return;
        let version = null;
        let busy = false;
        let timer;
        async function tick(force = false) {
            if (busy) return;
            if (document.visibilityState !== 'visible') return;
            busy = true;
            const currentRevision = revision;
            try {
                const response = await request('/api/sincronizacion/estado/?zona=ADMIN');
                const delta = await response.json();
                if (!response.ok || !delta.ok) return;
                if (!force && version === delta.version) return;
                const bellUrl = document.getElementById('contenedorAlertasAdmin')?.dataset.alertasUrl
                    || document.getElementById('formCsrfAlertas')?.getAttribute('action')
                    || window.location.href;
                const htmlResponse = await request(bellUrl, { headers: { 'X-Requested-With': 'XMLHttpRequest' } });
                if (!htmlResponse.ok) return;
                const doc = new DOMParser().parseFromString(await htmlResponse.text(), 'text/html');
                const next = doc.getElementById('contenedorAlertasAdmin');
                const current = document.getElementById('contenedorAlertasAdmin');
                if (!next || !current || revision !== currentRevision || current.querySelector('.dropdown-menu.show')) return;
                current.innerHTML = next.innerHTML;
                version = delta.version;
            } catch (_error) {
                // finally vuelve a programar después de un corte o timeout.
            } finally {
                busy = false;
                clearTimeout(timer);
                if (document.visibilityState === 'visible') {
                    timer = setTimeout(tick, 4000);
                }
            }
        }
        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'visible') {
                tick(true);
            } else {
                clearTimeout(timer);
            }
        });
        document.addEventListener('hidden.bs.dropdown', () => tick(true));
        document.addEventListener('safari:alertas-leidas', () => tick(true));
        global.addEventListener('online', () => tick(true));
        tick();
    });

    global.SafariSync = { fetch: request, acknowledge, reconcileReady, checkLocalChange, isRead: key => readKeys.has(String(key)), get revision() { return revision; } };
})(window);
