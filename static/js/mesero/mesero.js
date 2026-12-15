const meseroConfig = (() => {
    const el = document.getElementById('meseroConfigData');
    if (!el) return {};
    try { return JSON.parse(el.textContent || '{}'); } catch (e) { return {}; }
})();

function obtenerCsrfTokenMesero() {
    return document.getElementById('csrfTokenMeseroGlobal')?.value
        || document.querySelector('[name=csrfmiddlewaretoken]')?.value
        || '';
}

// ==========================================================================
// Aloy & Echo - Ergonomía Táctil y Auditiva Unificada para Salón
// ==========================================================================
const STORAGE_AUDIO_MESERO = 'safari_audio_v2_mesero';
const STORAGE_VISTA_PC_MESERO = 'safari_mesero_vista_pc';
const STORAGE_TAB_MOVIL_MESERO = 'safari_mesero_mobile_tab';

function reproducirChimeMesero(tipo = 'exito') {
    if (window.SafariAudioAlerts) {
        const perfil = tipo === 'alerta' ? 'alerta' : (tipo === 'pedido_listo' ? 'pedido_listo' : 'exito');
        return window.SafariAudioAlerts.play(perfil, STORAGE_AUDIO_MESERO);
    }
    return false;
}

function vibrarTactil(patron = [40, 60, 40]) {
    try {
        if ('vibrate' in navigator) {
            navigator.vibrate(patron);
        }
    } catch (e) {}
}

function inicializarModoSol() {
    const btn = document.getElementById('btnToggleModoSol');
    if (!btn) return;
    const guardado = localStorage.getItem('safari_mesero_modo_sol');
    const activoInicial = guardado === 'true';
    if (activoInicial) {
        document.body.classList.add('safari-modo-sol');
    }
    btn.setAttribute('aria-pressed', activoInicial ? 'true' : 'false');
    btn.addEventListener('click', () => {
        document.body.classList.toggle('safari-modo-sol');
        const activo = document.body.classList.contains('safari-modo-sol');
        btn.setAttribute('aria-pressed', activo ? 'true' : 'false');
        localStorage.setItem('safari_mesero_modo_sol', activo ? 'true' : 'false');
        vibrarTactil([30]);
    });
}

function actualizarBotonVistaMovil(esMovil) {
    const btn = document.getElementById('btnToggleVistaMovil');
    const icon = document.getElementById('iconoVistaMovil');
    const text = document.getElementById('textoVistaMovil');
    if (!btn) return;
    btn.setAttribute('aria-pressed', esMovil ? 'true' : 'false');
    if (text) text.innerText = esMovil ? 'Vista PC' : 'Vista Celular';
    if (icon) {
        icon.className = esMovil ? 'bi bi-laptop text-primary' : 'bi bi-phone-fill text-danger';
    }
}

function cambiarTabMovil(tab, guardar = true) {
    const valido = (tab === 'mesas' || tab === 'menu' || tab === 'comanda') ? tab : 'mesas';
    document.body.setAttribute('data-mobile-tab', valido);
    document.querySelectorAll('[data-mobile-tab-btn]').forEach((btn) => {
        const activo = btn.getAttribute('data-mobile-tab-btn') === valido;
        btn.classList.toggle('active', activo);
        btn.setAttribute('aria-pressed', activo ? 'true' : 'false');
    });
    if (guardar) {
        try {
            sessionStorage.setItem(STORAGE_TAB_MOVIL_MESERO, valido);
        } catch (e) {}
        const shell = document.getElementById('meseroAppShell');
        if (shell && typeof shell.scrollTo === 'function') {
            shell.scrollTo({ top: 0, behavior: 'smooth' });
        }
        if (typeof window.scrollTo === 'function') {
            window.scrollTo({ top: 0, behavior: 'smooth' });
        }
    }
}

function inicializarModoVistaMesero() {
    let vistaPc = false;
    try {
        vistaPc = localStorage.getItem(STORAGE_VISTA_PC_MESERO) === 'true';
    } catch (e) {}
    document.body.classList.toggle('safari-mesero-movil', !vistaPc);
    actualizarBotonVistaMovil(!vistaPc);

    let tabGuardado = 'mesas';
    try {
        const prev = sessionStorage.getItem(STORAGE_TAB_MOVIL_MESERO);
        if (prev === 'mesas' || prev === 'menu' || prev === 'comanda') {
            tabGuardado = prev;
        }
    } catch (e) {}
    cambiarTabMovil(tabGuardado, false);

    const btn = document.getElementById('btnToggleVistaMovil');
    if (btn) {
        btn.addEventListener('click', () => {
            const ahoraMovil = document.body.classList.toggle('safari-mesero-movil');
            actualizarBotonVistaMovil(ahoraMovil);
            try {
                localStorage.setItem(STORAGE_VISTA_PC_MESERO, ahoraMovil ? 'false' : 'true');
            } catch (e) {}
            vibrarTactil([25]);
        });
    }
}

function leerJsonScriptMesero(docRef, scriptId) {
    const root = docRef || document;
    const el = root.getElementById(scriptId);
    if (!el) return {};
    try {
        return JSON.parse(el.textContent || '{}');
    } catch (e) {
        return {};
    }
}

// Cuentas abiertas, estado de mesas y pedidos activos en el local (sincronizados en vivo cada 1 segundo)
let cuentasAbiertas = leerJsonScriptMesero(document, 'cuentasAbiertasData');
let mesasSalon = leerJsonScriptMesero(document, 'mesasSalonData');
let pedidosMesaActivos = leerJsonScriptMesero(document, 'pedidosMesaActivosData');

// Estado del Mesero inicializado con la primera mesa real del local
let mesaSeleccionada = meseroConfig.mesaInicial || { id: 1, identificador: 'Mesa 1', capacidad: 4, estado: 'HABILITADA', meseroId: null, meseroNombre: '', comensalesActuales: 0 };
let comensales = 1;
let carrito = {}; // id -> { id, nombre, precio, destino, cantidad, nota }
let notasProductos = {}; // id -> string
const carritosPorMesa = {}; // mesaId -> { carrito, notas, ventaId }
const enviosPorMesa = new Set();
let filtrarSoloCapacidadMesas = true;

function guardarBorradorMesaActual() {
    if (!mesaSeleccionada || !mesaSeleccionada.id) return;
    const key = String(mesaSeleccionada.id);
    if (Object.keys(carrito).length === 0 && Object.keys(notasProductos).length === 0) {
        delete carritosPorMesa[key];
    } else {
        // El sondeo puede renovar cuentasAbiertas mientras se prepara la ronda.
        const ventaId = carritosPorMesa[key]?.ventaId ?? cuentasAbiertas[key]?.venta_id ?? 0;
        carritosPorMesa[key] = { carrito, notas: notasProductos, ventaId };
    }
}

function sincronizarControlesProductoConCarrito() {
    document.querySelectorAll('.qty-display').forEach(el => {
        const pid = el.id.replace('qty_', '');
        el.innerText = carrito[pid]?.cantidad || 0;
    });
    document.querySelectorAll('.btn-nota-plato').forEach(btn => {
        const pid = btn.id.replace('btnNota_', '');
        const nota = String(notasProductos[pid] || (carrito[pid] ? carrito[pid].nota : '') || '');
        actualizarBotonNota(pid, nota);
    });
}

function mesaAjenaDeOtroMesero(mesaObj = mesaSeleccionada) {
    if (!mesaObj) return false;
    const mId = mesaObj.meseroId ? Number(mesaObj.meseroId) : null;
    const uId = meseroConfig.usuarioActualId ? Number(meseroConfig.usuarioActualId) : null;
    return Boolean(mId && uId && mId !== uId);
}

function aplicarFiltroCapacidadMesas() {
    const btn = document.getElementById('btnToggleFiltroCapacidad');
    const txt = document.getElementById('textoFiltroCapacidad');
    const aviso = document.getElementById('avisoFiltroCapacidadMesas');
    const avisoNum = document.getElementById('avisoCapacidadNum');
    const cols = document.querySelectorAll('.mesa-grid-col');
    if (comensales <= 1) {
        btn?.classList.add('d-none');
        aviso?.classList.add('d-none');
        cols.forEach(col => {
            col.classList.remove('d-none');
            col.querySelector('.mesa-card')?.classList.remove('mesa-capacidad-menor');
        });
        return;
    }
    btn?.classList.remove('d-none');
    btn?.setAttribute('aria-pressed', filtrarSoloCapacidadMesas ? 'true' : 'false');
    if (txt) {
        txt.innerText = filtrarSoloCapacidadMesas ? 'Ver todas' : `Solo ≥ ${comensales} pers.`;
    }
    let visibles = 0;
    cols.forEach(col => {
        const card = col.querySelector('.mesa-card[data-capacidad]');
        const cap = Number(card?.getAttribute('data-capacidad') || 0);
        const insuficiente = cap > 0 && cap < comensales;
        card?.classList.toggle('mesa-capacidad-menor', insuficiente);
        const seleccionada = Number(col.dataset.mesaCol) === Number(mesaSeleccionada?.id);
        if (filtrarSoloCapacidadMesas && insuficiente && !seleccionada) {
            col.classList.add('d-none');
        } else {
            col.classList.remove('d-none');
            if (!insuficiente) visibles++;
        }
    });
    if (aviso) {
        aviso.classList.toggle('d-none', !(filtrarSoloCapacidadMesas && visibles === 0));
    }
    if (avisoNum) {
        avisoNum.innerText = comensales >= 6 ? '6+' : String(comensales);
    }
}

// Seleccionar Mesa en el Mapa
function seleccionarMesa(id, identificador, capacidad, estado, meseroId = null, meseroNombre = '', comensalesActuales = 0) {
    const cambioDeMesa = !mesaSeleccionada || Number(mesaSeleccionada.id) !== Number(id);
    if (cambioDeMesa && mesaSeleccionada && mesaSeleccionada.id) {
        guardarBorradorMesaActual();
    }

    const card = document.getElementById(`cardMesa_${id}`);
    const meseroIdReal = meseroId !== null && meseroId !== ''
        ? Number(meseroId)
        : (card?.getAttribute('data-mesero-id') ? Number(card.getAttribute('data-mesero-id')) : null);
    const meseroNomReal = meseroNombre || card?.getAttribute('data-mesero-nombre') || '';
    const comActReal = comensalesActuales || Number(card?.getAttribute('data-comensales-actuales') || 0);

    mesaSeleccionada = {
        id,
        identificador,
        capacidad,
        estado,
        meseroId: meseroIdReal,
        meseroNombre: meseroNomReal,
        comensalesActuales: comActReal,
    };

    if (cambioDeMesa) {
        const borrador = carritosPorMesa[String(id)];
        carrito = borrador ? borrador.carrito : {};
        notasProductos = borrador ? borrador.notas : {};
        sincronizarControlesProductoConCarrito();
    }

    // Marcar visualmente la tarjeta seleccionada
    document.querySelectorAll('.mesa-card').forEach(c => c.classList.remove('mesa-seleccionada'));
    if (card) card.classList.add('mesa-seleccionada');

    // Actualizar textos en la interfaz
    document.getElementById('mesaActivaBadge').innerHTML = `<i class="bi bi-geo-alt-fill me-1"></i> ${escapeHtml(identificador)}`;
    const estadoSpan = document.getElementById('mesaActivaEstado');
    if (estado === 'HABILITADA') {
        estadoSpan.innerText = 'Libre / Habilitada';
        estadoSpan.className = 'text-success';
    } else if (estado === 'OCUPADA') {
        estadoSpan.innerText = 'Ocupada por Comensales';
        estadoSpan.className = 'text-danger';
    } else if (estado === 'INACTIVA') {
        estadoSpan.innerText = 'Inactiva';
        estadoSpan.className = 'text-secondary';
    } else {
        estadoSpan.innerText = 'Reservada';
        estadoSpan.className = 'text-warning-emphasis';
    }

    const comandaMesaEl = document.getElementById('comandaMesaNombre');
    if (comandaMesaEl) comandaMesaEl.innerText = identificador;

    const btnIrMenuNom = document.getElementById('btnIrMenuMesaNombre');
    if (btnIrMenuNom) btnIrMenuNom.innerText = identificador;
    const stripBadge = document.getElementById('mesaMenuStripBadge');
    if (stripBadge) stripBadge.innerText = identificador;
    const stripEstado = document.getElementById('mesaMenuStripEstado');
    if (stripEstado) {
        stripEstado.innerText = estado === 'OCUPADA' ? 'Ocupada' : (estado === 'HABILITADA' ? 'Libre' : (estado === 'INACTIVA' ? 'Inactiva' : 'Reservada'));
    }

    // Actualizar vista de cuenta abierta, botones rápidos y comandas activas para esta mesa
    actualizarEstadoCuentaMesa(id);
    aplicarFiltroCapacidadMesas();
    renderizarComanda();
    refrescarBadgesMesasSalon();
}

