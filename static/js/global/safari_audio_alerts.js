/**
 * Parque Safari - Motor Unificado de Alertas Sonoras (Web Audio API),
 * Notificaciones Persistentes (Flex Stack + ARIA Live) y Bus Inter-Pestañas (BroadcastChannel).
 *
 * Soluciona:
 * - Políticas de Autoplay sin condición de carrera captura/burbuja y sin bloqueo de audioCtx.resume().
 * - Alerta sonora instantánea de Cocina/Barra -> Cajero (Monitor y Crear Ticket) y Mesero.
 * - Sincronización en < 5 ms entre pestañas del mismo navegador vía BroadcastChannel.
 */
(function (global) {
    'use strict';

    const SafariAudioAlerts = (() => {
        let audioCtx = null;
        let unlocked = false;
        let listenersBound = false;
        let pendingProfile = null;
        let pendingTimestamp = 0;
        const boundButtons = [];

        function getAudioContextClass() {
            return global.AudioContext || global.webkitAudioContext || null;
        }

        function isEnabled(storageKey) {
            try {
                return localStorage.getItem(storageKey) !== 'false';
            } catch (_err) {
                return true;
            }
        }

        function setEnabled(storageKey, val) {
            try {
                localStorage.setItem(storageKey, val ? 'true' : 'false');
            } catch (_err) {
                // Ignorar si localStorage está restringido
            }
        }

        function notifyButtonsState() {
            boundButtons.forEach((cfg) => refreshButtonUI(cfg));
        }

        function probeInitialState() {
            if (audioCtx) {
                unlocked = audioCtx.state === 'running';
                return unlocked;
            }
            const Ctx = getAudioContextClass();
            if (!Ctx) return false;
            try {
                audioCtx = new Ctx();
                unlocked = audioCtx.state === 'running';
                if (unlocked) {
                    removeUnlockListeners();
                } else if (typeof audioCtx.addEventListener === 'function') {
                    audioCtx.addEventListener('statechange', () => {
                        if (audioCtx && audioCtx.state === 'running' && !unlocked) {
                            unlocked = true;
                            removeUnlockListeners();
                            notifyButtonsState();
                            flushPendingAlert();
                        }
                    });
                }
            } catch (_err) {
                unlocked = false;
            }
            return unlocked;
        }

        function ensureContextFromGesture() {
            const Ctx = getAudioContextClass();
            if (!Ctx) return null;
            if (!audioCtx) {
                try {
                    audioCtx = new Ctx();
                } catch (_err) {
                    return null;
                }
            }

            if (audioCtx.state === 'running') {
                unlocked = true;
                removeUnlockListeners();
                notifyButtonsState();
                flushPendingAlert();
            } else if (audioCtx.state === 'suspended') {
                audioCtx.resume().then(() => {
                    if (audioCtx && audioCtx.state === 'running') {
                        unlocked = true;
                        removeUnlockListeners();
                        notifyButtonsState();
                        flushPendingAlert();
                    }
                }).catch(() => {});
            }

            // Pulso silencioso para desbloquear WebKit / Safari iOS dentro del gesto del usuario
            try {
                if (audioCtx) {
                    const buf = audioCtx.createBuffer(1, 1, 22050);
                    const src = audioCtx.createBufferSource();
                    src.buffer = buf;
                    src.connect(audioCtx.destination);
                    src.start(0);
                    if (audioCtx.state === 'running') {
                        unlocked = true;
                    }
                }
            } catch (_err) {}
            return audioCtx;
        }

        function handleUserUnlockGesture(ev) {
            // Si el usuario hizo clic en el botón de toggle de sonido, dejamos que su listener maneje
            // el desbloqueo sin alterar el estado antes de verificar wasLocked (evita silenciarlo por error).
            if (ev && ev.target && typeof ev.target.closest === 'function') {
                if (ev.target.closest('[data-safari-audio-toggle="1"]')) {
                    return;
                }
            }
            ensureContextFromGesture();
        }

        function bindUnlockListeners() {
            if (listenersBound || unlocked) return;
            listenersBound = true;
            ['pointerdown', 'touchstart', 'click', 'keydown'].forEach((evt) => {
                document.addEventListener(evt, handleUserUnlockGesture, { capture: true, passive: true });
            });
        }

        function removeUnlockListeners() {
            if (!listenersBound) return;
            listenersBound = false;
            ['pointerdown', 'touchstart', 'click', 'keydown'].forEach((evt) => {
                document.removeEventListener(evt, handleUserUnlockGesture, { capture: true });
            });
        }

        async function getRunningContext() {
            const Ctx = getAudioContextClass();
            if (!Ctx) return null;
            if (!audioCtx) {
                try {
                    audioCtx = new Ctx();
                } catch (_err) {
                    return null;
                }
            }
            if (audioCtx.state === 'running') {
                unlocked = true;
                removeUnlockListeners();
                notifyButtonsState();
                return audioCtx;
            }
            if (audioCtx.state === 'suspended') {
                try {
                    // Timeout breve de 60ms para no colgar jamás si autoplay está bloqueado
                    await Promise.race([
                        audioCtx.resume().catch(() => {}),
                        new Promise((resolve) => setTimeout(resolve, 60)),
                    ]);
                } catch (_err) {}
            }
            if (audioCtx && audioCtx.state === 'running') {
                unlocked = true;
                removeUnlockListeners();
                notifyButtonsState();
                return audioCtx;
            }
            unlocked = false;
            return null;
        }

        function scheduleTone(ctx, freq, startTime, duration, vol = 0.3, wave = 'triangle') {
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();

            osc.type = wave;
            osc.frequency.setValueAtTime(freq, startTime);

            gain.gain.setValueAtTime(0.0001, startTime);
            gain.gain.exponentialRampToValueAtTime(Math.max(0.001, vol), startTime + 0.02);
            gain.gain.exponentialRampToValueAtTime(0.0001, startTime + duration);

            osc.connect(gain);
            gain.connect(ctx.destination);

            osc.start(startTime);
            osc.stop(startTime + duration + 0.06);
        }

        function playOnContext(ctx, profile) {
            const t = ctx.currentTime + 0.02;
            if (profile === 'cocina') {
                // Campana de pase de cocina caliente (E5 -> A5 + armónico)
                scheduleTone(ctx, 659.25, t, 0.28, 0.34, 'triangle');
                scheduleTone(ctx, 880.00, t + 0.17, 0.55, 0.40, 'triangle');
                scheduleTone(ctx, 1760.00, t + 0.17, 0.35, 0.12, 'sine');
            } else if (profile === 'barra') {
                // Campana cristalina de barista / barra (G5 -> C6 + armónico)
                scheduleTone(ctx, 783.99, t, 0.26, 0.32, 'triangle');
                scheduleTone(ctx, 1046.50, t + 0.16, 0.50, 0.38, 'triangle');
                scheduleTone(ctx, 2093.00, t + 0.16, 0.30, 0.10, 'sine');
            } else if (profile === 'pedido_listo') {
                // Timbre triple de servicio listo para Cajero y Mesero (G5 -> B5 -> D6 -> G6)
                scheduleTone(ctx, 783.99, t, 0.18, 0.34, 'triangle');
                scheduleTone(ctx, 987.77, t + 0.12, 0.18, 0.36, 'triangle');
                scheduleTone(ctx, 1174.66, t + 0.24, 0.28, 0.40, 'triangle');
                scheduleTone(ctx, 1567.98, t + 0.44, 0.58, 0.42, 'sine');
                scheduleTone(ctx, 783.99, t + 0.44, 0.45, 0.18, 'triangle');
            } else if (profile === 'alerta') {
                scheduleTone(ctx, 880.00, t, 0.14, 0.24, 'triangle');
                scheduleTone(ctx, 440.00, t + 0.14, 0.24, 0.24, 'triangle');
            } else {
                // Éxito / Confirmación rápida (C5 -> E5 -> G5)
                scheduleTone(ctx, 523.25, t, 0.12, 0.22, 'sine');
                scheduleTone(ctx, 659.25, t + 0.08, 0.14, 0.24, 'sine');
                scheduleTone(ctx, 783.99, t + 0.16, 0.28, 0.26, 'sine');
            }
        }

        function flushPendingAlert() {
            if (!pendingProfile) return;
            const age = Date.now() - pendingTimestamp;
            const prof = pendingProfile;
            pendingProfile = null;
            if (age <= 30000 && audioCtx && audioCtx.state === 'running') {
                playOnContext(audioCtx, prof);
            }
        }

        async function play(profile = 'pedido_listo', storageKey = null) {
            if (storageKey && !isEnabled(storageKey)) return false;

            const ctx = await getRunningContext();
            if (!ctx) {
                pendingProfile = profile;
                pendingTimestamp = Date.now();
                bindUnlockListeners();
                notifyButtonsState();
                return false;
            }
            try {
                playOnContext(ctx, profile);
                return true;
            } catch (_err) {
                return false;
            }
        }

        function refreshButtonUI(cfg) {
            const btn = document.getElementById(cfg.buttonId);
            if (!btn) return;
            const enabled = isEnabled(cfg.storageKey);
            const isDark = cfg.variant === 'dark-header';
            const preserveHeaderLabelPc = btn.dataset?.safariLabelPc === '1' || Boolean(btn.querySelector?.('.header-label-pc'));
            if (preserveHeaderLabelPc && btn.dataset) {
                btn.dataset.safariLabelPc = '1';
            }
            const labelClass = preserveHeaderLabelPc
                ? 'header-label-pc small fw-bold'
                : 'd-none d-md-inline small fw-bold';
            const padClass = preserveHeaderLabelPc ? 'px-2 px-sm-3' : 'px-3';

            btn.setAttribute('data-safari-audio-toggle', '1');

            if (!enabled) {
                btn.setAttribute('data-audio-locked', '0');
                btn.className = isDark
                    ? `btn btn-sm btn-outline-light text-on-brand-muted rounded-pill ${padClass} d-flex align-items-center gap-1 shadow-sm`
                    : `btn btn-sm btn-outline-secondary bg-white text-muted rounded-pill ${padClass} d-flex align-items-center gap-1 shadow-xs`;
                btn.innerHTML = `<i class="bi bi-volume-mute-fill" aria-hidden="true"></i> <span class="${labelClass}">Sonido OFF</span>`;
                btn.setAttribute('aria-pressed', 'false');
                btn.title = 'Alertas sonoras silenciadas. Clic para activar.';
                return;
            }

            if (!unlocked) {
                btn.setAttribute('data-audio-locked', '1');
                btn.className = `btn btn-sm btn-warning text-dark rounded-pill ${padClass} d-flex align-items-center gap-1 shadow-sm fw-bold`;
                btn.innerHTML = `<i class="bi bi-volume-up-fill" aria-hidden="true"></i> <span class="${labelClass}">Activar Sonido</span>`;
                btn.setAttribute('aria-pressed', 'true');
                btn.title = 'Haz clic aquí (o toca la pantalla) para habilitar las alertas de sonido del navegador.';
                return;
            }

            btn.setAttribute('data-audio-locked', '0');
            btn.className = isDark
                ? `btn btn-sm btn-outline-light rounded-pill ${padClass} d-flex align-items-center gap-1 shadow-sm`
                : `btn btn-sm btn-success text-white rounded-pill ${padClass} d-flex align-items-center gap-1 shadow-xs fw-bold`;
            btn.innerHTML = `<i class="bi bi-volume-up-fill" aria-hidden="true"></i> <span class="${labelClass}">Sonido ON</span>`;
            btn.setAttribute('aria-pressed', 'true');
            btn.title = 'Alerta sonora activa y desbloqueada. Clic para silenciar.';
        }

        function bindToggleButton(options) {
            const cfg = {
                buttonId: options.buttonId,
                storageKey: options.storageKey,
                testProfile: options.testProfile || 'pedido_listo',
                variant: options.variant || 'light-header',
            };
            if (!boundButtons.some((b) => b.buttonId === cfg.buttonId)) {
                boundButtons.push(cfg);
            }

            probeInitialState();
            bindUnlockListeners();

            const btn = document.getElementById(cfg.buttonId);
            if (btn && btn.dataset.safariAudioBound !== '1') {
                btn.dataset.safariAudioBound = '1';
                btn.addEventListener('click', async () => {
                    const wasLocked = btn.getAttribute('data-audio-locked') === '1';
                    const currentlyEnabled = isEnabled(cfg.storageKey);

                    if (currentlyEnabled && wasLocked) {
                        pendingProfile = null;
                    }
                    ensureContextFromGesture();

                    // Si estaba pendiente de primer gesto, este clic desbloquea y prueba el timbre sin apagarlo
                    if (currentlyEnabled && wasLocked) {
                        const ctx = await getRunningContext();
                        if (ctx) {
                            playOnContext(ctx, cfg.testProfile);
                        }
                        refreshButtonUI(cfg);
                        return;
                    }

                    const nextState = !currentlyEnabled;
                    setEnabled(cfg.storageKey, nextState);
                    if (nextState) {
                        const ctx = await getRunningContext();
                        if (ctx) {
                            playOnContext(ctx, cfg.testProfile);
                        }
                    }
                    refreshButtonUI(cfg);
                });
            }
            refreshButtonUI(cfg);
        }

        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'visible' && audioCtx && audioCtx.state === 'suspended' && unlocked) {
                audioCtx.resume().catch(() => {});
            }
        });

        probeInitialState();
        bindUnlockListeners();

        return {
            play,
            isEnabled,
            setEnabled,
            bindToggleButton,
            isUnlocked: () => unlocked,
            unlock: ensureContextFromGesture,
        };
    })();

    const SafariReadyNotifier = (() => {
        const deferredQueue = [];
        const activeToasts = new Map();
        let modalObserverBound = false;
        let modalMutationObserver = null;
        let fallbackModalTimer = null;
        let isFlushing = false;

        function normalizeKey(item) {
            return item && item.key ? String(item.key) : '';
        }

        function isItemRead(key) {
            return Boolean(key && global.SafariSync?.isRead?.(key));
        }

        function hasOpenModal() {
            return Boolean(document.querySelector('.modal.show, dialog[open], .swal2-container'));
        }

        function announceText(text) {
            if (!text) return;
            if (typeof document.body?.ariaNotify === 'function') {
                try {
                    document.body.ariaNotify(text);
                    return;
                } catch (_err) {}
            }
            const liveRegion = document.getElementById('safariReadyAriaLive');
            if (liveRegion) {
                liveRegion.textContent = '';
                if (typeof global.requestAnimationFrame === 'function') {
                    global.requestAnimationFrame(() => {
                        liveRegion.textContent = text;
                    });
                } else {
                    liveRegion.textContent = text;
                }
            }
        }

        function stopModalReplayWatchers() {
            if (modalMutationObserver) {
                modalMutationObserver.disconnect();
                modalMutationObserver = null;
            }
            clearTimeout(fallbackModalTimer);
            fallbackModalTimer = null;
        }

        function startModalReplayWatchers() {
            if (deferredQueue.length === 0) {
                stopModalReplayWatchers();
                return;
            }
            if (typeof MutationObserver === 'function' && document.body && typeof document.body.nodeType === 'number') {
                if (!modalMutationObserver) {
                    modalMutationObserver = new MutationObserver(() => {
                        if (deferredQueue.length === 0) {
                            stopModalReplayWatchers();
                            return;
                        }
                        if (!hasOpenModal()) {
                            flushDeferred();
                        }
                    });
                    modalMutationObserver.observe(document.body, {
                        childList: true,
                        subtree: true,
                        attributes: true,
                        attributeFilter: ['class', 'open'],
                    });
                }
                return;
            }
            if (!fallbackModalTimer) {
                const pollModalClosed = () => {
                    fallbackModalTimer = null;
                    if (deferredQueue.length === 0) return;
                    if (!hasOpenModal()) {
                        flushDeferred();
                        return;
                    }
                    fallbackModalTimer = setTimeout(pollModalClosed, 350);
                };
                fallbackModalTimer = setTimeout(pollModalClosed, 350);
            }
        }

        function showToastElement(item) {
            const key = normalizeKey(item);
            // Un acuse puede terminar mientras este aviso espera el cierre del modal.
            if (isItemRead(key)) return;
            const region = document.getElementById('safariReadyToastRegion');
            if (!region) return;

            if (key && activeToasts.has(key)) {
                activeToasts.get(key).dismiss(false);
            }

            const toastEl = document.createElement('div');
            const toastId = 'safariReadyToast_' + String(key || Date.now()).replace(/[^a-zA-Z0-9_-]/g, '_');
            const existing = typeof document.getElementById === 'function' ? document.getElementById(toastId) : null;
            if (existing) {
                try {
                    if (typeof existing.hidePopover === 'function') existing.hidePopover();
                } catch (_err) {}
                if (typeof existing.remove === 'function') existing.remove();
            }

            toastEl.id = toastId;
            toastEl.dataset.readyKeys = key;
            toastEl.className = 'safari-ready-toast rounded-4';
            toastEl.setAttribute('role', 'status');

            const header = document.createElement('div');
            header.className = 'safari-ready-toast-header';

            const titleWrap = document.createElement('div');
            const title = document.createElement('div');
            title.className = 'safari-ready-toast-title';
            title.innerHTML = '<i class="bi bi-bell-fill text-success me-1" aria-hidden="true"></i>';
            const titleSpan = document.createElement('span');
            titleSpan.textContent = `¡Pedido Listo en ${item.estacion || 'Cocina'}!`;
            title.appendChild(titleSpan);

            const meta = document.createElement('div');
            meta.className = 'safari-ready-toast-meta';
            const strongCode = document.createElement('strong');
            strongCode.textContent = `#${item.codigo || ('COM-' + String(item.pedido_id || '').padStart(4, '0'))}`;
            meta.appendChild(strongCode);
            meta.appendChild(document.createTextNode(` • ${item.mesa || 'Mostrador'}`));

            titleWrap.appendChild(title);
            titleWrap.appendChild(meta);

            const closeBtn = document.createElement('button');
            closeBtn.type = 'button';
            closeBtn.className = 'btn-close safari-toast-close-btn';
            closeBtn.setAttribute('aria-label', 'Marcar leído el aviso de pedido listo');
            closeBtn.title = 'Marcar leído';

            header.appendChild(titleWrap);
            header.appendChild(closeBtn);
            toastEl.appendChild(header);

            let priorFocus = document.activeElement;
            let restoreFocusPending = false;
            let hideTimer = null;

            function dismissToast(restoreFocusIfFocused) {
                clearTimeout(hideTimer);
                if (key && activeToasts.get(key)?.toastEl === toastEl) {
                    activeToasts.delete(key);
                }
                const wasFocusedInside = restoreFocusPending
                    || (typeof toastEl.contains === 'function' && toastEl.contains(document.activeElement));
                toastEl.classList.remove('safari-toast-open');
                if (typeof toastEl.remove === 'function') {
                    toastEl.remove();
                }
                if ((restoreFocusIfFocused || restoreFocusPending)
                    && wasFocusedInside
                    && priorFocus
                    && priorFocus.isConnected !== false
                    && typeof priorFocus.focus === 'function') {
                    restoreFocusPending = false;
                    priorFocus.focus();
                } else if (restoreFocusIfFocused) {
                    restoreFocusPending = false;
                }
            }

            function scheduleAutoHide() {
                clearTimeout(hideTimer);
                hideTimer = setTimeout(() => {
                    if (toastEl.matches(':hover') || toastEl.contains(document.activeElement)) {
                        scheduleAutoHide();
                        return;
                    }
                    dismissToast(false);
                }, 12000);
            }

            closeBtn.addEventListener('click', async () => {
                restoreFocusPending = (typeof toastEl.contains === 'function' && toastEl.contains(document.activeElement))
                    || document.activeElement === closeBtn;
                closeBtn.disabled = true;
                const estacion = key.split(':')[1] || 'TODAS';
                if (await global.SafariSync.acknowledge(item.pedido_id, estacion)) {
                    dismissToast(true);
                } else {
                    closeBtn.disabled = false;
                    if (restoreFocusPending && typeof closeBtn.focus === 'function') {
                        closeBtn.focus();
                    }
                    restoreFocusPending = false;
                }
            });
            toastEl.addEventListener('mouseenter', () => clearTimeout(hideTimer));
            toastEl.addEventListener('mouseleave', scheduleAutoHide);
            toastEl.addEventListener('focusin', (ev) => {
                clearTimeout(hideTimer);
                if (ev?.relatedTarget
                    && typeof toastEl.contains === 'function'
                    && !toastEl.contains(ev.relatedTarget)
                    && typeof ev.relatedTarget.focus === 'function') {
                    priorFocus = ev.relatedTarget;
                }
            });
            toastEl.addEventListener('focusout', scheduleAutoHide);

            if (key) {
                activeToasts.set(key, { toastEl, dismiss: dismissToast });
            }

            region.appendChild(toastEl);
            if (typeof global.requestAnimationFrame === 'function') {
                global.requestAnimationFrame(() => toastEl.classList.add('safari-toast-open'));
            } else {
                toastEl.classList.add('safari-toast-open');
            }

            announceText(`Pedido ${item.codigo} listo en ${item.estacion || 'Cocina'} para ${item.mesa || 'Mostrador'}`);
            scheduleAutoHide();
        }

        function purgeKeys(keys) {
            const keySet = new Set(Array.isArray(keys) ? keys.map((k) => String(k)) : []);
            for (let idx = deferredQueue.length - 1; idx >= 0; idx--) {
                const qKey = normalizeKey(deferredQueue[idx]);
                if ((qKey && keySet.has(qKey)) || isItemRead(qKey)) {
                    deferredQueue.splice(idx, 1);
                }
            }
            for (const [k, entry] of Array.from(activeToasts.entries())) {
                if (keySet.has(k) || isItemRead(k)) {
                    entry.dismiss(true);
                }
            }
            const region = document.getElementById('safariReadyToastRegion');
            if (region && typeof region.querySelectorAll === 'function') {
                region.querySelectorAll('.safari-ready-toast, [id^="safariReadyToast_"]').forEach((toastEl) => {
                    const domKey = String(toastEl?.dataset?.readyKeys || '');
                    if (domKey && (keySet.has(domKey) || isItemRead(domKey))) {
                        if (activeToasts.has(domKey)) activeToasts.get(domKey).dismiss(true);
                        else if (typeof toastEl.remove === 'function') toastEl.remove();
                    }
                });
            }
            if (deferredQueue.length === 0) {
                stopModalReplayWatchers();
            }
        }

        function reconcileListos(listosDetalle) {
            if (!Array.isArray(listosDetalle)) return;
            const activeKeys = new Set(listosDetalle.map((entry) => normalizeKey(entry)).filter(Boolean));
            for (let idx = deferredQueue.length - 1; idx >= 0; idx--) {
                const qKey = normalizeKey(deferredQueue[idx]);
                if (!qKey || !activeKeys.has(qKey) || isItemRead(qKey)) {
                    deferredQueue.splice(idx, 1);
                }
            }
            for (const [k, entry] of Array.from(activeToasts.entries())) {
                if (!activeKeys.has(k) || isItemRead(k)) {
                    entry.dismiss(true);
                }
            }
            const region = document.getElementById('safariReadyToastRegion');
            if (region && typeof region.querySelectorAll === 'function') {
                region.querySelectorAll('.safari-ready-toast, [id^="safariReadyToast_"]').forEach((toastEl) => {
                    const domKey = String(toastEl?.dataset?.readyKeys || '');
                    if (!domKey || !activeKeys.has(domKey) || isItemRead(domKey)) {
                        if (domKey && activeToasts.has(domKey)) activeToasts.get(domKey).dismiss(true);
                        else if (typeof toastEl.remove === 'function') toastEl.remove();
                    }
                });
            }
            if (deferredQueue.length === 0) {
                stopModalReplayWatchers();
            }
        }

        function flushDeferred() {
            if (isFlushing || deferredQueue.length === 0) return;
            if (hasOpenModal()) return;
            isFlushing = true;
            stopModalReplayWatchers();
            try {
                while (deferredQueue.length > 0 && !hasOpenModal()) {
                    const nextItem = deferredQueue.shift();
                    showToastElement(nextItem);
                }
            } finally {
                isFlushing = false;
                if (deferredQueue.length > 0) {
                    startModalReplayWatchers();
                }
            }
        }

        function bindModalCloseReplay() {
            if (modalObserverBound) return;
            modalObserverBound = true;
            document.addEventListener('hidden.bs.modal', flushDeferred);
            document.addEventListener('close', flushDeferred, true);
            document.addEventListener('safari:aviso-leido', () => purgeKeys([]));
        }

        function notifyReady(item) {
            if (!item) return;
            const key = normalizeKey(item);
            if (isItemRead(key)) return;
            bindModalCloseReplay();
            if (hasOpenModal()) {
                if (!key || !deferredQueue.some((q) => normalizeKey(q) === key)) {
                    deferredQueue.push(item);
                }
                startModalReplayWatchers();
                return;
            }
            showToastElement(item);
        }

        return { notifyReady, reconcileListos, purgeKeys };
    })();

    const SafariSyncBus = (() => {
        let channel = null;
        if (typeof BroadcastChannel !== 'undefined') {
            try {
                channel = new BroadcastChannel('safari_pos_sync_v1');
            } catch (_err) {
                channel = null;
            }
        }

        function publish(payload) {
            if (!channel) return;
            try {
                channel.postMessage({ ...payload, ts: Date.now() });
            } catch (_err) {}
        }

        function subscribe(handler) {
            if (!channel || typeof handler !== 'function') return;
            channel.addEventListener('message', (ev) => {
                if (ev && ev.data) handler(ev.data);
            });
        }

        return { publish, subscribe };
    })();

    SafariSyncBus.subscribe((ev) => {
        if (ev && ev.type === 'aviso_leido') {
            SafariReadyNotifier?.purgeKeys?.(ev.claves_leidas || []);
        }
    });

    /**
     * Monitor liviano reutilizable para pantallas POS secundarias (/vendedor/crear-ticket/)
     * que solo necesitan escuchar alertas sonoras y toasts de pedidos listos sin descargar HTML completo.
     */
    const SafariReadyMonitor = (() => {
        function start(options) {
            const storageKey = options.storageKey || 'safari_audio_v2_cajero';
            const visibleMs = options.visibleMs || 2000;
            let seenKeys = null;
            let lastVersion = null;
            let inFlight = false;
            let pendingRun = false;
            let timerId = null;

            function schedule(customDelay) {
                clearTimeout(timerId);
                if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
                    return;
                }
                const delay = typeof customDelay === 'number' ? customDelay : visibleMs;
                timerId = setTimeout(tick, delay);
            }

            async function tick() {
                if (global.SafariSync?.isSessionExpired?.()) {
                    clearTimeout(timerId);
                    return;
                }
                if (typeof document !== 'undefined' && document.visibilityState && document.visibilityState !== 'visible') {
                    return;
                }
                if (inFlight) {
                    pendingRun = true;
                    return;
                }
                inFlight = true;
                const revisionLecturas = global.SafariSync.revision;
                try {
                    const search = (global.location && global.location.search) || '';
                    const resp = await global.SafariSync.fetch('/api/sincronizacion/estado/' + search, {
                        headers: { 'X-Requested-With': 'XMLHttpRequest' },
                        priority: 'low',
                    });
                    if (resp && resp.ok) {
                        const ct = (resp.headers && typeof resp.headers.get === 'function')
                            ? String(resp.headers.get('content-type') || '').toLowerCase()
                            : 'application/json';
                        if (!ct.includes('application/json')) return;
                        const delta = await resp.json();
                        if (revisionLecturas !== global.SafariSync.revision) return;
                        if (delta && delta.sesion_expirada) {
                            global.SafariSync?.handleSessionExpired?.('delta', delta.error || '');
                            return;
                        }
                        if (global.SafariSync?.checkLocalChange?.(delta)) return;
                        if (delta.ok && Array.isArray(delta.listos_detalle)) {
                            SafariReadyNotifier?.reconcileListos?.(delta.listos_detalle);
                            const actuales = new Set(delta.listos_detalle.map((i) => i.key));
                            if (seenKeys === null) {
                                // Primera lectura establece línea base sin sonar pedidos históricos
                                seenKeys = actuales;
                            } else {
                                const nuevos = delta.listos_detalle.filter((i) => i.key && !seenKeys.has(i.key));
                                seenKeys = actuales;
                                if (nuevos.length > 0) {
                                    SafariAudioAlerts.play('pedido_listo', storageKey);
                                    nuevos.slice(0, 3).forEach((i) => SafariReadyNotifier.notifyReady(i));
                                }
                            }
                        }
                        if (delta.ok && delta.version) {
                            if (lastVersion === null) {
                                lastVersion = delta.version;
                            } else if (delta.version !== lastVersion) {
                                lastVersion = delta.version;
                                if (typeof options.onVersionChange === 'function') {
                                    try { options.onVersionChange(delta); } catch (_err) {}
                                }
                                if (typeof document !== 'undefined' && typeof CustomEvent === 'function' && typeof document.dispatchEvent === 'function') {
                                    document.dispatchEvent(new CustomEvent('safari:sync-version', { detail: delta }));
                                }
                            }
                        }
                    }
                } catch (_err) {
                } finally {
                    inFlight = false;
                    if (global.SafariSync?.isSessionExpired?.()) {
                        clearTimeout(timerId);
                    } else if (pendingRun) {
                        pendingRun = false;
                        schedule(80);
                    } else {
                        schedule();
                    }
                }
            }

            document.addEventListener('visibilitychange', () => {
                if (document.visibilityState === 'visible') {
                    tick();
                } else {
                    clearTimeout(timerId);
                }
            });

            SafariSyncBus.subscribe((ev) => {
                if (ev && ev.type === 'pedido_estado') {
                    tick();
                }
            });

            tick();
        }

        return { start };
    })();

    global.SafariAudioAlerts = SafariAudioAlerts;
    global.SafariReadyNotifier = SafariReadyNotifier;
    global.SafariSyncBus = SafariSyncBus;
    global.SafariReadyMonitor = SafariReadyMonitor;
})(window);
