// Carga de datos 100% reales desde el servidor Django (RF18 - Cero Mocks)
let chartDataServer = { meses: {}, dias: {}, horas: {} };
let data15Meses = { labels: ["Sin datos"], ventas: [0], ganancias: [0], unidad: "CLP" };
let dataPorDia = { labels: ["Sin datos"], ventas: [0], ganancias: [0], unidad: "CLP" };
let dataPorHora = { labels: ["Sin datos"], ventas: [0], ganancias: [0], unidad: "CLP" };

let currentChart = null;
let donutChart = null;
let timeframeActual = 'mes';

function hidratarDatosChart(rootDoc) {
    const docRef = rootDoc || document;
    const rawEl = docRef.getElementById('chartDataJson');
    if (!rawEl) return false;
    try {
        chartDataServer = JSON.parse(rawEl.textContent) || { meses: {}, dias: {}, horas: {} };
    } catch (_err) {
        return false;
    }

    if (docRef !== document) {
        const currentJsonEl = document.getElementById('chartDataJson');
        if (currentJsonEl) {
            currentJsonEl.textContent = rawEl.textContent;
        }
    }

    data15Meses = {
        labels: (chartDataServer.meses && chartDataServer.meses.labels && chartDataServer.meses.labels.length) ? chartDataServer.meses.labels : ["Sin datos"],
        ventas: (chartDataServer.meses && chartDataServer.meses.ventas && chartDataServer.meses.ventas.length) ? chartDataServer.meses.ventas : [0],
        ganancias: (chartDataServer.meses && chartDataServer.meses.ganancias && chartDataServer.meses.ganancias.length) ? chartDataServer.meses.ganancias : [0],
        unidad: "CLP"
    };

    dataPorDia = {
        labels: (chartDataServer.dias && chartDataServer.dias.labels && chartDataServer.dias.labels.length) ? chartDataServer.dias.labels : ["Sin datos"],
        ventas: (chartDataServer.dias && chartDataServer.dias.ventas && chartDataServer.dias.ventas.length) ? chartDataServer.dias.ventas : [0],
        ganancias: (chartDataServer.dias && chartDataServer.dias.ganancias && chartDataServer.dias.ganancias.length) ? chartDataServer.dias.ganancias : [0],
        unidad: "CLP"
    };

    dataPorHora = {
        labels: (chartDataServer.horas && chartDataServer.horas.labels && chartDataServer.horas.labels.length) ? chartDataServer.horas.labels : ["Sin datos"],
        ventas: (chartDataServer.horas && chartDataServer.horas.ventas && chartDataServer.horas.ventas.length) ? chartDataServer.horas.ventas : [0],
        ganancias: (chartDataServer.horas && chartDataServer.horas.ganancias && chartDataServer.horas.ganancias.length) ? chartDataServer.horas.ganancias : [0],
        unidad: "CLP"
    };
    return true;
}

hidratarDatosChart(document);

function formatearMoneda(val, _unidad) {
    if (window.SafariUtils && typeof window.SafariUtils.formatearMoneda === 'function') {
        return window.SafariUtils.formatearMoneda(val);
    }
    const num = Number(val);
    return '$' + Math.round(Number.isFinite(num) ? num : 0).toLocaleString('es-CL');
}

function obtenerDataTemporalidad(tipo) {
    if (tipo === 'hora') return dataPorHora;
    if (tipo === 'dia') return dataPorDia;
    return data15Meses;
}