function puedeAtenderSalonMesero() {
    return meseroConfig.puedeAtenderSalon !== false;
}

function alertarBloqueoCajaMesero() {
    const msg = meseroConfig.motivoBloqueoAtencion || 'No hay una caja abierta en este local. Solicita al cajero abrir caja antes de atender mesas o emitir comandas.';
    if (typeof swalToast !== 'undefined') {
        swalToast.fire({ icon: 'warning', title: msg });
    }
    const alertaBox = document.getElementById('alertaCajaMeseroBox');
    if (alertaBox) {
        alertaBox.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
}

let tomandoRelevo = false;
async function tomarRelevoMesa() {
    if (!mesaSeleccionada?.id || tomandoRelevo) return;
    if (!puedeAtenderSalonMesero()) return alertarBloqueoCajaMesero();
    tomandoRelevo = true;
    const boton = document.getElementById('btnTomarRelevoMesa');
    if (boton) boton.disabled = true;
    try {
        const formData = new FormData();
        formData.append('csrfmiddlewaretoken', obtenerCsrfTokenMesero());
        formData.append('accion', 'tomar_relevo_mesa');
        formData.append('mesa_id', mesaSeleccionada.id);
        formData.append('comensales', comensales);
        if (mesaSeleccionada.estado === 'RESERVADA') {
            if (typeof Swal !== 'undefined') {
                const resRes = await Swal.fire({
                    icon: 'question',
                    title: 'Mesa reservada',
                    text: `${mesaSeleccionada.identificador} figura como RESERVADA. ¿Confirmas sentar a los comensales de la reserva?`,
                    showCancelButton: true,
                    confirmButtonText: 'Sí, ocupar reserva',
                    cancelButtonText: 'Cancelar',
                });
                if (!resRes.isConfirmed) return;
                formData.append('confirmar_reserva', '1');
            }
        }
        const fetcher = (typeof window !== 'undefined' && window.SafariSync?.fetch) ? window.SafariSync.fetch : fetch;
        const resp = await fetcher(window.location.href, {
            method: 'POST',
            body: formData,
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' },
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.status === 401 || data.sesion_expirada || resp.redirected) {
            window.SafariSync?.handleSessionExpired?.('relevo_401');
            return;
        }
        if (resp.ok && data.ok) {
            await autoSincronizarMesasMesero(true);
            if (typeof swalToast !== 'undefined') {
                swalToast.fire({ icon: 'success', title: data.mensaje || 'Relevo confirmado.' });
            }
        } else if (typeof swalToast !== 'undefined') {
            swalToast.fire({ icon: 'warning', title: data.error || 'No se pudo tomar el relevo.' });
        }
    } catch (e) {
        if (typeof swalToast !== 'undefined') {
            swalToast.fire({ icon: 'error', title: 'Error de red al tomar relevo de mesa.' });
        }
    } finally {
        tomandoRelevo = false;
        if (boton) boton.disabled = false;
    }
}

async function ejecutarAccionMesaRapida(accion) {
    if (!mesaSeleccionada || !mesaSeleccionada.id) return;
    if (accion === 'ocupar_mesa' && !puedeAtenderSalonMesero()) {
        alertarBloqueoCajaMesero();
        return;
    }

    let confirmarReserva = false;
    let confirmarCapacidad = false;
    let confirmarOtroMesero = false;

    if (accion === 'ocupar_mesa' && typeof Swal !== 'undefined') {
        if (mesaSeleccionada.estado === 'RESERVADA') {
            const resRes = await Swal.fire({
                icon: 'question',
                title: 'Mesa reservada',
                text: `${mesaSeleccionada.identificador} está RESERVADA. ¿Confirmas sentar al cliente de la reserva?`,
                showCancelButton: true,
                confirmButtonText: 'Sí, sentar reserva',
                cancelButtonText: 'Cancelar',
            });
            if (!resRes.isConfirmed) return;
            confirmarReserva = true;
        }
        if (mesaSeleccionada.capacidad && comensales > mesaSeleccionada.capacidad) {
            const resCap = await Swal.fire({
                icon: 'warning',
                title: 'Capacidad menor',
                text: `${mesaSeleccionada.identificador} tiene capacidad para ${mesaSeleccionada.capacidad} personas y seleccionaste ${comensales}. ¿Ocupar igual?`,
                showCancelButton: true,
                confirmButtonText: 'Ocupar igual',
                cancelButtonText: 'Elegir otra mesa',
            });
            if (!resCap.isConfirmed) return;
            confirmarCapacidad = true;
        }
    }

    if (accion === 'liberar_mesa' && mesaAjenaDeOtroMesero() && typeof Swal !== 'undefined') {
        const resOtro = await Swal.fire({
            icon: 'warning',
            title: `Atendida por ${mesaSeleccionada.meseroNombre}`,
            text: `¿Confirmas liberar ${mesaSeleccionada.identificador} asignada a ${mesaSeleccionada.meseroNombre}?`,
            showCancelButton: true,
            confirmButtonText: 'Sí, liberar',
            cancelButtonText: 'Cancelar',
        });
        if (!resOtro.isConfirmed) return;
        confirmarOtroMesero = true;
    }

    const form = document.createElement('form');
    form.method = 'POST';
    form.action = window.location.href;

    const campos = {
        csrfmiddlewaretoken: obtenerCsrfTokenMesero(),
        accion,
        mesa_id: mesaSeleccionada.id,
        comensales,
    };
    if (confirmarReserva) campos.confirmar_reserva = '1';
    if (confirmarCapacidad) campos.confirmar_capacidad = '1';
    if (confirmarOtroMesero) campos.confirmar_otro_mesero = '1';

    Object.entries(campos).forEach(([name, value]) => {
        const inp = document.createElement('input');
        inp.type = 'hidden';
        inp.name = name;
        inp.value = value;
        form.appendChild(inp);
    });

    try {
        sessionStorage.setItem(STORAGE_TAB_MOVIL_MESERO, 'mesas');
    } catch (e) {}

    document.body.appendChild(form);
    form.submit();
}

async function marcarPedidoServidoMesero(pedidoId, estacion) {
    try {
        const formData = new FormData();
        formData.append('pedido_id', pedidoId);
        formData.append('nuevo_estado', 'ENTREGADO');
        if (estacion && estacion !== 'GENERAL') formData.append('estacion', estacion);
        formData.append('csrfmiddlewaretoken', obtenerCsrfTokenMesero());

        const fetcher = (typeof window !== 'undefined' && window.SafariSync?.fetch) ? window.SafariSync.fetch : fetch;
        const resp = await fetcher((meseroConfig.urlCambiarEstadoPedido || '/cocina/cambiar-estado/'), {
            method: 'POST',
            body: formData,
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
        });
        const ct = resp.headers.get('content-type') || '';
        const data = ct.includes('application/json') ? await resp.json() : {};
        if (resp.status === 401 || data.sesion_expirada) {
            if (typeof swalToast !== 'undefined') {
                swalToast.fire({ icon: 'warning', title: 'Tu sesión expiró. Recarga e inicia sesión para actualizar la entrega.' });
            }
            return;
        }
        if (resp.ok && (data.ok || data.status === 'ok')) {
            if (window.SafariSyncBus) {
                window.SafariSyncBus.publish({
                    type: 'pedido_estado',
                    pedido_id: pedidoId,
                    nuevo_estado: data.estado_global,
                    estacion: data.estacion,
                });
            }
            await autoSincronizarMesasMesero(true);
            if (typeof swalToast !== 'undefined') {
                const entrega = data.estado_global === 'ENTREGADO' ? 'servida en mesa' : `entrega parcial de ${data.estacion}`;
                swalToast.fire({ icon: 'success', title: `Comanda #COM-${String(pedidoId).padStart(4, '0')} · ${entrega}.` });
            }
        } else if (typeof swalToast !== 'undefined') {
            swalToast.fire({ icon: 'error', title: data.mensaje || data.error || 'No se pudo marcar la comanda como entregada.' });
        }
    } catch (e) {
        console.error(e);
        if (typeof swalToast !== 'undefined') {
            swalToast.fire({ icon: 'error', title: 'Error de red al marcar pedido como servido.' });
        }
    }
}

// Seleccionar Comensales
function setComensales(num, btn) {
    comensales = num;
    document.querySelectorAll('.btn-comensal').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    const txtPersonas = num >= 6 ? '6+ Personas' : `${num} ${num === 1 ? 'Persona' : 'Personas'}`;
    document.getElementById('comandaComensales').innerText = txtPersonas;
    if (num > 1) {
        filtrarSoloCapacidadMesas = true;
    }
    aplicarFiltroCapacidadMesas();
}

// Helper para sanitizar texto
function escapeHtml(text) {
    if (typeof window !== 'undefined' && window.SafariUtils && typeof window.SafariUtils.escapeHtml === 'function') {
        return window.SafariUtils.escapeHtml(text);
    }
    const div = document.createElement('div');
    div.textContent = text || '';
    return div.innerHTML;
}

// Modificar Cantidad (+ / -)
function modificarCantidad(id, nombre, precio, destino, delta) {
    if (enviosPorMesa.has(String(mesaSeleccionada.id))) return;
    if (!carrito[id]) {
        carrito[id] = { id, nombre, precio, destino, cantidad: 0, nota: notasProductos[id] || '' };
    }

    carrito[id].cantidad += delta;
    if (delta > 0) {
        vibrarTactil([20]);
    }
    if (carrito[id].cantidad <= 0) {
        delete carrito[id];
    }
    const contador = document.getElementById(`qty_${id}`);
    if (contador) contador.innerText = carrito[id]?.cantidad || 0;

    guardarBorradorMesaActual();
    renderizarComanda();
    refrescarBadgesMesasSalon();
}

// Renderizar Lista de Comanda
function renderizarComanda() {
    const container = document.getElementById('listaComandaItems');
    const items = Object.values(carrito);
    const btnDespachar = document.getElementById('btnDespacharComanda');

    let total = 0;
    let totalItems = 0;
    let countCocina = 0;
    let countBarra = 0;
    let countSalon = 0;

    const boxVerTickets = document.getElementById('boxVerTicketsPreview');
    if (items.length === 0) {
        container.innerHTML = `
            <div class="text-center py-4 text-muted" id="comandaVaciaMsg">
                <i class="bi bi-bag-plus display-5 d-block mb-2 text-warning-emphasis" aria-hidden="true"></i>
                Selecciona alimentos o bebidas con los botones <strong>(+)</strong> para armar la comanda de la mesa.
            </div>`;
        btnDespachar.disabled = true;
        if (boxVerTickets) boxVerTickets.style.display = 'none';
    } else {
        let html = '';
        items.forEach(item => {
            const subtotal = item.precio * item.cantidad;
            total += subtotal;
            totalItems += item.cantidad;

            if (item.destino === 'COCINA') countCocina += item.cantidad;
            else if (item.destino === 'BARRA') countBarra += item.cantidad;
            else countSalon += item.cantidad;

            html += `
                <div class="d-flex justify-content-between align-items-center p-2 mb-2 rounded-3 border bg-white shadow-sm">
                    <div style="max-width: 68%; min-width: 0;">
                        <div class="fw-bold small text-dark">${item.cantidad}x ${escapeHtml(item.nombre)}</div>
                        ${item.nota ? `
                            <div class="comanda-item-nota">
                                <strong class="text-danger">* NOTA:</strong> ${escapeHtml(item.nota)}
                            </div>
                        ` : ''}
                        <small class="text-muted">$${item.precio.toLocaleString('es-CL')} c/u</small>
                    </div>
                    <div class="text-end">
                        <span class="fw-bold text-danger d-block">$${subtotal.toLocaleString('es-CL')}</span>
                        <button type="button" class="btn btn-sm btn-link text-danger p-0 ms-2 text-decoration-none" data-cart-remove-id="${item.id}" data-cart-remove-nombre="${escapeHtml(item.nombre)}" data-cart-remove-precio="${item.precio}" data-cart-remove-destino="${escapeHtml(item.destino)}" data-cart-remove-delta="-${item.cantidad}" title="Eliminar ítem" aria-label="Eliminar ${escapeHtml(item.nombre)} de la comanda">
                            <i class="bi bi-x-circle fs-5" aria-hidden="true"></i>
                        </button>
                    </div>
                </div>`;
        });
        container.innerHTML = html;
        const puedeAtender = puedeAtenderSalonMesero();
        btnDespachar.disabled = !puedeAtender || enviosPorMesa.has(String(mesaSeleccionada.id));
        if (boxVerTickets) boxVerTickets.style.display = 'block';

        const tieneCocina = items.some(it => it.destino === 'COCINA');
        const tieneBarra = items.some(it => it.destino === 'BARRA');
        let destinoLabel = 'Cocina y Barra';
        if (tieneCocina && !tieneBarra) destinoLabel = 'Cocina';
        else if (!tieneCocina && tieneBarra) destinoLabel = 'Barra';

        const esCuentaAbierta = !!(cuentasAbiertas[mesaSeleccionada.id] || cuentasAbiertas[String(mesaSeleccionada.id)]);
        if (!puedeAtender) {
            btnDespachar.innerHTML = '<i class="bi bi-lock-fill me-2 fs-4" aria-hidden="true"></i> Requiere Caja Abierta';
        } else if (esCuentaAbierta) {
            btnDespachar.innerHTML = `<i class="bi bi-send-check-fill me-2 fs-4" aria-hidden="true"></i> Enviar Ronda a ${destinoLabel}`;
        } else {
            btnDespachar.innerHTML = `<i class="bi bi-send-check-fill me-2 fs-4" aria-hidden="true"></i> Enviar a ${destinoLabel}`;
        }
    }

    // Actualizar contadores por zona de impresión
    document.getElementById('contadorCocina').innerText = `${countCocina} ítems`;
    document.getElementById('contadorBarra').innerText = `${countBarra} ítems`;
    document.getElementById('contadorSalon').innerText = `${countSalon} ítems`;

    // Actualizar Total Desktop
    document.getElementById('totalComandaTexto').innerText = `$${total.toLocaleString('es-CL')}`;

    // Actualizar Barra Flotante de Celular
    const mobileMesa = document.getElementById('mobileComandaMesa');
    const mobileTotal = document.getElementById('mobileComandaTotal');
    if (mobileMesa && mobileTotal) {
        mobileMesa.innerText = `${mesaSeleccionada.identificador} • ${totalItems} ${totalItems === 1 ? 'ítem' : 'ítems'}`;
        mobileTotal.innerText = `$${total.toLocaleString('es-CL')}`;
    }
    const mobileTabComandaBadge = document.getElementById('mobileTabComandaBadge');
    if (mobileTabComandaBadge) {
        mobileTabComandaBadge.innerText = String(totalItems);
    }
}

// Desplazamiento fluido hacia la comanda en móvil
function scrollHaciaComanda() {
    if (document.body?.classList?.contains('safari-mesero-movil')) {
        cambiarTabMovil('comanda');
        return;
    }
    if (typeof window !== 'undefined' && typeof window.SafariUtils?.scrollHaciaComanda === 'function') {
        return window.SafariUtils.scrollHaciaComanda('#panelComanda');
    }
    const panel = document.getElementById('panelComanda');
    if (panel) {
        panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
}

// Vaciar Comanda
function vaciarComanda() {
    if (enviosPorMesa.has(String(mesaSeleccionada.id))) return;
    carrito = {};
    notasProductos = {};
    guardarBorradorMesaActual();
    document.querySelectorAll('.qty-display').forEach(d => d.innerText = '0');
    document.querySelectorAll('.btn-nota-plato').forEach(b => {
        b.classList.remove('tiene-nota');
        const span = b.querySelector('span');
        if (span) span.innerText = 'Nota';
    });
    renderizarComanda();
    refrescarBadgesMesasSalon();
}

// Modal de Notas Libres
const MAX_NOTA_COMIDA_CHARS = 100;

function actualizarContadorNotaMesero() {
    const input = document.getElementById('notaTextoInput');
    const contador = document.getElementById('notaMeseroContadorAyuda');
    if (!input || !contador) return;
    if (input.value.length > MAX_NOTA_COMIDA_CHARS) {
        input.value = input.value.slice(0, MAX_NOTA_COMIDA_CHARS);
    }
    const largo = input.value.length;
    contador.textContent = `${largo} / ${MAX_NOTA_COMIDA_CHARS} caracteres`;
    contador.classList.toggle('text-danger', largo >= MAX_NOTA_COMIDA_CHARS);
    contador.classList.toggle('text-warning', largo >= 85 && largo < MAX_NOTA_COMIDA_CHARS);
    contador.classList.toggle('text-muted', largo < 85);
}

function abrirNotaModal(id, nombre) {
    document.getElementById('notaProductoId').value = id;
    document.getElementById('modalNotaTitulo').innerHTML = `<i class="bi bi-pencil-square text-lcd-amber me-2" aria-hidden="true"></i>Nota para: ${escapeHtml(nombre)}`;
    const notaActual = String(notasProductos[id] || (carrito[id] ? carrito[id].nota : '')).slice(0, MAX_NOTA_COMIDA_CHARS);
    document.getElementById('notaTextoInput').value = notaActual;
    actualizarContadorNotaMesero();

    const btnQuitar = document.getElementById('btnQuitarNota');
    if (btnQuitar) {
        btnQuitar.style.display = notaActual ? 'inline-block' : 'none';
    }

    const modalEl = document.getElementById('modalNota');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    modal.show();

    setTimeout(() => {
        const input = document.getElementById('notaTextoInput');
        if (input) {
            input.focus();
            input.select();
        }
    }, 350);
}

function quitarNota() {
    const id = document.getElementById('notaProductoId').value;
    document.getElementById('notaTextoInput').value = '';
    actualizarContadorNotaMesero();
    guardarNota();
}

function guardarNota() {
    if (enviosPorMesa.has(String(mesaSeleccionada.id))) return;
    const id = document.getElementById('notaProductoId').value;
    const nota = document.getElementById('notaTextoInput').value.trim().slice(0, MAX_NOTA_COMIDA_CHARS);
    notasProductos[id] = nota;

    if (carrito[id]) {
        carrito[id].nota = nota;
    } else if (nota) {
        // Si el producto no estaba en el pedido, agregarlo con cantidad 1 automáticamente
        const card = document.getElementById(`btnNota_${id}`)?.closest('.product-mesero-card');
        if (card) {
            const btnMas = card.querySelector('.qty-control-btn[data-qty-delta="1"], .qty-control-btn[onclick*=", 1)"]');
            if (btnMas) {
                btnMas.click();
                if (carrito[id]) carrito[id].nota = nota;
            }
        }
    }

    // Actualizar estilo visual del botón
    actualizarBotonNota(id, nota);
    guardarBorradorMesaActual();

    renderizarComanda();
    const modalEl = document.getElementById('modalNota');
    const modal = bootstrap.Modal.getInstance(modalEl);
    if (modal) modal.hide();
}

function actualizarBotonNota(id, nota) {
    const btn = document.getElementById(`btnNota_${id}`);
    const textSpan = document.getElementById(`btnNotaText_${id}`);
    if (btn && textSpan) {
        if (nota) {
            btn.classList.add('tiene-nota');
            const preview = nota.length > 14 ? nota.substring(0, 12) + '...' : nota;
            textSpan.innerHTML = `<i class="bi bi-check2 me-1"></i>${escapeHtml(preview)}`;
            btn.title = `Nota activa: ${nota}`;
        } else {
            btn.classList.remove('tiene-nota');
            textSpan.innerText = 'Nota';
            btn.title = 'Agregar nota libre para cocina o barra';
        }
    }
}

// Abrir Modal de Impresión Inteligente
function abrirModalTickets() {
    const items = Object.values(carrito);
    if (items.length === 0) {
        if (typeof swalToast !== 'undefined') {
            swalToast.fire({
                icon: 'warning',
                title: 'La comanda está vacía. Selecciona productos antes de ver los tickets.'
            });
        }
        return;
    }

    const itemsCocina = items.filter(i => i.destino === 'COCINA');
    const itemsBarra = items.filter(i => i.destino === 'BARRA');

    const ahora = new Date();
    const fechaStr = ahora.toLocaleDateString('es-CL', { day: '2-digit', month: '2-digit', year: 'numeric' });
    const horaStr = ahora.toLocaleTimeString('es-CL', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    const numeroComanda = Math.floor(1000 + Math.random() * 9000);

    const colCocina = document.getElementById('colTicketCocina');
    const colBarra = document.getElementById('colTicketBarra');
    const bannerMsg = document.getElementById('modalTicketsBannerMsg');

    // Poblar y Gestionar Visibilidad Ticket Cocina (Cero Desperdicio de Papel)
    let totalItemsCocina = 0;
    if (itemsCocina.length > 0) {
        if (colCocina) colCocina.style.display = 'flex';
        document.getElementById('tikCocinaCodigo').innerText = `#COC-${numeroComanda}`;
        document.getElementById('tikCocinaFecha').innerText = fechaStr;
        document.getElementById('tikCocinaHora').innerText = horaStr;
        document.getElementById('tikCocinaMesa').innerText = `${mesaSeleccionada.identificador.toUpperCase()} (${comensales} PERS.)`;

        let htmlC = '';
        itemsCocina.forEach(it => {
            totalItemsCocina += it.cantidad;
            htmlC += `
                <div class="thermal-ticket-item">
                    <span class="thermal-ticket-qty">${it.cantidad}</span>
                    <span class="thermal-ticket-name">${escapeHtml(it.nombre).toUpperCase()}</span>
                </div>
                ${it.nota ? `
                    <div class="thermal-ticket-note">
                        * NOTA: ${escapeHtml(it.nota).toUpperCase()}
                    </div>
                ` : ''}
            `;
        });
        document.getElementById('tikCocinaItems').innerHTML = htmlC;
    } else {
        if (colCocina) colCocina.style.display = 'none';
        document.getElementById('tikCocinaItems').innerHTML = '';
    }
    document.getElementById('tikCocinaTotalItems').innerText = totalItemsCocina;

    // Poblar y Gestionar Visibilidad Ticket Barra (Cero Desperdicio de Papel)
    let totalItemsBarra = 0;
    if (itemsBarra.length > 0) {
        if (colBarra) colBarra.style.display = 'flex';
        document.getElementById('tikBarraCodigo').innerText = `#BAR-${numeroComanda}`;
        document.getElementById('tikBarraFecha').innerText = fechaStr;
        document.getElementById('tikBarraHora').innerText = horaStr;
        document.getElementById('tikBarraMesa').innerText = `${mesaSeleccionada.identificador.toUpperCase()} (${comensales} PERS.)`;

        let htmlB = '';
        itemsBarra.forEach(it => {
            totalItemsBarra += it.cantidad;
            htmlB += `
                <div class="thermal-ticket-item">
                    <span class="thermal-ticket-qty">${it.cantidad}</span>
                    <span class="thermal-ticket-name">${escapeHtml(it.nombre).toUpperCase()}</span>
                </div>
                ${it.nota ? `
                    <div class="thermal-ticket-note">
                        * NOTA: ${escapeHtml(it.nota).toUpperCase()}
                    </div>
                ` : ''}
            `;
        });
        document.getElementById('tikBarraItems').innerHTML = htmlB;
    } else {
        if (colBarra) colBarra.style.display = 'none';
        document.getElementById('tikBarraItems').innerHTML = '';
    }
    document.getElementById('tikBarraTotalItems').innerText = totalItemsBarra;

    // Actualizar Mensaje Informativo en Encabezado del Modal
    if (bannerMsg) {
        if (itemsCocina.length > 0 && itemsBarra.length > 0) {
            bannerMsg.innerText = 'Se emitirán 2 tickets independientes (Cocina y Barra) según destino:';
        } else if (itemsCocina.length > 0) {
            bannerMsg.innerText = 'Comanda destinada únicamente a Cocina Caliente (sin desperdicio de papel en Barra).';
        } else {
            bannerMsg.innerText = 'Comanda destinada únicamente a Barra / Bebidas (sin desperdicio de papel en Cocina).';
        }
    }

    const modal = new bootstrap.Modal(document.getElementById('modalTickets'));
    modal.show();
}

// Despacho Directo e Instantáneo con Alerta Rápida para Hora Pico
async function enviarComandaDirecta() {
    const mesaId = String(mesaSeleccionada.id);
    if (enviosPorMesa.has(mesaId)) return;
    if (!puedeAtenderSalonMesero()) {
        alertarBloqueoCajaMesero();
        return;
    }
    const items = Object.values(carrito);
    if (items.length === 0) {
        if (typeof swalToast !== 'undefined') {
            swalToast.fire({
                icon: 'warning',
                title: 'La comanda está vacía. Selecciona productos antes de enviar.'
            });
        }
        return;
    }

    let modoAtencion = '';
    let confirmarReserva = '';
    let confirmarCapacidad = '';

    if (typeof Swal !== 'undefined') {
        if (mesaSeleccionada?.estado === 'RESERVADA') {
            const resRes = await Swal.fire({
                icon: 'question',
                title: 'Mesa reservada',
                text: `${mesaSeleccionada.identificador} figura como RESERVADA. ¿Confirmas sentar a los comensales de la reserva?`,
                showCancelButton: true,
                confirmButtonText: 'Sí, sentar y enviar',
                cancelButtonText: 'Cancelar',
            });
            if (!resRes.isConfirmed) return;
            confirmarReserva = '1';
        }

        if (
            mesaSeleccionada?.capacidad
            && comensales > mesaSeleccionada.capacidad
            && (mesaSeleccionada.estado === 'HABILITADA' || mesaSeleccionada.estado === 'RESERVADA')
        ) {
            const resCap = await Swal.fire({
                icon: 'warning',
                title: 'Capacidad menor',
                text: `${mesaSeleccionada.identificador} tiene capacidad para ${mesaSeleccionada.capacidad} personas y seleccionaste ${comensales}. ¿Enviar igual?`,
                showCancelButton: true,
                confirmButtonText: 'Enviar igual',
                cancelButtonText: 'Cambiar mesa',
            });
            if (!resCap.isConfirmed) return;
            confirmarCapacidad = '1';
        }

        if (mesaAjenaDeOtroMesero()) {
            const resOtro = await Swal.fire({
                icon: 'warning',
                title: `Mesa atendida por ${mesaSeleccionada.meseroNombre}`,
                text: `¿Deseas tomar el relevo de ${mesaSeleccionada.identificador} a tu nombre o solo agregar esta ronda colaborando?`,
                showCancelButton: true,
                showDenyButton: true,
                confirmButtonText: 'Tomar Relevo y Enviar',
                denyButtonText: 'Solo Agregar Ronda',
                cancelButtonText: 'Cancelar',
            });
            if (resOtro.isConfirmed) {
                modoAtencion = 'relevo';
            } else if (resOtro.isDenied) {
                modoAtencion = 'colaborar';
            } else {
                return;
            }
        }
    }

    // Ocultar modal de vista previa si estaba abierto
    const modalTicketsEl = document.getElementById('modalTickets');
    const modalTicketsInstance = bootstrap.Modal.getInstance(modalTicketsEl);
    if (modalTicketsInstance) {
        modalTicketsInstance.hide();
    }

    if (mesaId !== String(mesaSeleccionada.id) || enviosPorMesa.has(mesaId)) return;
    const ventaId = carritosPorMesa[mesaSeleccionada.id]?.ventaId;
    if (ventaId !== (cuentasAbiertas[mesaSeleccionada.id]?.venta_id ?? 0)) {
        const aviso = 'La cuenta cambió. No se envió la comanda. Revisa la mesa y vacía el borrador antes de crear otro.';
        if (typeof Swal !== 'undefined') Swal.fire({ icon: 'warning', text: aviso });
        else window.alert(aviso);
        return;
    }

    const btnDespachar = document.getElementById('btnDespacharComanda');
    if (btnDespachar) {
        btnDespachar.disabled = true;
        btnDespachar.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span> Enviando a preparar...';
    }

    // Disparar envío formal de comanda
    enviosPorMesa.add(mesaId);
    try {
        await ejecutarEnvioComandaForm({ ventaId, modoAtencion, confirmarReserva, confirmarCapacidad });
    } finally {
        enviosPorMesa.delete(mesaId);
        renderizarComanda();
    }
}

function confirmarYAtenderOtra() {
    enviarComandaDirecta();
}

// Cola Local Offline Resiliente de Comandas para Meseros (Pérdidas de Wi-Fi en Terreno)
const CLAVE_COLA_OFFLINE = 'safari_mesero_offline_queue';

function guardarComandaOffline(mesaId, mesaNombre, itemsArray, ventaId, opciones) {
    const cola = JSON.parse(localStorage.getItem(CLAVE_COLA_OFFLINE) || '[]');
    const comandaOffline = {
        id_temp: 'OFF-' + Date.now(),
        mesa_id: mesaId,
        venta_id: ventaId,
        opciones,
        mesa_nombre: mesaNombre,
        items: itemsArray,
        fecha_hora: new Date().toISOString()
    };
    cola.push(comandaOffline);
    localStorage.setItem(CLAVE_COLA_OFFLINE, JSON.stringify(cola));
    return comandaOffline;
}

let colaOfflineSyncEnCurso = false;

async function sincronizarColaOfflineMesero() {
    if (colaOfflineSyncEnCurso) return;
    let cola = [];
    try {
        cola = JSON.parse(localStorage.getItem(CLAVE_COLA_OFFLINE) || '[]');
    } catch (e) {
        cola = [];
    }
    if (!cola || cola.length === 0) return;

    colaOfflineSyncEnCurso = true;
    try {
        console.log(`[Safari Mesero] Sincronizando ${cola.length} comandas guardadas offline...`);
        const csrfToken = obtenerCsrfTokenMesero();
        const fallidas = [];
        const avisosImpresion = [];
        let sesionExpiradaDetectada = false;

        for (let idx = 0; idx < cola.length; idx++) {
            const comanda = cola[idx];
            if (comanda.revisar_cuenta || comanda.venta_id == null) {
                fallidas.push({ ...comanda, revisar_cuenta: true });
                continue;
            }
            try {
                const formData = new FormData();
                formData.append('csrfmiddlewaretoken', csrfToken);
                formData.append('accion', 'enviar_comanda');
                formData.append('mesa_id', comanda.mesa_id);
                formData.append('venta_id', comanda.venta_id);
                for (const [campo, valor] of Object.entries(comanda.opciones || {})) {
                    if (['comensales', 'modo_atencion', 'confirmar_reserva', 'confirmar_capacidad'].includes(campo)) {
                        formData.append(campo, valor);
                    }
                }
                formData.append('items_json', JSON.stringify(comanda.items));

                const resp = await fetch(window.location.href, {
                    method: 'POST',
                    body: formData,
                    headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
                });

                const ct = resp.headers.get('content-type') || '';
                if (resp.status === 401 || resp.redirected || (resp.status >= 300 && resp.status < 400)) {
                    sesionExpiradaDetectada = true;
                    fallidas.push(...cola.slice(idx));
                    break;
                }
                if (!ct.includes('application/json')) {
                    fallidas.push(comanda);
                    continue;
                }

                const data = await resp.json();
                if (data.sesion_expirada) {
                    sesionExpiradaDetectada = true;
                    fallidas.push(...cola.slice(idx));
                    break;
                }

                if (!resp.ok || (!data.ok && data.status !== 'ok')) {
                    if (data.cuenta_cambiada) comanda.revisar_cuenta = true;
                    fallidas.push(comanda);
                } else if (data.aviso_impresion) {
                    avisosImpresion.push(data.aviso_impresion);
                }
            } catch (err) {
                fallidas.push(comanda);
            }
        }

        if (fallidas.length === 0) {
            localStorage.removeItem(CLAVE_COLA_OFFLINE);
            if (!avisosImpresion.length && typeof swalToast !== 'undefined') {
                swalToast.fire({
                    icon: 'success',
                    title: `¡Conexión restaurada! Se sincronizaron ${cola.length} comanda(s) guardadas offline.`
                });
            }
            autoSincronizarMesasMesero(true);
        } else {
            localStorage.setItem(CLAVE_COLA_OFFLINE, JSON.stringify(fallidas));
            const revisar = fallidas.filter(c => c.revisar_cuenta);
            if (revisar.length && typeof swalToast !== 'undefined') {
                swalToast.fire({
                    icon: 'warning',
                    title: 'Comandas sin enviar. Verifica las cuentas de ' + revisar.map(c => c.mesa_nombre).join(', '),
                });
            }
            if (sesionExpiradaDetectada && typeof swalToast !== 'undefined') {
                swalToast.fire({
                    icon: 'warning',
                    title: `Sesión expirada: se resguardaron ${fallidas.length} comanda(s) offline pendientes. Inicia sesión para reintentar.`
                });
            }
        }
        if (avisosImpresion.length) {
            const text = avisosImpresion.join('\n');
            if (typeof Swal !== 'undefined') Swal.fire({ icon: 'warning', title: 'Comandas registradas con impresión pendiente', text });
            else window.alert(text);
        }
    } finally {
        colaOfflineSyncEnCurso = false;
    }
}

window.addEventListener('online', () => {
    sincronizarColaOfflineMesero();
});
document.addEventListener('DOMContentLoaded', () => {
    if (navigator.onLine) sincronizarColaOfflineMesero();
});

async function ejecutarEnvioComandaForm(opts) {
    const mesaId = String(mesaSeleccionada.id);
    const items = Object.values(carrito);
    const opciones = { comensales };
    if (opts.modoAtencion) opciones.modo_atencion = opts.modoAtencion;
    if (opts.confirmarReserva) opciones.confirmar_reserva = opts.confirmarReserva;
    if (opts.confirmarCapacidad) opciones.confirmar_capacidad = opts.confirmarCapacidad;

    const sinConexion = !navigator.onLine;
    let datos;
    try {
        if (sinConexion) {
            guardarComandaOffline(mesaId, mesaSeleccionada.identificador, items, opts.ventaId, opciones);
        } else {
            const form = new FormData();
            const campos = {
                csrfmiddlewaretoken: obtenerCsrfTokenMesero(), accion: 'enviar_comanda',
                mesa_id: mesaId, venta_id: opts.ventaId, items_json: JSON.stringify(items), ...opciones,
            };
            Object.entries(campos).forEach(([campo, valor]) => form.append(campo, valor));
            const respuesta = await window.SafariSync.fetch(window.location.href, {
                method: 'POST', body: form,
                headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' },
            });
            if (respuesta.status === 401 || respuesta.redirected) {
                window.SafariSync.handleSessionExpired('comanda_401');
                return;
            }
            datos = await respuesta.json();
            if (!respuesta.ok || !datos.ok) {
                if (typeof swalToast !== 'undefined') {
                    swalToast.fire({ icon: 'warning', title: datos.error || 'No se pudo registrar la comanda. Revisa el borrador.' });
                }
                return;
            }
        }
    } catch (error) {
        const aviso = sinConexion ? 'No se pudo guardar en la tableta. Conservamos el borrador.'
            : 'No se confirmó el envío. Verifica la cuenta antes de reintentar.';
        if (typeof swalToast !== 'undefined') {
            swalToast.fire({ icon: 'warning', title: aviso });
        }
        return;
    }

    // Mientras la petición está en curso el mesero puede atender otra mesa.
    delete carritosPorMesa[mesaId];
    if (mesaId === String(mesaSeleccionada.id)) {
        carrito = {};
        notasProductos = {};
        sincronizarControlesProductoConCarrito();
        cambiarTabMovil('mesas');
    }
    refrescarBadgesMesasSalon();
    if (sinConexion) {
        if (typeof swalToast !== 'undefined') {
            swalToast.fire({ icon: 'warning', title: 'Comanda guardada en la tableta. Se enviará al reconectar.' });
        }
        return;
    }
    window.SafariSyncBus?.publish({ type: 'pedido_estado', pedido_id: datos.pedido_id });
    if (typeof swalToast !== 'undefined') {
        swalToast.fire({ icon: datos.aviso_impresion ? 'warning' : 'success', title: datos.aviso_impresion || datos.mensaje });
    }
    reproducirChimeMesero('exito');
    vibrarTactil([50, 70, 50]);
    await autoSincronizarMesasMesero(true);
}

function filtrarCategoria(cat, btn) {
    document.querySelectorAll('.filter-cat-btn').forEach(b => {
        const activa = btn ? b === btn : b.dataset.filterCat === cat;
        b.classList.toggle('active', activa);
        b.setAttribute('aria-pressed', String(activa));
    });
    filtrarTextoPlatos();
}

function filtrarTextoPlatos() {
    const query = document.getElementById('buscadorPlatos').value.toLowerCase().trim();
    const categoria = document.querySelector('.filter-cat-btn.active')?.dataset.filterCat || 'todos';
    let visibles = 0;
    document.querySelectorAll('.item-plato').forEach(card => {
        const coincide = (categoria === 'todos' || card.dataset.cat === categoria)
            && (card.dataset.nombre || '').toLowerCase().includes(query);
        card.classList.toggle('d-none', !coincide);
        if (coincide) visibles++;
    });
    document.getElementById('sinResultadosPlatos')?.classList.toggle('d-none', visibles > 0);
}

function retirarAgotadosDeBorradores(disponibles) {
    guardarBorradorMesaActual();
    let cambio = false;
    for (const [mesaId, borrador] of Object.entries(carritosPorMesa)) {
        for (const id of new Set([...Object.keys(borrador.carrito), ...Object.keys(borrador.notas)])) {
            if (disponibles.has(id)) continue;
            delete borrador.carrito[id];
            delete borrador.notas[id];
            cambio = true;
        }
        if (!Object.keys(borrador.carrito).length && !Object.keys(borrador.notas).length) {
            delete carritosPorMesa[mesaId];
        }
    }
    return cambio;
}

function refrescarBadgesMesasSalon() {
    document.querySelectorAll('[id^="cuentaCardInfo_"]').forEach(cardInfo => {
        const mId = cardInfo.id.replace('cuentaCardInfo_', '');
        const cuenta = cuentasAbiertas[mId] || cuentasAbiertas[String(mId)];
        const pedidosActivos = pedidosMesaActivos[mId] || pedidosMesaActivos[String(mId)] || [];
        const totalEl = document.getElementById(`cuentaCardTotal_${mId}`);

        if (cuenta) {
            cardInfo.style.display = 'block';
            if (totalEl) totalEl.innerText = `$${Number(cuenta.total || 0).toLocaleString('es-CL')}`;
        } else if (pedidosActivos.length > 0) {
            cardInfo.style.display = 'block';
            const tieneListo = pedidosActivos.some(p => p.estaciones_listas?.length);
            if (totalEl) totalEl.innerText = tieneListo ? '¡Listo p/ Servir!' : `${pedidosActivos.length} comanda(s)`;
        } else {
            cardInfo.style.display = 'none';
        }

        const cartInfo = document.getElementById(`cartMesaInfo_${mId}`);
        const cartQtyEl = document.getElementById(`cartMesaQty_${mId}`);
        if (cartInfo && cartQtyEl) {
            const mapaCart = (mesaSeleccionada && String(mesaSeleccionada.id) === mId)
                ? carrito
                : (carritosPorMesa[mId]?.carrito || {});
            const qty = Object.values(mapaCart).reduce((acc, it) => acc + (Number(it.cantidad) || 0), 0);
            cartQtyEl.innerText = String(qty);
            cartInfo.classList.toggle('d-none', qty === 0);
        }
    });
    const badgeLibres = document.getElementById('mobileTabMesasBadge');
    if (badgeLibres) {
        badgeLibres.innerText = String(document.querySelectorAll('.mesa-card[data-estado="HABILITADA"]').length);
    }
}

// Funciones de Gestión de Cuenta Abierta, Botones Rápidos y Comandas Activas de Mesa
function actualizarEstadoCuentaMesa(mesaId) {
    const cuenta = cuentasAbiertas[mesaId] || cuentasAbiertas[String(mesaId)];
    const pedidosActivos = pedidosMesaActivos[mesaId] || pedidosMesaActivos[String(mesaId)] || [];
    const banner = document.getElementById('bannerCuentaAbierta');
    const bannerPedidos = document.getElementById('bannerPedidosActivosMesa');
    const lateralBox = document.getElementById('lateralCuentaAbiertaBox');
    const btnCerrarLateral = document.getElementById('btnCerrarCuentaLateral');
    const btnDespachar = document.getElementById('btnDespacharComanda');
    const labelTotalComanda = document.getElementById('labelTotalComanda');
    const btnOcupar = document.getElementById('btnOcuparMesaRapido');
    const btnLiberar = document.getElementById('btnLiberarMesaRapido');

    const puedeAtender = puedeAtenderSalonMesero();

    // Botones rápidos de ocupación / liberación sincronizados con Caja
    if (btnOcupar) {
        btnOcupar.style.display = (mesaSeleccionada && mesaSeleccionada.estado === 'HABILITADA') ? 'inline-block' : 'none';
        btnOcupar.classList.toggle('opacity-50', !puedeAtender);
        btnOcupar.setAttribute('aria-disabled', puedeAtender ? 'false' : 'true');
        if (puedeAtender) {
            btnOcupar.removeAttribute('aria-describedby');
        } else {
            btnOcupar.setAttribute('aria-describedby', 'alertaCajaMeseroBox');
        }
    }
    if (btnLiberar) {
        btnLiberar.style.display = (mesaSeleccionada && mesaSeleccionada.estado === 'OCUPADA' && !cuenta) ? 'inline-block' : 'none';
    }

    const respBadge = document.getElementById('mesaResponsableBadge');
    const respTexto = document.getElementById('mesaResponsableTexto');
    const btnRelevo = document.getElementById('btnTomarRelevoMesa');
    if (respBadge && respTexto) {
        if (mesaSeleccionada && mesaSeleccionada.estado === 'OCUPADA' && mesaSeleccionada.meseroId) {
            const esMia = meseroConfig.usuarioActualId && Number(mesaSeleccionada.meseroId) === Number(meseroConfig.usuarioActualId);
            respTexto.innerText = esMia ? 'Atendida por ti' : `Atiende ${mesaSeleccionada.meseroNombre || 'Colega'}`;
            respBadge.className = esMia
                ? 'badge bg-primary-subtle text-primary-emphasis border border-primary-subtle px-2 py-1 rounded-pill fw-bold'
                : 'badge bg-danger-subtle text-danger-emphasis border border-danger-subtle px-2 py-1 rounded-pill fw-bold';
            if (btnRelevo) btnRelevo.classList.toggle('d-none', esMia);
        } else {
            respBadge.classList.add('d-none');
            if (btnRelevo) btnRelevo.classList.add('d-none');
        }
    }

    if (cuenta) {
        if (banner) {
            banner.style.display = 'block';
            document.getElementById('cuentaRondasBadge').innerText = `Ronda #${cuenta.rondas}`;
            document.getElementById('cuentaHoraTexto').innerText = cuenta.hora_apertura;
            document.getElementById('cuentaTotalTexto').innerText = `$${cuenta.total.toLocaleString('es-CL')}`;
            const totalConsumos = cuenta.items.reduce((acc, it) => acc + it.cantidad, 0);
            document.getElementById('cuentaItemsResumen').innerText = `(${totalConsumos} ${totalConsumos === 1 ? 'consumo previo' : 'consumos previos'})`;
        }

        if (lateralBox) {
            lateralBox.style.display = 'block';
            document.getElementById('lateralRondasBadge').innerText = `${cuenta.rondas} ${cuenta.rondas === 1 ? 'Ronda' : 'Rondas'}`;
            document.getElementById('lateralTotalAcumulado').innerText = `$${cuenta.total.toLocaleString('es-CL')}`;
        }

        if (btnCerrarLateral) btnCerrarLateral.style.display = 'block';
        if (labelTotalComanda) labelTotalComanda.innerText = 'Nueva Ronda:';

        if (btnDespachar && Object.keys(carrito).length === 0) {
            btnDespachar.innerHTML = puedeAtender
                ? '<i class="bi bi-send-check-fill me-2 fs-4" aria-hidden="true"></i> Enviar Ronda Adicional'
                : '<i class="bi bi-lock-fill me-2 fs-4" aria-hidden="true"></i> Requiere Caja Abierta';
        }
    } else {
        if (banner) banner.style.display = 'none';
        if (lateralBox) lateralBox.style.display = 'none';
        if (btnCerrarLateral) btnCerrarLateral.style.display = 'none';
        if (labelTotalComanda) labelTotalComanda.innerText = 'Total Comanda:';
        if (btnDespachar && Object.keys(carrito).length === 0) {
            btnDespachar.innerHTML = puedeAtender
                ? '<i class="bi bi-send-check-fill me-2 fs-4" aria-hidden="true"></i> Enviar a Cocina y Barra'
                : '<i class="bi bi-lock-fill me-2 fs-4" aria-hidden="true"></i> Requiere Caja Abierta';
        }
    }

    // Mostrar comandas activas de la mesa (incluyendo las enviadas y pagadas desde Caja)
    if (bannerPedidos) {
        if (pedidosActivos.length > 0) {
            let htmlPed = `
                <div class="d-flex justify-content-between align-items-center mb-2">
                    <span class="fw-bold small text-dark">
                        <i class="bi bi-broadcast text-primary me-1"></i>COMANDAS ACTIVAS EN PRODUCCIÓN (${pedidosActivos.length})
                    </span>
                    <small class="text-muted">Sincronizado con Caja, Cocina y Barra</small>
                </div>
                <div class="d-flex flex-column gap-2">
            `;
            pedidosActivos.forEach(pa => {
                let estadoBadge = '';
                let btnServir = '';
                if (pa.estaciones_listas?.length) {
                    estadoBadge = '<span class="badge bg-success text-white">¡LISTO PARA SERVIR!</span>';
                    btnServir = pa.estaciones_listas.map(estacion => {
                        const etiqueta = { COCINA: 'Cocina', BARRA: 'Barra', GENERAL: 'en Mesa' }[estacion];
                        return `<button type="button" class="btn btn-sm btn-success rounded-pill fw-bold px-3" data-servir-pedido-id="${pa.pedido_id}" data-estacion="${escapeHtml(estacion)}"><i class="bi bi-check2-all me-1" aria-hidden="true"></i>Servir ${etiqueta}</button>`;
                    }).join(' ');
                } else if (pa.estado === 'EN_PREPARACION') {
                    estadoBadge = '<span class="badge bg-primary text-white">En Preparación</span>';
                } else {
                    estadoBadge = '<span class="badge bg-warning text-dark">Pendiente en Cola</span>';
                }
                const pagadoTag = pa.venta_estado === 'PAGADA'
                    ? '<span class="badge bg-success-subtle text-success border border-success-subtle ms-1">Pagado en Caja</span>'
                    : '<span class="badge bg-warning-subtle text-dark border ms-1">En Cuenta</span>';
                const resumenItems = (pa.items || []).map(i => `${i.cantidad}x ${escapeHtml(i.nombre)}`).join(', ');
                htmlPed += `
                    <div class="p-2 rounded-3 bg-white border d-flex justify-content-between align-items-center flex-wrap gap-2">
                        <div>
                            <div class="fw-bold small text-dark">#${escapeHtml(pa.codigo)} • ${escapeHtml(pa.hora)} hrs ${estadoBadge} ${pagadoTag}</div>
                            <div class="small text-muted">${resumenItems}</div>
                        </div>
                        <div>${btnServir}</div>
                    </div>
                `;
            });
            htmlPed += '</div>';
            bannerPedidos.innerHTML = htmlPed;
            bannerPedidos.style.display = 'block';
        } else {
            bannerPedidos.innerHTML = '';
            bannerPedidos.style.display = 'none';
        }
    }
}

function abrirModalDetalleCuenta() {
    const cuenta = cuentasAbiertas[mesaSeleccionada.id] || cuentasAbiertas[String(mesaSeleccionada.id)];
    if (!cuenta) return;

    document.getElementById('modalDetalleMesaNom').innerText = mesaSeleccionada.identificador;
    document.getElementById('modalDetalleMeseroNom').innerText = cuenta.cajero_nombre;
    document.getElementById('modalDetalleRondasCount').innerText = `${cuenta.rondas} ${cuenta.rondas === 1 ? 'Ronda' : 'Rondas'}`;

    const tbody = document.getElementById('modalDetalleItemsBody');
    let rowsHtml = '';
    cuenta.items.forEach(it => {
        const notaHtml = it.nota ? `<div class="text-danger small fst-italic mt-1 text-break"><i class="bi bi-chat-left-dots me-1"></i>Nota: ${escapeHtml(it.nota)}</div>` : '';
        rowsHtml += `
            <tr>
                <td class="fw-bold text-primary py-3" style="font-size: 1.1rem;">${it.cantidad}x</td>
                <td class="py-3">
                    <span class="fw-semibold text-dark fs-6">${escapeHtml(it.nombre)}</span>
                    ${notaHtml}
                </td>
                <td class="text-end text-muted py-3 fs-6">$${it.precio.toLocaleString('es-CL')}</td>
                <td class="text-end fw-bold text-dark py-3" style="font-size: 1.15rem;">$${it.subtotal.toLocaleString('es-CL')}</td>
            </tr>
        `;
    });
    tbody.innerHTML = rowsHtml;
    document.getElementById('modalDetalleTotal').innerText = `$${cuenta.total.toLocaleString('es-CL')}`;

    const modal = new bootstrap.Modal(document.getElementById('modalDetalleCuenta'));
    modal.show();
}

function pasarDeDetalleACobro() {
    const modalDetalleEl = document.getElementById('modalDetalleCuenta');
    const modalDetalle = bootstrap.Modal.getInstance(modalDetalleEl);
    if (modalDetalle) modalDetalle.hide();
    abrirModalCerrarCuenta();
}

let meseroPctSeleccionado = 10;

function actualizarTotalConRedondeo() {
    if (!mesaSeleccionada) return;
    const cuenta = cuentasAbiertas[mesaSeleccionada.id] || cuentasAbiertas[String(mesaSeleccionada.id)];
    if (!cuenta) return;

    const metodo = document.querySelector('input[name="metodo_pago"]:checked')?.value || 'EFECTIVO';
    const inputMonto = document.getElementById('inputMontoPagoParcial');
    const totalCuenta = Math.max(0, Math.round(Number(cuenta.total) || 0));
    const rawMonto = inputMonto ? String(inputMonto.value).trim() : '';
    const parcialVal = rawMonto !== '' ? Number(rawMonto) : NaN;
    const montoBase = (!isNaN(parcialVal) && parcialVal > 0) ? Math.round(parcialVal) : totalCuenta;

    const neto = Math.round(montoBase / 1.19);
    const iva = Math.round(montoBase * 19 / 119);

    let propina = 0;
    let pctEfectivo = '';
    if (meseroPctSeleccionado === 'custom') {
        const customVal = Math.max(0, parseFloat(document.getElementById('meseroCustomTipInput')?.value) || 0);
        propina = Math.round(customVal);
        pctEfectivo = '';
    } else {
        pctEfectivo = Number(meseroPctSeleccionado) || 0;
        propina = Math.round(montoBase * (pctEfectivo / 100));
    }

    const totalSinRedondeo = Math.round(montoBase + propina);
    let ajusteRedondeo = 0;
    if (metodo === 'EFECTIVO' && totalSinRedondeo > 5 && !cuenta.moneda_fisica) {
        const resto = totalSinRedondeo % 10;
        if (resto >= 1 && resto <= 5) {
            ajusteRedondeo = -resto;
        } else if (resto >= 6 && resto <= 9) {
            ajusteRedondeo = 10 - resto;
        }
    }
    const totalRedondeado = totalSinRedondeo + ajusteRedondeo;

    const displayTotal = document.getElementById('modalCerrarTotal');
    if (displayTotal) displayTotal.innerText = `$${Math.round(totalRedondeado).toLocaleString('es-CL')}`;

    // Actualizar hidden fields del formulario
    const hidPct = document.getElementById('meseroPorcentajePropina');
    const hidMonto = document.getElementById('meseroMontoPropina');
    const hidIncluir = document.getElementById('meseroIncluirPropina');
    if (hidPct) hidPct.value = pctEfectivo === '' ? '' : String(pctEfectivo);
    if (hidMonto) hidMonto.value = Math.round(propina);
    if (hidIncluir) hidIncluir.value = propina > 0 ? '1' : '0';

    // Actualizar desglose visual
    const elConsumo = document.getElementById('meseroDesgloseConsumo');
    const elNeto = document.getElementById('meseroDesgloseNeto');
    const elIva = document.getElementById('meseroDesgloseIva');
    const elPctLabel = document.getElementById('meseroDesglosePctLabel');
    const elPropina = document.getElementById('meseroDesglosePropina');
    const elFilaRed = document.getElementById('meseroFilaRedondeo');
    const elRedondeo = document.getElementById('meseroDesgloseRedondeo');

    if (elConsumo) elConsumo.innerText = `$${Math.round(montoBase).toLocaleString('es-CL')}`;
    if (elNeto) elNeto.innerText = `$${neto.toLocaleString('es-CL')}`;
    if (elIva) elIva.innerText = `$${iva.toLocaleString('es-CL')}`;
    if (elPctLabel) elPctLabel.innerText = meseroPctSeleccionado === 'custom' ? 'Manual' : `${pctEfectivo}%`;
    if (elPropina) elPropina.innerText = `+$${Math.round(propina).toLocaleString('es-CL')}`;

    const boxRedondeo = document.getElementById('boxRedondeoLey');
    const txtDetalle = document.getElementById('txtDetalleRedondeo');
    const badgeMonto = document.getElementById('badgeRedondeoMonto');

    if (metodo === 'EFECTIVO') {
        if (elFilaRed) elFilaRed.classList.remove('d-none');
        if (elRedondeo) elRedondeo.innerText = `${ajusteRedondeo >= 0 ? '+' : ''}$${ajusteRedondeo} CLP`;
        if (boxRedondeo) boxRedondeo.classList.remove('d-none');
        if (txtDetalle && badgeMonto) {
            if (ajusteRedondeo !== 0) {
                txtDetalle.innerText = `Total $${totalSinRedondeo.toLocaleString('es-CL')} -> Redondeo Ley 20.956: ${ajusteRedondeo > 0 ? '+' : ''}$${ajusteRedondeo} CLP`;
                badgeMonto.innerText = `${ajusteRedondeo > 0 ? '+' : ''}$${ajusteRedondeo} CLP`;
                badgeMonto.className = ajusteRedondeo > 0 ? 'badge bg-warning-subtle text-warning-emphasis border border-warning-subtle rounded-pill fw-bold' : 'badge bg-info-subtle text-info-emphasis border border-info-subtle rounded-pill fw-bold';
            } else {
                txtDetalle.innerText = cuenta.moneda_fisica ? 'Promoción de moneda física. Cobro exacto.' : 'Cobro exacto sin redondeo.';
                badgeMonto.innerText = '$0 CLP';
                badgeMonto.className = 'badge bg-success-subtle text-success border border-success-subtle rounded-pill fw-bold';
            }
        }
    } else {
        if (elFilaRed) elFilaRed.classList.add('d-none');
        if (boxRedondeo) boxRedondeo.classList.add('d-none');
    }
}

async function abrirModalCerrarCuenta() {
    const cuenta = cuentasAbiertas[mesaSeleccionada.id] || cuentasAbiertas[String(mesaSeleccionada.id)];
    if (!cuenta) return;

    let confirmarOtro = '';
    if (mesaAjenaDeOtroMesero() && typeof Swal !== 'undefined') {
        const resOtro = await Swal.fire({
            icon: 'warning',
            title: `Mesa atendida por ${mesaSeleccionada.meseroNombre}`,
            text: `¿Confirmas cobrar y cerrar ${mesaSeleccionada.identificador} asignada a ${mesaSeleccionada.meseroNombre}?`,
            showCancelButton: true,
            confirmButtonText: 'Sí, ir a cobrar',
            cancelButtonText: 'Cancelar',
        });
        if (!resOtro.isConfirmed) return;
        confirmarOtro = '1';
    }
    const hidOtro = document.getElementById('modalCerrarConfirmOtro');
    if (hidOtro) hidOtro.value = confirmarOtro;

    const inputParcial = document.getElementById('inputMontoPagoParcial');
    if (inputParcial) inputParcial.value = '';
    const customTip = document.getElementById('meseroCustomTipInput');
    if (customTip) customTip.value = '';
    const customWrapper = document.getElementById('meseroCustomTipBox');
    if (customWrapper) customWrapper.classList.add('d-none');
    meseroPctSeleccionado = 10;
    document.querySelectorAll('#meseroTipButtonGroup button').forEach(b => {
        const es10 = b.getAttribute('data-pct') === '10';
        b.classList.toggle('active', es10);
        b.classList.toggle('btn-success', es10);
        b.classList.toggle('fw-bold', es10);
        b.classList.toggle('btn-outline-secondary', !es10);
    });
    const radioEfectivo = document.querySelector('input[name="metodo_pago"][value="EFECTIVO"]');
    if (radioEfectivo) radioEfectivo.checked = true;

    document.getElementById('modalCerrarMesaNom').innerText = mesaSeleccionada.identificador;
    document.getElementById('modalCerrarMesaId').value = mesaSeleccionada.id;
    document.getElementById('modalCerrarTotal').innerText = `$${cuenta.total.toLocaleString('es-CL')}`;
    document.getElementById('modalCerrarResumen').innerText = `En ${cuenta.rondas} ${cuenta.rondas === 1 ? 'ronda acumulada' : 'rondas acumuladas'} (${cuenta.items.length} productos)`;

    const modal = new bootstrap.Modal(document.getElementById('modalCerrarCuenta'));
    actualizarTotalConRedondeo();
    modal.show();
}

async function abrirModalReasignarMesa() {
    const cuenta = cuentasAbiertas[mesaSeleccionada.id] || cuentasAbiertas[String(mesaSeleccionada.id)];
    if (!cuenta) {
        if (typeof swalToast !== 'undefined') {
            swalToast.fire({
                icon: 'warning',
                title: 'La mesa seleccionada no tiene una cuenta abierta para reasignar.'
            });
        }
        return;
    }

    let confirmarOtro = '';
    if (mesaAjenaDeOtroMesero() && typeof Swal !== 'undefined') {
        const resOtro = await Swal.fire({
            icon: 'warning',
            title: `Mesa atendida por ${mesaSeleccionada.meseroNombre}`,
            text: `¿Confirmas reasignar ${mesaSeleccionada.identificador} que atiende ${mesaSeleccionada.meseroNombre}?`,
            showCancelButton: true,
            confirmButtonText: 'Sí, reasignar',
            cancelButtonText: 'Cancelar',
        });
        if (!resOtro.isConfirmed) return;
        confirmarOtro = '1';
    }

    document.getElementById('modalReasignarOrigenId').value = mesaSeleccionada.id;
    document.getElementById('modalReasignarOrigenNom').innerText = mesaSeleccionada.identificador;
    document.getElementById('modalReasignarRondasBadge').innerText = `${cuenta.rondas} ${cuenta.rondas === 1 ? 'Ronda' : 'Rondas'}`;
    document.getElementById('modalReasignarTotalTexto').innerText = `$${cuenta.total.toLocaleString('es-CL')}`;
    const hidOtro = document.getElementById('modalReasignarConfirmOtro');
    if (hidOtro) hidOtro.value = confirmarOtro;
    const hidCap = document.getElementById('modalReasignarConfirmCap');
    if (hidCap) hidCap.value = '';
    const comensalesAtencion = Number(mesaSeleccionada.comensalesActuales || 0) || (comensales > 1 ? comensales : 0);
    const hidCom = document.getElementById('modalReasignarComensales');
    if (hidCom) hidCom.value = comensalesAtencion ? String(comensalesAtencion) : '';

    const selectDestino = document.getElementById('modalReasignarDestinoSelect');
    if (selectDestino) {
        const listaMesas = Object.values(mesasSalon || {});
        if (listaMesas.length > 0) {
            selectDestino.innerHTML = '<option value="" disabled selected>-- Elige una mesa libre --</option>';
            const ordenadas = [...listaMesas]
                .filter(m => Number(m.id) !== Number(mesaSeleccionada.id))
                .sort((a, b) => {
                    const dispA = a.estado === 'HABILITADA' ? 0 : 1;
                    const dispB = b.estado === 'HABILITADA' ? 0 : 1;
                    if (dispA !== dispB) return dispA - dispB;
                    const aptaA = (!comensalesAtencion || a.capacidad >= comensalesAtencion) ? 0 : 1;
                    const aptaB = (!comensalesAtencion || b.capacidad >= comensalesAtencion) ? 0 : 1;
                    if (aptaA !== aptaB) return aptaA - aptaB;
                    return Number(a.capacidad || 0) - Number(b.capacidad || 0);
                });
            ordenadas.forEach(m => {
                const opt = document.createElement('option');
                opt.value = String(m.id);
                opt.setAttribute('data-capacidad', String(m.capacidad || 0));
                if (m.estado === 'HABILITADA') {
                    const corta = comensalesAtencion && m.capacidad < comensalesAtencion;
                    opt.textContent = corta
                        ? `${m.identificador} (${m.capacidad} pers. - Menor al grupo de ${comensalesAtencion})`
                        : `${m.identificador} (Capacidad: ${m.capacidad} pers.) - Libre`;
                } else if (m.estado === 'OCUPADA') {
                    opt.disabled = true;
                    opt.textContent = `${m.identificador} (Ocupada${m.mesero_asignado_nombre ? ` - ${m.mesero_asignado_nombre}` : ''})`;
                } else if (m.estado === 'RESERVADA') {
                    opt.disabled = true;
                    opt.textContent = `${m.identificador} (Reservada)`;
                } else {
                    opt.disabled = true;
                    opt.textContent = `${m.identificador} (Inactiva / Mantenimiento)`;
                }
                selectDestino.appendChild(opt);
            });
        } else {
            Array.from(selectDestino.options).forEach(opt => {
                opt.disabled = (Number(opt.value) === Number(mesaSeleccionada.id));
            });
        }
        selectDestino.value = '';
    }

    const modal = new bootstrap.Modal(document.getElementById('modalReasignarMesa'));
    modal.show();
}

function pasarDeDetalleAReasignar() {
    const modalDetalleEl = document.getElementById('modalDetalleCuenta');
    const modalDetalle = bootstrap.Modal.getInstance(modalDetalleEl);
    if (modalDetalle) modalDetalle.hide();
    abrirModalReasignarMesa();
}

document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('input[name="metodo_pago"]').forEach(r => {
        r.addEventListener('change', actualizarTotalConRedondeo);
    });

    const meseroTipButtons = document.querySelectorAll('#meseroTipButtonGroup button');
    const meseroCustomContainer = document.getElementById('meseroCustomTipBox');
    const meseroCustomInput = document.getElementById('meseroCustomTipInput');

    meseroTipButtons.forEach(btn => {
        btn.addEventListener('click', (e) => {
            e.preventDefault();
            meseroTipButtons.forEach(b => {
                b.classList.remove('btn-success', 'fw-bold');
                b.classList.add('btn-outline-secondary');
            });
            btn.classList.remove('btn-outline-secondary');
            btn.classList.add('btn-success', 'fw-bold');

            const pctVal = btn.getAttribute('data-pct');
            if (pctVal === 'custom') {
                meseroPctSeleccionado = 'custom';
                meseroCustomContainer?.classList.remove('d-none');
                meseroCustomInput?.focus();
            } else {
                meseroPctSeleccionado = Number(pctVal);
                meseroCustomContainer?.classList.add('d-none');
            }
            actualizarTotalConRedondeo();
        });
    });

    document.getElementById('inputMontoPagoParcial')?.addEventListener('input', actualizarTotalConRedondeo);
    meseroCustomInput?.addEventListener('input', actualizarTotalConRedondeo);

    if (Array.isArray(meseroConfig.mensajes) && typeof swalToast !== 'undefined') {
        meseroConfig.mensajes.forEach(msg => {
            swalToast.fire({ icon: msg.icon || 'success', title: msg.title || '' });
        });
    }

    const inputNota = document.getElementById('notaTextoInput');
    if (inputNota) {
        inputNota.addEventListener('input', actualizarContadorNotaMesero);
        inputNota.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                guardarNota();
            }
        });
    }

    refrescarBadgesMesasSalon();
    if (mesaSeleccionada && mesaSeleccionada.id) {
        seleccionarMesa(
            mesaSeleccionada.id,
            mesaSeleccionada.identificador,
            mesaSeleccionada.capacidad,
            mesaSeleccionada.estado,
            mesaSeleccionada.meseroId ?? null,
            mesaSeleccionada.meseroNombre || '',
            mesaSeleccionada.comensalesActuales || 0
        );
    }
    aplicarFiltroCapacidadMesas();

    document.getElementById('btnToggleFiltroCapacidad')?.addEventListener('click', () => {
        filtrarSoloCapacidadMesas = !filtrarSoloCapacidadMesas;
        aplicarFiltroCapacidadMesas();
    });

    const formReasignar = document.getElementById('formReasignarMesa');
    if (formReasignar) {
        formReasignar.addEventListener('submit', async (e) => {
            const hidCap = document.getElementById('modalReasignarConfirmCap');
            if (hidCap && hidCap.value === '1') return;
            const sel = document.getElementById('modalReasignarDestinoSelect');
            const opt = sel?.options?.[sel.selectedIndex];
            const capDest = Number(opt?.getAttribute('data-capacidad') || 0);
            const grupo = Number(document.getElementById('modalReasignarComensales')?.value || 0);
            if (capDest && grupo && capDest < grupo && typeof Swal !== 'undefined') {
                e.preventDefault();
                const resCap = await Swal.fire({
                    icon: 'warning',
                    title: 'Capacidad menor en destino',
                    text: `La mesa elegida tiene ${capDest} asientos y hay ${grupo} comensales. ¿Confirmar traslado igual?`,
                    showCancelButton: true,
                    confirmButtonText: 'Sí, trasladar igual',
                    cancelButtonText: 'Elegir otra',
                });
                if (resCap.isConfirmed && hidCap) {
                    hidCap.value = '1';
                    formReasignar.submit();
                }
            }
        });
    }

    // Delegación CSP-compliant: mapa de mesas (click y teclado Enter/Space)
    const contenedorMesas = document.getElementById('contenedorMesas');
    if (contenedorMesas) {
        const activarCardMesa = (card) => {
            if (!card) return;
            const id = Number(card.getAttribute('data-mesa-id'));
            const ident = card.getAttribute('data-identificador') || '';
            const cap = Number(card.getAttribute('data-capacidad') || 0);
            const est = card.getAttribute('data-estado') || '';
            const mId = card.getAttribute('data-mesero-id');
            const mNom = card.getAttribute('data-mesero-nombre') || '';
            const comAct = Number(card.getAttribute('data-comensales-actuales') || 0);
            seleccionarMesa(id, ident, cap, est, mId ? Number(mId) : null, mNom, comAct);
        };
        contenedorMesas.addEventListener('click', (e) => {
            const card = e.target.closest('.mesa-card[data-mesa-id]');
            if (card) activarCardMesa(card);
        });
        contenedorMesas.addEventListener('keydown', (e) => {
            if (e.key !== 'Enter' && e.key !== ' ') return;
            const card = e.target.closest('.mesa-card[data-mesa-id]');
            if (card) {
                e.preventDefault();
                activarCardMesa(card);
            }
        });
    }

    // Delegación CSP-compliant: grilla de productos y comanda
    const grillaProductos = document.getElementById('grillaProductos');
    if (grillaProductos) {
        grillaProductos.addEventListener('click', (e) => {
            const btnNota = e.target.closest('[data-nota-plato-id]');
            if (btnNota) {
                abrirNotaModal(
                    Number(btnNota.getAttribute('data-nota-plato-id')),
                    btnNota.getAttribute('data-nota-plato-nombre') || ''
                );
                return;
            }
            const btnQty = e.target.closest('[data-qty-id]');
            if (btnQty) {
                modificarCantidad(
                    Number(btnQty.getAttribute('data-qty-id')),
                    btnQty.getAttribute('data-qty-nombre') || '',
                    Number(btnQty.getAttribute('data-qty-precio') || 0),
                    btnQty.getAttribute('data-qty-destino') || '',
                    Number(btnQty.getAttribute('data-qty-delta') || 0)
                );
            }
        });
    }

    const listaComandaItems = document.getElementById('listaComandaItems');
    if (listaComandaItems) {
        listaComandaItems.addEventListener('click', (e) => {
            const btnDel = e.target.closest('[data-cart-remove-id]');
            if (btnDel) {
                modificarCantidad(
                    Number(btnDel.getAttribute('data-cart-remove-id')),
                    btnDel.getAttribute('data-cart-remove-nombre') || '',
                    Number(btnDel.getAttribute('data-cart-remove-precio') || 0),
                    btnDel.getAttribute('data-cart-remove-destino') || '',
                    Number(btnDel.getAttribute('data-cart-remove-delta') || 0)
                );
            }
        });
    }

    const bannerPedidosActivosMesa = document.getElementById('bannerPedidosActivosMesa');
    if (bannerPedidosActivosMesa) {
        bannerPedidosActivosMesa.addEventListener('click', (e) => {
            const btnServir = e.target.closest('[data-servir-pedido-id]');
            if (btnServir && !btnServir.disabled) {
                btnServir.disabled = true;
                marcarPedidoServidoMesero(Number(btnServir.getAttribute('data-servir-pedido-id')), btnServir.dataset.estacion).finally(() => {
                    btnServir.disabled = false;
                });
            }
        });
    }

    const contenedorCampanaListos = document.getElementById('contenedorCampanaListos');
    if (contenedorCampanaListos) {
        contenedorCampanaListos.addEventListener('submit', (e) => {
            const form = e.target.closest('form[data-servir-ajax="true"], form');
            const pid = Number(form?.querySelector('input[name="pedido_id"]')?.value || 0);
            if (form && pid) {
                e.preventDefault();
                const submitBtn = form.querySelector('button[type="submit"]');
                if (submitBtn) submitBtn.disabled = true;
                marcarPedidoServidoMesero(pid, form.elements.estacion?.value).finally(() => {
                    if (submitBtn) submitBtn.disabled = false;
                });
            }
        });
    }

    // Filtros, buscador, comensales y acciones generales de Mesero
    document.getElementById('buscadorPlatos')?.addEventListener('input', filtrarTextoPlatos);
    filtrarTextoPlatos();

    document.querySelectorAll('[data-mesa-rapida]').forEach((btn) => {
        btn.addEventListener('click', () => {
            ejecutarAccionMesaRapida(btn.getAttribute('data-mesa-rapida'));
        });
    });

    document.querySelectorAll('[data-comensales]').forEach((btn) => {
        btn.addEventListener('click', () => {
            setComensales(Number(btn.getAttribute('data-comensales')), btn);
        });
    });

    document.querySelectorAll('[data-filter-cat]').forEach((btn) => {
        btn.addEventListener('click', () => {
            filtrarCategoria(btn.getAttribute('data-filter-cat'), btn);
        });
    });

    const accionesMesero = {
        'reasignar-mesa': () => abrirModalReasignarMesa(),
        'detalle-cuenta': () => abrirModalDetalleCuenta(),
        'cerrar-cuenta': () => abrirModalCerrarCuenta(),
        'vaciar-comanda': () => vaciarComanda(),
        'enviar-comanda': () => enviarComandaDirecta(),
        'abrir-tickets': () => abrirModalTickets(),
        'scroll-comanda': () => scrollHaciaComanda(),
        'quitar-nota': () => quitarNota(),
        'guardar-nota': () => guardarNota(),
        'print': () => window.print(),
        'detalle-a-reasignar': () => pasarDeDetalleAReasignar(),
        'detalle-a-cobro': () => pasarDeDetalleACobro(),
        'tomar-relevo': () => tomarRelevoMesa(),
    };
    document.querySelectorAll('[data-mesero-action]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const fn = accionesMesero[btn.getAttribute('data-mesero-action')];
            if (fn) fn();
        });
    });

    document.querySelectorAll('[data-mobile-tab-btn]').forEach((btn) => {
        btn.addEventListener('click', () => {
            cambiarTabMovil(btn.getAttribute('data-mobile-tab-btn'));
        });
    });

    document.querySelectorAll('[data-mobile-tab-go]').forEach((btn) => {
        btn.addEventListener('click', () => {
            cambiarTabMovil(btn.getAttribute('data-mobile-tab-go'));
        });
    });
});

