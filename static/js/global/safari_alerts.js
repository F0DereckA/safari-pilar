/**
 * Safari Pilar - SweetAlert2 configurado con clases y estilos de Bootstrap 5
 * Reemplaza los popups nativos del navegador por modales estilizados, accesibles y modernos.
 */

if (!window.__safariAlertsLoaded) {
    window.__safariAlertsLoaded = true;

    // Instancia estándar con botones de Bootstrap
    var swalWithBootstrapButtons = window.swalWithBootstrapButtons || Swal.mixin({
        customClass: {
            confirmButton: "btn btn-success px-4 py-2 rounded-pill fw-bold mx-2 shadow-sm",
            cancelButton: "btn btn-danger px-4 py-2 rounded-pill fw-bold mx-2 shadow-sm",
            actions: "gap-2 my-2"
        },
        buttonsStyling: false
    });

    // Instancia para acciones destructivas / eliminar
    var swalDangerBootstrap = window.swalDangerBootstrap || Swal.mixin({
        customClass: {
            confirmButton: "btn btn-danger px-4 py-2 rounded-pill fw-bold mx-2 shadow-sm",
            cancelButton: "btn btn-secondary px-4 py-2 rounded-pill fw-bold mx-2 shadow-sm",
            actions: "gap-2 my-2"
        },
        buttonsStyling: false
    });

    // Instancia para advertencias / pausar o desactivar
    var swalWarningBootstrap = window.swalWarningBootstrap || Swal.mixin({
        customClass: {
            confirmButton: "btn btn-warning text-dark px-4 py-2 rounded-pill fw-bold mx-2 shadow-sm",
            cancelButton: "btn btn-secondary px-4 py-2 rounded-pill fw-bold mx-2 shadow-sm",
            actions: "gap-2 my-2"
        },
        buttonsStyling: false
    });

    // Toast flotante elegante en la esquina superior derecha
    var swalToast = window.swalToast || Swal.mixin({
        toast: true,
        position: "top-end",
        showConfirmButton: false,
        timer: 3500,
        timerProgressBar: true,
        didOpen: (toast) => {
            toast.onmouseenter = Swal.stopTimer;
            toast.onmouseleave = Swal.resumeTimer;
        }
    });

    window.swalWithBootstrapButtons = swalWithBootstrapButtons;
    window.swalDangerBootstrap = swalDangerBootstrap;
    window.swalWarningBootstrap = swalWarningBootstrap;
    window.swalToast = swalToast;

    // Confirmación flotante unificada (reemplaza window.confirm nativo)
    window.safariConfirm = async function(opciones) {
        const cfg = typeof opciones === "string" ? { text: opciones } : (opciones || {});
        const esPeligroso = Boolean(cfg.danger);
        const mixin = esPeligroso ? swalDangerBootstrap : swalWithBootstrapButtons;
        const resultado = await mixin.fire({
            icon: cfg.icon || (esPeligroso ? "warning" : "question"),
            title: cfg.title || "Confirmar acción",
            text: cfg.text || "¿Confirmas realizar esta acción?",
            showCancelButton: true,
            confirmButtonText: cfg.confirmText || "Aceptar",
            cancelButtonText: cfg.cancelText || "Cancelar",
            reverseButtons: true,
            focusCancel: esPeligroso
        });
        return Boolean(resultado && resultado.isConfirmed);
    };

    // Alerta flotante unificada con auto-cierre en mensajes de confirmación/éxito
    window.safariAlert = function(opciones) {
        const cfg = typeof opciones === "string" ? { text: opciones } : (opciones || {});
        const icon = cfg.icon || "info";
        if (icon === "success" || icon === "info") {
            return swalToast.fire({
                icon,
                title: cfg.title || cfg.text || "Operación completada",
                timer: cfg.timer || 3500
            });
        }
        return Swal.fire({
            icon,
            title: cfg.title || (icon === "error" ? "Ocurrió un problema" : "Atención"),
            text: cfg.text || "",
            confirmButtonText: cfg.confirmText || "Entendido",
            timer: cfg.timer || undefined,
            timerProgressBar: Boolean(cfg.timer)
        });
    };

    // Auto-cierre tras unos segundos para alertas flash (Bootstrap .alert-dismissible)
    document.addEventListener("DOMContentLoaded", function() {
        const alertasFlash = document.querySelectorAll(".alert.alert-dismissible:not([data-no-autohide])");
        alertasFlash.forEach(function(alerta) {
            setTimeout(function() {
                if (!document.body.contains(alerta)) return;
                if (window.bootstrap && window.bootstrap.Alert) {
                    window.bootstrap.Alert.getOrCreateInstance(alerta).close();
                } else {
                    alerta.classList.remove("show");
                    setTimeout(function() { alerta.remove(); }, 250);
                }
            }, 4000);
        });
    });
}