function renderizarChart(tipo) {
    const ctx = document.getElementById('mixedChart').getContext('2d');
    let dataSelected, tituloText, subtituloText;

    if (tipo === 'hora') {
        dataSelected = dataPorHora;
        tituloText = 'Ventas por hora';
        subtituloText = 'Ventas agrupadas por hora en el período seleccionado · Montos en CLP';
    } else if (tipo === 'dia') {
        dataSelected = dataPorDia;
        tituloText = 'Evolución diaria de ventas';
        subtituloText = 'Ventas por día del período seleccionado · Montos en CLP';
    } else {
        dataSelected = data15Meses;
        tituloText = 'Evolución mensual de ventas';
        subtituloText = 'Historial de los últimos 15 meses · Montos en CLP';
    }

    document.getElementById('chartTitulo').innerText = tituloText;
    document.getElementById('chartSubtitulo').innerText = subtituloText;

    if (currentChart) {
        currentChart.destroy();
    }

    currentChart = new Chart(ctx, {
        data: {
            labels: dataSelected.labels,
            datasets: [
                // BARRAS: Ventas
                {
                    type: 'bar',
                    label: 'Ventas',
                    data: dataSelected.ventas,
                    backgroundColor: 'rgba(198, 40, 40, 0.75)',
                    hoverBackgroundColor: 'rgba(198, 40, 40, 0.95)',
                    borderColor: '#c62828',
                    borderWidth: 1.5,
                    borderRadius: 6,
                    barPercentage: 0.65,
                    order: 2
                },
                // LÍNEA: Ganancias (Requisito clave: diagrama de barras con línea de ganancia)
                {
                    type: 'line',
                    label: 'Ganancia estimada',
                    data: dataSelected.ganancias,
                    borderColor: '#f59e0b',
                    backgroundColor: 'rgba(245, 158, 11, 0.2)',
                    pointBackgroundColor: '#b45309',
                    pointBorderColor: '#ffffff',
                    pointBorderWidth: 2,
                    pointRadius: 5,
                    pointHoverRadius: 8,
                    tension: 0.35,
                    borderWidth: 3,
                    fill: false,
                    order: 1
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: {
                mode: 'index',
                intersect: false,
            },
            plugins: {
                legend: {
                    display: true,
                    position: 'top',
                    labels: {
                        font: {
                            family: "'Nunito', sans-serif",
                            size: 13,
                            weight: 'bold'
                        },
                        usePointStyle: true
                    }
                },
                tooltip: {
                    backgroundColor: 'rgba(45, 33, 24, 0.92)',
                    titleFont: { family: "'Oswald', sans-serif", size: 14 },
                    bodyFont: { family: "'Nunito', sans-serif", size: 13 },
                    padding: 12,
                    callbacks: {
                        label: function(context) {
                            const val = context.parsed.y;
                            return `${context.dataset.label}: ${formatearMoneda(val, dataSelected.unidad)}`;
                        }
                    }
                }
            },
            scales: {
                x: {
                    grid: {
                        display: false
                    },
                    ticks: {
                        font: {
                            family: "'Nunito', sans-serif",
                            size: 11,
                            weight: 'bold'
                        }
                    }
                },
                y: {
                    beginAtZero: true,
                    grid: {
                        color: '#f0ede6'
                    },
                    ticks: {
                        font: {
                            family: "'Nunito', sans-serif",
                            size: 11
                        },
                        callback: function(value) {
                            return formatearMoneda(value, dataSelected.unidad);
                        }
                    }
                }
            }
        }
    });
}

// Alternar temporalidad
function cambiarTemporalidad(tipo) {
    timeframeActual = tipo;
    document.querySelectorAll('.btn-timeframe').forEach(b => {
        b.classList.remove('active');
        b.setAttribute('aria-pressed', 'false');
    });
    const tablaMeses = document.getElementById('seccionTablaMeses');
    let btnActivo = null;
    if (tipo === 'hora') {
        btnActivo = document.getElementById('btnHora');
        if (tablaMeses) tablaMeses.classList.add('d-none');
    } else if (tipo === 'dia') {
        btnActivo = document.getElementById('btnDia');
        if (tablaMeses) tablaMeses.classList.add('d-none');
    } else {
        btnActivo = document.getElementById('btnMes');
        if (tablaMeses) tablaMeses.classList.remove('d-none');
    }
    if (btnActivo) {
        btnActivo.classList.add('active');
        btnActivo.setAttribute('aria-pressed', 'true');
    }
    renderizarChart(tipo);
}


// Control dinámico de campos en el modal de exportación
function iniciarCalendarioReporte() {
    const fecha = document.getElementById('inputFechaDia');
    const selector = document.getElementById('fechaReporte');
    if (!selector || !fecha?.value || !fecha.min || !fecha.max) return;

    const abrir = document.getElementById('abrirFechaReporte');
    const panel = document.getElementById('calendarioReporte');
    const meses = document.getElementById('mesCalendarioReporte');
    const anterior = document.getElementById('mesAnteriorReporte');
    const siguiente = document.getElementById('mesSiguienteReporte');
    const dias = document.getElementById('diasReporte');
    const formato = new Intl.DateTimeFormat('es-CL', { dateStyle: 'long', timeZone: 'UTC' });
    const mesTexto = new Intl.DateTimeFormat('es-CL', { month: 'long', year: 'numeric', timeZone: 'UTC' });
    const iso = fechaUTC => fechaUTC.toISOString().slice(0, 10);
    const inicio = new Date(fecha.min.slice(0, 7) + '-01');
    for (let mes = inicio; iso(mes) <= fecha.max; mes.setUTCMonth(mes.getUTCMonth() + 1)) {
        meses.add(new Option(mesTexto.format(mes), iso(mes).slice(0, 7)));
    }

    function cerrar() {
        panel.hidden = true;
        abrir.setAttribute('aria-expanded', 'false');
        abrir.querySelector('span').textContent = formato.format(new Date(fecha.value));
    }

    function elegir(valor) {
        fecha.value = valor;
        fecha.dispatchEvent(new Event('change', { bubbles: true }));
        cerrar();
        abrir.focus();
    }

    function mostrarMes() {
        anterior.disabled = meses.selectedIndex === 0;
        siguiente.disabled = meses.selectedIndex === meses.length - 1;
        const dia = new Date(meses.value + '-01');
        const desplazamiento = (dia.getUTCDay() + 6) % 7;
        dias.replaceChildren();
        for (let i = 0; i < desplazamiento; i++) dias.append(document.createElement('span'));
        while (iso(dia).startsWith(meses.value)) {
            const valor = iso(dia);
            const boton = document.createElement('button');
            boton.type = 'button';
            boton.textContent = dia.getUTCDate();
            boton.disabled = valor < fecha.min || valor > fecha.max;
            boton.setAttribute('aria-label', formato.format(dia));
            boton.setAttribute('aria-pressed', String(valor === fecha.value));
            boton.addEventListener('click', () => elegir(valor));
            dias.append(boton);
            dia.setUTCDate(dia.getUTCDate() + 1);
        }
    }

    abrir.addEventListener('click', () => {
        if (!panel.hidden) return cerrar();
        meses.value = fecha.value.slice(0, 7);
        mostrarMes();
        panel.hidden = false;
        abrir.setAttribute('aria-expanded', 'true');
        dias.querySelector('[aria-pressed="true"]')?.focus();
    });
    meses.addEventListener('change', mostrarMes);
    anterior.addEventListener('click', () => { meses.selectedIndex--; mostrarMes(); });
    siguiente.addEventListener('click', () => { meses.selectedIndex++; mostrarMes(); });
    document.getElementById('hoyReporte').addEventListener('click', () => elegir(fecha.max));
    document.getElementById('cerrarFechaReporte').addEventListener('click', () => {
        cerrar();
        abrir.focus();
    });
    selector.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !panel.hidden) {
            event.stopPropagation();
            cerrar();
            abrir.focus();
        }
    });
    fecha.form.addEventListener('change', event => {
        if (event.target.name === 'tipo_rango') cerrar();
    });
    document.getElementById('modalExportarVentas').addEventListener('hidden.bs.modal', cerrar);
    cerrar();
    fecha.labels[0].htmlFor = abrir.id;
    fecha.hidden = true;
    selector.hidden = false;
}

