// static/js/administrador/admin_header.js
// Manejo ergonómico de navegación por 3 Categorías Madre (Hover en PC, Touch en Móvil/Tablet)
// Cumplimiento estricto de Norma ISO/IEC 27400 y directivas de arquitectura modular AGENTS.md

document.addEventListener('DOMContentLoaded', function() {
    // 1. Manejo fluido de hover con debounce para PC (pantallas >= 992px)
    if (window.matchMedia('(min-width: 992px)').matches) {
        document.querySelectorAll('.safari-category-dropdown').forEach(function(dropdown) {
            let timeoutId = null;
            const toggleBtn = dropdown.querySelector('[data-bs-toggle="dropdown"]');
            const menu = dropdown.querySelector('.dropdown-menu');

            if (!toggleBtn || !menu) return;

            dropdown.addEventListener('mouseenter', function() {
                clearTimeout(timeoutId);
                // Cerrar otros dropdowns de categoría abiertos
                document.querySelectorAll('.safari-category-dropdown .dropdown-menu.show').forEach(function(m) {
                    if (m !== menu) {
                        m.classList.remove('show');
                        const otherBtn = m.closest('.safari-category-dropdown')?.querySelector('[data-bs-toggle="dropdown"]');
                        if (otherBtn) {
                            otherBtn.classList.remove('show');
                            otherBtn.setAttribute('aria-expanded', 'false');
                        }
                    }
                });

                menu.classList.add('show');
                toggleBtn.classList.add('show');
                toggleBtn.setAttribute('aria-expanded', 'true');
            });

            dropdown.addEventListener('mouseleave', function() {
                timeoutId = setTimeout(function() {
                    menu.classList.remove('show');
                    toggleBtn.classList.remove('show');
                    toggleBtn.setAttribute('aria-expanded', 'false');
                }, 180);
            });
        });
    }

    // 2. Cierre automático de menú móvil Offcanvas al navegar
    document.querySelectorAll('#offcanvasSafariMenu a.dropdown-item').forEach(function(link) {
        link.addEventListener('click', function() {
            const offcanvasEl = document.getElementById('offcanvasSafariMenu');
            if (offcanvasEl && typeof bootstrap !== 'undefined') {
                const offcanvasInstance = bootstrap.Offcanvas.getInstance(offcanvasEl);
                if (offcanvasInstance) offcanvasInstance.hide();
            }
        });
    });

    // 3. Indicador de sesión activa (solo si seguridad_sesion.js no gestiona ya #indicadorSesionSafari)
    const relojContenedor = document.getElementById('contenedorRelojSesion');
    if (
        relojContenedor &&
        !document.getElementById('indicadorSesionSafari') &&
        !window.__safariSessionControlActive &&
        !relojContenedor.hasChildNodes()
    ) {
        if (window.SafariUtils && typeof window.SafariUtils.bindReloj === 'function') {
            window.SafariUtils.bindReloj(relojContenedor);
        } else {
            const spanReloj = document.createElement('span');
            spanReloj.className = 'badge bg-white text-muted border border-secondary-subtle px-2.5 py-1 rounded-pill small d-none d-md-inline-flex align-items-center gap-1 shadow-xs';
            spanReloj.setAttribute('data-safari-session-placeholder', 'true');
            spanReloj.innerHTML = '<i class="bi bi-clock-history text-secondary" aria-hidden="true"></i> <span id="relojSesionTexto">Sesión Activa</span>';
            relojContenedor.appendChild(spanReloj);
        }
    }

    // 4. Delegación global CSP-compliant para controles compartidos de Administración
    document.addEventListener('change', function(e) {
        const autoEl = e.target.closest('[data-auto-submit="true"]');
        if (autoEl && autoEl.form) {
            autoEl.form.submit();
            return;
        }
        const toggleEl = e.target.closest('[data-toggle-section]');
        if (toggleEl) {
            const target = document.getElementById(toggleEl.getAttribute('data-toggle-section'));
            if (target) {
                target.classList.toggle('d-none', !toggleEl.checked);
            }
        }
    });

    document.addEventListener('submit', async function(e) {
        const formConfirm = e.target.closest('form[data-confirm-submit]');
        if (formConfirm) {
            if (formConfirm.dataset.confirmado === '1') {
                return;
            }
            e.preventDefault();
            const msg = formConfirm.getAttribute('data-confirm-submit') || '¿Confirmar acción?';
            let confirmado = false;
            if (typeof window.safariConfirm === 'function') {
                confirmado = await window.safariConfirm({
                    title: 'Confirmar acción',
                    text: msg,
                    danger: /eliminar|anular|borrar|deshacer/i.test(msg),
                    confirmText: 'Sí, continuar',
                    cancelText: 'Cancelar'
                });
            } else if (window.Swal && typeof window.Swal.fire === 'function') {
                const res = await window.Swal.fire({
                    icon: 'warning',
                    title: 'Confirmar acción',
                    text: msg,
                    showCancelButton: true,
                    confirmButtonText: 'Sí, continuar',
                    cancelButtonText: 'Cancelar',
                    reverseButtons: true
                });
                confirmado = Boolean(res && res.isConfirmed);
            }
            if (confirmado) {
                formConfirm.dataset.confirmado = '1';
                const btnSubmit = formConfirm.querySelector('button[type="submit"], input[type="submit"]');
                if (btnSubmit) btnSubmit.disabled = true;
                formConfirm.submit();
            }
        }
    });

    document.addEventListener('click', function(e) {
        if (e.target.closest('[data-safari-action="print"]')) {
            window.print();
        }
    });
});

