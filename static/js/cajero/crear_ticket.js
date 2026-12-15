let posPorcentajePropina = 0;

function cambiarPropinaPos(pct, btn) {
    posPorcentajePropina = Number(pct) || 0;
    document.querySelectorAll('#posTipButtonGroup button').forEach(b => {
        b.classList.remove('active', 'btn-success', 'fw-bold');
        b.classList.add('btn-outline-secondary');
    });
    if (btn) {
        btn.classList.remove('btn-outline-secondary');
        btn.classList.add('active', 'btn-success', 'fw-bold');
    }
    actualizarResumen();
}
window.cambiarPropinaPos = cambiarPropinaPos;

const posConfig = (() => {

    const el = document.getElementById('posConfigData');

    if (!el) return {};

    try { return JSON.parse(el.textContent || '{}'); } catch (e) { return {}; }

})();



const productos = (() => {
    try {
        return JSON.parse(document.getElementById('productosPosData')?.textContent || '{}');
    } catch (e) {
        return {};
    }
})();

const ofertasPos = (() => {
    try {
        return JSON.parse(document.getElementById('ofertasPosData')?.textContent || '[]');
    } catch (e) {
        return [];
    }
})();

let sincronizandoStockPos = false;
let syncStockPosPendiente = false;
let ultimoEventoSyncStockPos = null;

function sincronizarOpcionesSelectEnSitio(actualSelect, nuevoSelect) {
    if (!actualSelect || !nuevoSelect) return { cambio: false, valorPerdido: false };
    if (actualSelect.innerHTML.trim() === nuevoSelect.innerHTML.trim()) {
        return { cambio: false, valorPerdido: false };
    }
    const valorPrevio = actualSelect.value;
    const nuevasOpts = Array.from(nuevoSelect.options || []);
    const existentesPorValor = new Map();
    Array.from(actualSelect.options || []).forEach(opt => {
        if (opt.value) existentesPorValor.set(opt.value, opt);
    });

    const frag = document.createDocumentFragment();
    nuevasOpts.forEach(nuevaOpt => {
        const val = nuevaOpt.value;
        const existente = val ? existentesPorValor.get(val) : null;
        if (existente) {
            existente.textContent = nuevaOpt.textContent;
            existente.disabled = nuevaOpt.disabled;
            if (nuevaOpt.dataset && nuevaOpt.dataset.estado !== undefined) {
                existente.dataset.estado = nuevaOpt.dataset.estado;
            }
            frag.appendChild(existente);
        } else {
            frag.appendChild(nuevaOpt.cloneNode(true));
        }
    });
    actualSelect.replaceChildren(frag);

    let valorPerdido = false;
    if (valorPrevio) {
        const sigueDisponible = Array.from(actualSelect.options || []).some(o => o.value === valorPrevio && !o.disabled);
        if (sigueDisponible) {
            actualSelect.value = valorPrevio;
        } else {
            actualSelect.value = '';
            valorPerdido = true;
        }
    }
    return { cambio: true, valorPerdido };
}

async function sincronizarDisponibilidadPos(ev) {
    ultimoEventoSyncStockPos = ev || null;
    const localActual = document.body?.dataset?.safariLocalId || '';
    if (ev && ev.local_id && localActual && String(ev.local_id) !== String(localActual)) {
        return;
    }
    if (sincronizandoStockPos) {
        syncStockPosPendiente = true;
        return;
    }
    sincronizandoStockPos = true;
    try {
        const fetcher = (typeof window !== 'undefined' && window.SafariSync?.fetch) ? window.SafariSync.fetch : fetch;
        const response = await fetcher(window.location.href, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            priority: 'low',
        });
        if (!response.ok) return;
        const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
        const catalogo = doc.getElementById('productosPosData');
        const contActual = document.getElementById('contenedorProductos');
        if (!catalogo || !contActual) return;

        const nuevoCatalogo = JSON.parse(catalogo.textContent || '{}');
        const nuevasOfertasEl = doc.getElementById('ofertasPosData');
        if (nuevasOfertasEl && Array.isArray(ofertasPos)) {
            try {
                const parsedOfertas = JSON.parse(nuevasOfertasEl.textContent || '[]');
                if (Array.isArray(parsedOfertas)) {
                    ofertasPos.length = 0;
                    parsedOfertas.forEach(o => ofertasPos.push(o));
                }
            } catch (error) {
                console.error('No se pudieron sincronizar las ofertas del POS.', error);
            }
        }

        const activeEl = document.activeElement;
        const focoCarrito = activeEl?.dataset?.cartQtyId
            ? `[data-cart-qty-id="${activeEl.dataset.cartQtyId}"][data-cart-qty-delta="${activeEl.dataset.cartQtyDelta}"]`
            : null;
        let focoTarjetaSelector = null;
        if (activeEl && contActual.contains(activeEl)) {
            const qtyAttr = activeEl.getAttribute('data-qty-id');
            const qtyDeltaAttr = activeEl.getAttribute('data-qty-delta');
            const notaAttr = activeEl.getAttribute('data-nota-cajero-id');
            if (qtyAttr && qtyDeltaAttr) {
                focoTarjetaSelector = `[data-qty-id="${qtyAttr}"][data-qty-delta="${qtyDeltaAttr}"]`;
            } else if (notaAttr) {
                focoTarjetaSelector = `[data-nota-cajero-id="${notaAttr}"]`;
            } else if (activeEl.id) {
                focoTarjetaSelector = `#${activeEl.id}`;
            }
        }

        const agotados = [];
        contActual.querySelectorAll('[data-id]').forEach(actual => {
            const cardId = actual.getAttribute('data-id');
            if (!cardId) return;
            if (!doc.querySelector(`#contenedorProductos [data-id="${cardId}"]`)) {
                const nombreProd = productos[cardId]?.nombre;
                actual.remove();
                if (Number(cantidades[cardId]) > 0) {
                    delete cantidades[cardId];
                    delete pesosBalanzaCajero[cardId];
                    delete notasProductosCajero[cardId];
                    if (nombreProd) agotados.push(nombreProd);
                } else if (nombreProd && ev && Number(ev.producto_id) === Number(cardId)) {
                    agotados.push(nombreProd);
                }
                delete productos[cardId];
            }
        });

        let reemplazoCardConFoco = false;
        Object.keys(nuevoCatalogo).forEach(id => {
            productos[id] = nuevoCatalogo[id];
            const pesaje = pesosBalanzaCajero[id];
            if (pesaje) pesaje.precioCalculado = precioPesajePos(productos[id].precio_base, pesaje.gramos);
            if (cantidades[id] === undefined) cantidades[id] = 0;
            const selector = `#contenedorProductos [data-id="${id}"]`;
            const actual = contActual.querySelector(selector);
            const nuevo = doc.querySelector(selector);
            if (nuevo) {
                if (!actual) {
                    contActual.appendChild(nuevo);
                } else if (actual.innerHTML.trim() !== nuevo.innerHTML.trim()) {
                    const teniaFoco = Boolean(activeEl && actual.contains(activeEl));
                    actual.replaceWith(nuevo);
                    if (teniaFoco) reemplazoCardConFoco = true;
                }
                const qty = document.getElementById(`qty-${id}`);
                if (qty) qty.innerText = cantidades[id] || 0;
                actualizarBotonNotaCajero(id, notasProductosCajero[id] || '');
            }
        });

        if (reemplazoCardConFoco && focoTarjetaSelector) {
            const nuevoFoco = contActual.querySelector(focoTarjetaSelector);
            if (nuevoFoco && typeof nuevoFoco.focus === 'function') {
                nuevoFoco.focus({ preventScroll: true });
            }
        }

        const actualSelectMesa = document.getElementById('pos_mesa_id');
        const nuevoSelectMesa = doc.getElementById('pos_mesa_id');
        if (actualSelectMesa && nuevoSelectMesa) {
            sincronizarOpcionesSelectEnSitio(actualSelectMesa, nuevoSelectMesa);
        }

        if (typeof BalanzaDigital !== 'undefined' && typeof BalanzaDigital.refrescarProductos === 'function') {
            BalanzaDigital.refrescarProductos();
        }

        aplicarFiltros();
        actualizarResumen();
        if (focoCarrito) document.querySelector(focoCarrito)?.focus({ preventScroll: true });

        if (agotados.length > 0 && typeof swalWarningBootstrap !== 'undefined') {
            swalWarningBootstrap.fire({
                icon: 'info',
                title: 'Producto agotado',
                text: agotados.join(', '),
            });
        }
    } catch (error) {
        console.warn('No se pudo actualizar el stock de la caja:', error);
    } finally {
        sincronizandoStockPos = false;
        if (syncStockPosPendiente) {
            syncStockPosPendiente = false;
            sincronizarDisponibilidadPos(ultimoEventoSyncStockPos);
        }
    }
}

window.SafariSyncBus?.subscribe((ev) => {
    if (!ev) return;
    const debeSincronizar = ev.type === 'stock_producto'
        || ev.type === 'stock_actualizado'
        || ev.tipo === 'stock_actualizado'
        || ev.type === 'mesa_estado'
        || ev.type === 'nueva_comanda'
        || ev.type === 'venta_anulada';
    if (debeSincronizar) {
        sincronizarDisponibilidadPos(ev);
    }
});

if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('safari:sync-version', () => {
        sincronizarDisponibilidadPos();
    });
}

function calcularTarifaTrabajadorLineaPos(prod, baseUnit, qty, balanzaItem) {
    const baseSub = Math.round(baseUnit * qty);
    const modo = String(prod.modo_desc_trab || 'GLOBAL').toUpperCase();
    if (modo === 'EXCLUIDO') {
        return { baseSub, funcSub: baseSub, aplico: false };
    }
    if (modo === 'PRECIO_FIJO' && prod.precio_trab_fijo !== null && prod.precio_trab_fijo !== undefined) {
        const fijo = Number(prod.precio_trab_fijo);
        let funcSub = baseSub;
        if (balanzaItem) {
            const precioPubKilo = Number(prod.precio_base || 0);
            if (precioPubKilo > 0 && fijo < precioPubKilo) {
                funcSub = Math.round(baseSub * (fijo / precioPubKilo));
            }
        } else {
            const unitTrab = Math.min(baseUnit, fijo);
            funcSub = Math.round(unitTrab * qty);
        }
        return { baseSub, funcSub, aplico: funcSub < baseSub };
    }
    const pctRaw = modo === 'PORCENTAJE' ? Number(prod.desc_trab_pct ?? 0) : Number(posConfig.porcentajeDescTrabDefault ?? 50);
    const pct = Math.max(0, Math.min(100, pctRaw));
    const funcSub = Math.round(baseSub * ((100 - pct) / 100));
    return { baseSub, funcSub, aplico: funcSub < baseSub };
}

function calcularTotalesDescuentoFuncionarioPos() {
    let baseLista = 0;
    let totalTrabajador = 0;
    let algunItemBeneficiado = false;
    for (const [id, qty] of Object.entries(cantidades)) {
        if (qty > 0 && productos[id]) {
            const prod = productos[id];
            const balanzaItem = pesosBalanzaCajero[id];
            const baseUnit = balanzaItem ? balanzaItem.precioCalculado : Number(prod.precio_base || prod.precio || 0);
            const linea = calcularTarifaTrabajadorLineaPos(prod, baseUnit, qty, balanzaItem);
            baseLista += linea.baseSub;
            totalTrabajador += linea.funcSub;
            if (linea.aplico) algunItemBeneficiado = true;
        }
    }
    return {
        baseLista,
        totalTrabajador,
        descuento: Math.max(0, baseLista - totalTrabajador),
        algunItemBeneficiado,
    };
}



// Estado del carrito/pedido y notas

const cantidades = {};

Object.keys(productos).forEach(id => { cantidades[id] = 0; });