function actualizarControlesRango() {
    const r15 = document.getElementById('rango15Meses');
    const rMes = document.getElementById('rangoMes');
    const rSem = document.getElementById('rangoSemana');
    const rDia = document.getElementById('rangoDia');

    const contDia = document.getElementById('contenedorDiaSelector');
    const contMes = document.getElementById('contenedorMesSelector');

    if (rDia && rDia.checked) {
        contDia.classList.remove('d-none');
        contMes.classList.add('d-none');
    } else if (rSem && rSem.checked) {
        contDia.classList.remove('d-none');
        contMes.classList.add('d-none');
    } else if (rMes && rMes.checked) {
        contDia.classList.add('d-none');
        contMes.classList.remove('d-none');
    } else {
        contDia.classList.add('d-none');
        contMes.classList.add('d-none');
    }
}

// Inicializar gráfico al cargar la página

function renderizarDonutMediosPago() {
    const canvas = document.getElementById('mediosPagoDonutChart');
    if (!canvas) return;
    if (donutChart) {
        donutChart.destroy();
        donutChart = null;
    }
    const ctx = canvas.getContext('2d');
    const mpData = (chartDataServer && chartDataServer.medios_pago) ? chartDataServer.medios_pago : null;

    if (!mpData || !mpData.labels || mpData.labels.length === 0 || (mpData.totales.length === 1 && mpData.totales[0] === 0)) {
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ctx.font = '13px Nunito, sans-serif';
        ctx.fillStyle = '#9ca3af';
        ctx.textAlign = 'center';
        ctx.fillText('Sin datos de pago en el período', canvas.width / 2, 90);
        return;
    }

    const paletaColores = [
        '#16a34a', // Efectivo (Verde)
        '#2563eb', // Débito (Azul)
        '#8b5cf6', // Crédito (Púrpura)
        '#f59e0b', // Transferencia (Ámbar)
        '#ef4444'  // Otro
    ];

    donutChart = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: mpData.labels,
            datasets: [{
                data: mpData.totales,
                backgroundColor: paletaColores.slice(0, mpData.labels.length),
                hoverOffset: 6,
                borderWidth: 2,
                borderColor: '#ffffff'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    position: 'bottom',
                    labels: {
                        boxWidth: 12,
                        padding: 10,
                        font: { family: 'Nunito, sans-serif', size: 11, weight: 'bold' }
                    }
                },
                tooltip: {
                    callbacks: {
                        label: function(context) {
                            const val = context.parsed;
                            const total = context.dataset.data.reduce((a, b) => a + b, 0);
                            const pct = total > 0 ? ((val / total) * 100).toFixed(1) : 0;
                            return ` ${context.label}: ${formatearMoneda(val)} (${pct}%)`;
                        }
                    }
                }
            },
            cutout: '62%'
        }
    });
}

