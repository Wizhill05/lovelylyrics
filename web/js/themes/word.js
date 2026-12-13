// "Word": the song is typed into a word processor from 2003 on an old CRT monitor. The camera
// frames the line being typed and glides along with the cursor; now and then a long held word is
// misspelled first and corrected with the backspace key, and a proofreader marks spelling (red)
// and grammar (green) as it goes. A port of ilovelyrics' WordCinemaTheme.qml (GPL-3.0).
//
// The simulated screen (`desk`, a few hundred pixels high) is drawn into a small 2D canvas with
// the bitmap fonts, on whole pixels. WebGL2 then shows it through shaders/crt.frag: the monitor
// and the camera that films it. Like the widget, the glow textures are only blurred again when the
// picture changes, the tube redraws at most 30 times a second, and nothing is drawn while paused.
// WordEngine.js plans the typing and the page layout, WordGrammar.js proofreads.

import * as Word from "../engines/wordEngine.js";
import { CRT_FS, GLOW_FS } from "./wordShaders.js";
import { createGL, program, texture, draw, fitCanvas } from "../gl.js";
import { formatTimeNs } from "../backend.js";
import { statusText } from "../status.js";

const MS = 1e6;
const BULGE = 0.07;
const SPILL = 1.3;           // glow textures reach this far beyond the picture
const TUBE_HZ = 30;          // the tube's noise, flicker and camera drift step this often
const POWER_MS = 1300;
const CAPTION = " - Spicy Word";

const easeInOutSine = (x) => -(Math.cos(Math.PI * x) - 1) / 2;
const easeInOutQuad = (x) => (x < 0.5 ? 2 * x * x : 1 - (-2 * x + 2) ** 2 / 2);
const easeOutQuad = (x) => 1 - (1 - x) * (1 - x);
const clamp01 = (x) => Math.max(0, Math.min(1, x));

// The autofocus needs a moment to find the screen: [duration ms, to, easing], starting at 1.
const FOCUS = [[700, 1, null], [650, 0.12, easeInOutQuad], [260, 0.3, easeInOutSine], [420, 0, easeOutQuad]];
const FOCUS_MS = FOCUS.reduce((s, f) => s + f[0], 0);

function focusAt(ms) {
    let from = 1;
    for (const [d, to, ease] of FOCUS) {
        if (ms < d) return ease ? from + (to - from) * ease(ms / d) : from;
        ms -= d;
        from = to;
    }
    return 0;
}

const MENU = [["File", 0], ["Edit", 0], ["View", 0], ["Insert", 0], ["Format", 1], ["Tools", 0], ["Table", 1], ["Window", 0], ["Help", 0]];

// ---- a little 2D toolkit on whole pixels ------------------------------------------------------

class Pen {
    constructor(g, measure) {
        this.g = g;
        this.measure = measure;
    }

    // fill: a color, [from, to] (top to bottom), or [[stop, color], ...]; border inside the box.
    paint(fill, x, y, h, horizontal = false, w = 0) {
        if (typeof fill === "string") return fill;
        const gr = horizontal ? this.g.createLinearGradient(x, 0, x + w, 0) : this.g.createLinearGradient(0, y, 0, y + h);
        if (typeof fill[0] === "string") {
            gr.addColorStop(0, fill[0]);
            gr.addColorStop(1, fill[1]);
        } else {
            for (const [s, c] of fill) gr.addColorStop(s, c);
        }
        return gr;
    }

    rect(x, y, w, h, fill, border = null, bw = 1, radius = 0, horizontal = false) {
        const g = this.g;
        if (w <= 0 || h <= 0) return;
        const shape = (ox, oy, ow, oh, r) => {
            g.beginPath();
            if (r > 0 && g.roundRect) g.roundRect(ox, oy, ow, oh, r);
            else g.rect(ox, oy, ow, oh);
        };
        if (border) {
            g.fillStyle = border;
            shape(x, y, w, h, radius);
            g.fill();
            if (fill === null) {
                // Transparent inside: cut it back out.
                g.save();
                g.globalCompositeOperation = "destination-out";
                shape(x + bw, y + bw, w - 2 * bw, h - 2 * bw, Math.max(0, radius - bw));
                g.fill();
                g.restore();
                return;
            }
            x += bw; y += bw; w -= 2 * bw; h -= 2 * bw; radius = Math.max(0, radius - bw);
        }
        if (fill === null || w <= 0 || h <= 0) return;
        g.fillStyle = this.paint(fill, x, y, h, horizontal, w);
        shape(x, y, w, h, radius);
        g.fill();
    }