let notasProductosCajero = {};

let pesosBalanzaCajero = {};

let convenioActivo = null;



let categoriaActual = 'todos';



function escapeHtml(text) {
    if (typeof window !== 'undefined' && window.SafariUtils && typeof window.SafariUtils.escapeHtml === 'function') {
        return window.SafariUtils.escapeHtml(text);
    }
    const div = document.createElement('div');
    div.textContent = text || '';
    return div.innerHTML;
}



// Modales de Notas para Cajero
const MAX_NOTA_COMIDA_CHARS = 100;

function actualizarContadorNotaCajero() {
    const input = document.getElementById('notaCajeroTextoInput');
    const contador = document.getElementById('notaCajeroContadorAyuda');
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

function abrirNotaCajeroModal(id, nombre) {

    document.getElementById('notaCajeroProductoId').value = id;

    document.getElementById('modalNotaCajeroTitulo').innerHTML = `<i class="bi bi-pencil-square text-lcd-amber me-2" aria-hidden="true"></i>Nota para: ${escapeHtml(nombre)}`;

    const notaActual = String(notasProductosCajero[id] || '').slice(0, MAX_NOTA_COMIDA_CHARS);

    document.getElementById('notaCajeroTextoInput').value = notaActual;
    actualizarContadorNotaCajero();



    const btnQuitar = document.getElementById('btnQuitarNotaCajero');

    if (btnQuitar) {

        btnQuitar.style.display = notaActual ? 'inline-block' : 'none';

    }



    const modalEl = document.getElementById('modalNotaCajero');

    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);

    modal.show();



    setTimeout(() => {

        const input = document.getElementById('notaCajeroTextoInput');

        if (input) {

            input.focus();

            input.select();

        }

    }, 350);

}



function quitarNotaCajero() {

    document.getElementById('notaCajeroTextoInput').value = '';
    actualizarContadorNotaCajero();

    guardarNotaCajero();

}



function guardarNotaCajero() {

    const id = document.getElementById('notaCajeroProductoId').value;

    const nota = document.getElementById('notaCajeroTextoInput').value.trim().slice(0, MAX_NOTA_COMIDA_CHARS);

    notasProductosCajero[id] = nota;



    if (nota && (!cantidades[id] || cantidades[id] === 0)) {

        cambiarCantidad(id, 1);

    }



    actualizarBotonNotaCajero(id, nota);

    actualizarResumen();



    const modalEl = document.getElementById('modalNotaCajero');

    const modal = bootstrap.Modal.getInstance(modalEl);

    if (modal) modal.hide();

}



function actualizarBotonNotaCajero(id, nota) {

    const btn = document.getElementById(`btnNotaCajero_${id}`);

    const textSpan = document.getElementById(`btnNotaCajeroText_${id}`);

    if (btn && textSpan) {

        if (nota) {

            btn.classList.add('tiene-nota');

            const preview = nota.length > 14 ? nota.substring(0, 12) + '...' : nota;

            textSpan.innerHTML = `<i class="bi bi-check2 me-1"></i>${escapeHtml(preview)}`;

            btn.title = `Nota activa: ${nota}`;

        } else {

            btn.classList.remove('tiene-nota');

            textSpan.innerText = 'Nota';

            btn.title = 'Agregar nota o instrucción especial';

        }

    }

}



// Modificar cantidad con botones (+) y (-)

function cambiarCantidad(id, delta) {

    cantidades[id] = Math.max(0, (cantidades[id] || 0) + delta);

    if (cantidades[id] <= 0) {
        delete pesosBalanzaCajero[id];
    }

    const qtyElement = document.getElementById('qty-' + id);

    if (qtyElement) {

        qtyElement.innerText = cantidades[id];

    }

    actualizarResumen();

}



// Redondeo de efectivo: 1 a 5 baja, 6 a 9 sube. Conserva la regla comercial de la promo con moneda física.

function calcularRedondeoChile(monto, metodo, tienePromoMoneda = false) {

    const m = Math.round(Number(monto) || 0);

    if (metodo !== 'EFECTIVO' || m === 0 || m <= 5 || tienePromoMoneda) return { final: m, ajuste: 0 };

    const resto = m % 10;

    if (resto === 0) return { final: m, ajuste: 0 };

    if (resto <= 5) return { final: m - resto, ajuste: -resto };

    return { final: m + (10 - resto), ajuste: 10 - resto };

}



function formatearMoneda(valor) {
    if (typeof window !== 'undefined' && window.SafariUtils && typeof window.SafariUtils.formatearMoneda === 'function') {
        return window.SafariUtils.formatearMoneda(valor);
    }
    return '$' + Number(valor || 0).toLocaleString('es-CL');
}



function calcularSubtotalItemJS(prod, qty) {

    const base = Number(prod.precio_base || prod.precio || 0);

    let subtotal = 0;

    let promoTexto = '';

    let ahorro = 0;



    if (prod.tipo_oferta === '3X2') {

        const g3 = Math.floor(qty / 3);

        const r3 = qty % 3;

        subtotal = (g3 * 2 + r3) * base;

        ahorro = (qty * base) - subtotal;

        if (g3 > 0) promoTexto = `Promo 3x2 (${g3} gratis)`;

    } else if (prod.tipo_oferta === '2X1') {

        const g2 = Math.floor(qty / 2);

        const r2 = qty % 2;

        subtotal = (g2 + r2) * base;

        ahorro = (qty * base) - subtotal;

        if (g2 > 0) promoTexto = `Promo 2x1 (${g2} gratis)`;

    } else if (prod.tipo_oferta === 'SEGUNDA_1') {
        const p2 = Number(prod.precio_oferta !== null && prod.precio_oferta !== undefined ? prod.precio_oferta : 1);
        const pares = Math.floor(qty / 2);
        const resto = qty % 2;
        const lim = Number(prod.limite_oferta_por_ticket || 0);
        let paresPromo = pares;
        let paresNormal = 0;
        if (lim > 0 && pares > lim) {
            paresPromo = lim;
            paresNormal = pares - lim;
        }
        subtotal = (paresPromo * (base + p2)) + (paresNormal * 2 * base) + (resto * base);
        ahorro = (qty * base) - subtotal;
        if (paresPromo > 0) {
            promoTexto = `Promo 2da a $${p2}` + (lim > 0 ? ` (máx ${lim})` : '');
        }

    } else if (prod.tipo_oferta === 'PRECIO_FIJO' && prod.precio_oferta) {

        subtotal = qty * Number(prod.precio_oferta);

        ahorro = (qty * base) - subtotal;

        promoTexto = `Precio Rebajado`;

    } else if (prod.tipo_oferta === 'DESCUENTO_PCT' && prod.descuento_pct > 0) {
        const pct = Math.min(100, Math.max(0, Number(prod.descuento_pct || 0)));
        const factor = (100 - pct) / 100;
        subtotal = Math.max(0, Math.round(qty * (base * factor)));
        ahorro = Math.max(0, (qty * base) - subtotal);
        promoTexto = `${Math.round(pct)}% Dcto.`;

    } else if (prod.tipo_oferta === 'SEGUNDA_PCT') {
        const pct = Number(prod.descuento_pct || 50);
        const p2 = Math.round(base * (1 - (pct / 100)));
        const pares = Math.floor(qty / 2);
        const resto = qty % 2;
        const lim = Number(prod.limite_oferta_por_ticket || 0);
        let paresPromo = pares;
        let paresNormal = 0;
        if (lim > 0 && pares > lim) {
            paresPromo = lim;
            paresNormal = pares - lim;
        }
        subtotal = (paresPromo * (base + p2)) + (paresNormal * 2 * base) + (resto * base);
        ahorro = Math.max(0, (qty * base) - subtotal);
        if (paresPromo > 0) {
            promoTexto = `Promo 2da al ${Math.round(pct)}%` + (lim > 0 ? ` (máx ${lim})` : '');
        }

    } else if (prod.tipo_oferta === 'LLEVA_2_POR') {
        const packPrecio = Number(prod.precio_oferta || Math.round(base * 1.5));
        const pares = Math.floor(qty / 2);
        const resto = qty % 2;
        const lim = Number(prod.limite_oferta_por_ticket || 0);
        let paresPromo = pares;
        let paresNormal = 0;
        if (lim > 0 && pares > lim) {
            paresPromo = lim;
            paresNormal = pares - lim;
        }
        subtotal = (paresPromo * packPrecio) + (paresNormal * 2 * base) + (resto * base);
        ahorro = Math.max(0, (qty * base) - subtotal);
        if (paresPromo > 0) {
            promoTexto = `Pack 2 por $${packPrecio.toLocaleString('es-CL')}` + (lim > 0 ? ` (máx ${lim})` : '');
        }

    } else if (prod.tipo_oferta === 'CANTIDAD_MINIMA') {
        const minCant = Number(prod.cantidad_minima_oferta || 2);
        const precioUnit = Number(prod.precio_oferta || base);
        if (qty >= minCant) {
            subtotal = qty * precioUnit;
            ahorro = Math.max(0, (qty * base) - subtotal);
            promoTexto = `Precio x Vol (${qty} un. a $${precioUnit.toLocaleString('es-CL')})`;
        } else {
            subtotal = qty * base;
            ahorro = 0;
            promoTexto = `(Mín. ${minCant} un. para $${precioUnit.toLocaleString('es-CL')})`;
        }

    } else {

        subtotal = qty * Number(prod.precio);

    }

    return { subtotal, promoTexto, ahorro };

}



// Actualizar panel lateral en vivo

function aplicaConvenioInstitucional(id) {
    return convenioActivo?.tipo === 'CONVENIO_INSTITUCIONAL' && Number(id) === Number(convenioActivo.producto_id);
}

function ahorroConvenioLinea(id, cantidad, subtotal, balanza) {
    if (!aplicaConvenioInstitucional(id)) return 0;
    const tarifa = Number(convenioActivo.precio_convenio || 0);
    const unitario = balanza ? Math.max(1, Math.round(tarifa * balanza.gramos / 1000)) : tarifa;
    return Math.max(0, subtotal - (unitario * cantidad));
}

function calcularLineaEfectivaPos(id, qty) {
    const prod = productos[id];
    const q = Number(qty || 0);
    if (!prod || q <= 0) {
        return {
            subtotalCatalogo: 0,
            subtotalEfectivo: 0,
            ahorroConvenio: 0,
            esBalanza: false,
            promoTexto: '',
            ahorroPromo: 0,
            balanzaItem: null,
        };
    }
    const balanzaItem = pesosBalanzaCajero[id] || null;
    const calc = balanzaItem
        ? { subtotal: balanzaItem.precioCalculado * q, promoTexto: `Balanza ${balanzaItem.gramos}g`, ahorro: 0 }
        : calcularSubtotalItemJS(prod, q);
    let subtotalCatalogo = calc.subtotal;
    let subtotalEfectivo = calc.subtotal;
    let ahorroConvenio = 0;

    if (aplicaConvenioInstitucional(id)) {
        const tarifa = Number(convenioActivo.precio_convenio || 0);
        const unitario = balanzaItem ? Math.max(1, Math.round(tarifa * balanzaItem.gramos / 1000)) : tarifa;
        const subtotalConv = Math.round(unitario * q);
        if (subtotalConv <= subtotalCatalogo) {
            ahorroConvenio = subtotalCatalogo - subtotalConv;
        } else {
            subtotalCatalogo = subtotalConv;
            ahorroConvenio = 0;
        }
        subtotalEfectivo = subtotalConv;
    }

    return {
        subtotalCatalogo,
        subtotalEfectivo,
        ahorroConvenio,
        esBalanza: Boolean(balanzaItem),
        promoTexto: aplicaConvenioInstitucional(id) && !balanzaItem ? '' : calc.promoTexto,
        ahorroPromo: aplicaConvenioInstitucional(id) ? 0 : calc.ahorro || 0,
        balanzaItem,
    };
}