function actualizarGraficosDesdeServidor(doc) {
    if (!hidratarDatosChart(doc)) return;
    if (currentChart) {
        const dataSelected = obtenerDataTemporalidad(timeframeActual);
        currentChart.data.labels = dataSelected.labels;
        currentChart.data.datasets[0].data = dataSelected.ventas;
        currentChart.data.datasets[1].data = dataSelected.ganancias;
        currentChart.update('none');
    } else {
        renderizarChart(timeframeActual);
    }
    renderizarDonutMediosPago();
}

document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('.btn-timeframe[data-timeframe]').forEach(btn => {
        btn.addEventListener('click', () => {
            cambiarTemporalidad(btn.getAttribute('data-timeframe'));
        });
    });
    document.querySelectorAll('input[name="tipo_rango"]').forEach(radio => {
        radio.addEventListener('change', actualizarControlesRango);
    });
    iniciarCalendarioReporte();
    actualizarControlesRango();
    renderizarChart('mes');
    renderizarDonutMediosPago();

// Sincronización delta-first del dashboard analítico (evita recalcular BI cada 1.5s sin cambios)
let sincDashboard = false;
let ultimaVersionDeltaDashboard = null;
let dashSyncTimer = null;

function programarSyncDashboard(delayMs) {
    clearTimeout(dashSyncTimer);
    if (document.visibilityState !== 'visible') return; // Pausar en pestaña oculta
    const delay = typeof delayMs === 'number' ? delayMs : 4000;
    dashSyncTimer = setTimeout(autoSincronizarDashboard, delay);
}

