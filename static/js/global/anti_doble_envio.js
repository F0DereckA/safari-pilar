/**
 * Venta Safari - Protección contra Doble Envío (Double Submit Prevention)
 * Deshabilita los botones de envío inmediatamente al procesar formularios POST
 * y muestra retroalimentación visual (spinner) evitando duplicación de registros.
 */
(function () {
    'use strict';

    document.addEventListener('submit', function (event) {
        const form = event.target && typeof event.target.closest === 'function'
            ? event.target.closest('form')
            : null;
        if (!form) return;

        const method = (form.getAttribute('method') || form.method || '').toUpperCase();
        if (method !== 'POST') return;

        // Ignorar formularios asíncronos (AJAX / KDS / Barra / confirmaciones JS) o excluidos explícitamente
        const esExcluido = typeof form.matches === 'function' && form.matches(
            '[data-kds-ajax="true"], [data-barra-ajax="true"], [data-ajax-form="true"], [data-no-anti-double="true"]'
        );
        if (
            event.defaultPrevented ||
            esExcluido ||
            form.dataset.ajax === 'true' ||
            form.dataset.kdsAjax === 'true' ||
            form.dataset.barraAjax === 'true' ||
            form.dataset.ajaxForm === 'true' ||
            form.dataset.noAntiDouble === 'true' ||
            form.dataset.ajaxOferta !== undefined ||
            form.dataset.ajaxMenu !== undefined ||
            form.classList.contains('form-ajax') ||
            form.classList.contains('form-eliminar-trabajador') ||
            form.closest('#modalCerrarJornada')
        ) {
            return;
        }

        // Verificar si el formulario ya está en proceso de envío
        if (form.dataset.enviando === 'true') {
            event.preventDefault();
            event.stopPropagation();
            return false;
        }

        // Si el formulario falla la validación HTML5, no bloquear
        if (typeof form.checkValidity === 'function' && !form.checkValidity()) {
            return;
        }

        const submitBtn = event.submitter || form.querySelector('button[type="submit"], input[type="submit"]');
        if (submitBtn) {
            form.dataset.enviando = 'true';
            const esInput = submitBtn.tagName === 'INPUT';
            submitBtn.dataset.originalContent = esInput ? submitBtn.value : submitBtn.innerHTML;

            // Bloqueo y estado visual en el siguiente microtick solo si no fue cancelado por otro listener
            setTimeout(function () {
                if (event.defaultPrevented) {
                    form.dataset.enviando = 'false';
                    return;
                }
                submitBtn.disabled = true;
                submitBtn.classList.add('disabled');
                if (esInput) {
                    submitBtn.value = 'Procesando...';
                } else {
                    submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>Procesando...';
                }
            }, 10);

            // Timeout de seguridad: si no ha habido redirección en 8 segundos, restaurar botón
            setTimeout(function () {
                form.dataset.enviando = 'false';
                submitBtn.disabled = false;
                submitBtn.classList.remove('disabled');
                if (submitBtn.dataset.originalContent) {
                    if (esInput) {
                        submitBtn.value = submitBtn.dataset.originalContent;
                    } else {
                        submitBtn.innerHTML = submitBtn.dataset.originalContent;
                    }
                }
            }, 8000);
        }
    });
})();