function _calcularBaseOfertaPos(op, baseParaDesc) {
    const segunda = op.tipo_campana === 'SEGUNDA_UNIDAD';
    if (segunda && op.precio_segunda_unidad == null) return 0;
    if (!segunda && !op.producto_especifico_id && !op.categoria_aplicable_id) {
        return Math.max(0, baseParaDesc);
    }
    let montoObjetivo = 0;
    for (const [id, qty] of Object.entries(cantidades)) {
        const q = Number(qty || 0);
        if (q <= 0 || !productos[id]) continue;
        const prod = productos[id];
        if (op.producto_especifico_id && Number(prod.id) !== Number(op.producto_especifico_id)) continue;
        if (op.categoria_aplicable_id && Number(prod.categoria_id) !== Number(op.categoria_aplicable_id)) continue;
        const linea = calcularLineaEfectivaPos(id, q);
        if (segunda) {
            const pares = Math.floor(q / 2);
            if (!pares) continue;
            const objetivo = (q - pares) * Number(prod.precio_base ?? prod.precio) + pares * op.precio_segunda_unidad;
            montoObjetivo += Math.max(0, linea.subtotalEfectivo - objetivo);
        } else {
            montoObjetivo += linea.subtotalEfectivo;
        }
    }
    return Math.min(Math.max(0, baseParaDesc), Math.max(0, montoObjetivo));
}

function calcularDescuentoOfertaPos(baseParaDesc, metodoParaPromo) {
    let descMedioPago = 0;
    let ofertaMedioPagoAplicada = null;
    if (baseParaDesc > 0 && Array.isArray(ofertasPos)) {
        for (const op of ofertasPos) {
            if (op.medio_pago_requerido === 'TODOS' || op.medio_pago_requerido === metodoParaPromo) {
                const baseCamp = _calcularBaseOfertaPos(op, baseParaDesc);
                if (baseCamp <= 0) continue;
                if (op.monto_minimo_compra > 0 && baseParaDesc < op.monto_minimo_compra) {
                    continue;
                }
                let candDesc = op.tipo_campana === 'SEGUNDA_UNIDAD'
                    ? Math.round(baseCamp)
                    : Math.round(baseCamp * (op.descuento_porcentaje / 100));
                if (op.tope_descuento_clp > 0 && candDesc > op.tope_descuento_clp) {
                    candDesc = op.tope_descuento_clp;
                }
                candDesc = Math.min(Math.max(0, candDesc), baseCamp);
                if (candDesc > descMedioPago) {
                    descMedioPago = candDesc;
                    ofertaMedioPagoAplicada = op;
                }
            }
        }
    }
    return { descMedioPago, ofertaMedioPagoAplicada };
}

function tieneLineaPromoMonedaFisicaPos(esDescFuncionario) {
    if (esDescFuncionario) return false;
    return Object.entries(cantidades).some(([prodId, qty]) => {
        const q = Number(qty || 0);
        if (q <= 0) return false;
        const p = productos[prodId];
        if (!p) return false;
        const bal = pesosBalanzaCajero[prodId];
        if (aplicaConvenioInstitucional(prodId)) {
            const tarifa = Number(convenioActivo.precio_convenio);
            const unitario = bal ? Math.max(1, Math.round(tarifa * bal.gramos / 1000)) : tarifa;
            return unitario === 1 || unitario === 5;
        }
        if (bal) {
            return bal.precioCalculado === 1 || bal.precioCalculado === 5;
        }
        if (p.tipo_oferta === 'SEGUNDA_1') {
            const p2 = Number(p.precio_oferta !== null && p.precio_oferta !== undefined ? p.precio_oferta : 1);
            return q >= 2 && (p2 === 1 || p2 === 5);
        }
        if (p.tipo_oferta === 'PRECIO_FIJO') {
            const pf = Number(p.precio_oferta);
            return pf === 1 || pf === 5;
        }
        if (p.tipo_oferta === 'CANTIDAD_MINIMA') {
            const minCant = Number(p.cantidad_minima_oferta || 2);
            const po = Number(p.precio_oferta);
            return q >= minCant && (po === 1 || po === 5);
        }
        const precioUnit = Number(p.precio || 0);
        return precioUnit === 1 || precioUnit === 5;
    });
}

function calcularBonificacionConvenio(subtotal, ahorroInstitucional) {
    if (!convenioActivo) return 0;
    switch (convenioActivo.tipo_beneficio) {
        case 'DESAYUNO_INCLUIDO': return subtotal;
        case 'DESCUENTO_PORCENTAJE': return Math.round(subtotal * convenioActivo.valor_descuento / 100);
        case 'DESCUENTO_MONTO': return Math.min(subtotal, Math.round(convenioActivo.valor_descuento));
        default: return Math.max(0, ahorroInstitucional);
    }
}

function actualizarResumen() {

    let total = 0;
    let ahorroInstitucional = 0;

    let totalItems = 0;

    const lista = document.getElementById('listaItemsPedido');

    lista.innerHTML = '';



    let tieneItems = false;



    for (const [id, qty] of Object.entries(cantidades)) {

        if (qty > 0 && productos[id]) {

            tieneItems = true;

            totalItems += qty;

            const prod = productos[id];
            const linea = calcularLineaEfectivaPos(id, qty);
            const balanzaItem = linea.balanzaItem;
            const subtotal = linea.subtotalCatalogo;

            total += subtotal;
            ahorroInstitucional += linea.ahorroConvenio;



            const notaProd = notasProductosCajero[id] || '';

            const row = document.createElement('div');

            row.className = 'order-item-row d-flex justify-content-between align-items-center';

            row.innerHTML = `

                <div style="max-width: 68%; min-width: 0;">

                    <div class="fw-bold text-dark" style="font-size: 0.9rem;">${escapeHtml(prod.nombre)}</div>

                    ${linea.promoTexto ? `

                        <div class="badge ${linea.esBalanza ? 'bg-info text-dark' : 'bg-danger text-white'} mb-1" style="font-size: 0.72rem;">

                            <i class="bi ${linea.esBalanza ? 'bi-speedometer2' : 'bi-fire'} me-1"></i>${escapeHtml(linea.promoTexto)}${linea.ahorroPromo > 0 ? ` (Ahorro: ${formatearMoneda(linea.ahorroPromo)})` : ''}

                        </div>

                    ` : ''}

                    ${notaProd ? `

                        <div class="order-item-nota">

                            <strong class="text-danger">* NOTA:</strong> ${escapeHtml(notaProd)}

                        </div>

                    ` : ''}

                    <small class="text-muted">${balanzaItem ? `${qty} x ${balanzaItem.gramos}g (${formatearMoneda(prod.precio_base || prod.precio)}/kg)` : `${qty} x ${formatearMoneda(aplicaConvenioInstitucional(id) && linea.ahorroConvenio === 0 ? Math.round(linea.subtotalEfectivo / qty) : prod.precio)}`}</small>

                </div>

                <div class="text-end">

                    <span class="fw-bold text-danger d-block">${formatearMoneda(subtotal)}</span>

                    <div>

                        <button type="button" class="btn btn-sm btn-link text-muted p-0 ms-2" data-cart-qty-id="${id}" data-cart-qty-delta="-1" title="Restar" aria-label="Restar ${escapeHtml(prod.nombre)}">

                            <i class="bi bi-dash-circle fs-5" aria-hidden="true"></i>

                        </button>

                        <button type="button" class="btn btn-sm btn-link text-warning-emphasis p-0 ms-1" data-cart-qty-id="${id}" data-cart-qty-delta="1" title="Sumar" aria-label="Sumar ${escapeHtml(prod.nombre)}">

                            <i class="bi bi-plus-circle fs-5" aria-hidden="true"></i>

                        </button>

                    </div>

                </div>

            `;

            lista.appendChild(row);

        }

    }



    if (!tieneItems) {

        lista.innerHTML = `

            <div class="text-center text-muted py-4" id="emptyCartMessage">

                <i class="bi bi-cart-x fs-1 text-secondary opacity-50"></i>

                <p class="mt-2 mb-0 small">El pedido está vacío.</p>

                <span class="text-muted" style="font-size: 0.75rem;">Agrega alimentos o bebidas usando los botones (+).</span>

            </div>

        `;

    }



    const chkFunc = document.getElementById('chkDescuentoFuncionario');
    const esDescFuncionario = Boolean(chkFunc && chkFunc.checked);

    let totalBaseLista = 0;
    let montoDescFuncionario = 0;
    if (esDescFuncionario && total > 0) {
        const resFunc = calcularTotalesDescuentoFuncionarioPos();
        totalBaseLista = resFunc.baseLista;
        montoDescFuncionario = resFunc.descuento;
        document.getElementById('subtotalDisplay').innerText = formatearMoneda(totalBaseLista);
    } else {
        document.getElementById('subtotalDisplay').innerText = formatearMoneda(total);
    }

    const filaDescFunc = document.getElementById('filaDescuentoFuncionario');
    const montoDescFuncSpan = document.getElementById('montoDescuentoFuncionario');
    if (esDescFuncionario && total > 0) {
        if (filaDescFunc && montoDescFuncSpan) {
            filaDescFunc.classList.remove('d-none');
            filaDescFunc.classList.add('d-flex');
            if (montoDescFuncionario > 0) {
                filaDescFunc.classList.remove('text-warning-emphasis');
                filaDescFunc.classList.add('text-primary');
                montoDescFuncSpan.innerText = `-${formatearMoneda(montoDescFuncionario)}`;
            } else {
                filaDescFunc.classList.remove('text-primary');
                filaDescFunc.classList.add('text-warning-emphasis');
                montoDescFuncSpan.innerText = 'Sin beneficio (-$0)';
            }
        }
    } else if (filaDescFunc) {
        filaDescFunc.classList.add('d-none');
        filaDescFunc.classList.remove('d-flex', 'text-warning-emphasis');
        filaDescFunc.classList.add('text-primary');
    }

    // Cálculo de Descuento Huésped / Cabaña QR (Tarea 7)

    const montoBonificado = esDescFuncionario ? 0 : Math.max(0, calcularBonificacionConvenio(total, ahorroInstitucional));

    const filaDesc = document.getElementById('filaDescuentoConvenio');

    const montoDescSpan = document.getElementById('montoDescuentoConvenio');



    if (!esDescFuncionario && convenioActivo && total > 0 && (convenioActivo.tipo !== 'CONVENIO_INSTITUCIONAL' || montoBonificado > 0)) {

        if (filaDesc && montoDescSpan) {

            filaDesc.classList.remove('d-none');

            filaDesc.classList.add('d-flex');

            montoDescSpan.innerText = `-${formatearMoneda(montoBonificado)}`;

        }

    } else if (filaDesc) {

        filaDesc.classList.add('d-none');

        filaDesc.classList.remove('d-flex');

    }



    const modalidadActiva = document.querySelector('input[name="pos_modalidad"]:checked')?.value || 'VENTA_RAPIDA';

    const modoCobroMesa = modalidadActiva === 'MESA'

        ? (document.querySelector('input[name="pos_modo_cuenta"]:checked')?.value || 'PAGADA')

        : 'PAGADA';



    const bloqueMetodo = document.getElementById('bloqueMetodoPagoPOS');

    const btnCobro = document.getElementById('btnProcesarCobroPOS');

    if (modoCobroMesa === 'ABIERTA') {

        if (bloqueMetodo) bloqueMetodo.classList.add('d-none');

        if (btnCobro && !btnCobro.disabled) {

            btnCobro.innerHTML = '<i class="bi bi-send-check-fill me-2"></i>Enviar Pedido a Salón y Cocina/Barra';

        }

    } else {

        if (bloqueMetodo) bloqueMetodo.classList.remove('d-none');

        if (btnCobro && !btnCobro.disabled) {

            btnCobro.innerHTML = '<i class="bi bi-cash-coin me-2"></i>Cobrar y Enviar a Cocina/Barra';

        }

    }



    const metodoSeleccionado = modoCobroMesa === 'ABIERTA'
        ? 'EFECTIVO'
        : (document.querySelector('input[name="pos_metodo_pago"]:checked')?.value || 'EFECTIVO');

    // Descuento reactivo por medio de pago o convenio tarjeta
    const subtotalDespuesFunc = esDescFuncionario ? Math.max(0, totalBaseLista - montoDescFuncionario) : total;
    const baseParaDesc = Math.max(0, subtotalDespuesFunc - montoBonificado);
    const { descMedioPago, ofertaMedioPagoAplicada } = esDescFuncionario
        ? { descMedioPago: 0, ofertaMedioPagoAplicada: null }
        : calcularDescuentoOfertaPos(baseParaDesc, modoCobroMesa === 'ABIERTA' ? null : metodoSeleccionado);

    const filaDescTarjeta = document.getElementById('filaDescuentoTarjeta');
    const labelDescTarjeta = document.getElementById('labelDescuentoTarjeta');
    const montoDescTarjeta = document.getElementById('montoDescuentoTarjeta');

    if (descMedioPago > 0 && ofertaMedioPagoAplicada) {
        if (filaDescTarjeta && montoDescTarjeta) {
            filaDescTarjeta.classList.remove('d-none');
            filaDescTarjeta.classList.add('d-flex');
            if (labelDescTarjeta) {
                const nombreCorto = ofertaMedioPagoAplicada.banco_convenio || ofertaMedioPagoAplicada.nombre || 'Promo';
                const beneficio = ofertaMedioPagoAplicada.tipo_campana === 'SEGUNDA_UNIDAD'
                    ? `2ª a ${formatearMoneda(ofertaMedioPagoAplicada.precio_segunda_unidad)}`
                    : `${ofertaMedioPagoAplicada.descuento_porcentaje}%`;
                labelDescTarjeta.innerText = `Promo ${nombreCorto} (${beneficio}):`;
            }
            montoDescTarjeta.innerText = `-${formatearMoneda(descMedioPago)}`;
        }
    } else if (filaDescTarjeta) {
        filaDescTarjeta.classList.add('d-none');
        filaDescTarjeta.classList.remove('d-flex');
    }

    const baseConsumoAfecto = Math.max(0, subtotalDespuesFunc - montoBonificado - descMedioPago);
    const netoAfecto = Math.round(baseConsumoAfecto / 1.19);
    const iva19 = Math.round(baseConsumoAfecto * 19 / 119);
    const montoPropinaPos = Math.round(baseConsumoAfecto * (posPorcentajePropina / 100));
    const totalConPropina = baseConsumoAfecto + montoPropinaPos;

    const elNeto = document.getElementById('posNetoTxt');
    const elIva = document.getElementById('posIvaTxt');
    const elProp = document.getElementById('posPropinaTxt');
    if (elNeto) elNeto.innerText = formatearMoneda(netoAfecto);
    if (elIva) elIva.innerText = formatearMoneda(iva19);
    if (elProp) elProp.innerText = `+${formatearMoneda(montoPropinaPos)}`;

    const totalFinalPagar = totalConPropina;



    // Detección de promo con monedas físicas de $1 o $5 pesos (excluida cuando aplica Descuento Trabajador)
    const tienePromoMoneda = tieneLineaPromoMonedaFisicaPos(esDescFuncionario);

    const resRedondeo = modoCobroMesa === 'ABIERTA'
        ? { final: totalFinalPagar, ajuste: 0 }
        : calcularRedondeoChile(totalFinalPagar, metodoSeleccionado, tienePromoMoneda);

    const boxRedondeo = document.getElementById('boxRedondeoPOS');

    const txtRedondeo = document.getElementById('txtRedondeoPOS');



    document.getElementById('totalActualDisplay').innerText = formatearMoneda(resRedondeo.final);



    if (boxRedondeo && txtRedondeo) {

        if (modoCobroMesa === 'PAGADA' && tienePromoMoneda && metodoSeleccionado === 'EFECTIVO' && total > 0) {

            boxRedondeo.classList.remove('d-none');

            txtRedondeo.innerHTML = `<i class="bi bi-coin text-warning-emphasis me-1" aria-hidden="true"></i> <strong>Promo Moneda Física:</strong> Cobro exacto sin redondeo. Recibir moneda física de $1 o $5 en caja.`;

        } else if (modoCobroMesa === 'PAGADA' && metodoSeleccionado === 'EFECTIVO' && total > 0 && resRedondeo.ajuste !== 0) {

            boxRedondeo.classList.remove('d-none');

            txtRedondeo.innerText = `Ajuste Ley 20.956: ${resRedondeo.ajuste > 0 ? '+' : ''}$${resRedondeo.ajuste} CLP (Efectivo)`;

        } else {

            boxRedondeo.classList.add('d-none');

        }

    }



    document.getElementById('itemCountBadge').innerText = totalItems + (totalItems === 1 ? ' ítem' : ' ítems');



    // Actualizar barra flotante para tabletas y smartphones

    const mobTotal = document.getElementById('mobileComandaTotal');

    const mobLabel = document.getElementById('mobileComandaMesa');

    const selectMesa = document.getElementById('pos_mesa_id');
    const opcionMesaActual = selectMesa && selectMesa.options && selectMesa.selectedIndex > 0
        ? selectMesa.options[selectMesa.selectedIndex]
        : null;

    const avisoReserva = document.getElementById('avisoMesaReservadaPos');
    if (avisoReserva && avisoReserva.classList) {
        const esReservada = Boolean(
            modalidadActiva === 'MESA'
            && opcionMesaActual
            && (String(opcionMesaActual.dataset?.estado || '').toUpperCase() === 'RESERVADA' || /\bReservada\b/i.test(opcionMesaActual.textContent || ''))
        );
        avisoReserva.classList.toggle('d-none', !esReservada);
    }

    const textoUbicacion = (modalidadActiva === 'MESA' && opcionMesaActual)

        ? opcionMesaActual.text.split('(')[0].trim()

        : 'Mostrador';

    if (mobTotal) mobTotal.innerText = formatearMoneda(resRedondeo.final);

    if (mobLabel) mobLabel.innerText = `${textoUbicacion} • ${totalItems} ` + (totalItems === 1 ? 'ítem' : 'ítems');

}