// Auto-sincronización fluida secuencial + Alerta Sonora Instantánea de Pedidos Listos
let sincronizandoMesas = false;
let syncPendienteMesero = false;
let ultimaVersionDeltaMesero = null;
let meseroSyncTimer = null;
let seenReadyKeysMesero = null;

function inicializarSeenReadyKeysMesero() {
    if (seenReadyKeysMesero !== null) return;
    seenReadyKeysMesero = new Set();
    document.querySelectorAll('#contenedorCampanaListos [data-ready-keys]').forEach(aviso => {
        aviso.dataset.readyKeys.split(',').filter(Boolean).forEach(key => seenReadyKeysMesero.add(key));
    });
}

function procesarAlertasListosMesero(listosDetalle) {
    if (!Array.isArray(listosDetalle)) return;
    if (seenReadyKeysMesero === null) {
        inicializarSeenReadyKeysMesero();
    }

    const actualesKeys = new Set(listosDetalle.map(item => item.key));
    const nuevos = listosDetalle.filter(item => item.key && !seenReadyKeysMesero.has(item.key));

    // Reconciliar pedidos ya servidos/entregados
    for (const k of Array.from(seenReadyKeysMesero)) {
        if (!actualesKeys.has(k)) seenReadyKeysMesero.delete(k);
    }
    actualesKeys.forEach(k => seenReadyKeysMesero.add(k));

    if (nuevos.length > 0) {
        reproducirChimeMesero('pedido_listo');
        vibrarTactil([120, 60, 120]);
        if (window.SafariReadyNotifier) {
            nuevos.slice(0, 3).forEach(item => window.SafariReadyNotifier.notifyReady(item));
        }
    }
}

