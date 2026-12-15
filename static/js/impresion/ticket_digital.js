document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('[data-safari-action="print"]').forEach(function(btn) {
        btn.addEventListener('click', function() {
            window.print();
        });
    });

    document.querySelectorAll('[data-safari-action="back"]').forEach(function(btn) {
        btn.addEventListener('click', function() {
            const fallbackUrl = btn.dataset.fallbackUrl || '/';
            const sameOriginReferrer = Boolean(
                document.referrer && document.referrer.startsWith(window.location.origin)
            );
            if (window.history.length > 1 && sameOriginReferrer) {
                window.history.back();
            } else {
                window.location.href = fallbackUrl;
            }
        });
    });

    if (typeof window.bootstrap === 'undefined') {
        document.querySelectorAll('[data-bs-toggle="collapse"]').forEach(function(btn) {
            btn.addEventListener('click', function() {
                var targetSel = btn.getAttribute('data-bs-target');
                if (!targetSel) return;
                var target = document.querySelector(targetSel);
                if (!target) return;
                var opened = target.classList.toggle('show');
                btn.setAttribute('aria-expanded', opened ? 'true' : 'false');
            });
        });
    }

    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('auto_print') === '1' && document.querySelector('[data-safari-action="print"]')) {
        setTimeout(function() {
            window.print();
        }, 500);
    }
});