    // Text in the bitmap fonts; other scripts with the browser's fonts (sizes like the widget's).
    text(text, x, y, font = "ui", color = "#000000") {
        const g = this.g;
        text = String(text);
        if (!text) return 0;
        g.fillStyle = color;
        if (Word.canDraw(text, font)) {
            let cx = x;
            for (const ch of text) {
                const gl = Word.glyph(ch, font);
                for (const r of gl.rects) g.fillRect(cx + r[0], y + r[1], r[2], r[3]);
                cx += gl.advance;
            }
            return cx - x;
        }
        g.font = fallbackFont(font);
        g.textBaseline = "alphabetic";
        g.fillText(text, x, y + Word.ascent(font));
        return Math.ceil(g.measureText(text).width);
    }

    width(text, font = "ui") {
        text = String(text);
        if (Word.canDraw(text, font)) return Word.textWidth(text, font);
        return Math.ceil(this.measure(text, font));
    }

    wave(x, y, w, color) {
        const height = [0, 1, 2, 1];
        const phase = x & 3;
        this.g.fillStyle = color;
        for (let i = 0; i < w; i++) this.g.fillRect(x + i, y + height[(i + phase) & 3], 1, 1);
    }
}

function fallbackFont(font) {
    const size = font === "title" ? 31 : font === "body" ? 23 : 11;
    const bold = font === "title" || font === "uiBold" ? "bold " : "";
    return `${bold}${size}px "Noto Sans", "DejaVu Sans", sans-serif`;
}

export default class WordTheme {
    static id = "word";
    static label = "Word";
    static sublabel = "Typed on an old monitor";
    static light = false;
    static ownTransport = true; // play, skip and the song's position are in the toolbar and scroll bar

    constructor(root, { backend, settings, requestRender }) {
        this.b = backend;
        this.settings = settings;
        this.requestRender = requestRender;
        this.root = root;
        root.classList.add("theme-word");
        root.replaceChildren();

        this.canvas = document.createElement("canvas");
        this.canvas.className = "theme-canvas";
        root.append(this.canvas);

        // The simulated screen.
        this.desk = document.createElement("canvas");
        this.dg = this.desk.getContext("2d");
        this.mg = document.createElement("canvas").getContext("2d"); // measuring other scripts
        this.measure = (text, font) => {
            this.mg.font = fallbackFont(font);
            return this.mg.measureText(text).width;
        };
        this.pen = new Pen(this.dg, this.measure);
        this.icons = new Image();
        this.icons.src = "img/word-icons.png";
        this.icons.onload = () => { this.deskKey = ""; this.requestRender(); };

        this.vw = 0;
        this.vh = 0;
        this.doc = null;
        this.docKey = null;
        this.stepIndex = 0;
        this.shownPos = 0;
        this.caretOn = true;
        this.caretHold = 0;
        this.tick = 0;
        this.tickAt = 0;
        this.clock = "";
        this.hovered = "";
        this.hits = [];            // [action, x, y, w, h] on the desk
        this.camX = null;          // paper camera (desk px), smoothed
        this.camY = null;
        this.camYFrom = 0;
        this.camYTo = 0;
        this.camYStart = 0;
        this.camYDur = 0;
        this.lastT = 0;
        this.startedAt = performance.now();
        this.deskKey = "";
        this.drawnKey = "";

        this.gl = null;
        try {
            this.setupGL();
        } catch (e) {
            console.warn("lovelylyrics: Word theme falls back to plain 2D", e);
            this.gl = null;
        }
        if (!this.gl) {
            this.ctx2d = this.canvas.getContext("2d");
        }

        this.onMove = (e) => {
            const h = this.targetAt(this.toDesk(e.clientX, e.clientY));
            if (h !== this.hovered) {
                this.hovered = h;
                this.canvas.style.cursor = h ? "pointer" : "";
                this.requestRender();
            }
        };
        this.onLeave = () => { if (this.hovered) { this.hovered = ""; this.requestRender(); } };
        this.onClick = (e) => {
            const p = this.toDesk(e.clientX, e.clientY);
            const b = this.b;
            switch (this.targetAt(p)) {
            case "previous": b.previousTrack(); break;
            case "play": b.playPause(); break;
            case "next": b.nextTrack(); break;
            case "seek": {
                const bar = this.hits.find((h) => h[0] === "seek");
                if (bar && b.lengthNs > 0) b.seekToNs(clamp01((p.x - bar[1]) / bar[3]) * b.lengthNs);
                break;
            }
            }
        };
        this.canvas.addEventListener("pointermove", this.onMove);
        this.canvas.addEventListener("pointerleave", this.onLeave);
        this.canvas.addEventListener("click", this.onClick);
    }