function scrollHaciaComanda() {
    if (typeof window !== 'undefined' && typeof window.SafariUtils?.scrollHaciaComanda === 'function') {
        return window.SafariUtils.scrollHaciaComanda('.order-summary-panel');
    }
    const panel = document.querySelector('.order-summary-panel');
    if (panel) {
        panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
}



// Consumo Interno del Personal / Fiado (RF10)

function abrirModalConsumoInterno() {

    const tienePesajeBalanza = Object.entries(cantidades).some(([id, qty]) => qty > 0 && Boolean(pesosBalanzaCajero[id]));
    if (tienePesajeBalanza) {
        if (typeof Swal !== 'undefined') {
            Swal.fire('No compatible con Consumo Interno', 'Los productos pesados en balanza no aplican para consumo interno. Quita el pesaje o ingrésalos como unidades normales.', 'warning');
        } else {
            alert('Los productos pesados en balanza no aplican para consumo interno.');
        }
        return;
    }

    let total = 0;

    let itemsCount = 0;

    let itemsHtml = '';



    for (const [id, qty] of Object.entries(cantidades)) {

        if (qty > 0 && productos[id]) {

            const prod = productos[id];

            const precioBaseOficial = Number(prod.precio_base ?? prod.precio ?? 0);

            const sub = precioBaseOficial * qty;

            total += sub;

            itemsCount += qty;

            itemsHtml += `<div class="d-flex justify-content-between py-1 border-bottom border-light">

                <span>${qty}x ${escapeHtml(prod.nombre)}</span>

                <span class="fw-bold">${formatearMoneda(sub)}</span>

            </div>`;

        }

    }



    if (itemsCount === 0) {

        swalWarningBootstrap.fire({

            title: "Pedido vacío",

            text: "Agrega al menos un producto antes de registrar un consumo interno.",

            icon: "warning",

            confirmButtonText: "Entendido"

        });

        return;

    }



    document.getElementById('consumoCantItems').innerText = `${itemsCount} ítems`;

    document.getElementById('consumoListaItems').innerHTML = itemsHtml;

    document.getElementById('consumoTotalDisplay').innerText = formatearMoneda(total);



    const modalEl = document.getElementById('modalConsumoInterno');

    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);

    modal.show();

}



async function confirmarConsumoInterno() {

    const empleadoId = document.getElementById('consumoEmpleadoId').value;

    const tipoConsumo = document.getElementById('consumoTipo').value;

    const observaciones = document.getElementById('consumoObservaciones').value;



    if (!empleadoId) {

        swalWarningBootstrap.fire({

            title: "Colaborador requerido",

            text: "Debes seleccionar al colaborador beneficiario del consumo interno.",

            icon: "warning",

            confirmButtonText: "Aceptar"

        });

        return;

    }



    const items = [];

    for (const [id, qty] of Object.entries(cantidades)) {

        if (qty > 0 && productos[id]) {

            const prod = productos[id];

            items.push({

                id: id,

                nombre: prod.nombre,

                cantidad: qty,

                nota: notasProductosCajero[id] || ''

            });

        }

    }



    const btnConfirmar = document.getElementById('btnConfirmarConsumoInterno');

    btnConfirmar.disabled = true;

    btnConfirmar.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Registrando...';



    try {

        const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';

        const formData = new FormData();

        formData.append('empleado_id', empleadoId);

        formData.append('tipo_consumo', tipoConsumo);

        formData.append('observaciones', observaciones);

        formData.append('items_json', JSON.stringify(items));

        formData.append('csrfmiddlewaretoken', csrfToken);



        const response = await fetch((posConfig.urlRegistrarConsumoInterno || '/consumo-interno/registrar/'), {

            method: 'POST',

            body: formData,

            headers: {

                'X-CSRFToken': csrfToken,

                'X-Requested-With': 'XMLHttpRequest',

                'Accept': 'application/json'

            }

        });



        const ctCons = response.headers && typeof response.headers.get === 'function' ? (response.headers.get('content-type') || '') : 'application/json';
        if (response.status === 401 || !ctCons.includes('application/json')) {
            swalDangerBootstrap.fire({
                title: "Sesión expirada",
                text: "Tu sesión expiró o el servidor respondió inesperadamente. Recarga la página e inicia sesión.",
                icon: "warning",
                confirmButtonText: "Recargar"
            }).then(() => window.location.reload());
            return;
        }
        const data = await response.json();
        if (data.sesion_expirada) {
            swalDangerBootstrap.fire({
                title: "Sesión expirada",
                text: data.error || "Inicia sesión nuevamente.",
                icon: "warning",
                confirmButtonText: "Recargar"
            }).then(() => window.location.reload());
            return;
        }



        if (response.ok && data.ok) {

            const modalEl = document.getElementById('modalConsumoInterno');

            const modal = bootstrap.Modal.getInstance(modalEl);

            if (modal) modal.hide();



            swalWithBootstrapButtons.fire({

                title: "¡Consumo Registrado!",

                html: `<b>${escapeHtml(data.codigo_consumo)}</b> registrado para <b>${escapeHtml(data.empleado)}</b>.<br>
                    ${escapeHtml(data.tipo_consumo || tipoConsumo)} &middot; <b>${formatearMoneda(data.total)}</b><br>
                    ${tipoConsumo === 'FIADO' ? 'Pendiente de descuento por planilla.' : 'Sin descuento por planilla.'}<br>
                    <small class="text-muted">No se suma a la recaudación de caja.</small>`,

                icon: "success",
                timer: 4000,
                timerProgressBar: true,
                confirmButtonText: "Aceptar"

            });



            limpiarPedido();

            if (typeof window !== 'undefined' && window.SafariSyncBus) {
                window.SafariSyncBus.publish({ type: 'consumo_interno', tipo: 'consumo_interno' });
            }

        } else {

            swalDangerBootstrap.fire({

                title: "Error al registrar",

                text: data.error || "No se pudo procesar el consumo interno.",

                icon: "error",

                confirmButtonText: "Reintentar"

            });

        }

    } catch (err) {

        console.error(err);

        swalDangerBootstrap.fire({

            title: "Error de comunicación",

            text: "Ocurrió un error al contactar al servidor. Revisa tu conexión.",

            icon: "error",

            confirmButtonText: "Cerrar"

        });

    } finally {

        btnConfirmar.disabled = false;

        btnConfirmar.innerHTML = '<i class="bi bi-check2-circle me-1"></i> Confirmar y Registrar';

    }

}



