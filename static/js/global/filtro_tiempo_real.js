/**
 * Parque Safari - Filtro y Búsqueda en Tiempo Real (Reactividad por Cada Tecleo)
 * Permite filtrar tablas, tarjetas y listas instantáneamente con cada tecla pulsada ('input' event).
 * Sin necesidad de presionar Enter ni recargar la página ("apreta Z y se actualiza al tiro").
 */
(function () {
    // Normalizar texto: minúsculas y eliminación de tildes/diacríticos
    function normalizar(texto) {
        if (!texto) return '';
        return String(texto)
            .toLowerCase()
            .normalize("NFD")
            .replace(/[\u0300-\u036f]/g, "")
            .trim();
    }

    /**
     * Inicializa un buscador en tiempo real
     * @param {Object} config
     *   - inputId: ID del input de texto
     *   - itemSelector: Selector CSS de cada fila o tarjeta a filtrar
     *   - textSelector: Selector opcional de texto interno (o todo el item si no se pasa)
     *   - counterId: ID opcional del badge o texto de conteo de resultados
     *   - emptyId: ID opcional del contenedor de mensaje "sin resultados"
     *   - secondaryFilters: Array de { selectId: string, dataAttr: string } para filtros adicionales (locales, roles, etc.)
     */
    function configurarFiltroEnVivo(config) {
        const input = document.getElementById(config.inputId);
        if (!input || input.dataset.filtroEnVivoInit === '1') return;
        input.dataset.filtroEnVivoInit = '1';

        const items = document.querySelectorAll(config.itemSelector);
        const counter = config.counterId ? document.getElementById(config.counterId) : null;
        const emptyMsg = config.emptyId ? document.getElementById(config.emptyId) : null;

        // Función de filtrado reactivo
        function ejecutarFiltro() {
            const query = normalizar(input.value);
            let coincidencias = 0;

            // Valores de filtros secundarios si existen
            const filtrosExtra = (config.secondaryFilters || []).map(f => {
                const el = document.getElementById(f.selectId);
                return {
                    valor: el ? normalizar(el.value) : '',
                    dataAttr: f.dataAttr
                };
            }).filter(f => f.valor && f.valor !== 'todos' && f.valor !== '');

            items.forEach(function (item) {
                // Comprobación de texto
                let coincideTexto = true;
                if (query) {
                    const textoItem = config.textSelector
                        ? normalizar(Array.from(item.querySelectorAll(config.textSelector)).map(el => el.textContent).join(' '))
                        : normalizar(item.textContent);
                    coincideTexto = textoItem.includes(query);
                }

                // Comprobación de filtros secundarios (por ejemplo local o rol)
                let coincideFiltrosExtra = true;
                filtrosExtra.forEach(f => {
                    const itemVal = normalizar(item.getAttribute(`data-${f.dataAttr}`) || item.dataset[f.dataAttr] || '');
                    if (!itemVal) return;
                    if (f.dataAttr === 'local') {
                        const tokens = itemVal.split('|').map(t => t.trim()).filter(Boolean);
                        if (!(tokens.includes(f.valor) || itemVal.includes(f.valor))) {
                            coincideFiltrosExtra = false;
                        }
                    } else if (itemVal !== f.valor) {
                        coincideFiltrosExtra = false;
                    }
                });

                if (coincideTexto && coincideFiltrosExtra) {
                    item.style.display = '';
                    item.classList.remove('d-none');
                    coincidencias++;
                } else {
                    item.style.display = 'none';
                    item.classList.add('d-none');
                }
            });

            // Actualizar contador si existe
            if (counter) {
                counter.textContent = coincidencias;
            }

            // Mostrar u ocultar mensaje de "sin resultados"
            if (emptyMsg) {
                if (coincidencias === 0 && items.length > 0) {
                    emptyMsg.classList.remove('d-none');
                    emptyMsg.style.display = 'block';
                } else {
                    emptyMsg.classList.add('d-none');
                    emptyMsg.style.display = 'none';
                }
            }
        }

        // Reactividad instantánea con cada tecleo; evita recargar al pulsar Enter sin bloquear el botón "Filtrar"
        let filtroDebounceTimer = null;
        const programarFiltro = function () {
            clearTimeout(filtroDebounceTimer);
            filtroDebounceTimer = setTimeout(ejecutarFiltro, 60);
        };
        input.addEventListener('input', programarFiltro);
        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                const formPadre = input.closest('form');
                if (formPadre && !formPadre.classList.contains('form-servidor')) {
                    e.preventDefault();
                    ejecutarFiltro();
                }
            }
        });

        // Vincular filtros secundarios para que también actualicen al cambiar
        (config.secondaryFilters || []).forEach(f => {
            const el = document.getElementById(f.selectId);
            if (el) {
                el.addEventListener('change', ejecutarFiltro);
            }
        });

        // Botón de limpiar búsqueda si existe
        const btnLimpiar = document.querySelector(`[data-limpiar-filtro="${config.inputId}"]`);
        if (btnLimpiar) {
            btnLimpiar.addEventListener('click', function () {
                input.value = '';
                ejecutarFiltro();
                input.focus();
            });
        }
    }

    // Exponer globalmente para inicializar en cualquier módulo
    window.SafariFiltroEnVivo = {
        configurar: configurarFiltroEnVivo,
        normalizar: normalizar
    };

    // Auto-inicialización para campos comunes al cargar el DOM (sin colisionar con trabajadores.js ni gestion.js)
    document.addEventListener('DOMContentLoaded', function () {
        // 1. Buscador de Productos (vista productos; en gestion.html lo configura gestion.js)
        if (document.getElementById('buscarProductoEnVivo') && !document.getElementById('tbodyProductosGestion')) {
            configurarFiltroEnVivo({
                inputId: 'buscarProductoEnVivo',
                itemSelector: '.producto-fila',
                counterId: 'contadorProductosEnVivo',
                emptyId: 'sinProductosMensaje',
                secondaryFilters: [
                    { selectId: 'filtroCategoriaProd', dataAttr: 'categoria' },
                    { selectId: 'filtroLocalProd', dataAttr: 'local' }
                ]
            });
        }

        // 2. Buscador de Mesas (vista mesas; en gestion.html lo configura gestion.js)
        if (document.getElementById('buscarMesaEnVivo') && !document.getElementById('contenedorMesasGestion')) {
            configurarFiltroEnVivo({
                inputId: 'buscarMesaEnVivo',
                itemSelector: '.mesa-item',
                counterId: 'contadorMesasEnVivo',
                emptyId: 'sinMesasMensaje',
                secondaryFilters: [
                    { selectId: 'filtroLocalMesa', dataAttr: 'local' },
                    { selectId: 'filtroEstadoMesa', dataAttr: 'estado' }
                ]
            });
        }

        // 3. Buscador de Menús (vista menus; en gestion.html lo configura gestion.js)
        if (document.getElementById('buscarMenuEnVivo') && !document.getElementById('gestionTabs')) {
            configurarFiltroEnVivo({
                inputId: 'buscarMenuEnVivo',
                itemSelector: '.menu-card-item',
                counterId: 'contadorMenusEnVivo',
                emptyId: 'sinMenusMensaje',
                secondaryFilters: [
                    { selectId: 'filtroLocalMenu', dataAttr: 'local' }
                ]
            });
        }

        // 4. Buscador de Historial de Acciones (usa .timeline-row y #filtroTipoEvento)
        if (document.getElementById('buscarHistorialEnVivo')) {
            configurarFiltroEnVivo({
                inputId: 'buscarHistorialEnVivo',
                itemSelector: '.timeline-row',
                counterId: 'contadorHistorialEnVivo',
                emptyId: 'sinHistorialMensaje'
            });
        }
    });
})();