    destroy() {
        this.canvas.removeEventListener("pointermove", this.onMove);
        this.canvas.removeEventListener("pointerleave", this.onLeave);
        this.canvas.removeEventListener("click", this.onClick);
        const lose = this.gl && this.gl.getExtension("WEBGL_lose_context");
        if (lose) lose.loseContext();
        this.root.classList.remove("theme-word");
        this.root.replaceChildren();
    }

    // ---- GL -------------------------------------------------------------------------------------

    setupGL() {
        const gl = createGL(this.canvas);
        if (!gl) return;
        this.crt = program(gl, CRT_FS);
        this.blur = program(gl, GLOW_FS);
        this.srcTex = texture(gl);
        // The glow is in linear light: half floats keep the dark end smooth where they can be drawn to.
        const half = Boolean(gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float"));
        const target = (w, h) => {
            const tex = texture(gl);
            if (half) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
            else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
            const fb = gl.createFramebuffer();
            gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
            gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
            if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw new Error("glow framebuffer");
            gl.bindFramebuffer(gl.FRAMEBUFFER, null);
            return { tex, fb, w, h };
        };
        this.glowX = target(256, 144);
        this.glowY = target(256, 144);
        this.hazeX = target(64, 36);
        this.hazeY = target(64, 36);
        this.gl = gl;
        this.canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
        this.canvas.addEventListener("webglcontextrestored", () => {
            try { this.setupGL(); } catch (err) { this.gl = null; }
            this.drawnKey = "";
            this.deskKey = "";
            this.requestRender();
        });
    }

    blurPass(src, dst, margin, sx, sy) {
        const gl = this.gl;
        gl.bindFramebuffer(gl.FRAMEBUFFER, dst.fb);
        gl.viewport(0, 0, dst.w, dst.h);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, src);
        gl.uniform1i(this.blur.u.source, 0);
        gl.uniform1f(this.blur.u.margin, margin);
        gl.uniform2f(this.blur.u.stride, sx, sy);
        draw(gl);
    }

    // ---- state -------------------------------------------------------------------------------------

    get lowRes() { return Boolean(this.settings.get("wordLowRes")); }

    rebuild() {
        const b = this.b;
        const byline = b.artist ? `by ${b.artistsDisplay || b.artist}` : "";
        this.doc = Word.buildDocument(b.lines, { title: b.title, byline }, this.measure);
        this.stepIndex = 0;
        this.camX = null;
        this.camY = null;
        this.follow(true);
    }

    follow(force) {
        const b = this.b;
        const pos = b.displayPosNs;
        // The clock is corrected against the player and can step back a few ms, which would take
        // back a letter for one frame.
        if (!force && b.isPlaying && pos < this.shownPos && this.shownPos - pos < 250 * MS) return;
        this.shownPos = pos;
        const i = Word.stepAt(this.doc, pos, this.stepIndex);
        if (i !== this.stepIndex) {
            this.stepIndex = i;
            this.caretHold = 16;
            this.caretOn = true;
        }
    }

    get step() { return this.doc.steps[Math.min(this.stepIndex, this.doc.steps.length - 1)]; }

    update() {
        const b = this.b;
        const key = [b.lines, b.title, b.artist, b.artistsDisplay];
        if (!this.docKey || key.some((k, i) => k !== this.docKey[i])) {
            this.docKey = key;
            this.rebuild();
        }
        this.requestRender();
    }

    wantsFrames() {
        const t = performance.now();
        const camMoving = this.camYDur > 0 && t - this.camYStart < this.camYDur
            || (this.camX !== null && Math.abs(this.camX - this.camXTarget) > 0.3);
        return t - this.startedAt < Math.max(POWER_MS, FOCUS_MS) + 50 || camMoving;
    }

    // Where the camera looks and how it drifts: x, y offset, roll, distance (crt.frag's `shot`).
    shot(time) {
        return [
            0.0022 * Math.sin(time * 0.61) + 0.0014 * Math.sin(time * 1.37 + 1) + 0.0005 * Math.sin(time * 3.1),
            0.0030 * Math.sin(time * 0.47 + 2) + 0.0018 * Math.sin(time * 1.13) + 0.0007 * Math.sin(time * 2.7 + 1),
            0.0011 * Math.sin(time * 0.38 + 0.5) + 0.0005 * Math.sin(time * 0.97),
            1.055 + 0.0035 * Math.sin(time * 0.21),
        ];
    }