// Limpiar el pedido

function limpiarPedido() {

    for (const id in cantidades) {

        cantidades[id] = 0;

        const qtyElement = document.getElementById('qty-' + id);

        if (qtyElement) qtyElement.innerText = '0';

    }

    notasProductosCajero = {};
    pesosBalanzaCajero = {};
    convenioActivo = null;
    posPorcentajePropina = 0;

    const inpConv = document.getElementById('inputCodigoConvenio');
    if (inpConv) inpConv.value = '';
    const badgeConv = document.getElementById('badgeConvenioEstado');
    if (badgeConv) {
        badgeConv.textContent = 'Sin aplicar';
        badgeConv.className = 'badge bg-secondary';
    }
    const infoConv = document.getElementById('infoConvenioBox');
    if (infoConv) infoConv.classList.add('d-none');
    const filaConv = document.getElementById('filaDescuentoConvenio');
    if (filaConv) {
        filaConv.classList.add('d-none');
        filaConv.classList.remove('d-flex');
    }

    const chkFunc = document.getElementById('chkDescuentoFuncionario');
    if (chkFunc) {
        chkFunc.checked = false;
        chkFunc.setAttribute('aria-expanded', 'false');
    }
    const boxFunc = document.getElementById('boxDescuentoFuncionario');
    if (boxFunc) boxFunc.classList.add('d-none');
    const selFunc = document.getElementById('selectFuncionarioDescuento');
    if (selFunc) selFunc.value = '';
    const boxSupFunc = document.getElementById('boxSupervisorDescFunc');
    if (boxSupFunc) boxSupFunc.classList.add('d-none');
    const supUserFunc = document.getElementById('inputSupervisorDescUser');
    if (supUserFunc) supUserFunc.value = '';
    const supPassFunc = document.getElementById('inputSupervisorDescPass');
    if (supPassFunc) supPassFunc.value = '';
    const filaDescFunc = document.getElementById('filaDescuentoFuncionario');
    if (filaDescFunc) {
        filaDescFunc.classList.add('d-none');
        filaDescFunc.classList.remove('d-flex');
    }

    document.querySelectorAll('#posTipButtonGroup button').forEach(b => {
        const esCero = b.getAttribute('data-pct') === '0';
        b.classList.toggle('active', esCero);
        b.classList.toggle('btn-success', esCero);
        b.classList.toggle('fw-bold', esCero);
        b.classList.toggle('btn-outline-secondary', !esCero);
    });

    document.querySelectorAll('.btn-nota-cajero').forEach(b => {

        b.classList.remove('tiene-nota');

        const span = b.querySelector('span');

        if (span) span.innerText = 'Nota';

    });

    actualizarResumen();

}



function cambiarModalidadOperativa(modalidad) {

    const selectorBox = document.getElementById('selectorMesaBox');

    const badgeTxt = document.getElementById('badgeModalidadTexto');

    if (modalidad === 'MESA') {

        if (selectorBox) selectorBox.classList.remove('d-none');

        if (badgeTxt) {

            badgeTxt.innerText = 'Consumo en Salón';

            badgeTxt.className = 'badge bg-danger-subtle text-danger border px-2 py-0';

        }

    } else {

        if (selectorBox) selectorBox.classList.add('d-none');

        const mesaSelect = document.getElementById('pos_mesa_id');

        if (mesaSelect) mesaSelect.value = '';

        const radioCobrarAhora = document.getElementById('modo_cobrar_ahora');

        if (radioCobrarAhora) radioCobrarAhora.checked = true;

        if (badgeTxt) {

            badgeTxt.innerText = 'Venta Rápida';

            badgeTxt.className = 'badge bg-secondary-subtle text-secondary border px-2 py-0';

        }

    }

    actualizarResumen();

}



// Procesar venta / pedido real contra SQLite y despachar inmediatamente a Cocina, Barra y Salón

async function procesarCobroPOS() {

    const modalidadCobro = document.querySelector('input[name="pos_modalidad"]:checked')?.value || 'VENTA_RAPIDA';

    const mesaIdCobro = document.getElementById('pos_mesa_id')?.value || '';

    const modoCuenta = modalidadCobro === 'MESA'

        ? (document.querySelector('input[name="pos_modo_cuenta"]:checked')?.value || 'PAGADA')

        : 'PAGADA';



    if (modalidadCobro === 'MESA' && !mesaIdCobro) {

        swalWarningBootstrap.fire({

            title: "Mesa Requerida (RF11.1)",

            text: "Debes elegir una mesa del salón para asignar el pedido.",

            icon: "warning",

            confirmButtonText: "Entendido"

        });

        return;

    }

    let confirmarReserva = false;
    if (modalidadCobro === 'MESA') {
        const selectMesaEl = document.getElementById('pos_mesa_id');
        const optMesaSel = selectMesaEl?.options && selectMesaEl.selectedIndex >= 0
            ? selectMesaEl.options[selectMesaEl.selectedIndex]
            : null;
        const estadoMesaSel = String(optMesaSel?.dataset?.estado || '').toUpperCase();
        const esMesaReservada = estadoMesaSel === 'RESERVADA'
            || /\bReservada\b/i.test(optMesaSel?.textContent || '');
        if (esMesaReservada) {
            if (typeof swalWarningBootstrap !== 'undefined') {
                const nombreMesaSel = (optMesaSel?.textContent || 'La mesa seleccionada').split('(')[0].trim();
                const resReserva = await swalWarningBootstrap.fire({
                    title: "Mesa Reservada",
                    text: `${nombreMesaSel} figura como RESERVADA. ¿Confirmas sentar a los comensales de la reserva y enviar el pedido?`,
                    icon: "question",
                    showCancelButton: true,
                    confirmButtonText: "Sí, confirmar reserva",
                    cancelButtonText: "Cancelar"
                });
                if (!resReserva.isConfirmed) {
                    return;
                }
            }
            confirmarReserva = true;
        }
    }



    let subtotalBruto = 0;
    let ahorroInstitucional = 0;

    const itemsPayload = [];

    for (const [id, qty] of Object.entries(cantidades)) {

        if (qty > 0 && productos[id]) {

            const prod = productos[id];
            const linea = calcularLineaEfectivaPos(id, qty);
            const balanzaItem = linea.balanzaItem;

            subtotalBruto += linea.subtotalCatalogo;

            const payloadItem = {

                producto_id: Number(id),

                nombre: prod.nombre,

                cantidad: qty,

                nota: notasProductosCajero[id] || ''

            };
            if (balanzaItem && balanzaItem.gramos > 0) {
                payloadItem.peso_gramos = balanzaItem.gramos;
            }
            itemsPayload.push(payloadItem);
            if (aplicaConvenioInstitucional(id)) {
                payloadItem.convenio_id = convenioActivo.convenio_id;
                ahorroInstitucional += linea.ahorroConvenio;
            }

        }

    }



    if (itemsPayload.length === 0) {

        swalWarningBootstrap.fire({

            title: "Pedido vacío",

            text: "Agrega al menos un alimento o bebida antes de procesar el pedido.",

            icon: "warning",

            confirmButtonText: "Entendido"

        });

        return;

    }



    const esDescFuncionario = Boolean(document.getElementById('chkDescuentoFuncionario')?.checked);
    const funcionarioId = document.getElementById('selectFuncionarioDescuento')?.value || '';
    const supUserFunc = (document.getElementById('inputSupervisorDescUser')?.value || '').trim();
    const supPassFunc = document.getElementById('inputSupervisorDescPass')?.value || '';

    if (esDescFuncionario) {
        if (convenioActivo) {
            swalWarningBootstrap.fire({
                title: "Beneficios no acumulables",
                text: "El Descuento Trabajador no puede combinarse con convenios.",
                icon: "warning",
                confirmButtonText: "Entendido"
            });
            return;
        }
        if (modalidadCobro === 'MESA' && modoCuenta === 'ABIERTA') {
            swalWarningBootstrap.fire({
                title: "Pago inmediato requerido",
                text: "El Descuento Trabajador se cobra en el momento en caja; no permite cuentas abiertas ni fiado.",
                icon: "warning",
                confirmButtonText: "Entendido"
            });
            return;
        }
        if (!funcionarioId) {
            swalWarningBootstrap.fire({
                title: "Colaborador requerido",
                text: "Selecciona al trabajador activo beneficiario del descuento.",
                icon: "warning",
                confirmButtonText: "Entendido"
            });
            return;
        }
        if (!posConfig.usuarioEsAdmin && Number(funcionarioId) === Number(posConfig.usuarioId) && (!supUserFunc || !supPassFunc)) {
            swalWarningBootstrap.fire({
                title: "Autorización requerida",
                text: "No puedes auto-aplicarte el Descuento Trabajador sin credenciales de Supervisor/Administrador.",
                icon: "warning",
                confirmButtonText: "Entendido"
            });
            return;
        }
        const checkFuncCarrito = calcularTotalesDescuentoFuncionarioPos();
        if (!checkFuncCarrito.algunItemBeneficiado) {
            swalWarningBootstrap.fire({
                title: "Productos sin beneficio",
                text: "Ninguno de los productos en el pedido tiene Descuento Trabajador habilitado.",
                icon: "warning",
                confirmButtonText: "Entendido"
            });
            return;
        }
    }

    const montoBonificado = esDescFuncionario ? 0 : Math.max(0, calcularBonificacionConvenio(subtotalBruto, ahorroInstitucional));

    const metodoCobro = modoCuenta === 'ABIERTA'
        ? 'EFECTIVO'
        : (document.querySelector('input[name="pos_metodo_pago"]:checked')?.value || 'EFECTIVO');
    const metodoParaPromo = modoCuenta === 'ABIERTA' ? null : metodoCobro;
    let subtotalParaCobro = subtotalBruto;
    if (esDescFuncionario) {
        subtotalParaCobro = calcularTotalesDescuentoFuncionarioPos().totalTrabajador;
    }
    const baseParaDesc = Math.max(0, subtotalParaCobro - montoBonificado);
    const { descMedioPago } = esDescFuncionario
        ? { descMedioPago: 0 }
        : calcularDescuentoOfertaPos(baseParaDesc, metodoParaPromo);

    const baseConsumoParaPropina = Math.max(0, subtotalParaCobro - montoBonificado - descMedioPago);
    const montoPropinaFinal = Math.round(baseConsumoParaPropina * (posPorcentajePropina / 100));

    const datosPedido = {
        itemsPayload,
        metodoCobro,
        modalidadCobro,
        mesaIdCobro,
        confirmarReserva,
        modoCuenta,
        montoBonificado,
        codigoConvenio: !esDescFuncionario && convenioActivo && convenioActivo.tipo !== 'CONVENIO_INSTITUCIONAL' ? (convenioActivo.codigoCompleto || convenioActivo.codigo || '') : '',
        subtotalBruto: subtotalParaCobro,
        porcentajePropina: posPorcentajePropina,
        montoPropina: montoPropinaFinal,
        descuentoFuncionario: esDescFuncionario,
        funcionarioId,
        supervisorUsername: supUserFunc,
        supervisorPassword: supPassFunc
    };

    // Si es pago electrónico con tarjeta, simular Terminal POS Bancario Transbank/Getnet (Cortana & Inspector Legal)
    if ((metodoCobro === 'DEBITO' || metodoCobro === 'CREDITO') && modoCuenta === 'PAGADA') {
        pedidoPendientePos = datosPedido;
        const totalTexto = document.getElementById('totalActualDisplay')?.innerText || '$0';
        abrirModalPosSimulado(metodoCobro, totalTexto);
        return;
    }

    await ejecutarDespachoTicketBackend(datosPedido);
}

