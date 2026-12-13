// "Brat": flat lime green, one lowercase black word in the middle, softly blurred, punctuation
// stripped. A port of ilovelyrics' MinimalCinemaTheme.qml (GPL-3.0).
//
// The page only changes when the shown word changes: every frame merely finds the current group.

import { statusText } from "../status.js";

const MS = 1e6;
const MIN_SHOW_NS = 200 * MS;   // shorter words are bundled with the next ones
const MAX_REPEAT_STEPS = 4;
const REPEAT_STEP = 0.18;       // "yeah yeah yeah": each repeat a step bigger
const BG_SCALE = 0.6;           // (backing vocals) are drawn smaller
const STRETCH_Y = 1.18;
export const BRAT_FONT = 'Calibri, Carlito, "Liberation Sans Narrow", "Arial Narrow", "Helvetica Neue", Arial, sans-serif';

const PUNCT = /[!"#$%&'()*+,\-./:;<=>?@[\\\]^_`{|}~¡¿«»‹›“”„‘’‚–—…·•‧，。！？、；：（）【】《》〈〉「」『』〔〕]/g;

export function cleanWord(word) {
    return String(word || "").toLowerCase().replace(PUNCT, "").trim();
}

// The line split into display groups: [{startNs, text, parts: [{text, bg, spaceBefore}]}]. A word
// shows from its start until the next one starts; groups last at least MIN_SHOW_NS.
export function wordGroups(line) {
    if (!line || !line.tokens || line.tokens.length === 0) return [];
    const toks = line.tokens;
    const lineEnd = Number(line.endNs || 0);
    const groups = [];
    let cur = null;
    let inParen = false;
    for (let i = 0; i < toks.length; i++) {
        const raw = String(toks[i].text || "").trim();
        const bg = inParen || raw.startsWith("(");
        for (const ch of raw) {
            if (ch === "(") inParen = true;
            else if (ch === ")") inParen = false;
        }
        const start = Number(toks[i].startNs || 0);
        const end = i + 1 < toks.length ? Number(toks[i + 1].startNs || 0) : Math.max(lineEnd, Number(toks[i].endNs || 0));
        const word = cleanWord(toks[i].text);
        if (!cur) cur = { startNs: start, text: "", parts: [], spaceBefore: false };
        if (word !== "") {
            const space = cur.text !== "" && cur.spaceBefore;
            cur.text += (space ? " " : "") + word;
            cur.parts.push({ text: word, bg, spaceBefore: space });
            cur.spaceBefore = toks[i].hasSpaceAfter !== false;
        }
        if (end - cur.startNs >= MIN_SHOW_NS || i + 1 === toks.length) {
            if (cur.text !== "") groups.push({ startNs: cur.startNs, text: cur.text, parts: cur.parts });
            cur = null;
        }
    }
    return groups;
}

export default class BratTheme {
    static id = "brat";
    static label = "Brat";
    static sublabel = "Minimal: the current word only";
    static light = true;

    constructor(root, { backend }) {
        this.backend = backend;
        this.root = root;
        root.classList.add("theme-brat");
        root.innerHTML = "";
        this.wordEl = document.createElement("div");
        this.wordEl.className = "brat-word";
        this.statusEl = document.createElement("div");
        this.statusEl.className = "brat-status";
        root.append(this.wordEl, this.statusEl);
        this.measure = document.createElement("canvas").getContext("2d");

        this.lineIndex = -2;
        this.lines = null;
        this.groups = [];
        this.held = null;
        this.repeat = 0;
        this.shownKey = "";
        this.size = { w: 0, h: 0 };
        this.ro = new ResizeObserver(() => this.layout(true));
        this.ro.observe(root);
    }

    destroy() {
        this.ro.disconnect();
        this.root.classList.remove("theme-brat");
        this.root.innerHTML = "";
    }

    wantsFrames() { return false; }

    update() {
        const b = this.backend;
        if (b.lines !== this.lines) {
            this.lines = b.lines;
            this.lineIndex = -2;
            this.repeat = 0;
            this.held = null;
        }
        this.frame();
        const status = b.lines.length === 0 ? statusText(b) : "";
        if (this.statusEl.textContent !== status) this.statusEl.textContent = status;
        this.statusEl.hidden = status === "";
    }

    frame() {
        const b = this.backend;
        if (b.activeLineIndex !== this.lineIndex) {
            this.lineIndex = b.activeLineIndex;
            this.groups = wordGroups(b.lines[this.lineIndex]);
        }
        let idx = -1;
        for (let i = 0; i < this.groups.length; i++) {
            if (this.groups[i].startNs <= b.displayPosNs) idx = i;
            else break;
        }
        const live = idx >= 0 ? this.groups[idx] : null;
        // The word holds until the next one arrives, through gaps and instrumentals.
        if (live) {
            const h = this.held;
            if (!(h && h.startNs === live.startNs && h.text === live.text)) {
                this.repeat = h && h.text === live.text ? this.repeat + 1 : 0;
                this.held = live;
            }
        }
        if (b.lines.length === 0) this.held = null;
        this.layout(false);
    }

    layout(force) {
        const g = this.held;
        const w = this.root.clientWidth || 1;
        const h = this.root.clientHeight || 1;
        const key = g ? `${g.startNs}|${g.text}|${this.repeat}` : "";
        if (!force && key === this.shownKey) return;
        this.shownKey = key;
        const el = this.wordEl;
        el.replaceChildren();
        if (!g) return;

        const base = Math.max(36, Math.min(110, Math.round(Math.min(w, h) * 0.10)));
        const emphasis = 1 + REPEAT_STEP * Math.min(this.repeat, MAX_REPEAT_STEPS);
        let px = Math.round(base * emphasis);
        this.measure.font = `${base}px ${BRAT_FONT}`;
        const advance = this.measure.measureText(g.text).width * emphasis;
        const maxWidth = Math.max(200, w * 0.8);
        if (advance > maxWidth) px = Math.max(28, Math.floor(px * maxWidth / advance));

        const allBg = g.parts.every((p) => p.bg);
        const bgPx = Math.max(14, Math.round(px * BG_SCALE));
        el.style.fontSize = (allBg ? bgPx : px) + "px";
        el.style.transform = `translate(-50%, -50%) scaleY(${STRETCH_Y})`;
        // Text nodes only: song words never go in as HTML.
        for (const part of g.parts) {
            const text = (part.spaceBefore ? " " : "") + part.text;
            if (part.bg && !allBg) {
                const span = document.createElement("span");
                span.style.fontSize = bgPx + "px";
                span.textContent = text;
                el.append(span);
            } else {
                el.append(document.createTextNode(text));
            }
        }
    }
}
