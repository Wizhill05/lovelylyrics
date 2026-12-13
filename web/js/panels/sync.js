// The timing fixer: lyric lines and words scroll past a fixed "now" playhead. Fix the offset by
// dragging the lyrics, the wheel, the nudge buttons or Tap. A port of ilovelyrics' SyncPanel.qml.
// The per-song result is saved by the helper; the global default lives in the settings.

import { formatOffset } from "../backend.js";

const SEC = 1e9;
const MS = 1e6;
const ACCENT = "#5ee6a0";
const STEPS = [-500, -100, -10, 0, 10, 100, 500];

function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
}

export class SyncPanel {
    constructor(host, { backend, requestRender, wake, toast }) {
        this.b = backend;
        this.requestRender = requestRender;
        this.wake = wake;
        this.toast = toast;
        this.open = false;
        this.pinned = false;
        this.peekTimer = 0;
        this.onOpen = () => {};

        const root = el("section", "panel sync-panel");
        root.hidden = true;
        root.setAttribute("aria-label", "Lyric timing");
        const close = el("button", "close", "×");
        close.type = "button";
        close.title = "Close (Esc)";
        close.addEventListener("click", () => this.close());

        const head = el("div", "row sync-head");
        const title = el("h2", "", "Timing");
        this.readout = el("span", "big", "±0 ms");
        this.detail = el("span", "hint", "");
        const reset = el("button", "pill", "Reset this song");
        reset.type = "button";
        reset.addEventListener("click", () => { this.b.resetTrackOffset(); this.interacted(); });
        head.append(title, this.readout, this.detail, reset);

        this.canvas = el("canvas", "sync-timeline");
        this.canvas.height = 84;
        this.canvas.setAttribute("aria-hidden", "true");
        this.ctx = this.canvas.getContext("2d");

        const nudges = el("div", "row sync-nudges");
        for (const step of STEPS) {
            const btn = el("button", step === 0 ? "pill primary" : "pill", step === 0 ? "Tap" : (step > 0 ? "+" : "−") + Math.abs(step));
            btn.type = "button";
            btn.title = step === 0 ? "Click when a line starts (T)" : step > 0 ? "Lyrics earlier" : "Lyrics later";
            btn.addEventListener("click", () => (step === 0 ? this.tap() : this.nudge(step)));
            nudges.append(btn);
        }

        const hint = el("p", "hint");
        hint.append("Drag the lyrics, scroll, or use ");
        for (const [k, t] of [["↑", " / "], ["↓", " to nudge (Shift ×10), "], ["T", " to tap when a line starts, "], ["Backspace", " to reset."]]) {
            hint.append(el("kbd", "", k), t);
        }
        const global = el("p", "hint sync-global");
        this.globalText = global;

        root.append(close, head, this.canvas, nudges, hint, global);
        host.append(root);
        this.root = root;

        // Drag: dragged right = the lyrics arrive later = smaller offset.
        let drag = null;
        this.canvas.addEventListener("pointerdown", (e) => {
            drag = { x: e.clientX, start: this.b.trackOffsetMs };
            this.canvas.setPointerCapture(e.pointerId);
            this.interacted();
        });
        this.canvas.addEventListener("pointermove", (e) => {
            if (!drag) return;
            const nsPerPx = this.windowNs / Math.max(1, this.canvas.clientWidth);
            const ms = drag.start - ((e.clientX - drag.x) * nsPerPx) / MS;
            this.b.setTrackOffset(Math.round(ms / 10) * 10);
            this.interacted();
        });
        const end = () => { drag = null; };
        this.canvas.addEventListener("pointerup", end);
        this.canvas.addEventListener("pointercancel", end);

        let acc = 0;
        root.addEventListener("wheel", (e) => {
            e.preventDefault();
            e.stopPropagation();
            acc += -(e.deltaY || e.deltaX) * (e.deltaMode === 1 ? 40 : 1);
            const step = e.shiftKey ? 10 : e.ctrlKey ? 250 : 50;
            while (Math.abs(acc) >= 100) {
                this.nudge(acc > 0 ? step : -step);
                acc += acc > 0 ? -100 : 100;
            }
        }, { passive: false });
    }

    get windowNs() { return this.canvas.clientWidth < 400 ? 6 * SEC : 9 * SEC; }

    show(pinned) {
        this.pinned = pinned || this.pinned;
        if (!this.open) {
            this.open = true;
            this.root.hidden = false;
            this.onOpen();
        }
        clearTimeout(this.peekTimer);
        if (!this.pinned) this.peekTimer = setTimeout(() => this.close(), 4500);
        this.update();
        this.requestRender();
    }