let pedidoPendientePos = null;
let posSimTimers = [];
let posSimOperacionId = 0;
let posSimProcesando = false;

function cancelarTimersPosSimulado() {
    posSimTimers.forEach(timerId => clearTimeout(timerId));
    posSimTimers = [];
}

function resetearEstadoModalPosSimulado({ limpiarPendiente = false } = {}) {
    cancelarTimersPosSimulado();
    posSimOperacionId++;
    posSimProcesando = false;
    if (limpiarPendiente) {
        pedidoPendientePos = null;
    }
    const statusText = document.getElementById('posStatusText');
    if (statusText) {
        statusText.innerText = 'Esperando tarjeta del cliente (Chip o Contactless)...';
    }
    const btnSim = document.getElementById('btnSimularAcercarTarjeta');
    if (btnSim) {
        btnSim.disabled = false;
        btnSim.innerHTML = '<i class="bi bi-upc-scan me-1"></i> Simular Lectura de Tarjeta (Aprobada)';
    }
    const btnBypass = document.getElementById('btnBypassPosDocente');
    if (btnBypass) {
        btnBypass.disabled = false;
    }
}

function abrirModalPosSimulado(metodoCobro, montoTexto) {
    const modalEl = document.getElementById('modalPosBancarioSimulado');
    if (!modalEl) {
        if (pedidoPendientePos) {
            const datos = { ...pedidoPendientePos };
            pedidoPendientePos = null;
            ejecutarDespachoTicketBackend(datos);
        }
        return;
    }
    resetearEstadoModalPosSimulado({ limpiarPendiente: false });
    const txtTipo = document.getElementById('posTipoTarjetaTexto');
    if (txtTipo) {
        txtTipo.innerText = metodoCobro === 'CREDITO' ? 'CRÉDITO TRANSBANK' : 'DÉBITO REDCOMPRA';
    }
    const txtMonto = document.getElementById('posMontoDisplay');
    if (txtMonto) {
        txtMonto.innerText = (montoTexto || document.getElementById('totalActualDisplay')?.innerText || '$0') + ' CLP';
    }
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    modal.show();
}

function simularTransaccionPos() {
    if (!pedidoPendientePos || posSimProcesando) return;
    cancelarTimersPosSimulado();
    posSimProcesando = true;
    const opIdActual = ++posSimOperacionId;
    const statusText = document.getElementById('posStatusText');
    const btnSim = document.getElementById('btnSimularAcercarTarjeta');
    const btnBypass = document.getElementById('btnBypassPosDocente');
    if (btnSim) {
        btnSim.disabled = true;
        btnSim.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Leyendo Chip / Contactless...';
    }
    if (btnBypass) {
        btnBypass.disabled = true;
    }
    if (statusText) statusText.innerText = 'Leyendo Chip criptográfico EMV...';

    const t1 = setTimeout(() => {
        if (opIdActual !== posSimOperacionId || !pedidoPendientePos) return;
        if (statusText) statusText.innerText = 'Conectando con Servidor Transbank / Switch Bancario...';
        const t2 = setTimeout(() => {
            if (opIdActual !== posSimOperacionId || !pedidoPendientePos) return;
            const codAuth = 'AUTH-' + Math.floor(100000 + Math.random() * 900000);
            if (statusText) {
                statusText.innerHTML = `<strong class="text-lcd-green"><i class="bi bi-check-circle-fill me-1"></i> ¡Transacción Aprobada! Aut: #${codAuth}</strong>`;
            }
            const t3 = setTimeout(() => {
                if (opIdActual !== posSimOperacionId || !pedidoPendientePos) return;
                completarCobroPosExitoso();
            }, 600);
            posSimTimers.push(t3);
        }, 600);
        posSimTimers.push(t2);
    }, 500);
    posSimTimers.push(t1);
}

async function completarCobroPosExitoso() {
    cancelarTimersPosSimulado();
    posSimOperacionId++;
    posSimProcesando = false;
    const datos = pedidoPendientePos ? { ...pedidoPendientePos } : null;
    pedidoPendientePos = null;
    const modalEl = document.getElementById('modalPosBancarioSimulado');
    if (modalEl) {
        const instance = bootstrap.Modal.getInstance(modalEl);
        if (instance) instance.hide();
    }
    resetearEstadoModalPosSimulado({ limpiarPendiente: true });
    if (datos) {
        await ejecutarDespachoTicketBackend(datos);
    }
}

async function ejecutarDespachoTicketBackend(datos) {
    const { itemsPayload, metodoCobro, modalidadCobro, mesaIdCobro, modoCuenta, montoBonificado, subtotalBruto } = datos;
    const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';

    const btnCobro = document.getElementById('btnProcesarCobroPOS');
    if (btnCobro) {
        btnCobro.disabled = true;
        btnCobro.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span> Registrando y enviando a KDS...';
    }

    try {
        const formData = new FormData();
        formData.append('items_json', JSON.stringify(itemsPayload));
        formData.append('metodo_pago', metodoCobro);
        formData.append('modalidad', modalidadCobro);
        formData.append('mesa_id', mesaIdCobro);
        if (datos.confirmarReserva) {
            formData.append('confirmar_reserva', '1');
        }
        formData.append('modo_cuenta', modoCuenta);
        formData.append('monto_bonificado', String(montoBonificado));
        if (datos.codigoConvenio) {
            formData.append('codigo_convenio', datos.codigoConvenio);
        }
        if (datos.descuentoFuncionario) {
            formData.append('descuento_funcionario', '1');
            formData.append('funcionario_id', String(datos.funcionarioId || ''));
            if (datos.supervisorUsername) {
                formData.append('supervisor_username', datos.supervisorUsername);
            }
            if (datos.supervisorPassword) {
                formData.append('supervisor_password', datos.supervisorPassword);
            }
        }
        formData.append('porcentaje_propina', String(datos.porcentajePropina || 0));
        formData.append('monto_propina', String(datos.montoPropina || 0));
        if ((datos.montoPropina || 0) > 0) {
            formData.append('incluir_propina', '1');
        }
        formData.append('csrfmiddlewaretoken', csrfToken);

        const resp = await fetch((posConfig.urlCrearTicket || window.location.pathname), {
            method: 'POST',
            body: formData,
            headers: {
                'X-Requested-With': 'XMLHttpRequest',
                'Accept': 'application/json'
            }
        });

        const contentType = resp.headers.get('content-type') || '';
        let data = {};
        if (contentType.includes('application/json')) {
            try {
                data = await resp.json();
            } catch (jsonErr) {
                data = { ok: false, error: `Respuesta del servidor no válida (código HTTP ${resp.status}).` };
            }
        } else {
            data = { ok: false, sesion_expirada: resp.status === 401, error: 'Tu sesión expiró o el servidor respondió en formato inesperado. Recarga la página e inicia sesión.' };
        }

        if (resp.status === 401 || data.sesion_expirada) {
            swalDangerBootstrap.fire({
                title: "Sesión expirada",
                text: data.error || "Debes iniciar sesión nuevamente para emitir la comanda.",
                icon: "warning",
                confirmButtonText: "Ir al acceso"
            }).then(() => { window.location.reload(); });
            return;
        }

        if (!resp.ok || !data.ok) {
            swalDangerBootstrap.fire({
                title: "No se pudo emitir la comanda",
                text: data.error || "Verifica que tu caja esté habilitada e intenta nuevamente.",
                icon: "error",
                confirmButtonText: "Entendido"
            });
            return;
        }

        // Registrar beneficio QR de cabaña si aplica y no fue registrado atómicamente en crear_ticket
        if (datos.codigoConvenio && data.ticket_comprobante_id && montoBonificado > 0 && !data.convenio_aplicado_en_venta) {
            try {
                const qrData = new FormData();
                qrData.append('codigo', datos.codigoConvenio || convenioActivo.codigo || '');
                qrData.append('monto_original', subtotalBruto);
                qrData.append('monto_bonificado', montoBonificado);
                qrData.append('monto_pagado', Math.max(0, subtotalBruto - montoBonificado));
                if (data.ticket_comprobante_id) {
                    qrData.append('ticket_id', String(data.ticket_comprobante_id));
                }
                qrData.append('csrfmiddlewaretoken', csrfToken);
                const respConv = await fetch('/api/convenios/aplicar/', {
                    method: 'POST',
                    body: qrData,
                    headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
                });
                if (!respConv.ok) {
                    console.warn('No se pudo confirmar registro secundario de convenio QR:', respConv.status);
                }
            } catch (errConv) {
                console.warn('Error de red en registro secundario de convenio QR (venta ya emitida):', errConv);
            }
        }

        document.getElementById('modalTicketId').innerText = '#' + data.codigo_comanda;
        if (typeof window !== 'undefined' && window.SafariSyncBus) {
            window.SafariSyncBus.publish({ type: 'nueva_comanda' });
        }
        const elMetodoTxt = document.getElementById('modalMetodoPagoTexto');
        if (elMetodoTxt) {
            elMetodoTxt.innerText = data.modo_cuenta === 'ABIERTA' ? 'Pago al Final en Salón' : metodoCobro;
        }
        document.getElementById('modalTotalCobrado').innerText = formatearMoneda(data.total);

        const ticketsEmitidosStr = (data.tickets && data.tickets.length > 0)
            ? `<div class="mt-1 small text-dark">Tickets registrados: <strong>${escapeHtml(data.tickets.join(' • '))}</strong></div>`
            : '';

        document.getElementById('modalDestinoTexto').innerHTML = `
            Comanda <strong>#${escapeHtml(data.codigo_comanda)}</strong> (${escapeHtml(data.ubicacion || 'Mostrador')}) enviada en tiempo real a <strong>${escapeHtml(data.destino || 'Producción')}</strong>.
            ${ticketsEmitidosStr}
            ${data.aviso_impresion ? `<div class="alert alert-warning mt-2" role="alert">${escapeHtml(data.aviso_impresion)}</div>` : ''}
        `;

        const comandaBadge = document.getElementById('comandaBadge');
        if (comandaBadge && data.pedido_id) {
            comandaBadge.innerText = '#COM-' + String(Number(data.pedido_id) + 1).padStart(4, '0');
        }

        limpiarPedido();
        const modal = bootstrap.Modal.getOrCreateInstance(document.getElementById('modalCobro'));
        modal.show();

    } catch (err) {
        console.error(err);
        swalDangerBootstrap.fire({
            title: "Error de conexión",
            text: "No fue posible conectar con el servidor central. Intenta nuevamente.",
            icon: "error",
            confirmButtonText: "Cerrar"
        });
    } finally {
        if (btnCobro) {
            btnCobro.disabled = false;
            btnCobro.innerHTML = '<i class="bi bi-cash-coin me-2"></i>Cobrar y Enviar a Cocina/Barra';
        }
        actualizarResumen();
    }
}