// Los accesos de Gestión reutilizan el botón original para cargar los datos del registro.
function abrirFormularioGestion() {
    const destino = window.location.hash.slice(1);
    const perfil = /^modalEditarTrabajador_(\d+)$/.exec(destino);
    let boton;
    if (perfil) {
        boton = document.getElementById('editarPerfil_' + perfil[1]);
    } else if (/^modal(Crear(Trabajador|Mesa|Producto)|Editar(Mesa|Producto)_\d+)$/.test(destino)) {
        boton = document.querySelector('[data-bs-target="#' + destino + '"]');
    } else {
        return;
    }
    if (boton && window.bootstrap?.Modal) {
        boton.click();
        history.replaceState(history.state, '', location.pathname + location.search);
    }
}

window.addEventListener('load', abrirFormularioGestion);
window.addEventListener('hashchange', abrirFormularioGestion);

// Sincronización en vivo sin F5 y con preservación de scroll para submódulos administrativos
(function iniciarSyncAdminGenerico() {
    if (typeof window === 'undefined' || typeof document === 'undefined') return;

    let ultimaVersionAdmin = null;
    let sincronizando = false;
    let timer = null;

    function tieneSyncPropio() {
        return Boolean(
            document.querySelector('script[src*="panel_principal.js"], script[src*="dashboard.js"]')
        );
    }

    function usuarioEditandoOConDialogo() {
        if (document.querySelector('.modal.show, .swal2-container')) return true;
        const activo = document.activeElement;
        if (activo && activo.closest('main') && /^(INPUT|TEXTAREA|SELECT)$/i.test(activo.tagName)) {
            return true;
        }
        return false;
    }

    async function ejecutarSync(forzar = false) {
        if (tieneSyncPropio()) return;
        if (document.visibilityState && document.visibilityState !== 'visible') return;
        if (sincronizando) return;
        sincronizando = true;
        try {
            const fetcher = window.SafariSync?.fetch || window.fetch.bind(window);
            const deltaResp = await fetcher('/api/sincronizacion/estado/?zona=ADMIN', {
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            });
            if (!deltaResp.ok) return;
            const delta = await deltaResp.json();
            if (!delta || !delta.ok) return;

            if (ultimaVersionAdmin === null && !forzar) {
                ultimaVersionAdmin = delta.version;
                return;
            }
            if (!forzar && ultimaVersionAdmin === delta.version) {
                return;
            }
            if (usuarioEditandoOConDialogo()) {
                return;
            }

            const htmlResp = await fetcher(window.location.href, {
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            });
            if (!htmlResp.ok) return;
            const html = await htmlResp.text();
            const doc = new DOMParser().parseFromString(html, 'text/html');
            const nuevoMain = doc.querySelector('main');
            const actualMain = document.querySelector('main');
            if (!nuevoMain || !actualMain) return;
            if (usuarioEditandoOConDialogo()) return;

            if (nuevoMain.innerHTML !== actualMain.innerHTML) {
                const scrollPos = window.scrollY;
                actualMain.innerHTML = nuevoMain.innerHTML;
                if (typeof window.SafariFiltroEnVivo?.reaplicar === 'function') {
                    window.SafariFiltroEnVivo.reaplicar();
                }
                window.scrollTo(0, scrollPos);
            }
            ultimaVersionAdmin = delta.version;
        } catch (err) {
            // Silencioso ante microcortes de red
        } finally {
            sincronizando = false;
            clearTimeout(timer);
            timer = setTimeout(() => ejecutarSync(false), 5000);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (tieneSyncPropio()) return;
        timer = setTimeout(() => ejecutarSync(false), 5000);
    });

    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible' && !tieneSyncPropio()) {
            ejecutarSync(false);
        }
    });

    window.addEventListener('online', () => {
        if (!tieneSyncPropio()) ejecutarSync(false);
    });

    window.SafariSyncBus?.subscribe((ev) => {
        if (!tieneSyncPropio() && ev && ev.type) {
            ejecutarSync(false);
        }
    });
})();
