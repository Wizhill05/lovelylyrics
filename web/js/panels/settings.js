// Settings kept in this browser. Lyric folders are the helper's settings
// (config.json), on purpose: a page never decides file paths.

import { formatOffset } from "../backend.js";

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
        this.select("Tunnel theme: car sounds", "tunnelSound", [["off", "Off"], ["quiet", "Quiet"], ["on", "On"]]);
        this.check("Tunnel theme: engine sound", "tunnelEngine");

        this.buildLan();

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

    // "Show on another screen": the helper serves this page on the local network too.
    // Only the playing device's own pages get the switch (and the link, which holds the key).
    buildLan() {
        const box = el("div", "lan");
        box.hidden = true;
        box.append(el("h3", "", "Show on another screen"));
        const inp = document.createElement("input");
        inp.type = "checkbox";
        inp.addEventListener("change", () => {
            this.lanBusy = true;
            this.b.send({ cmd: "lan", on: inp.checked });
        });
        const l = el("label", "field");
        l.append(el("span", "", "Share on this Wi-Fi"), inp);
        const url = el("p", "lan-url");
        const note = el("p", "hint");
        const row = el("div", "row");
        const copy = el("button", "pill", "Copy link");
        copy.type = "button";
        copy.addEventListener("click", () => {
            const text = url.textContent;
            const done = () => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy link"; }, 1500); };
            if (navigator.clipboard && window.isSecureContext) {
                navigator.clipboard.writeText(text).then(done, () => this.selectUrl(url));
            } else {
                this.selectUrl(url);
            }
        });
        const fresh = el("button", "pill", "New link");
        fresh.type = "button";
        fresh.title = "Make a new link; devices using the old one are disconnected";
        fresh.addEventListener("click", () => this.b.send({ cmd: "lan", newKey: true }));
        row.append(copy, fresh);
        box.append(l, url, row, note);
        this.root.append(box);
        this.lanParts = { box, inp, url, row, note };
    }

    selectUrl(node) {
        const range = document.createRange();
        range.selectNodeContents(node);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
    }

    renderLan() {
        const { box, inp, url, row, note } = this.lanParts;
        const lan = this.b.lan;
        box.hidden = !lan;
        if (!lan) return;
        this.lanBusy = false;
        inp.checked = Boolean(lan.on);
        url.textContent = lan.on ? lan.url || "" : "";
        url.hidden = row.hidden = !(lan.on && lan.url);
        if (lan.error) {
            note.textContent = lan.error;
        } else if (lan.on && lan.url) {
            const n = Number(lan.viewers) || 0;
            note.textContent = "Open this link in a browser on a phone, tablet, TV or computer on the same Wi-Fi. "
                + "Anyone with the link can watch and control playback; \u201cNew link\u201d locks them out. "
                + (n ? `${n} other screen${n === 1 ? "" : "s"} watching.` : "")
                + (lan.note ? " " + lan.note : "");
        } else {
            note.textContent = "Lets another device on the same Wi-Fi show these lyrics while this one plays.";
        }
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
        this.renderLan();
        const b = this.b;
        const parts = [];
        parts.push(b.connected ? "Connected to the helper." : "Not connected to the helper.");
        if (b.trackId) {
            if (b.lines.length) {
                parts.push(`Lyrics from ${b.providerName || "?"}${b.fromStore ? " (saved copy)" : ""}, `
                    + (b.hasWordSync ? "word by word." : "line by line."));
            }
            if (b.trackOffsetMs) parts.push(`This song: ${formatOffset(b.trackOffsetMs)}.`);
            if (b.player) parts.push(`Player: ${b.player.replace(/^org\.mpris\.MediaPlayer2\./, "").replace(/^(win|mac):/, "")}.`);
        }
        this.info.textContent = parts.join(" ");
    }

    toggle() { this.open ? this.close() : this.show(); }

    show() {
        this.open = true;
        this.root.hidden = false;
        this.refresh();
        if (this.b.lan) this.b.send({ cmd: "lan" });   // the address may have changed (other Wi-Fi)
        this.onOpen();
    }

    close() {
        this.open = false;
        this.root.hidden = true;
    }
}
