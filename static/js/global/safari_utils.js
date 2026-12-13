/**
 * Parque Safari - Utilidades Compartidas de Interfaz (SafariUtils)
 * Centraliza sanitización HTML, formato de moneda CLP, inicialización de toasts,
 * enlace de reloj de sesión y navegación segura de retorno.
 */
(function (global) {
    'use strict';

    function escapeHtml(text) {
        if (text === null || text === undefined) return '';
        return String(text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatearMoneda(val) {
        const num = Number(val);
        const safeNum = Number.isFinite(num) ? num : 0;
        return '$' + Math.round(safeNum).toLocaleString('es-CL');
    }

    function initToasts(options) {
        const opts = options || {};
        const selector = opts.selector || '.toast-container .toast';
        const excludeId = opts.excludeId || '';
        const delay = typeof opts.delay === 'number' ? opts.delay : 4000;
        const doc = global.document;
        const bs = global.bootstrap;
        if (!doc || !bs || typeof bs.Toast !== 'function') return;

        doc.querySelectorAll(selector).forEach(function (el) {
            if (excludeId && el.id === excludeId) return;
            const toast = bs.Toast.getOrCreateInstance
                ? bs.Toast.getOrCreateInstance(el, { delay: delay })
                : new bs.Toast(el, { delay: delay });
            toast.show();
            setTimeout(function () {
                try { toast.hide(); } catch (_err) {}
            }, delay);
        });
    }

    function bindReloj(target, options) {
        const opts = options || {};
        const doc = global.document;
        if (!doc) return null;
        const el = typeof target === 'string' ? doc.getElementById(target) : target;
        if (!el) return null;

        if (opts.mode === 'live') {
            const renderHora = function () {
                const now = new Date();
                el.textContent = now.toLocaleTimeString('es-CL', {
                    hour: '2-digit',
                    minute: '2-digit',
                    second: '2-digit'
                });
            };
            renderHora();
            return setInterval(renderHora, typeof opts.interval === 'number' ? opts.interval : 1000);
        }

        // Modo indicador de sesión en cabecera: evita duplicar si seguridad_sesion.js ya está activo
        if (doc.getElementById('indicadorSesionSafari') || global.__safariSessionControlActive) {
            return el;
        }
        if (!el.hasChildNodes()) {
            const spanReloj = doc.createElement('span');
            spanReloj.className = 'badge bg-white text-muted border border-secondary-subtle px-2.5 py-1 rounded-pill small d-none d-md-inline-flex align-items-center gap-1 shadow-xs';
            spanReloj.setAttribute('data-safari-session-placeholder', 'true');

            const icon = doc.createElement('i');
            icon.className = 'bi bi-clock-history text-secondary';
            icon.setAttribute('aria-hidden', 'true');

            const texto = doc.createElement('span');
            texto.id = 'relojSesionTexto';
            texto.textContent = opts.label || 'Sesión Activa';

            spanReloj.appendChild(icon);
            spanReloj.appendChild(doc.createTextNode(' '));
            spanReloj.appendChild(texto);
            el.appendChild(spanReloj);
        }
        return el;
    }

    function volverAtras(fallbackUrl) {
        const fallback = fallbackUrl || '/';
        if (global.history && global.history.length > 1) {
            global.history.back();
        } else if (global.location) {
            global.location.href = fallback;
        }
    }

    global.SafariUtils = Object.freeze({
        escapeHtml: escapeHtml,
        formatearMoneda: formatearMoneda,
        initToasts: initToasts,
        bindReloj: bindReloj,
        volverAtras: volverAtras,
    });
})(typeof window !== 'undefined' ? window : globalThis);
