// Karaoke line: a soft light sweeps the letters one by one, each letter lifts and swells on its own
// curve and settles, and a halo surrounds the words being sung. A port of ilovelyrics'
// SpicyWordLine.qml and shaders/word.frag (GPL-3.0).
//
// The widget does this with a shader per word. Here each letter of the active line is a <span> and
// the same curves set its color and transform; idle lines are plain text and cost nothing. Words in
// scripts that join their letters (Arabic, Indic, Thai...) are not split, so shaping stays intact:
// they sweep as a whole word.

const MS = 1e6;
const TAU = Math.PI * 2;

const SWEEP_EDGE = 1.6;      // softness of the light front, in letters
const WAVE_WIDTH = 3.5;      // how many letters move together
const REST_LIFT = 0.02;      // em a sung letter stays raised
const PEAK_LIFT = 0.05;      // em of extra float while singing
const PEAK_SCALE = 0.025;    // extra scale at the top of the swell
const MIN_WAVE_NS = 700 * MS;
const GLOW_ATTACK_NS = 280 * MS;
const GLOW_RELEASE_NS = 1100 * MS;
const MAX_TAIL_NS = 120 * MS; // how far the light may glide into a pause

const RTL = /[֐-ࣿיִ-﷿ﹰ-ﻼ]/;
const SHAPED = /[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-ﻼऀ-෿฀-໿ༀ-࿿က-႟ក-៿]/;
const segmenter = typeof Intl !== "undefined" && Intl.Segmenter ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null;

const clamp01 = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : x);
const smooth = (x) => { const t = clamp01(x); return t * t * (3 - 2 * t); };
// Calm glide: steady pace across the word, then a gentle settle at the end.
const glide = (x) => { const p = clamp01(x); return p < 0.78 ? 1.1236 * p : 1 - 2.5536 * (1 - p) * (1 - p); };

function graphemes(text) {
    return segmenter ? Array.from(segmenter.segment(text), (s) => s.segment) : Array.from(text);
}

// Colors as [r, g, b, a] (0..1); the sweep mixes between them.
export function parseColor(c) {
    const m = /^rgba?\(([^)]+)\)$/.exec(c);
    if (m) {
        const v = m[1].split(",").map((x) => parseFloat(x));
        return [v[0] / 255, v[1] / 255, v[2] / 255, v.length > 3 ? v[3] : 1];
    }
    const h = c.replace("#", "");
    const n = parseInt(h.length === 3 ? h.replace(/./g, "$&$&") : h.slice(0, 6), 16);
    return [(n >> 16 & 255) / 255, (n >> 8 & 255) / 255, (n & 255) / 255, h.length === 8 ? parseInt(h.slice(6), 16) / 255 : 1];
}

function mixColor(a, b, t) {
    const r = Math.round((a[0] + (b[0] - a[0]) * t) * 255);
    const g = Math.round((a[1] + (b[1] - a[1]) * t) * 255);
    const bl = Math.round((a[2] + (b[2] - a[2]) * t) * 255);
    const al = (a[3] + (b[3] - a[3]) * t).toFixed(3);
    return `rgba(${r},${g},${bl},${al})`;
}

export class WordLine {
    // opts: { base, lit (CSS colors), glowColor, glowRadius (px), glowStrength, sungGlow, motion }
    constructor(line, opts = {}) {
        this.line = line;
        this.o = {
            base: "rgba(255,255,255,0.34)", lit: "#ffffff", glowColor: "255,255,255",
            glowRadius: 12, glowStrength: 1.0, sungGlow: 0.4, motion: 1, ...opts,
        };
        this.baseC = parseColor(this.o.base);
        this.litC = parseColor(this.o.lit);
        this.el = document.createElement("div");
        this.el.className = "wl";
        this.state = "";            // future | active | past
        this.prepared = false;      // letter spans built
        this.glowLevel = 0;
        const toks = line.tokens || [];
        const first = toks.find((t) => /[\p{L}]/u.test(String(t.text || "")));
        this.rtl = Boolean(first && RTL.test(first.text));
        if (this.rtl) this.el.dir = "rtl";
        this.words = toks.map((tk, i) => {
            const text = String(tk.text || "");
            const startNs = Number(tk.startNs || 0);
            const endNs = Math.max(startNs + 1, Number(tk.endNs || startNs + 1));
            const nextStart = i + 1 < toks.length ? Number(toks[i + 1].startNs || endNs) : endNs + MAX_TAIL_NS;
            const tailNs = Math.max(0, Math.min(nextStart - endNs, (endNs - startNs) * 0.2, MAX_TAIL_NS));
            const span = document.createElement("span");
            span.className = "wl-word";
            span.textContent = text;
            this.el.append(span);
            if (tk.hasSpaceAfter) this.el.append(document.createTextNode(" "));
            const dur = endNs - startNs;
            const g = graphemes(text);
            const sweepNs = dur + tailNs;
            return {
                text, startNs, endNs, dur, sweepNs, span, letters: null, n: Math.max(1, g.length), g,
                shaped: SHAPED.test(text), rtl: RTL.test(text),
                waveDur: Math.max(sweepNs * 1.2, MIN_WAVE_NS + Math.max(1, g.length) * 40 * MS),
                amp: this.o.motion * (0.55 + 0.45 * clamp01((dur - 250 * MS) / (900 * MS))),
                key: "",
            };
        });
    }