    // Where a point of the window lies on the simulated screen (aim() and warp() in crt.frag).
    toDesk(cx, cy) {
        const r = this.canvas.getBoundingClientRect();
        const width = r.width || 1, height = r.height || 1;
        const shot = this.shot(this.tick / TUBE_HZ);
        const a = height / width;
        const sx = ((cx - r.left) / width) * 2 - 1, sy = (((cy - r.top) / height) * 2 - 1) * a;
        const c = Math.cos(shot[2]), s = Math.sin(shot[2]);
        const px = (c * sx - s * sy) * shot[3] + shot[0], py = ((s * sx + c * sy) * shot[3]) / a + shot[1];
        const k = 1 + BULGE * (px * px + py * py * a * a);
        return {
            x: ((px * k) / (1 + BULGE) * 0.5 + 0.5) * this.vw,
            y: ((py * k) / (1 + BULGE * a * a) * 0.5 + 0.5) * this.vh,
        };
    }

    targetAt(p) {
        for (const [action, x, y, w, h] of this.hits) {
            if (p.x >= x - 1 && p.y >= y - 1 && p.x < x + w + 1 && p.y < y + h + 1) return action;
        }
        return "";
    }

    // ---- frame ------------------------------------------------------------------------------------

    frame(t) {
        const b = this.b;
        if (!this.doc) this.update();
        const dt = this.lastT ? Math.min(100, t - this.lastT) : 16;
        this.lastT = t;

        // Simulated screen size: whatever the real resolution, one simulated pixel covers several real ones.
        const scale = this.lowRes ? 0.5 / Math.min(window.devicePixelRatio || 1, 2) : 1;
        fitCanvas(this.canvas, scale);
        const aspect = this.canvas.clientHeight > 0 ? this.canvas.clientWidth / this.canvas.clientHeight : 16 / 9;
        const vh = Math.round(Math.max(320, 545 / aspect));
        const vw = Math.round(vh * aspect);
        if (vw !== this.vw || vh !== this.vh) {
            this.vw = this.desk.width = vw;
            this.vh = this.desk.height = vh;
            this.deskKey = "";
        }

        // Slow clock: cursor blinking, tube noise, taskbar clock (30 a second, only while drawing).
        if (t - this.tickAt >= 1000 / TUBE_HZ) {
            const steps = Math.min(30, Math.floor((t - this.tickAt) / (1000 / TUBE_HZ)));
            this.tickAt = this.tickAt ? this.tickAt + steps * (1000 / TUBE_HZ) : t;
            for (let i = 0; i < steps; i++) {
                this.tick = (this.tick + 1) % 360000;
                if (this.caretHold > 0) this.caretHold--;
                else if (this.tick % 16 === 0) this.caretOn = !this.caretOn;
            }
            if (this.tick % 30 === 1 || !this.clock) {
                this.clock = new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
            }
        }

        this.follow(false);
        const step = this.step;
        const doc = this.doc;
        const row = doc.rows[step.row];
        const rowState = Word.rowView(doc, step.row, step, this.measure);

        // The camera trails the cursor smoothly; it moves down a row quickly, to a new page slowly.
        this.camXTarget = Word.MARGIN_X + Word.cameraAt(row, rowState.caret, vw / 2);
        if (this.camX === null) this.camX = this.camXTarget;
        else this.camX += (this.camXTarget - this.camX) * (1 - Math.exp(-dt / 130));
        const yTarget = row.y + row.h / 2;
        if (this.camY === null) {
            this.camY = this.camYFrom = this.camYTo = yTarget;
            this.camYDur = 0;
        } else if (yTarget !== this.camYTo) {
            const newPage = step.row > 0 && doc.rows[step.row - 1].page !== row.page;
            this.camYFrom = this.camY;
            this.camYTo = yTarget;
            this.camYStart = t;
            this.camYDur = newPage ? 620 : 190;
        }
        if (this.camYDur > 0) {
            const k = clamp01((t - this.camYStart) / this.camYDur);
            this.camY = this.camYFrom + (this.camYTo - this.camYFrom) * easeInOutQuad(k);
            if (k >= 1) this.camYDur = 0;
        }

        const elapsed = t - this.startedAt;
        const power = easeInOutSine(clamp01(elapsed / POWER_MS));
        const blurred = focusAt(elapsed);

        const viewTop = 69, viewBottom = vh - 46;
        const paperX = Math.round(vw / 2) - Math.round(this.camX);
        const paperY = Math.round((viewTop + viewBottom) / 2) - Math.round(this.camY);
        const sec = Math.floor(Math.min(b.audioPosNs, b.lengthNs || Infinity) / 1e9);
        const deskKey = [vw, vh, this.stepIndex, this.caretOn, paperX, paperY, this.hovered, this.clock, b.isPlaying,
            sec, b.lengthNs, b.lines.length, b.hasTrack, b.lyricState, b.retrying, this.icons.complete, doc].join("|");
        if (deskKey !== this.deskKey || this.docDrawn !== doc) {
            this.deskKey = deskKey;
            this.docDrawn = doc;
            this.drawDesk({ step, row, rowState, paperX, paperY, viewTop, viewBottom });
            this.deskDirty = true;
        }

        const drawKey = `${this.tick}|${power.toFixed(4)}|${blurred.toFixed(4)}|${this.canvas.width}x${this.canvas.height}`;
        if (!this.deskDirty && drawKey === this.drawnKey) return;
        this.drawnKey = drawKey;
        if (this.gl) this.drawGL(power, blurred);
        else this.draw2D();
        this.deskDirty = false;
    }

