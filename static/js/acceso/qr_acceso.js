function mostrarCopiadoExitoso() {
    const icon = document.getElementById('iconCopy');
    const text = document.getElementById('textCopy');
    if (icon) icon.className = 'bi bi-check2-circle me-1';
    if (text) text.innerText = '¡Copiado!';
    setTimeout(function () {
        if (icon) icon.className = 'bi bi-clipboard me-1';
        if (text) text.innerText = 'Copiar Enlace';
    }, 2500);
}

function copiarFallbackLegacy(texto) {
    const ta = document.createElement('textarea');
    ta.value = texto;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try {
        ok = document.execCommand('copy');
    } catch (e) {
        ok = false;
    }
    document.body.removeChild(ta);
    if (ok) mostrarCopiadoExitoso();
}

function copiarUrl() {
    const btnCopiar = document.getElementById('btnCopiarUrl');
    const urlDestino = (btnCopiar && btnCopiar.dataset.url) ? btnCopiar.dataset.url : `${window.location.origin}/`;
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(urlDestino).then(mostrarCopiadoExitoso).catch(function () {
            copiarFallbackLegacy(urlDestino);
        });
    } else {
        copiarFallbackLegacy(urlDestino);
    }
}

document.addEventListener('DOMContentLoaded', function() {
    const btnCopiar = document.getElementById('btnCopiarUrl');
    if (btnCopiar) {
        btnCopiar.addEventListener('click', copiarUrl);
    }
});