function programarSyncMesero(delayMs) {
    clearTimeout(meseroSyncTimer);
    if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
        return;
    }
    const delay = typeof delayMs === 'number' ? delayMs : 1500;
    meseroSyncTimer = setTimeout(() => autoSincronizarMesasMesero(false), delay);
}

async function autoSincronizarMesasMesero(forzar = false) {
    if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
        return;
    }
    if (sincronizandoMesas) {
        syncPendienteMesero = true;
        return;
    }
    sincronizandoMesas = true;

    try {
        let versionPendiente = null;
        const revisionLecturas = window.SafariSync.revision;
        // 1. Paso Delta Liviano: Verificar cambios y detectar al instante pedidos listos
        const deltaUrl = '/api/sincronizacion/estado/' + window.location.search;
        let debeActualizar = forzar;

        try {
            const deltaOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest' } };
            if (!forzar) deltaOpts.priority = 'low';
            const deltaResp = await window.SafariSync.fetch(deltaUrl, deltaOpts);
            if (!deltaResp.ok) throw new Error('Estado temporalmente no disponible');
            if (deltaResp.ok) {
                const delta = await deltaResp.json();
                if (revisionLecturas !== window.SafariSync.revision) return;
                if (window.SafariSync.checkLocalChange?.(delta)) return;
                if (delta.ok) {
                    // Disparar campana y notificación visual INMEDIATAMENTE desde el delta JSON
                    if (Array.isArray(delta.listos_detalle)) {
                        procesarAlertasListosMesero(delta.listos_detalle);
                    }

                    if (!forzar && ultimaVersionDeltaMesero && ultimaVersionDeltaMesero === delta.version) {
                        return; // Estado idéntico, ahorra descarga HTML
                    }
                    versionPendiente = delta.version;
                    debeActualizar = true;
                }
            }
        } catch (e) {
            debeActualizar = forzar;
        }

        // El delta retira avisos anulados incluso durante un diálogo. Diferir solo el HTML.
        if (!debeActualizar || (!forzar && document.querySelector('.modal.show, .swal2-container'))) {
            return;
        }

        const domOpts = { headers: { 'X-Requested-With': 'XMLHttpRequest' } };
        if (!forzar) domOpts.priority = 'low';
        const resp = await window.SafariSync.fetch(window.location.href, domOpts);
        if (!resp.ok) return;

        const textoHtml = await resp.text();
        const parser = new DOMParser();
        const doc = parser.parseFromString(textoHtml, 'text/html');
        if (!doc.getElementById('meseroConfigData')) throw new Error('Respuesta de pantalla incompleta');
        if (revisionLecturas !== window.SafariSync.revision) return;
        const scrollPos = window.scrollY;
        const shellEl = document.getElementById('meseroAppShell');
        const shellScroll = shellEl ? shellEl.scrollTop : 0;
        window.SafariSync.reconcileReady(doc);

        // 1. Actualizar datos vivos de cuentas abiertas, comandas activas y estado de apertura de caja
        const estadoAperturaPrevio = puedeAtenderSalonMesero();
        const nuevaConfigMesero = leerJsonScriptMesero(doc, 'meseroConfigData');
        const grilla = document.getElementById('grillaProductos');
        const carta = doc.getElementById('grillaProductos');
        if (grilla && carta) {
            const ids = new Set();
            const selector = '#grillaProductos [data-qty-id][data-qty-delta="1"]';
            let cambioCarta = false;
            doc.querySelectorAll(selector).forEach(btn => {
                const id = btn.dataset.qtyId;
                ids.add(id);
                if (!grilla.querySelector(`[data-qty-id="${id}"]`)) {
                    const cardNueva = btn.closest('.item-plato');
                    if (cardNueva) {
                        grilla.appendChild(cardNueva);
                        const qtyEl = document.getElementById(`qty_${id}`);
                        if (qtyEl) qtyEl.innerText = carrito[id]?.cantidad || 0;
                        cambioCarta = true;
                    }
                }
            });
            document.querySelectorAll(selector).forEach(btn => {
                if (!ids.has(btn.dataset.qtyId)) {
                    btn.closest('.item-plato')?.remove();
                    cambioCarta = true;
                }
            });
            if (retirarAgotadosDeBorradores(ids)) {
                sincronizarControlesProductoConCarrito();
                renderizarComanda();
                refrescarBadgesMesasSalon();
                if (typeof swalToast !== 'undefined') {
                    swalToast.fire({icon: 'warning', title: 'Se retiraron productos agotados. Revisa los borradores de las mesas.'});
                }
            }
            if (cambioCarta) filtrarTextoPlatos();
        }
        if (typeof nuevaConfigMesero.puedeAtenderSalon === 'boolean') {
            meseroConfig.puedeAtenderSalon = nuevaConfigMesero.puedeAtenderSalon;
            meseroConfig.motivoBloqueoAtencion = nuevaConfigMesero.motivoBloqueoAtencion || '';
        }
        const nuevoAlertaCaja = doc.getElementById('alertaCajaMeseroBox');
        const actualAlertaCaja = document.getElementById('alertaCajaMeseroBox');
        if (nuevoAlertaCaja && actualAlertaCaja && nuevoAlertaCaja.innerHTML.trim() !== actualAlertaCaja.innerHTML.trim()) {
            actualAlertaCaja.innerHTML = nuevoAlertaCaja.innerHTML;
        }
        const nuevoAvisoComanda = doc.getElementById('avisoBloqueoComandaBox');
        const actualAvisoComanda = document.getElementById('avisoBloqueoComandaBox');
        if (nuevoAvisoComanda && actualAvisoComanda && nuevoAvisoComanda.innerHTML.trim() !== actualAvisoComanda.innerHTML.trim()) {
            actualAvisoComanda.innerHTML = nuevoAvisoComanda.innerHTML;
        }
        if (estadoAperturaPrevio !== puedeAtenderSalonMesero()) {
            renderizarComanda();
        }
        cuentasAbiertas = leerJsonScriptMesero(doc, 'cuentasAbiertasData');
        mesasSalon = leerJsonScriptMesero(doc, 'mesasSalonData');
        pedidosMesaActivos = leerJsonScriptMesero(doc, 'pedidosMesaActivosData');

        // 2. Actualizar KPIs superiores de mesas libres / ocupadas
        const nuevoKpiBox = doc.getElementById('kpiMesasSalonBox');
        const actualKpiBox = document.getElementById('kpiMesasSalonBox');
        if (nuevoKpiBox && actualKpiBox && nuevoKpiBox.innerHTML.trim() !== actualKpiBox.innerHTML.trim()) {
            actualKpiBox.innerHTML = nuevoKpiBox.innerHTML;
        }

        // 3. Actualizar campana de pedidos listos en Cocina/Barra (si el menú no está desplegado)
        const nuevaCampana = doc.getElementById('contenedorCampanaListos');
        const actualCampana = document.getElementById('contenedorCampanaListos');
        if (nuevaCampana && actualCampana && !actualCampana.querySelector('.dropdown-menu.show')) {
            if (nuevaCampana.innerHTML.trim() !== actualCampana.innerHTML.trim()) {
                actualCampana.innerHTML = nuevaCampana.innerHTML;
            }
        }

        // 4. Actualizar grilla visual de mesas del salón (#contenedorMesas) solo si hubo cambios reales
        const nuevoMapa = doc.getElementById('contenedorMesas');
        const actualMapa = document.getElementById('contenedorMesas');
        if (nuevoMapa && actualMapa && nuevoMapa.innerHTML.trim() !== actualMapa.innerHTML.trim()) {
            actualMapa.innerHTML = nuevoMapa.innerHTML;
            document.querySelectorAll('.mesa-card').forEach(c => c.classList.remove('mesa-seleccionada'));
            refrescarBadgesMesasSalon();
            if (typeof aplicarFiltroCapacidadMesas === 'function') {
                aplicarFiltroCapacidadMesas();
            }
        }

        // 5. Refrescar estado en vivo de la mesa actualmente seleccionada por el mesero
        if (mesaSeleccionada && mesaSeleccionada.id) {
            const cardSel = document.getElementById(`cardMesa_${mesaSeleccionada.id}`);
            if (cardSel) {
                cardSel.classList.add('mesa-seleccionada');
                const nuevoEstado = cardSel.getAttribute('data-estado') || mesaSeleccionada.estado;
                mesaSeleccionada.estado = nuevoEstado;
                const nuevoMeseroId = cardSel.getAttribute('data-mesero-id');
                mesaSeleccionada.meseroId = nuevoMeseroId ? Number(nuevoMeseroId) : null;
                mesaSeleccionada.meseroNombre = cardSel.getAttribute('data-mesero-nombre') || '';
                mesaSeleccionada.comensalesActuales = Number(cardSel.getAttribute('data-comensales-actuales') || 0);
                const stripEstado = document.getElementById('mesaMenuStripEstado');
                if (stripEstado) {
                    stripEstado.innerText = nuevoEstado === 'OCUPADA' ? 'Ocupada' : (nuevoEstado === 'HABILITADA' ? 'Libre' : (nuevoEstado === 'INACTIVA' ? 'Inactiva' : 'Reservada'));
                }
                const estadoSpan = document.getElementById('mesaActivaEstado');
                if (estadoSpan) {
                    if (nuevoEstado === 'HABILITADA') {
                        estadoSpan.innerText = 'Libre / Habilitada';
                        estadoSpan.className = 'text-success';
                    } else if (nuevoEstado === 'OCUPADA') {
                        estadoSpan.innerText = 'Ocupada por Comensales';
                        estadoSpan.className = 'text-danger';
                    } else if (nuevoEstado === 'INACTIVA') {
                        estadoSpan.innerText = 'Inactiva';
                        estadoSpan.className = 'text-secondary';
                    } else {
                        estadoSpan.innerText = 'Reservada';
                        estadoSpan.className = 'text-warning-emphasis';
                    }
                }
            }
            actualizarEstadoCuentaMesa(mesaSeleccionada.id);
        }
        window.scrollTo(0, scrollPos);
        if (shellEl) shellEl.scrollTop = shellScroll;
        if (versionPendiente !== null) ultimaVersionDeltaMesero = versionPendiente;
    } catch (err) {
        // Silencioso ante contingencias de red
    } finally {
        sincronizandoMesas = false;
        if (syncPendienteMesero) {
            syncPendienteMesero = false;
            programarSyncMesero(80);
        } else {
            programarSyncMesero();
        }
    }
}