    drawGL(power, blurred) {
        const gl = this.gl;
        if (gl.isContextLost()) return;
        if (this.deskDirty) {
            gl.activeTexture(gl.TEXTURE0);
            gl.bindTexture(gl.TEXTURE_2D, this.srcTex);
            gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);   // row 0 at the top, like Qt's textures
            gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, this.desk);
            // The light the picture throws around, in two sizes: two passes each, in tiny textures.
            this.blur.use();
            this.blurPass(this.srcTex, this.glowX, SPILL, SPILL / 256, 0);
            this.blurPass(this.glowX.tex, this.glowY, 1, 0, 1 / 144);
            this.blurPass(this.glowY.tex, this.hazeX, 1, 1 / 64, 0);
            this.blurPass(this.hazeX.tex, this.hazeY, 1, 0, 1 / 36);
        }
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, this.canvas.width, this.canvas.height);
        const p = this.crt;
        p.use();
        const tex = [this.srcTex, this.glowY.tex, this.hazeY.tex];
        ["source", "glow", "haze"].forEach((name, i) => {
            gl.activeTexture(gl.TEXTURE0 + i);
            gl.bindTexture(gl.TEXTURE_2D, tex[i]);
            gl.uniform1i(p.u[name], i);
        });
        const time = this.tick / TUBE_HZ;
        gl.uniform1f(p.u.bulge, BULGE);
        gl.uniform1f(p.u.time, time);
        gl.uniform1f(p.u.power, power);
        gl.uniform1f(p.u.blurred, blurred);
        gl.uniform1f(p.u.margin, SPILL);
        gl.uniform2f(p.u.res, this.canvas.width, this.canvas.height);
        gl.uniform2f(p.u.grid, this.vw, this.vh);
        gl.uniform4f(p.u.shot, ...this.shot(time));
        draw(gl);
    }

    // Without WebGL2: the simulated screen, scaled up with hard pixels.
    draw2D() {
        const g = this.ctx2d;
        const W = this.canvas.width, H = this.canvas.height;
        g.fillStyle = "#050505";
        g.fillRect(0, 0, W, H);
        const k = Math.min(W / this.vw, H / this.vh) * 0.92;
        g.imageSmoothingEnabled = false;
        g.drawImage(this.desk, (W - this.vw * k) / 2, (H - this.vh * k) / 2, this.vw * k, this.vh * k);
    }

    // ---- the simulated screen -----------------------------------------------------------------------

    icon(n, x, y) {
        if (this.icons.complete && this.icons.naturalWidth) this.dg.drawImage(this.icons, n * 16, 0, 16, 16, x, y, 16, 16);
    }

    scrollButton(x, y, turn) {
        const P = this.pen;
        P.rect(x, y, 13, 13, ["#e4edfe", "#b4c9f7"], "#8fa9dd");
        for (let i = 0; i < 3; i++) {
            const across = 1 + i * 2;
            const vertical = turn % 2 === 0;
            const along = turn === 0 || turn === 3 ? 5 + i : 7 - i;
            P.rect(x + (vertical ? 6 - i : along), y + (vertical ? along : 6 - i), vertical ? across : 1, vertical ? 1 : across, "#3b5da8");
        }
    }

    windowButton(x, y, kind) {
        const P = this.pen;
        const hot = kind === "close" && this.hovered === "close";
        P.rect(x, y, 15, 14, kind === "close" ? [hot ? "#ffa080" : "#ee8566", "#c9370e"] : ["#5a93f7", "#1c50d0"], "#ffffff", 1, 2);
        if (kind === "minimize") P.rect(x + 4, y + 9, 5, 2, "#ffffff");
        if (kind === "restore") P.rect(x + 4, y + 4, 7, 6, null, "#ffffff");
        if (kind === "close") {
            for (let i = 0; i < 12; i++) {
                const n = i % 6;
                P.rect(x + 4 + (i < 6 ? n : 5 - n), y + 4 + n, 2, 1, "#ffffff");
            }
        }
    }

    grip(x, y) {
        for (let i = 0; i < 4; i++) this.pen.rect(x, y + i * 4, 2, 2, "#5c7fb8");
    }

    drawDesk({ step, row, rowState, paperX, paperY, viewTop, viewBottom }) {
        const b = this.b;
        const g = this.dg;
        const P = this.pen;
        const doc = this.doc;
        const vw = this.vw, vh = this.vh;
        const showStatus = b.lines.length === 0;
        this.hits = [];
        g.setTransform(1, 0, 0, 1, 0, 0);
        g.globalCompositeOperation = "source-over";
        g.fillStyle = "#8d97ac";
        g.fillRect(0, 0, vw, vh);

        // ---- pages ----
        g.save();
        g.translate(paperX, paperY);
        for (let i = 0; i < 3; i++) {
            const page = row.page - 1 + i;
            if (page < 0 || page >= doc.pages) continue;
            const y = page * (Word.PAGE_H + Word.PAGE_GAP);
            P.rect(3, y + 3, Word.PAGE_W, Word.PAGE_H, "#4a5163");
            P.rect(0, y, Word.PAGE_W, Word.PAGE_H, "#ffffff", "#000000");
            const num = String(page + 1);
            P.text(num, Math.round((Word.PAGE_W - P.width(num)) / 2), y + Word.PAGE_H - 24, "ui", "#555555");
        }
        // Rows in view: the current one and the seven before it.
        for (let number = Math.max(0, step.row - 7); number <= step.row; number++) {
            const src = doc.rows[number];
            const view = number === step.row ? rowState : Word.rowView(doc, number, step, this.measure);
            const x0 = Word.MARGIN_X, y0 = src.y;
            for (const w of view.words) P.text(w.text, x0 + w.x, y0, src.font, "#000000");
            for (const m of view.marks) P.wave(x0 + m.x, y0 + Word.ascent(src.font) + 3, m.w, m.red ? "#ff0000" : "#008a1c");
        }
        // The cursor.
        if (this.caretOn && !showStatus) {
            P.rect(Word.MARGIN_X + rowState.caret + 1, row.y + 2, 2, Word.fontHeight(row.font) - 2, "#000000");
        }
        // What the proofreader has to say, under the word but inside the window.
        const at = rowState.words[step.tipWord];
        if (step.tip && at) {
            const tw = P.width(step.tip) + 8;
            const x = Math.max(18 - paperX, Math.min(vw - 18 - tw - paperX, Word.MARGIN_X + Math.round(at.x + at.width / 2 - tw / 2)));
            const y = row.y + row.h + 4;
            P.rect(x, y, tw, 17, "#ffffe1", "#000000");
            P.text(step.tip, x + 4, y + 2, "ui", step.tipRed ? "#c00000" : "#006a16");
        }
        g.restore();

        // ---- rulers ----
        P.rect(0, 57, vw, 12, "#9ebef5");
        P.rect(paperX, 59, Word.PAGE_W, 8, "#6f93d6");
        P.rect(paperX + Word.MARGIN_X, 59, Word.TEXT_W, 8, "#ffffff");
        for (let i = 0; i < Math.floor(Word.TEXT_W / 8); i++) {
            const x = paperX + Word.MARGIN_X + i * 8;
            if (i % 8 !== 0) P.rect(x, 57 + (i % 4 === 0 ? 4 : 5), 1, i % 4 === 0 ? 4 : 2, "#333333");
            if (i > 0 && i % 8 === 0) P.text(String(i / 8), x - 3, 57);
        }
        for (const [x, y] of [[paperX + Word.MARGIN_X - 3, 58], [paperX + Word.MARGIN_X - 3, 65], [paperX + Word.MARGIN_X + Word.TEXT_W - 3, 65]]) {
            P.rect(x, y, 7, 3, "#c9daf6", "#33415c");
        }
        g.save();
        g.beginPath();
        g.rect(0, viewTop, 13, viewBottom - viewTop);
        g.clip();
        P.rect(0, viewTop, 13, viewBottom - viewTop, "#9ebef5");
        for (let i = 0; i < 3; i++) {
            const page = row.page - 1 + i;
            if (page < 0) continue;
            const y = paperY + page * (Word.PAGE_H + Word.PAGE_GAP);
            P.rect(2, y, 9, Word.PAGE_H, "#6f93d6");
            P.rect(2, y + Word.MARGIN_Y, 9, Word.PAGE_H - 2 * Word.MARGIN_Y, "#ffffff");
            for (let r = 0; r < Word.ROWS_PER_PAGE; r++) {
                const ry = y + Word.MARGIN_Y + r * Word.ROW_H;
                P.rect(5, ry + 8, 3, 1, "#333333");
                P.rect(4, ry + 16, 5, 1, "#333333");
                P.rect(5, ry + 24, 3, 1, "#333333");
                if (r > 0) P.text(String(r), 3, ry - 6);
            }
        }
        g.restore();

        // ---- vertical scroll bar: how far into the document ----
        {
            const x = vw - 13, h = viewBottom - viewTop;
            P.rect(x, viewTop, 13, h, "#eef3fe");
            this.scrollButton(x, viewTop, 0);
            this.scrollButton(x, viewTop + h - 13, 2);
            const total = doc.pages * (Word.PAGE_H + Word.PAGE_GAP);
            const th = Math.max(16, Math.round((h - 28) / Math.max(1.5, doc.pages)));
            const ty = 14 + Math.round((h - 28 - th) * clamp01(this.camY / total));
            P.rect(x, viewTop + ty, 13, th, ["#c9d9fd", "#b0c6f6"], "#8fa9dd");
        }

        // ---- title bar ----
        P.rect(0, 0, vw, 19, [[0, "#4a9bff"], [0.16, "#0a62ee"], [0.75, "#0054e0"], [1, "#003cb8"]]);
        this.icon(33, 3, 1);
        const caption = Word.fit(b.title || "Document1", "uiBold", vw - 170) + CAPTION;
        P.text(caption, 24, 4, "uiBold", "#00236e");
        P.text(caption, 23, 3, "uiBold", "#ffffff");
        this.windowButton(vw - 50, 2, "minimize");
        this.windowButton(vw - 34, 2, "restore");
        this.windowButton(vw - 18, 2, "close");

        // ---- menu bar ----
        P.rect(0, 19, vw, 17, ["#9ebef5", "#c4dafa"], null, 1, 0, true);
        this.grip(3, 20);
        {
            let x = 11;
            for (const [name, u] of MENU) {
                P.text(name, x, 21);
                P.rect(x + Word.textWidth(name.slice(0, u), "ui"), 33, Word.textWidth(name[u], "ui") - 1, 1, "#000000");
                x += Word.textWidth(name, "ui") + 11;
            }
            if (vw > 500) {
                P.rect(vw - 144, 20, 138, 15, "#ffffff", "#7f9db9");
                P.text("Type a question for help", vw - 140, 21, "ui", "#808080");
            }
        }

        // ---- toolbar ----
        P.rect(0, 36, vw, 21, "#9ebef5");
        P.rect(0, 36, vw - 3, 20, ["#e3efff", "#89aee5"], null, 1, 3);
        P.rect(2, 55, vw - 7, 1, "#3b619c");
        this.grip(3, 39);
        {
            const bold = row.kind === "title";
            const tools = [[0], [1], [2], [3], [5], "|", [6], [7], [8], "|", [10], [11], "|",
                [16, "previous"], [b.isPlaying ? 18 : 17, "play"], [19, "next"], "|",
                ["Times New Roman", 102], [bold ? "24" : "16", 29], "|",
                [20, "", bold], [21], [22], "|", [23, "", true], [24], [25], "|", [28], [31], [32]];
            let x = 10;
            const y = 37;
            for (const t of tools) {
                if (t === "|") {
                    P.rect(x + 1, y + 2, 1, 14, "#6a8ccb");
                    P.rect(x + 2, y + 2, 1, 14, "#f1f7ff");
                    x += 5;
                    continue;
                }
                if (typeof t[0] === "string") {
                    const w = t[1] + 2;
                    P.rect(x, y + 2, w - 2, 15, "#ffffff", "#7f9db9");
                    P.text(t[0], x + 3, y + 3);
                    P.rect(x + w - 10, y + 8, 5, 1, "#000000");
                    P.rect(x + w - 9, y + 9, 3, 1, "#000000");
                    P.rect(x + w - 8, y + 10, 1, 1, "#000000");
                    x += w;
                    continue;
                }
                const action = t[1] || "";
                const hot = action !== "" && this.hovered === action;
                if (hot || t[2] === true) P.rect(x, y, 18, 18, hot ? "#ffd58c" : "#ffc16a", "#000080");
                this.icon(t[0], x + 1, y + 1);
                if (action) this.hits.push([action, x, y, 17, 18]);
                x += 17;
            }
        }

        // ---- view buttons and horizontal scroll bar: where the song is ----
        {
            const y = viewBottom;
            P.rect(0, y, vw, 13, "#c4dafa");
            P.rect(28, y, 13, 13, "#ffc16a", "#000080");
            for (let i = 0; i < 4; i++) {
                for (let k = 0; k < 4; k++) P.rect(3 + i * 13, y + 3 + k * 2, k % 2 ? 5 : 7, 1, "#173d8f");
            }
            const bx = 58, bw = vw - 58 - 13;
            P.rect(bx, y, bw, 13, "#eef3fe");
            this.scrollButton(bx, y, 3);
            this.scrollButton(bx + bw - 13, y, 1);
            const done = b.lengthNs > 0 ? clamp01(b.audioPosNs / b.lengthNs) : 0;
            const tx = bx + 14 + Math.round((bw - 28 - 46) * done);
            P.rect(tx, y, 46, 13, [this.hovered === "seek" ? "#e2ebff" : "#c9d9fd", "#aac1f5"], "#8fa9dd");
            for (let i = 0; i < 4; i++) P.rect(tx + 19 + i * 2, y + 4, 1, 5, "#7f9bd6");
            this.hits.push(["seek", bx, y, bw, 13]);
        }

        // ---- status bar ----
        {
            const y = viewBottom + 13;
            P.rect(0, y, vw, 14, "#b9d0f5");
            P.rect(0, y, vw, 1, "#eaf2ff");
            const items = [
                [6, `Page ${row.page + 1}`],
                [54, "Sec 1"],
                [92, `${row.page + 1}/${doc.pages}`],
                [128, "At " + ((Word.MARGIN_Y + (row.line - 1) * Word.ROW_H) / 72).toFixed(1) + "\""],
                [170, "Ln " + row.line],
                [206, "Col " + (rowState.column + 1)],
                [252, "REC", true], [280, "TRK", true], [308, "EXT", true], [336, "OVR", !step.wrong],
                [368, doc.foreign ? "No proofing" : "English (U.S.)"],
                [452, b.hasTrack ? formatTimeNs(b.audioPosNs) + " / " + formatTimeNs(b.lengthNs) : ""],
            ];
            for (const [x, text, grey] of items) P.text(text, x, y + 1, "ui", grey ? "#8299c2" : "#000000");
            for (const x of [122, 246, 274, 302, 330, 362, 446, 530]) P.rect(x, y + 2, 1, 10, "#86a3d6");
        }

        // ---- taskbar ----
        {
            const y = viewBottom + 27;
            P.rect(0, y, vw, 19, [[0, "#5b94f2"], [0.2, "#2a66e0"], [1, "#1c48b8"]]);
            P.rect(0, y, 52, 19, ["#5fbf57", "#2b7f27"]);
            P.rect(52, y, 1, 19, "#123a8c");
            this.icon(17, 4, y + 2);
            P.text("start", 22, y + 4, "uiBold", "#1c4f1a");
            P.text("start", 21, y + 3, "uiBold", "#ffffff");
            P.rect(60, y + 2, 150, 16, "#1b45a8", "#12327e");
            this.icon(33, 63, y + 2);
            P.text(Word.fit(caption, "ui", 122), 82, y + 4, "ui", "#ffffff");
            P.rect(vw - 62, y, 62, 19, ["#3aa6f4", "#1280d6"]);
            P.rect(vw - 62, y, 1, 19, "#0b4c9c");
            P.text(this.clock, vw - 62 + Math.round((62 - P.width(this.clock)) / 2), y + 3, "ui", "#ffffff");
        }

        // ---- message box: no song, fetching, no lyrics ----
        if (showStatus) {
            const msg = statusText(b);
            const w = Math.max(200, P.width(msg) + 70), h = 84;
            const x = Math.round((vw - w) / 2), y = Math.round((vh - h) / 2);
            P.rect(x, y, w, h, "#ece9d8", "#0a49c6", 2);
            P.rect(x, y, w, 18, ["#3b86f7", "#0048cf"]);
            P.text("Spicy Word", x + 6, y + 3, "uiBold", "#ffffff");
            this.windowButton(x + w - 18, y + 2, "close");
            this.icon(34, x + 16, y + 29);
            P.text(msg, x + 44, y + 31);
            const bx = x + Math.round((w - 60) / 2);
            P.rect(bx, y + 56, 60, 18, "#f6f5ef", "#003c74", 1, 2);
            P.text("OK", bx + Math.round((60 - P.width("OK")) / 2), y + 59);
        }
    }
}