    // Build the letter spans ahead of time (the line is next), so activating it costs nothing.
    prepare() {
        if (this.prepared) return;
        this.prepared = true;
        for (const w of this.words) {
            if (w.shaped || !w.text) continue;
            w.span.replaceChildren();
            w.letters = w.g.map((ch) => {
                const s = document.createElement("span");
                s.className = "wl-ch";
                s.textContent = ch;
                w.span.append(s);
                return s;
            });
        }
    }

    unprepare() {
        if (!this.prepared) return;
        this.prepared = false;
        for (const w of this.words) {
            w.letters = null;
            w.key = "";
            w.span.textContent = w.text;
            w.span.removeAttribute("style");
        }
    }

    // state: "future" | "active" | "past". Idle lines get a class and nothing else.
    setState(state) {
        if (state === this.state) return;
        this.state = state;
        this.el.classList.toggle("wl-active", state === "active");
        this.el.classList.toggle("wl-past", state === "past");
        if (state !== "active") {
            for (const w of this.words) this.paintWord(w, state === "past" ? 1e18 : -1e18, 0);
        }
    }

    // Index of the word being sung.
    activeIndex(pos) {
        let idx = -1;
        for (let i = 0; i < this.words.length; i++) {
            if (this.words[i].startNs <= pos) idx = i;
            else break;
        }
        return idx;
    }

    // One frame of the active line (or of a line fading its halo out).
    update(pos, glowLevel = 1) {
        this.glowLevel = glowLevel;
        for (const w of this.words) this.paintWord(w, pos, glowLevel);
    }

    paintWord(w, pos, glowLevel) {
        const settleNs = Math.max(w.waveDur, w.dur + GLOW_RELEASE_NS);
        const t = Math.max(-1, Math.min(pos - w.startNs, settleNs + 1));
        // Finished or future words stop changing: skip the DOM when nothing moved.
        const key = t <= 0 ? "f" : t > settleNs ? "d" + glowLevel.toFixed(2) : "";
        if (key && key === w.key) return;
        w.key = key;

        let glow = 0;
        if (glowLevel > 0 && t > 0) {
            const attack = smooth(t / GLOW_ATTACK_NS);
            const release = 1 - smooth((t - w.dur) / GLOW_RELEASE_NS);
            glow = Math.min(1, glowLevel * Math.max(attack * release, this.o.sungGlow * attack) * this.o.glowStrength);
        }
        const fontPx = this.fontPx || (this.fontPx = parseFloat(getComputedStyle(this.el).fontSize) || 16);
        const restLift = fontPx * REST_LIFT * this.o.motion;
        const peakLift = fontPx * PEAK_LIFT * w.amp;
        const swell = PEAK_SCALE * w.amp;
        const sweep = glide(t / w.sweepNs) * (w.n - 1 + SWEEP_EDGE) - SWEEP_EDGE * 0.5;
        const wave = glide(t / w.waveDur) * (w.n - 1 + WAVE_WIDTH);
        const r = this.o.glowRadius;
        w.span.style.textShadow = glow > 0.01
            ? `0 0 ${(r * 0.35).toFixed(1)}px rgba(${this.o.glowColor},${(0.62 * glow).toFixed(3)}), 0 0 ${r}px rgba(${this.o.glowColor},${(0.85 * glow).toFixed(3)})`
            : "";

        if (!w.letters) {
            // Whole-word fallback (shaped scripts, or a line that is not prepared).
            const lit = clamp01((sweep + SWEEP_EDGE * 0.5) / (w.n - 1 + SWEEP_EDGE));
            const phase = clamp01(wave / (w.n - 1 + WAVE_WIDTH));
            const s = Math.sin(0.5 * TAU * phase);
            const bump = s * s * Math.exp(-2 * phase) * 2.4606;
            const lift = t <= 0 ? 0 : restLift * smooth(phase) + peakLift * bump;
            w.span.style.color = mixColor(this.baseC, this.litC, t <= 0 ? 0 : lit);
            w.span.style.transform = lift ? `translateY(${(-lift).toFixed(2)}px) scale(${(1 + swell * bump).toFixed(4)})` : "";
            return;
        }
        const n = w.letters.length;
        for (let i = 0; i < n; i++) {
            const letter = i; // spans follow the text order; the browser lays RTL words out itself
            const lit = smooth((sweep - letter) / SWEEP_EDGE + 0.5);
            const phase = clamp01((wave - Math.min(Math.max(letter, 0), n - 1)) / WAVE_WIDTH);
            const s = Math.sin(0.5 * TAU * phase);
            const bump = s * s * Math.exp(-2 * phase) * 2.4606;
            const lift = restLift * smooth(phase) + peakLift * bump;
            const st = w.letters[i].style;
            st.color = mixColor(this.baseC, this.litC, t <= 0 ? 0 : lit);
            st.transform = t <= 0 || lift < 0.01 ? "" : `translateY(${(-lift).toFixed(2)}px) scale(${(1 + swell * bump).toFixed(4)})`;
        }
    }

    // Centre of a word (for lines that scroll sideways).
    focusX(pos) {
        const i = this.activeIndex(pos);
        const c = (k) => { const s = this.words[k].span; return s.offsetLeft + s.offsetWidth / 2; };
        if (!this.words.length) return 0;
        if (i < 0) return c(0);
        if (i >= this.words.length - 1) return c(this.words.length - 1);
        const s0 = this.words[i].startNs;
        const s1 = this.words[i + 1].startNs;
        const f = s1 > s0 ? clamp01((pos - s0) / (s1 - s0)) : 1;
        return c(i) + (c(i + 1) - c(i)) * f;
    }
}