inicializarSeenReadyKeysMesero();
programarSyncMesero(1200);

document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
        autoSincronizarMesasMesero(false);
    } else {
        clearTimeout(meseroSyncTimer);
    }
});

if (window.SafariSyncBus) {
    window.SafariSyncBus.subscribe((ev) => {
        if (!ev) return;
        const esEventoStock = ev.type === 'stock_producto'
            || ev.type === 'stock_actualizado'
            || ev.tipo === 'stock_actualizado';
        if (esEventoStock) {
            const localBody = document.body?.dataset?.safariLocalId || '';
            if (!ev.local_id || !localBody || String(ev.local_id) === localBody) {
                ultimaVersionDeltaMesero = null;
                autoSincronizarMesasMesero(true);
            }
            return;
        }
        if (ev.type === 'pedido_estado' || ev.type === 'nueva_comanda' || ev.type === 'mesa_estado' || ev.type === 'venta_anulada') {
            ultimaVersionDeltaMesero = null;
            autoSincronizarMesasMesero(false);
        }
    });
}

// ==============================================================================
// Aloy & Echo: Monitor de Conectividad en Terreno (Salón Exterior / WiFi Safari)
// ==============================================================================
function inicializarMonitorRedSalón() {
    const pildora = document.getElementById('pildoraRedMesero');
    const icono = document.getElementById('iconoRedMesero');
    const texto = document.getElementById('textoRedMesero');
    if (!pildora || !icono || !texto) return;

    function actualizar() {
        if (navigator.onLine) {
            pildora.hidden = true;
            pildora.className = 'd-none';
            icono.className = 'bi bi-wifi-off text-white';
            texto.textContent = 'Sin conexión';
        } else {
            pildora.hidden = false;
            pildora.className = 'd-inline-flex align-items-center gap-1 px-3 py-1 rounded-pill border shadow-xs bg-danger text-white small fw-bold';
            icono.className = 'bi bi-wifi-off text-white';
            texto.textContent = 'Sin conexión';
            pildora.title = 'Sin conexión de red exterior. Las operaciones se sincronizarán al reconectar.';
        }
    }

    window.addEventListener('online', () => {
        actualizar();
        if (typeof Swal !== 'undefined') {
            Swal.fire({
                toast: true,
                position: 'top-end',
                icon: 'success',
                title: 'Conexión restablecida con el servidor',
                showConfirmButton: false,
                timer: 2500
            });
        }
    });

    window.addEventListener('offline', () => {
        actualizar();
        if (typeof Swal !== 'undefined') {
            Swal.fire({
                toast: true,
                position: 'top-end',
                icon: 'warning',
                title: 'Modo Fuera de Línea detectado',
                text: 'Revisa tu cobertura WiFi en salón exterior.',
                showConfirmButton: false,
                timer: 4000
            });
        }
    });

    actualizar();
}