function simularCobro() {

    return procesarCobroPOS();

}



// Filtrado por categoría

function filtrarCategoria(cat, element) {
    categoriaActual = cat;
    if (typeof window !== 'undefined' && typeof window.SafariUtils?.filtrarCategoria === 'function') {
        window.SafariUtils.filtrarCategoria(cat, element, { btnSelector: '.filter-pill', onFilter: aplicarFiltros });
    }
    if (!element || !element.classList.contains('active')) {
        document.querySelectorAll('.filter-pill').forEach(p => p.classList.remove('active'));
        if (element) element.classList.add('active');
    }
    aplicarFiltros();
}



function filtrarProductos() {

    aplicarFiltros();

}



function limpiarFiltroTexto() {

    document.getElementById('filtroTexto').value = '';

    aplicarFiltros();

}



function aplicarFiltros() {

    const texto = document.getElementById('filtroTexto').value.toLowerCase().trim();

    const items = document.querySelectorAll('.item-producto');

    let visibles = 0;



    items.forEach(item => {

        const cat = item.getAttribute('data-categoria');

        const nombre = item.getAttribute('data-nombre').toLowerCase();



        const coincideCategoria = (categoriaActual === 'todos' || cat === categoriaActual);

        const coincideTexto = (texto === '' || nombre.includes(texto));



        if (coincideCategoria && coincideTexto) {

            item.classList.remove('d-none');

            visibles++;

        } else {

            item.classList.add('d-none');

        }

    });



    const sinResultados = document.getElementById('sinResultados');

    if (visibles === 0) {

        sinResultados.classList.remove('d-none');

    } else {

        sinResultados.classList.add('d-none');

    }

}



document.addEventListener('DOMContentLoaded', () => {

    const filtroTexto = document.getElementById('filtroTexto');
    if (filtroTexto) {
        filtroTexto.addEventListener('input', filtrarProductos);
    }

    const btnLimpiarTexto = document.getElementById('btnLimpiarFiltroTexto');
    if (btnLimpiarTexto) {
        btnLimpiarTexto.addEventListener('click', limpiarFiltroTexto);
    }

    document.querySelectorAll('#posFilterCatGroup [data-filter-cat]').forEach(btn => {
        btn.addEventListener('click', () => {
            document.querySelectorAll('#posFilterCatGroup [data-filter-cat]').forEach(b => b.setAttribute('aria-pressed', 'false'));
            btn.setAttribute('aria-pressed', 'true');
            filtrarCategoria(btn.getAttribute('data-filter-cat'), btn);
        });
    });

    document.querySelectorAll('input[name="pos_modalidad"]').forEach(radio => {
        radio.addEventListener('change', () => cambiarModalidadOperativa(radio.value));
    });

    const selectMesaPos = document.getElementById('pos_mesa_id');
    if (selectMesaPos) {
        selectMesaPos.addEventListener('change', actualizarResumen);
    }

    document.querySelectorAll('input[name="pos_modo_cuenta"], input[name="pos_metodo_pago"]').forEach(radio => {
        radio.addEventListener('change', actualizarResumen);
    });

    const chkFuncPos = document.getElementById('chkDescuentoFuncionario');
    const selFuncPos = document.getElementById('selectFuncionarioDescuento');
    const boxFuncPos = document.getElementById('boxDescuentoFuncionario');
    const boxSupFuncPos = document.getElementById('boxSupervisorDescFunc');
    const actualizarVisibilidadSupFunc = () => {
        if (!boxSupFuncPos || !selFuncPos) return;
        const requiereSup = Boolean(
            chkFuncPos?.checked
            && selFuncPos.value
            && !posConfig.usuarioEsAdmin
            && Number(selFuncPos.value) === Number(posConfig.usuarioId)
        );
        boxSupFuncPos.classList.toggle('d-none', !requiereSup);
    };
    if (chkFuncPos) {
        chkFuncPos.addEventListener('change', () => {
            chkFuncPos.setAttribute('aria-expanded', chkFuncPos.checked ? 'true' : 'false');
            if (boxFuncPos) boxFuncPos.classList.toggle('d-none', !chkFuncPos.checked);
            actualizarVisibilidadSupFunc();
            actualizarResumen();
        });
    }
    if (selFuncPos) {
        selFuncPos.addEventListener('change', actualizarVisibilidadSupFunc);
    }

    document.querySelectorAll('#posTipButtonGroup [data-pct]').forEach(btn => {
        btn.addEventListener('click', () => cambiarPropinaPos(Number(btn.getAttribute('data-pct')), btn));
    });

    const listaItemsPedido = document.getElementById('listaItemsPedido');
    if (listaItemsPedido) {
        listaItemsPedido.addEventListener('click', (e) => {
            const btnQty = e.target.closest('[data-cart-qty-id]');
            if (btnQty) {
                cambiarCantidad(Number(btnQty.getAttribute('data-cart-qty-id')), Number(btnQty.getAttribute('data-cart-qty-delta')));
            }
        });
    }

    document.addEventListener('click', (e) => {
        const btnNota = e.target.closest('[data-nota-cajero-id]');
        if (btnNota) {
            abrirNotaCajeroModal(Number(btnNota.getAttribute('data-nota-cajero-id')), btnNota.getAttribute('data-nota-cajero-nombre') || '');
            return;
        }
        const btnQtyCatalog = e.target.closest('[data-qty-id]');
        if (btnQtyCatalog) {
            cambiarCantidad(Number(btnQtyCatalog.getAttribute('data-qty-id')), Number(btnQtyCatalog.getAttribute('data-qty-delta')));
            return;
        }
        const btnPosAction = e.target.closest('[data-pos-action]');
        if (btnPosAction) {
            const action = btnPosAction.getAttribute('data-pos-action');
            if (action === 'procesar-cobro') procesarCobroPOS();
            else if (action === 'abrir-consumo') abrirModalConsumoInterno();
            else if (action === 'abrir-balanza') abrirModalBalanzaDigital();
            else if (action === 'limpiar-pedido') limpiarPedido();
            else if (action === 'scroll-comanda') scrollHaciaComanda();
            else if (action === 'quitar-nota') quitarNotaCajero();
        }
    });

    const btnGuardarNota = document.getElementById('btnGuardarNotaCajero');
    if (btnGuardarNota) btnGuardarNota.addEventListener('click', guardarNotaCajero);

    const btnSimularPos = document.getElementById('btnSimularAcercarTarjeta');
    if (btnSimularPos) btnSimularPos.addEventListener('click', simularTransaccionPos);

    const btnBypassPos = document.getElementById('btnBypassPosDocente');
    if (btnBypassPos) btnBypassPos.addEventListener('click', completarCobroPosExitoso);

    const modalPosSimEl = document.getElementById('modalPosBancarioSimulado');
    if (modalPosSimEl) {
        modalPosSimEl.addEventListener('hide.bs.modal', () => {
            resetearEstadoModalPosSimulado({ limpiarPendiente: true });
        });
    }

    const btnConfirmarConsumo = document.getElementById('btnConfirmarConsumoInterno');
    if (btnConfirmarConsumo) btnConfirmarConsumo.addEventListener('click', confirmarConsumoInterno);

    const formConsumoInterno = document.getElementById('formConsumoInterno');
    if (formConsumoInterno) {
        formConsumoInterno.addEventListener('submit', (e) => {
            e.preventDefault();
            confirmarConsumoInterno();
        });
    }

    const inputNota = document.getElementById('notaCajeroTextoInput');

    if (inputNota) {

        inputNota.addEventListener('input', actualizarContadorNotaCajero);

        inputNota.addEventListener('keydown', (e) => {

            if (e.key === 'Enter' && !e.shiftKey) {

                e.preventDefault();

                guardarNotaCajero();

            }

        });

    }



    // Preseleccionar mesa si el Cajero ingresó desde el panel de Mesas en Salón (?mesa_id=...)

    const mesaPreId = String(posConfig.mesaPreseleccionadaId || '');

    if (mesaPreId) {

        const radioMesa = document.getElementById('modalidad_mesa');

        const selectMesa = document.getElementById('pos_mesa_id');

        if (radioMesa && selectMesa) {

            radioMesa.checked = true;

            cambiarModalidadOperativa('MESA');

            selectMesa.value = mesaPreId;

            actualizarResumen();

        }

    } else {

        actualizarResumen();

    }



    // Configuración universal para inputs de monto: limpiar 0 en focus y evitar ceros iniciales

    document.querySelectorAll('input[type="number"], .input-monto-limpio').forEach(input => {

        input.addEventListener('focus', function() {

            if (this.value === '0' || this.value === '') {

                this.value = '';

            } else {

                this.select();

            }

        });

        input.addEventListener('click', function() {

            if (this.value === '0') {

                this.value = '';

            } else {

                this.select();

            }

        });

        input.addEventListener('keydown', function(e) {

            if (this.value === '0' && e.key >= '0' && e.key <= '9') {

                this.value = '';

            }

        });

        input.addEventListener('input', function() {

            if (this.value && this.value.length > 1 && this.value.startsWith('0') && !this.value.includes('.')) {

                this.value = this.value.replace(/^0+(?=\d)/, '');

            }

        });

    });

});



// Lógica de Validación QR Huéspedes y Cabañas (Tarea 7)

document.getElementById('btnVerificarQR')?.addEventListener('click', verificarCodigoQR);

document.getElementById('inputCodigoConvenio')?.addEventListener('keypress', function(e) {

    if (e.key === 'Enter') {

        e.preventDefault();

        verificarCodigoQR();

    }

});



async function verificarCodigoQR() {

    const input = document.getElementById('inputCodigoConvenio');

    const codigo = input.value.trim();

    const badge = document.getElementById('badgeConvenioEstado');

    const infoBox = document.getElementById('infoConvenioBox');



    if (!codigo) {
        if (window.Swal) {
            window.Swal.fire({ icon: 'warning', title: 'Código requerido', text: 'Por favor ingresa o escanea un código QR o de barra.' });
        }
        return;
    }



    try {

        badge.className = 'badge bg-warning text-dark';

        badge.innerText = 'Consultando...';



        const resp = await fetch(`/api/convenios/verificar/?codigo=${encodeURIComponent(codigo)}`, {
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
        });

        const ct = resp.headers.get('content-type') || '';
        if (!ct.includes('application/json')) {
            throw new Error(`Respuesta inválida HTTP ${resp.status}`);
        }
        const data = await resp.json();



        infoBox.classList.remove('d-none');



        if (resp.ok && data.ok && data.puede_consumir) {

            convenioActivo = { ...data, codigoCompleto: codigo };

            badge.className = 'badge bg-success';

            badge.innerText = 'Válido y Aplicado';

            infoBox.className = 'mt-2 small p-2 rounded-2 border bg-success-subtle text-success border-success-subtle';

            infoBox.innerHTML = `
                <div class="fw-bold"><i class="bi bi-check-circle-fill me-1"></i>${escapeHtml(data.cabana || data.nombre_condicion || 'Convenio')} • ${escapeHtml(data.titular || data.producto_nombre || 'Autorizado')}</div>
                <div><strong>Beneficio:</strong> ${escapeHtml(data.tipo_display || data.mensaje || 'Convenio vigente')}</div>
                ${data.limite_diario ? `<div class="text-muted small">Consumos hoy: ${Number(data.consumos_hoy || 0)} de ${Number(data.limite_diario || 1)} permitidos.</div>` : ''}
            `;

            actualizarResumen();

        } else {

            convenioActivo = null;

            badge.className = 'badge bg-danger';

            badge.innerText = 'No Aplicable';

            infoBox.className = 'mt-2 small p-2 rounded-2 border bg-danger-subtle text-danger border-danger-subtle';

            infoBox.innerHTML = `<i class="bi bi-x-circle-fill me-1"></i>${escapeHtml(data.mensaje || data.error || 'Código no válido o límite diario alcanzado.')}`;

            actualizarResumen();

        }

    } catch (err) {

        badge.className = 'badge bg-danger';

        badge.innerText = 'Error';

        infoBox.classList.remove('d-none');

        infoBox.className = 'mt-2 small p-2 rounded-2 border bg-danger-subtle text-danger border-danger-subtle';

        infoBox.innerHTML = '<i class="bi bi-exclamation-triangle-fill me-1"></i>Error de conexión al verificar pase.';

    }

}