async function autoSincronizarDashboard() {
    if (sincDashboard) return;
    if (document.visibilityState !== 'visible') return;
    if (document.querySelector('.modal.show')) {
        programarSyncDashboard();
        return;
    }
    sincDashboard = true;
    const scrollPos = window.scrollY;
    const fetchFn = window.SafariSync?.fetch || fetch;
    const buildSignal = () => (
        typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function'
            ? AbortSignal.timeout(12000)
            : undefined
    );

    try {
        let debeRecargarDom = false;
        let versionPendiente = null;
        try {
            const deltaOpts = {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                priority: 'low',
            };
            const deltaSignal = buildSignal();
            if (deltaSignal) deltaOpts.signal = deltaSignal;

            const deltaResp = await fetchFn('/api/sincronizacion/estado/?zona=ADMIN', deltaOpts);
            if (deltaResp.ok) {
                const delta = await deltaResp.json();
                if (delta.ok) {
                    if (ultimaVersionDeltaDashboard === null) {
                        ultimaVersionDeltaDashboard = delta.version;
                        return; // Primera lectura coincide con render inicial
                    }
                    if (ultimaVersionDeltaDashboard === delta.version) {
                        return; // Cero consultas BI si no hay nuevas ventas/pedidos
                    }
                    versionPendiente = delta.version;
                    debeRecargarDom = true;
                }
            }
        } catch (_err) {
            debeRecargarDom = true;
        }

        if (!debeRecargarDom) return;

        const htmlOpts = {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            priority: 'low',
        };
        const htmlSignal = buildSignal();
        if (htmlSignal) htmlOpts.signal = htmlSignal;

        const resp = await fetchFn(window.location.href, htmlOpts);
        if (!resp.ok) return;
        const html = await resp.text();
        const parser = new DOMParser();
        const doc = parser.parseFromString(html, 'text/html');
        if (!doc.getElementById('contenedorDashboardKPIs')) return;

        ['contenedorDashboardKPIs', 'resumenPropinasDashboard', 'seccionTablaMeses'].forEach(id => {
            const nuevoEl = doc.getElementById(id);
            const actualEl = document.getElementById(id);
            if (nuevoEl && actualEl && nuevoEl.innerHTML.trim() !== actualEl.innerHTML.trim()) {
                actualEl.innerHTML = nuevoEl.innerHTML;
            }
        });

        const nuevoInferior = doc.getElementById('seccionTablasInferioresDashboard');
        const actualInferior = document.getElementById('seccionTablasInferioresDashboard');
        if (nuevoInferior && actualInferior && nuevoInferior.innerHTML.trim() !== actualInferior.innerHTML.trim()) {
            if (donutChart) {
                donutChart.destroy();
                donutChart = null;
            }
            actualInferior.innerHTML = nuevoInferior.innerHTML;
        }

        const nextBell = doc.getElementById('contenedorAlertasAdmin');
        const currentBell = document.getElementById('contenedorAlertasAdmin');
        const bellAbierto = Boolean(currentBell && currentBell.querySelector('.dropdown-menu.show'));
        if (nextBell && currentBell && !bellAbierto) {
            currentBell.innerHTML = nextBell.innerHTML;
        }

        actualizarGraficosDesdeServidor(doc);
        if (versionPendiente !== null && !bellAbierto) {
            ultimaVersionDeltaDashboard = versionPendiente;
        }
        window.scrollTo(0, scrollPos);
    } catch (_e) {
    } finally {
        sincDashboard = false;
        programarSyncDashboard();
    }
}

document.addEventListener('hidden.bs.dropdown', (e) => {
    if (e.target && e.target.closest && e.target.closest('#contenedorAlertasAdmin')) {
        autoSincronizarDashboard();
    }
});
document.addEventListener('safari:alertas-leidas', () => {
    autoSincronizarDashboard();
});

programarSyncDashboard(4000);

document.addEventListener('visibilitychange', () => {
    clearTimeout(dashSyncTimer);
    if (document.visibilityState === 'visible') {
        autoSincronizarDashboard();
    }
});

});