// Inicialización de Modo Sol, Botón de Sonido y Ergonomía
function inicializarAudioYBusMesero() {
    if (window.SafariAudioAlerts) {
        window.SafariAudioAlerts.bindToggleButton({
            buttonId: 'btnToggleMeseroAudio',
            storageKey: STORAGE_AUDIO_MESERO,
            testProfile: 'pedido_listo',
            variant: 'light-header',
        });
    }
    if (window.SafariSyncBus && Array.isArray(meseroConfig.mensajes)) {
        const envioReciente = meseroConfig.mensajes.some(m =>
            String(m.title || '').toLowerCase().includes('despachada con éxito')
        );
        if (envioReciente) {
            window.SafariSyncBus.publish({ type: 'nueva_comanda' });
        }
        const cambioMesa = meseroConfig.mensajes.some(m => {
            const t = String(m.title || '').toLowerCase();
            return t.includes('mesa') && (t.includes('cobrada') || t.includes('cerrada') || t.includes('liberada') || t.includes('asignada') || t.includes('reasignada') || t.includes('trasladada'));
        });
        if (cambioMesa) {
            window.SafariSyncBus.publish({ type: 'mesa_estado' });
        }
    }
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
        inicializarModoVistaMesero();
        inicializarModoSol();
        inicializarMonitorRedSalón();
        inicializarAudioYBusMesero();
    });
} else {
    inicializarModoVistaMesero();
    inicializarModoSol();
    inicializarMonitorRedSalón();
    inicializarAudioYBusMesero();
}

document.addEventListener('safari:aviso-leido', () => autoSincronizarMesasMesero(true));
document.addEventListener('hidden.bs.dropdown', () => autoSincronizarMesasMesero(true));

window.addEventListener('online', () => autoSincronizarMesasMesero(true));