// Monitoreo de Crédito / Fiado del Colaborador en Tiempo Real
document.addEventListener('DOMContentLoaded', () => {
    const selectColab = document.getElementById('consumoEmpleadoId');
    if (selectColab) {
        selectColab.addEventListener('change', function() {
            const opt = this.options[this.selectedIndex];
            const box = document.getElementById('boxInfoCreditoColaborador');
            const txtSaldo = document.getElementById('txtSaldoColaborador');
            const badge = document.getElementById('badgeEstadoCredito');
            if (!box || !opt || !opt.value) {
                if (box) box.classList.add('d-none');
                return;
            }
            const saldo = Number(opt.dataset.saldo || 0);
            box.classList.remove('d-none');
            txtSaldo.innerText = '$' + saldo.toLocaleString('es-CL') + ' CLP';
            if (saldo >= 60000) {
                badge.className = 'badge bg-danger';
                badge.innerText = '⚠️ Alto Riesgo (Cercano a Límite $100k)';
            } else if (saldo >= 30000) {
                badge.className = 'badge bg-warning text-dark';
                badge.innerText = 'Moderado';
            } else if (saldo > 0) {
                badge.className = 'badge bg-info-subtle text-info-emphasis';
                badge.innerText = 'Bajo';
            } else {
                badge.className = 'badge bg-success-subtle text-success';
                badge.innerText = 'Al Día ($0)';
            }
        });
    }
});


// ==============================================================================
// Cortana & Atlas: Emulador de Balanza Digital Serial/USB (Buffet al Peso)
// ==============================================================================
function precioPesajePos(precioKg, gramos) {
    return precioKg > 0 && gramos > 0 ? Math.max(1, Math.round(precioKg * gramos / 1000)) : 0;
}

const BalanzaDigital = (() => {
    let pesoBrutoGramos = 0;
    let taraGramos = 0;
    let productoSeleccionadoId = null;
    let modalBalanzaInstance = null;

    function refrescarProductos() {
        const selectEl = document.getElementById('selectProductoBalanza');
        if (!selectEl) return;
        const prodList = Object.values(productos);
        if (prodList.length === 0) {
            selectEl.replaceChildren();
            productoSeleccionadoId = null;
            pesoBrutoGramos = taraGramos = 0;
            const slider = document.getElementById('sliderPesoBalanza');
            if (slider) slider.value = 0;
            actualizarDisplay();
            return;
        }
        const valorPrevio = selectEl.value ? String(selectEl.value) : (productoSeleccionadoId ? String(productoSeleccionadoId) : '');
        const existentes = new Map();
        Array.from(selectEl.options || []).forEach(opt => {
            if (opt.value) existentes.set(String(opt.value), opt);
        });
        const frag = document.createDocumentFragment();
        prodList.forEach(p => {
            const val = String(p.id);
            const texto = `${p.nombre} - $${Number(p.precio_base || 0).toLocaleString('es-CL')} CLP`;
            const existente = existentes.get(val);
            if (existente) {
                if (existente.textContent !== texto) existente.textContent = texto;
                frag.appendChild(existente);
            } else {
                const opt = document.createElement('option');
                opt.value = p.id;
                opt.textContent = texto;
                frag.appendChild(opt);
            }
        });
        selectEl.replaceChildren(frag);
        const sigueDisponible = valorPrevio && Boolean(productos[valorPrevio]);
        if (sigueDisponible) {
            selectEl.value = valorPrevio;
            productoSeleccionadoId = parseInt(valorPrevio, 10);
        } else if (valorPrevio) {
            // El producto pesado ya no está disponible. No transferir su peso a otro.
            selectEl.value = '';
            productoSeleccionadoId = null;
            pesoBrutoGramos = taraGramos = 0;
            const slider = document.getElementById('sliderPesoBalanza');
            if (slider) slider.value = 0;
        } else {
            productoSeleccionadoId = parseInt(selectEl.value, 10) || null;
        }
        actualizarDisplay();
    }

    function init() {
        const modalEl = document.getElementById('modalBalanzaDigital');
        if (!modalEl) return;

        // Poblar selector con productos
        const selectEl = document.getElementById('selectProductoBalanza');
        if (selectEl) {
            refrescarProductos();
            selectEl.addEventListener('change', (e) => {
                productoSeleccionadoId = parseInt(e.target.value, 10) || null;
                actualizarDisplay();
            });
        }

        // Botones de peso rápido
        document.querySelectorAll('.btn-peso-rapido').forEach(btn => {
            btn.addEventListener('click', () => {
                const delta = parseInt(btn.getAttribute('data-peso-g') || '0');
                pesoBrutoGramos = Math.min(50000, Math.max(0, pesoBrutoGramos + delta));
                document.getElementById('sliderPesoBalanza').value = pesoBrutoGramos;
                actualizarDisplay();
            });
        });

        // Slider manual fino
        const slider = document.getElementById('sliderPesoBalanza');
        if (slider) {
            slider.addEventListener('input', (e) => {
                pesoBrutoGramos = parseInt(e.target.value);
                actualizarDisplay();
            });
        }

        // Tarar (descontar plato actual)
        document.getElementById('btnBalanzaTarar')?.addEventListener('click', () => {
            taraGramos = pesoBrutoGramos;
            actualizarDisplay();
        });

        // Poner en cero
        document.getElementById('btnBalanzaCero')?.addEventListener('click', () => {
            pesoBrutoGramos = 0;
            taraGramos = 0;
            if (slider) slider.value = 0;
            actualizarDisplay();
        });

        // Transferir al ticket
        document.getElementById('btnBalanzaTransferir')?.addEventListener('click', transferirAlTicket);
    }

    function actualizarDisplay() {
        const pesoNetoGramos = Math.max(0, pesoBrutoGramos - taraGramos);
        const pesoNetoKg = pesoNetoGramos / 1000.0;
        const brutoKg = pesoBrutoGramos / 1000.0;
        const taraKg = taraGramos / 1000.0;

        const prod = productos[productoSeleccionadoId];
        const precioUnit = prod ? prod.precio_base : 0;
        // Asumiendo que el precio base es por kg si es al peso, o calculando proporción
        const total = precioPesajePos(precioUnit, pesoNetoGramos);

        const elPeso = document.getElementById('balanzaDisplayPeso');
        const elBruto = document.getElementById('balanzaDisplayBruto');
        const elTara = document.getElementById('balanzaDisplayTara');
        const elPrecioKg = document.getElementById('balanzaDisplayPrecioKg');
        const elTotal = document.getElementById('balanzaDisplayTotal');
        const elLabelGramos = document.getElementById('labelGramosSlider');

        if (elPeso) elPeso.textContent = pesoNetoKg.toFixed(3);
        if (elBruto) elBruto.textContent = `${brutoKg.toFixed(3)} kg`;
        if (elTara) elTara.textContent = `${taraKg.toFixed(3)} kg`;
        if (elPrecioKg) elPrecioKg.textContent = `$${precioUnit.toLocaleString('es-CL')} / kg`;
        if (elTotal) elTotal.textContent = `$${total.toLocaleString('es-CL')} CLP`;
        if (elLabelGramos) elLabelGramos.textContent = `${pesoBrutoGramos} gramos`;
    }

    function transferirAlTicket() {
        const pesoNetoGramos = Math.max(0, pesoBrutoGramos - taraGramos);
        if (pesoNetoGramos <= 0) {
            if (typeof Swal !== 'undefined') {
                Swal.fire('Balanza en Cero', 'Debes colocar peso en la balanza antes de transferir.', 'warning');
            } else {
                alert('Debes colocar peso en la balanza antes de transferir.');
            }
            return;
        }

        if (!productoSeleccionadoId || !productos[productoSeleccionadoId]) {
            return;
        }

        const prodBalanza = productos[productoSeleccionadoId];
        const precioKg = Number(prodBalanza.precio_base || prodBalanza.precio || 0);
        const totalPesado = precioPesajePos(precioKg, pesoNetoGramos);

        pesosBalanzaCajero[productoSeleccionadoId] = {
            gramos: pesoNetoGramos,
            precioCalculado: totalPesado,
        };
        cantidades[productoSeleccionadoId] = 1;
        const qtyEl = document.getElementById('qty-' + productoSeleccionadoId);
        if (qtyEl) qtyEl.innerText = '1';

        const notaBalanza = `Balanza: ${pesoNetoGramos}g neto (Tara: ${taraGramos}g)`.slice(0, MAX_NOTA_COMIDA_CHARS);
        notasProductosCajero[productoSeleccionadoId] = notaBalanza;
        actualizarBotonNotaCajero(productoSeleccionadoId, notaBalanza);
        actualizarResumen();

        const modalEl = document.getElementById('modalBalanzaDigital');
        if (modalEl) {
            const inst = bootstrap.Modal.getInstance(modalEl);
            if (inst) inst.hide();
        }

        if (typeof Swal !== 'undefined') {
            Swal.fire({
                toast: true,
                position: 'top-end',
                icon: 'success',
                title: `Peso registrado: ${pesoNetoGramos}g`,
                showConfirmButton: false,
                timer: 2000
            });
        }
    }

    function abrirModal() {
        const modalEl = document.getElementById('modalBalanzaDigital');
        if (!modalEl) return;
        if (!modalBalanzaInstance) {
            modalBalanzaInstance = new bootstrap.Modal(modalEl);
        }
        actualizarDisplay();
        modalBalanzaInstance.show();
    }

    return { init, abrirModal, refrescarProductos };
})();

window.abrirModalBalanzaDigital = () => BalanzaDigital.abrirModal();

// Exportación global explícita para invocaciones desde atributos del DOM
window.cambiarCantidad = cambiarCantidad;
window.actualizarResumen = actualizarResumen;
window.procesarCobroPOS = procesarCobroPOS;
window.simularCobro = simularCobro;
window.limpiarPedido = limpiarPedido;
window.cambiarModalidadOperativa = cambiarModalidadOperativa;
window.filtrarCategoria = filtrarCategoria;
window.filtrarProductos = filtrarProductos;
window.limpiarFiltroTexto = limpiarFiltroTexto;
window.abrirNotaCajeroModal = abrirNotaCajeroModal;
window.quitarNotaCajero = quitarNotaCajero;
window.guardarNotaCajero = guardarNotaCajero;
window.abrirModalConsumoInterno = abrirModalConsumoInterno;
window.confirmarConsumoInterno = confirmarConsumoInterno;
window.simularTransaccionPos = simularTransaccionPos;
window.completarCobroPosExitoso = completarCobroPosExitoso;

function initPosAudioYAlertasListos() {
    if (window.SafariAudioAlerts) {
        window.SafariAudioAlerts.bindToggleButton({
            buttonId: 'btnTogglePosAudio',
            storageKey: 'safari_audio_v2_cajero',
            testProfile: 'pedido_listo',
            variant: 'light-header',
        });
    }
    if (window.SafariReadyMonitor) {
        window.SafariReadyMonitor.start({
            storageKey: 'safari_audio_v2_cajero',
            visibleMs: 2000,
            hiddenMs: 5000,
        });
    }
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
        BalanzaDigital.init();
        initPosAudioYAlertasListos();
    });
} else {
    BalanzaDigital.init();
    initPosAudioYAlertasListos();
}
