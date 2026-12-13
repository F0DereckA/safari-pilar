function escapeHtml(text) {
    if (window.SafariUtils && typeof window.SafariUtils.escapeHtml === 'function') {
        return window.SafariUtils.escapeHtml(text);
    }
    return String(text || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function formatearMonedaLocal(val) {
    if (window.SafariUtils && typeof window.SafariUtils.formatearMoneda === 'function') {
        return window.SafariUtils.formatearMoneda(val);
    }
    const num = Number(val);
    return '$' + Math.round(Number.isFinite(num) ? num : 0).toLocaleString('es-CL');
}

document.addEventListener('DOMContentLoaded', function () {
    // ==========================================
    // FILTRADO DINÁMICO EN TIEMPO REAL DE TICKETS
    // ==========================================
    window.filtrarTickets = function() {
        const texto = (document.getElementById('filtroTextoTicket')?.value || '').toLowerCase().trim();
        const hora = document.getElementById('filtroHoraTicket')?.value || 'todas';
        const rol = document.getElementById('filtroRolTicket')?.value || 'todos';
        const estado = document.getElementById('filtroEstadoTicket')?.value || 'todos';

        const rows = document.querySelectorAll('#tablaTicketsRecientes .ticket-row');
        let visibles = 0;

        rows.forEach(row => {
            const id = (row.getAttribute('data-id') || '').toLowerCase();
            const horaVal = row.getAttribute('data-hora') || '';
            const cliente = (row.getAttribute('data-cliente') || '').toLowerCase();
            const cajero = (row.getAttribute('data-cajero') || '').toLowerCase();
            const rolVal = row.getAttribute('data-rol') || '';
            const estadoVal = row.getAttribute('data-estado') || '';

            const matchTexto = !texto || id.includes(texto) || cliente.includes(texto) || cajero.includes(texto);

            let matchHora = true;
            if (hora !== 'todas') {
                const hInt = parseInt(horaVal.split(':')[0], 10);
                if (hora === 'anterior') {
                    matchHora = hInt < 12;
                } else {
                    matchHora = hInt === parseInt(hora, 10);
                }
            }

            const matchRol = rol === 'todos' || rolVal === rol;
            const matchEstado = estado === 'todos' || estadoVal === estado;

            if (matchTexto && matchHora && matchRol && matchEstado) {
                row.style.display = '';
                visibles++;
            } else {
                row.style.display = 'none';
            }
        });

        const badge = document.getElementById('contadorTicketsVisibles');
        if (badge) {
            badge.innerText = `${visibles} de ${rows.length} Comandas`;
        }
    };

    window.limpiarFiltrosTickets = function() {
        if (document.getElementById('filtroTextoTicket')) document.getElementById('filtroTextoTicket').value = '';
        if (document.getElementById('filtroHoraTicket')) document.getElementById('filtroHoraTicket').value = 'todas';
        if (document.getElementById('filtroRolTicket')) document.getElementById('filtroRolTicket').value = 'todos';
        if (document.getElementById('filtroEstadoTicket')) document.getElementById('filtroEstadoTicket').value = 'todos';
        window.filtrarTickets();
    };

    const filtroTexto = document.getElementById('filtroTextoTicket');
    if (filtroTexto) {
        filtroTexto.addEventListener('input', window.filtrarTickets);
    }
    ['filtroHoraTicket', 'filtroRolTicket', 'filtroEstadoTicket'].forEach(function (id) {
        const selectEl = document.getElementById(id);
        if (selectEl) {
            selectEl.addEventListener('change', window.filtrarTickets);
        }
    });
    const btnLimpiarFiltros = document.getElementById('btnLimpiarFiltrosTickets');
    if (btnLimpiarFiltros) {
        btnLimpiarFiltros.addEventListener('click', window.limpiarFiltrosTickets);
    }

    // ==========================================
    // APERTURA DE MODAL DETALLE DE TICKET
    // ==========================================
    document.addEventListener('click', function (e) {
        const btn = e.target.closest('.btn-ver-detalle-ticket');
        if (!btn) return;

        const id = btn.getAttribute('data-ticket-id') || '';
        const hora = btn.getAttribute('data-ticket-hora') || '';
        const cliente = btn.getAttribute('data-ticket-cliente') || '';
        const cajero = btn.getAttribute('data-ticket-cajero') || '';
        const rol = btn.getAttribute('data-ticket-rol') || '';
        const total = btn.getAttribute('data-ticket-total') || '$0';
        const estado = btn.getAttribute('data-ticket-estado') || '';
        const itemsRaw = btn.getAttribute('data-ticket-items') || '[]';

        document.getElementById('mdlTicketCodigo').innerText = '#' + id;
        document.getElementById('mdlTicketCliente').innerText = cliente;
        document.getElementById('mdlTicketHora').innerText = hora + ' hrs';
        document.getElementById('mdlTicketCajero').innerText = cajero;
        document.getElementById('mdlTicketTotal').innerText = total;
        const propina = Number(btn.dataset.ticketPropina);
        const porcentaje = Number(btn.dataset.ticketPorcentajePropina);
        const redondeo = Number(btn.dataset.ticketRedondeo);
        const etiqueta = porcentaje ? porcentaje + '%' : 'Manual';
        document.getElementById('mdlTicketConsumo').textContent = formatearMonedaLocal(Number(btn.dataset.ticketConsumo));
        document.getElementById('mdlTicketPropina').textContent = propina
            ? 'Propina (' + etiqueta + '): +' + formatearMonedaLocal(propina)
            : 'Sin propina ($0)';
        document.getElementById('mdlTicketRedondeo').textContent = redondeo
            ? 'Redondeo: ' + formatearMonedaLocal(redondeo) : '';
        document.getElementById('mdlTicketTotalLabel').textContent = estado === 'Pagado' ? 'Total Pagado' : 'Total pendiente';

        const rolBadge = document.getElementById('mdlTicketRolBadge');
        if (rol === 'Mesero') {
            rolBadge.className = 'badge bg-warning text-dark rounded-pill';
            rolBadge.innerHTML = '<i class="bi bi-person-walking me-1"></i>Mesero';
        } else {
            rolBadge.className = 'badge bg-primary text-white rounded-pill';
            rolBadge.innerHTML = '<i class="bi bi-person-badge me-1"></i>Cajero';
        }

        const estBadge = document.getElementById('mdlTicketEstadoBadge');
        estBadge.style.backgroundColor = '';
        if (estado === 'En Cocina') {
            estBadge.className = 'badge bg-danger text-white';
            estBadge.innerHTML = '<i class="bi bi-fire me-1"></i>' + estado;
        } else if (estado === 'En Barra') {
            estBadge.className = 'badge text-white';
            estBadge.style.backgroundColor = '#6b21a8';
            estBadge.innerHTML = '<i class="bi bi-cup-hot me-1"></i>' + estado;
        } else if (estado === 'Listo') {
            estBadge.className = 'badge bg-success text-white';
            estBadge.innerHTML = '<i class="bi bi-check2-circle me-1"></i>' + estado;
        } else {
            estBadge.className = 'badge bg-secondary text-white';
            estBadge.innerHTML = '<i class="bi bi-check2-all me-1"></i>' + estado;
        }

        let items = [];
        try {
            items = JSON.parse(itemsRaw);
        } catch (err) {
            items = [];
        }

        const tbody = document.getElementById('mdlTicketItemsBody');
        tbody.innerHTML = '';

        if (items.length > 0) {
            items.forEach(it => {
                const tr = document.createElement('tr');
                const destBadge = it.destino === 'Cocina'
                    ? '<span class="badge bg-danger-subtle text-danger-emphasis border border-danger-subtle">Cocina</span>'
                    : '<span class="badge bg-primary-subtle text-primary-emphasis border border-primary-subtle">Barra</span>';
                const notaHtml = it.nota ? `<small class="text-danger d-block fst-italic">* ${escapeHtml(it.nota)}</small>` : '';
                tr.innerHTML = `
                    <td><strong>${it.cantidad}x</strong></td>
                    <td>
                        <div class="fw-bold text-dark">${escapeHtml(it.nombre)}</div>
                        ${notaHtml}
                    </td>
                    <td>${destBadge}</td>
                    <td class="text-end text-muted">${formatearMonedaLocal(it.precio || 0)}</td>
                    <td class="text-end fw-bold text-dark">${formatearMonedaLocal(it.subtotal || (it.cantidad * it.precio) || 0)}</td>
                `;
                tbody.appendChild(tr);
            });
            document.getElementById('mdlTicketItemsConteo').innerText = `${items.length} productos incluidos`;
        } else {
            tbody.innerHTML = '<tr><td colspan="5" class="text-center text-muted py-2">Comanda consolidada de servicio</td></tr>';
            document.getElementById('mdlTicketItemsConteo').innerText = 'Comanda procesada';
        }

        const modal = new bootstrap.Modal(document.getElementById('modalDetalleTicket'));
        modal.show();
    });
});