    close() {
        this.open = false;
        this.pinned = false;
        clearTimeout(this.peekTimer);
        this.root.hidden = true;
    }

    // A nudge only "peeks" the panel; it hides again a few seconds after the last one.
    interacted() {
        this.wake();
        if (this.open && !this.pinned) {
            clearTimeout(this.peekTimer);
            this.peekTimer = setTimeout(() => this.close(), 4500);
        }
    }

    nudge(ms) {
        this.b.adjustOffset(ms);
        this.interacted();
    }

    tap() {
        this.interacted();
        const r = this.b.tapSync();
        if (r.ok) {
            this.toast(r.count > 1 ? `Tap ${r.count}: lined up with “${r.text}”` : `Lined up with “${r.text}”`, 1400);
        } else {
            this.toast("Tap when a line starts: no line close enough", 1400);
        }
    }

    update() {
        const b = this.b;
        this.readout.textContent = formatOffset(b.offsetMs);
        this.detail.textContent = b.globalOffsetMs !== 0
            ? `this song ${formatOffset(b.trackOffsetMs)}, all songs ${formatOffset(b.globalOffsetMs)}`
            : (b.trackOffsetMs !== 0 ? "saved for this song" : "");
        this.globalText.textContent = "Positive = lyrics earlier. The fix is saved for this song and comes back next time it plays. "
            + "A default for all songs is in Settings.";
    }

    draw() {
        const c = this.canvas;
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        const w = Math.round(c.clientWidth * dpr);
        const h = Math.round(84 * dpr);
        if (c.width !== w || c.height !== h) {
            c.width = w;
            c.height = h;
        }
        const ctx = this.ctx;
        const b = this.b;
        const pos = b.displayPosNs;
        const win = this.windowNs;
        const nsPerPx = win / Math.max(1, c.clientWidth);
        const center = c.clientWidth / 2;
        const x = (ns) => center + (ns - pos) / nsPerPx;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, c.clientWidth, 84);
        ctx.fillStyle = "rgba(255,255,255,0.035)";
        ctx.fillRect(0, 0, c.clientWidth, 84);

        // second ticks
        ctx.fillStyle = "rgba(255,255,255,0.16)";
        const first = Math.floor((pos - win / 2) / SEC);
        for (let s = first; s <= first + Math.ceil(win / SEC) + 1; s++) ctx.fillRect(Math.round(x(s * SEC)), 80, 1, 4);

        ctx.font = "12px " + getComputedStyle(document.body).fontFamily;
        ctx.textBaseline = "top";
        const lo = pos - win;
        const hi = pos + win;
        const active = b.activeLineIndex;
        for (let i = 0; i < b.lines.length; i++) {
            const line = b.lines[i];
            if (!line.text || line.endNs < lo || line.timeNs > hi) continue;
            const isActive = i === active;
            const isPast = i < active;
            const lx = x(line.timeNs);
            ctx.fillStyle = isActive ? ACCENT : `rgba(255,255,255,${isPast ? 0.22 : 0.5})`;
            ctx.fillRect(lx - 1, 0, 2, 84);
            const maxW = Math.max(0, Math.min((line.nextTimeNs - line.timeNs) / nsPerPx - 12, 260));
            ctx.fillStyle = isActive ? "#fff" : `rgba(255,255,255,${isPast ? 0.3 : 0.65})`;
            let text = line.text;
            if (ctx.measureText(text).width > maxW) {
                while (text.length > 1 && ctx.measureText(text + "…").width > maxW) text = text.slice(0, -1);
                text += "…";
            }
            if (maxW > 10) ctx.fillText(text, lx + 6, 6);
            for (const tok of line.tokens) {
                const tx = x(tok.startNs) + 1;
                const tw = Math.max(2, (tok.endNs - tok.startNs) / nsPerPx - 2);
                ctx.fillStyle = tok.startNs <= pos ? (isActive ? ACCENT : "rgba(255,255,255,0.4)") : "rgba(255,255,255,0.14)";
                ctx.fillRect(tx, 66, tw, 8);
            }
        }
        if (b.lines.length === 0) {
            ctx.fillStyle = "rgba(255,255,255,0.45)";
            ctx.textAlign = "center";
            ctx.fillText("No synced lyrics", center, 36);
            ctx.textAlign = "left";
        }
        // playhead: where the audio is now
        ctx.fillStyle = "#fff";
        ctx.fillRect(center - 1, 0, 2, 84);
    }
}
