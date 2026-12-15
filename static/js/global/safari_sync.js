(function (global) {
    'use strict';
    const readKeys = new Set();
    const inFlight = new Set();
    let revision = 0;
    let localReloading = false;
    let sessionExpiredHandled = false;
    const SESSION_EXPIRED_MSG = 'Tu sesión expiró o fue cerrada. Inicia sesión nuevamente.';

    function emitSessionExpired(reason, message) {
        if (typeof document !== 'undefined' && typeof CustomEvent === 'function' && typeof document.dispatchEvent === 'function') {
            document.dispatchEvent(new CustomEvent('safari:sesion-expirada', {
                detail: { reason, message },
            }));
        }
    }

    function handleSessionExpired(reason = 'expired', serverMessage = '') {
        if (sessionExpiredHandled) return true;
        sessionExpiredHandled = true;
        const msg = serverMessage || SESSION_EXPIRED_MSG;
        emitSessionExpired(reason, msg);

        const redirectToLogin = () => {
            if (global.location && global.location.pathname !== '/') {
                global.location.href = '/';
            }
        };

        if (global.Swal && typeof global.Swal.fire === 'function') {
            Promise.resolve(global.Swal.fire({
                icon: 'warning',
                title: 'Sesión expirada',
                text: msg,
                confirmButtonText: 'Iniciar sesión',
                allowOutsideClick: false,
            })).then(redirectToLogin).catch(redirectToLogin);
            setTimeout(redirectToLogin, 2500);
        } else if (global.swalToast && typeof global.swalToast.fire === 'function') {
            global.swalToast.fire({ icon: 'warning', title: msg });
            setTimeout(redirectToLogin, 1600);
        } else if (typeof global.alert === 'function') {
            global.alert(msg);
            redirectToLogin();
        } else {
            redirectToLogin();
        }
        return true;
    }

    function extractPathname(rawUrl) {
        const str = String(rawUrl || '');
        if (!str) return '';
        if (typeof URL === 'function') {
            try {
                const baseOrigin = (global.location && global.location.origin) || 'http://localhost';
                return new URL(str, baseOrigin).pathname;
            } catch (_err) {}
        }
        return str.replace(/^[a-zA-Z]+:\/\/[^/]+/, '').split(/[?#]/)[0];
    }

    function isLoginRedirectResponse(url, response, contentType) {
        if (!response) return false;
        const reqUrl = String(url || '');
        const ct = String(contentType || '').toLowerCase();
        if (response.redirected === true) {
            const redirPath = extractPathname(response.url || '');
            if (
                redirPath === '/'
                || redirPath === '/login/'
                || redirPath === '/accounts/login/'
                || redirPath === '/cambiar-clave-expirada/'
            ) {
                return true;
            }
            if (reqUrl.includes('/api/') && ct.includes('text/html')) {
                return true;
            }
        }
        if (reqUrl.includes('/api/') && ct.includes('text/html')) {
            return true;
        }
        return false;
    }

    function createSessionExpiredResponse(originalResponse, serverError = '') {
        const payload = {
            ok: false,
            sesion_expirada: true,
            error: serverError || SESSION_EXPIRED_MSG,
        };
        return {
            ok: false,
            status: 401,
            redirected: Boolean(originalResponse && originalResponse.redirected),
            url: (originalResponse && originalResponse.url) || '',
            headers: (originalResponse && originalResponse.headers) || { get: () => 'application/json' },
            json: async () => payload,
            text: async () => JSON.stringify(payload),
        };
    }

    function checkLocalChange(delta) {
        if (!delta) return false;
        if (delta.sesion_expirada) {
            handleSessionExpired('delta_flag', delta.error || '');
            return true;
        }
        if (!delta.ok) return false;
        if (Array.isArray(delta.listos_detalle)) {
            global.SafariReadyNotifier?.reconcileListos?.(delta.listos_detalle);
        }
        if (localReloading) return false;
        const initialLocalId = document.body?.dataset?.safariLocalId || '';
        if (!initialLocalId) return false;
        const searchStr = global.location?.search || '';
        const urlLocalId = typeof URLSearchParams === 'function'
            ? new URLSearchParams(searchStr).get('local_id')
            : null;
        if (delta.es_admin && urlLocalId) return false;
        const nuevoLocalId = urlLocalId ? delta.perfil_local_id : (delta.perfil_local_id || delta.local_id);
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

    async function request(url, options = {}) {
        let signal = options.signal;
        if (!signal) {
            if (typeof AbortSignal.timeout === 'function') signal = AbortSignal.timeout(12000);
            else {
                const controller = new AbortController();
                signal = controller.signal;
                setTimeout(() => controller.abort(), 12000);
            }
        }
        const fetchOptions = { cache: 'no-store', credentials: 'same-origin', ...options, signal };
        delete fetchOptions._safariLocalProbe;
        const response = await fetch(url, fetchOptions);
        const ct = (response && response.headers && typeof response.headers.get === 'function')
            ? String(response.headers.get('content-type') || '').toLowerCase()
            : '';

        if (response && response.status === 401) {
            let serverMsg = '';
            if (ct.includes('application/json') && typeof response.clone === 'function') {
                try {
                    const body = await response.clone().json();
                    if (body && body.error) serverMsg = String(body.error);
                } catch (_err) {}
            }
            handleSessionExpired('401', serverMsg);
            return response;
        }

        if (isLoginRedirectResponse(url, response, ct)) {
            handleSessionExpired('html_redirect');
            return createSessionExpiredResponse(response);
        }

        if (response && ct.includes('application/json') && typeof response.clone === 'function') {
            try {
                const payload = await response.clone().json();
                if (payload && payload.sesion_expirada) {
                    handleSessionExpired('sesion_expirada', payload.error || '');
                }
            } catch (_err) {}
        }

        if (
            response
            && response.status === 403
            && !options._safariLocalProbe
            && !localReloading
            && String(url || '').includes('/api/sincronizacion/estado/')
            && String(url || '').includes('local_id=')
            && typeof URL === 'function'
        ) {
            try {
                const baseOrigin = (global.location && global.location.origin) || 'http://localhost';
                const parsed = new URL(String(url), baseOrigin);
                parsed.searchParams.delete('local_id');
                const probeResp = await request(parsed.pathname + parsed.search, {
                    headers: options.headers || { 'X-Requested-With': 'XMLHttpRequest' },
                    _safariLocalProbe: true,
                });
                if (probeResp && probeResp.ok) {
                    const probeDelta = await probeResp.json();
                    checkLocalChange(probeDelta);
                }
            } catch (_err) {}
        }

        return response;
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
        const bell = typeof root.querySelector === 'function'
            ? root.querySelector('#contenedorCampanaListos')
            : null;
        const activeEl = (typeof document !== 'undefined' && root === document) ? document.activeElement : null;
        let focusWasInBell = false;
        root.querySelectorAll('[data-ready-keys]').forEach(item => {
            if (global.SafariReadyNotifier && item.classList?.contains?.('safari-ready-toast')) return;
            const keys = (item.dataset.readyKeys || '').split(',').filter(Boolean);
            if (keys.length && keys.every(key => readKeys.has(key))) {
                if (activeEl && typeof item.contains === 'function' && item.contains(activeEl)) {
                    if (bell && typeof bell.contains === 'function' && bell.contains(item)) {
                        focusWasInBell = true;
                    }
                }
                item.remove();
            }
        });
        if (!bell) return;
        const count = bell.querySelectorAll('[data-ready-keys]').length;
        const hasReady = count > 0;
        bell.querySelectorAll('[data-ready-count]').forEach(badge => {
            const labelPc = typeof badge.querySelector === 'function'
                ? badge.querySelector('.header-label-pc')
                : null;
            const docOwner = badge.ownerDocument || document;
            if (labelPc && typeof badge.appendChild === 'function' && typeof docOwner?.createTextNode === 'function') {
                labelPc.textContent = ` Listo${count === 1 ? '' : 's'}`;
                badge.textContent = '';
                badge.appendChild(docOwner.createTextNode(String(count)));
                badge.appendChild(labelPc);
            } else {
                badge.textContent = `${count} listo${count === 1 ? '' : 's'}`;
            }
            badge.classList.toggle('d-none', !hasReady);
        });
        const bellBtn = typeof bell.querySelector === 'function'
            ? bell.querySelector('#dropdownPedidosListos')
            : null;
        if (bellBtn && bellBtn.classList) {
            bellBtn.classList.toggle('btn-success', hasReady);
            bellBtn.classList.toggle('text-white', hasReady);
            bellBtn.classList.toggle('shadow-sm', hasReady);
            bellBtn.classList.toggle('btn-outline-secondary', !hasReady);
            bellBtn.classList.toggle('bg-white', !hasReady);
            bellBtn.classList.toggle('text-muted', !hasReady);
            const bellIcon = typeof bellBtn.querySelector === 'function'
                ? bellBtn.querySelector('.bi-bell-fill')
                : null;
            if (bellIcon && bellIcon.classList) {
                bellIcon.classList.toggle('text-lcd-amber', hasReady);
            }
            if (focusWasInBell && typeof bellBtn.focus === 'function') {
                bellBtn.focus();
            }
        }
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
                handleSessionExpired('ack_401');
                throw new Error('Tu sesión expiró o el servidor respondió en formato inesperado. Recarga la página.');
            }
            const data = await response.json();
            if (data && data.sesion_expirada) {
                handleSessionExpired('ack_flag', data.error || '');
                throw new Error(data.error || SESSION_EXPIRED_MSG);
            }
            if (!response.ok || !data.ok) throw new Error(data.error || 'No se pudo guardar la lectura. Intenta nuevamente.');
            (data.claves_leidas || []).forEach(k => readKeys.add(k));
            revision += 1;
            reconcileReady();
            document.dispatchEvent(new CustomEvent('safari:aviso-leido'));
            global.SafariSyncBus?.publish({ type: 'aviso_leido', claves_leidas: data.claves_leidas || [] });
            return true;
        } catch (error) {
            if (!sessionExpiredHandled) {
                errorNotice(error.message || 'No se pudo guardar la lectura. Intenta nuevamente.');
            }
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
                handleSessionExpired('admin_alert_401');
                throw new Error('Tu sesión expiró o el servidor respondió en formato inesperado. Recarga la página.');
            }
            const data = await response.json();
            if (data && data.sesion_expirada) {
                handleSessionExpired('admin_alert_flag', data.error || '');
                throw new Error(data.error || SESSION_EXPIRED_MSG);
            }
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
            if (!sessionExpiredHandled) {
                errorNotice(error.message || 'No se pudo guardar la lectura de la alerta.');
            }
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
            if (busy || sessionExpiredHandled) return;
            if (document.visibilityState !== 'visible') return;
            busy = true;
            const currentRevision = revision;
            try {
                const response = await request('/api/sincronizacion/estado/?zona=ADMIN');
                if (!response || !response.ok) return;
                const delta = await response.json();
                if (delta && delta.sesion_expirada) {
                    handleSessionExpired('admin_bell_flag', delta.error || '');
                    return;
                }
                if (!delta.ok) return;
                if (!force && version === delta.version) return;
                const bellUrl = document.getElementById('contenedorAlertasAdmin')?.dataset.alertasUrl
                    || document.getElementById('formCsrfAlertas')?.getAttribute('action')
                    || window.location.href;
                const htmlResponse = await request(bellUrl, { headers: { 'X-Requested-With': 'XMLHttpRequest' } });
                if (!htmlResponse || !htmlResponse.ok) return;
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
                if (!sessionExpiredHandled && document.visibilityState === 'visible') {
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

    global.SafariSync = {
        fetch: request,
        acknowledge,
        reconcileReady,
        checkLocalChange,
        handleSessionExpired,
        isSessionExpired: () => sessionExpiredHandled,
        isRead: key => readKeys.has(String(key)),
        get revision() { return revision; },
    };
})(window);
