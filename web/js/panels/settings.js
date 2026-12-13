// Settings kept in this browser. Lyric folders and allowed sites are the helper's settings
// (~/.config/lovelylyrics/config.json), on purpose: a page never decides file paths.

import { formatOffset } from "../backend.js";
import { servedByHelper } from "../connection.js";

function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
}

export class SettingsPanel {
    constructor(host, { backend, settings, conn, onOpen }) {
        this.b = backend;
        this.s = settings;
        this.conn = conn;
        this.onOpen = onOpen;
        this.open = false;

        const root = el("section", "panel settings-panel");
        root.hidden = true;
        root.setAttribute("aria-label", "Settings");
        const close = el("button", "close", "×");
        close.type = "button";
        close.title = "Close (Esc)";
        close.addEventListener("click", () => this.close());
        root.append(close, el("h2", "", "Settings"), el("p", "sub", "Kept in this browser."));
        this.root = root;

        this.fields = [];
        this.select("Hide rude words", "profanityFilter", [["none", "Off"], ["partial", "Partly (f**k)"], ["full", "Fully (****)"]]);
        this.select("Frame rate cap", "maxFps", [[30, "30 fps"], [60, "60 fps"], [90, "90 fps"], [120, "120 fps"], [144, "144 fps"], [0, "Screen rate"]], Number);
        this.number("Timing for all songs (ms, + = earlier)", "globalOffsetMs", -5000, 5000, 10);
        this.check("Song and controls while the mouse moves", "showTransport");
        this.check("Word theme: lower resolution (faster)", "wordLowRes");
        if (!servedByHelper()) this.number("Helper port", "helperPort", 1024, 65535, 1);

        this.info = el("p", "hint");
        root.append(this.info);
        const keys = el("p", "hint");
        keys.append("Keys: ");
        const list = [["Space", "play/pause"], ["← →", "seek 5 s"], ["N P", "next/previous"], ["O", "timing"],
            ["T", "tap sync"], ["↑ ↓", "nudge timing"], ["R", "other lyrics"], ["F", "full screen"], ["1–5", "themes"], ["S", "settings"]];
        list.forEach(([k, t], i) => keys.append(el("kbd", "", k), " " + t + (i + 1 < list.length ? ", " : ".")));
        root.append(keys);

        host.append(root);
        settings.addEventListener("change", () => this.refresh());
        backend.addEventListener("change", (e) => { if (this.open && e.detail !== "tick") this.refresh(); });
    }

    field(label, control) {
        const l = el("label", "field");
        l.append(el("span", "", label), control);
        this.root.append(l);
    }

    select(label, key, options, cast = String) {
        const sel = document.createElement("select");
        for (const [v, t] of options) {
            const o = el("option", "", t);
            o.value = String(v);
            sel.append(o);
        }
        sel.addEventListener("change", () => this.s.set(key, cast(sel.value)));
        this.fields.push(() => { sel.value = String(this.s.get(key)); });
        this.field(label, sel);
    }

    number(label, key, min, max, step) {
        const inp = document.createElement("input");
        Object.assign(inp, { type: "number", min, max, step });
        inp.addEventListener("change", () => {
            if (key === "globalOffsetMs") this.b.setGlobalOffset(Number(inp.value));
            else this.s.set(key, Number(inp.value));
            inp.value = String(this.s.get(key));
        });
        this.fields.push(() => { if (document.activeElement !== inp) inp.value = String(this.s.get(key)); });
        this.field(label, inp);
    }

    check(label, key) {
        const inp = document.createElement("input");
        inp.type = "checkbox";
        inp.addEventListener("change", () => this.s.set(key, inp.checked));
        this.fields.push(() => { inp.checked = Boolean(this.s.get(key)); });
        this.field(label, inp);
    }

    refresh() {
        for (const f of this.fields) f();
        const b = this.b;
        const parts = [];
        parts.push(b.connected ? "Connected to the helper." : "Not connected to the helper.");
        if (b.trackId) {
            if (b.lines.length) {
                parts.push(`Lyrics from ${b.providerName || "?"}${b.fromStore ? " (saved copy)" : ""}, `
                    + (b.hasWordSync ? "word by word." : "line by line."));
            }
            if (b.trackOffsetMs) parts.push(`This song: ${formatOffset(b.trackOffsetMs)}.`);
            if (b.player) parts.push(`Player: ${b.player.replace("org.mpris.MediaPlayer2.", "")}.`);
        }
        this.info.textContent = parts.join(" ");
    }

    toggle() { this.open ? this.close() : this.show(); }

    show() {
        this.open = true;
        this.root.hidden = false;
        this.refresh();
        this.onOpen();
    }

    close() {
        this.open = false;
        this.root.hidden = true;
    }
}
