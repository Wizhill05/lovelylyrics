// "Chalk": hand-lettered words in pastel chalk on a black board, colors picked from the cover.
// Every word snaps into a pose on its beat; words with a clear meaning act it out. Motion is drawn
// at 12 poses a second. A port of ilovelyrics' ChalkCinemaTheme.qml (GPL-3.0).
//
// engines/chalkEngine.js makes the strokes; they are drawn flat on two canvases (fine and coarse
// grain) and shaders/chalk.frag, rewritten below for WebGL2, turns them into chalk. Nothing is
// drawn unless the pose changes.

import * as Chalk from "../engines/chalkEngine.js";
import { statusText } from "../status.js";
import { createGL, program, texture, upload, draw, fitCanvas, loadPixels } from "../gl.js";

const WHITE = "#f4f1ea";

const CHALK_FS = `#version 300 es
precision highp float;
in vec2 uv;
out vec4 fragColor;
uniform sampler2D source;
uniform float seed;    // changes a few times a second so the grain "boils"
uniform float radius;  // width of the crumbling edge, physical px
uniform float grain;   // speck size, physical px
uniform vec2 res;      // physical px

float hash(vec2 p) {
    vec3 q = fract(vec3(p.xyx) * 0.1031);
    q += dot(q, q.yzx + 33.33);
    return fract((q.x + q.y) * q.z);
}

float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x),
               mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}

void main() {
    vec2 px = uv * res;
    vec2 t = radius / res;
    vec4 s = texture(source, uv) * 2.0;
    float total = 2.0;
    for (int i = 0; i < 6; i++) {
        float a = float(i) * 1.0472 + 0.4;
        s += texture(source, uv + vec2(cos(a), sin(a)) * t * 0.5) * 1.4;
        s += texture(source, uv + vec2(cos(a + 0.52), sin(a + 0.52)) * t);
        total += 2.4;
    }
    s /= total;
    if (s.a < 0.02) {
        fragColor = vec4(0.0);
        return;
    }
    vec2 shift = vec2(seed * 37.0, seed * 91.0);
    float fine = mix(hash(floor(px / grain) + shift), noise(px / (grain * 1.6) + shift), 0.25);
    float pressure = noise(px / 46.0 + 11.0) * 0.6 + noise(px / 13.0 + shift * 0.1) * 0.4;
    float need = 0.08 + 0.76 * fine + 0.40 * (pressure - 0.40);
    float a = smoothstep(need - 0.05, need + 0.05, s.a);
    vec3 col = s.rgb / s.a;
    col *= 0.88 + 0.16 * hash(floor(px / grain) + 5.0);
    fragColor = vec4(col * a, a);
}`;

// Draws engine marks ({path | text, color, sw, ...}) flat onto a 2D context in CSS pixels.
function paintMarks(ctx, marks, dpr) {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, ctx.canvas.width, ctx.canvas.height);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (const m of marks) {
        if (m.path) {
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.strokeStyle = m.color;
            ctx.lineWidth = m.sw;
            ctx.stroke(new Path2D(m.path));
        } else if (m.text) {
            // A word in a script the chalk alphabet does not have: a normal font, posed the same way.
            const cr = Math.cos(m.rot || 0), sr = Math.sin(m.rot || 0);
            const a = m.sx || 1, b = m.sy || 1, h = -(m.shear || 0) * a;
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.transform(cr * a, sr * a, cr * h - sr * b, sr * h + cr * b, m.x || 0, m.y || 0);
            ctx.fillStyle = m.color;
            ctx.font = `500 ${Math.max(1, Math.round(m.px || 1))}px "Noto Sans", system-ui, sans-serif`;
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(m.text, 0, 0);
        }
    }
}

export default class ChalkTheme {
    static id = "chalk";
    static label = "Chalk";
    static sublabel = "Hand-drawn words that act";
    static light = false;

    constructor(root, { backend, conn }) {
        this.b = backend;
        this.conn = conn;
        this.root = root;
        root.classList.add("theme-chalk");
        root.replaceChildren();
        this.canvas = document.createElement("canvas");
        this.canvas.className = "theme-canvas";
        root.append(this.canvas);
        this.flat = [document.createElement("canvas"), document.createElement("canvas")]; // fine, coarse
        this.ctx2d = this.flat.map((c) => c.getContext("2d"));

        this.gl = createGL(this.canvas, { alpha: false });
        if (this.gl) {
            try {
                this.prog = program(this.gl, CHALK_FS);
                this.tex = [texture(this.gl), texture(this.gl)];
            } catch (e) {
                console.warn("lovelylyrics: chalk shader failed, drawing flat", e);
                this.gl = null;
            }
        }
        if (!this.gl) {
            this.canvas.remove();
            this.canvas = document.createElement("canvas");
            this.canvas.className = "theme-canvas";
            root.append(this.canvas);
            this.plain = this.canvas.getContext("2d");
        }

        this.voices = Chalk.DEFAULT_COLORS;
        this.coverUrl = null;
        this.phraseCache = new Map();
        this.lines = null;
        this.strokes = [];
        this.drawnKey = "";
        this.drawnPos = 0;
        this.grainSeed = 0;
        this.measureCtx = document.createElement("canvas").getContext("2d");
        this.measureCtx.font = '500 100px "Noto Sans", system-ui, sans-serif';
        this.measure = (text) => this.measureCtx.measureText(text).width / 100;
        this.ro = new ResizeObserver(() => this.redraw(true));
        this.ro.observe(root);
    }

    destroy() {
        this.ro.disconnect();
        if (this.gl) this.gl.getExtension("WEBGL_lose_context")?.loseContext();
        this.root.classList.remove("theme-chalk");
        this.root.replaceChildren();
    }

    wantsFrames() { return false; }

    update() {
        const b = this.b;
        if (b.lines !== this.lines) {
            this.lines = b.lines;
            this.phraseCache.clear();
        }
        const url = this.conn.resolve(b.coverUrl);
        if (url !== this.coverUrl) {
            this.coverUrl = url;
            loadPixels(url).then((px) => {
                if (url !== this.coverUrl) return;
                this.voices = px ? Chalk.pickColors(px.data) : Chalk.DEFAULT_COLORS;
                this.redraw(true);
            });
        }
        this.redraw(true);
    }

    frame() { this.redraw(false); }

    phrasesOf(i) {
        const b = this.b;
        if (i < 0 || i >= b.lines.length) return [];
        let p = this.phraseCache.get(i);
        if (!p) {
            p = Chalk.makePhrases(b.lines[i], i, this.measure);
            this.phraseCache.set(i, p);
        }
        return p;
    }

    // The phrase being sung. A line with nothing to draw keeps the previous one on the board.
    currentPhrase(pos) {
        let li = this.b.activeLineIndex;
        while (li >= 0 && this.phrasesOf(li).length === 0) li--;
        if (li < 0) return null;
        const list = this.phrasesOf(li);
        let pi = 0;
        while (pi + 1 < list.length && list[pi + 1].start <= pos) pi++;
        return { line: li, part: pi, cur: list[pi] };
    }

    // The lyric clock moves every frame; this collapses it to 12 steps a second, restarted on every
    // syllable so words still land exactly on time.
    redraw(force) {
        const W = this.root.clientWidth;
        const H = this.root.clientHeight;
        if (W < 1 || H < 1) return;
        const b = this.b;
        const pos = b.displayPosNs;
        // The clock is corrected against the player and can step back a few ms; redrawing then
        // would flash the previous pose for one frame.
        if (!force && b.isPlaying && pos < this.drawnPos && this.drawnPos - pos < 250e6) return;
        this.drawnPos = pos;
        const step = Math.floor(pos / Chalk.STEP);
        const showStatus = b.lines.length === 0;
        const status = showStatus ? statusText(b) : "";
        let key;
        let now = null;
        let wordless = !showStatus && b.inInterlude;
        if (!showStatus && !wordless) {
            now = this.currentPhrase(pos);
            wordless = !now && b.lines[0].timeNs - pos > 1.5e9; // waiting for the first line too
        }
        if (showStatus) key = "s" + status;
        else if (wordless) key = "i" + step;
        else if (!now) key = "-";
        else {
            const wi = Chalk.wordAt(now.cur, pos);
            const hit = Chalk.lastHit(now.cur.words[wi], pos);
            key = `${now.line}.${now.part}.${wi}.${hit}.${Math.floor((pos - hit) / Chalk.STEP)}`;
        }
        if (!force && key === this.drawnKey) return;
        this.drawnKey = key;
        this.grainSeed = Math.floor(step / 2) % 64;
        if (showStatus) this.strokes = Chalk.notice(status, W, H, WHITE, this.measure);
        else if (wordless) this.strokes = Chalk.interlude(step, W, H, this.voices);
        else this.strokes = now ? Chalk.scene(now.cur, pos, W, H, this.voices) : [];
        this.paint(W, H);
    }

    paint(W, H) {
        fitCanvas(this.canvas);
        const dpr = this.canvas.width / W;
        if (!this.gl) {
            paintMarks(this.plain, this.strokes, dpr);
            return;
        }
        const gl = this.gl;
        for (const c of this.flat) {
            if (c.width !== this.canvas.width || c.height !== this.canvas.height) {
                c.width = this.canvas.width;
                c.height = this.canvas.height;
            }
        }
        const fine = this.strokes.filter((s) => s.fine);
        const coarse = this.strokes.filter((s) => !s.fine);
        paintMarks(this.ctx2d[0], fine, dpr);
        paintMarks(this.ctx2d[1], coarse, dpr);
        gl.viewport(0, 0, this.canvas.width, this.canvas.height);
        gl.clearColor(0, 0, 0, 1);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        this.prog.use();
        const u = this.prog.u;
        gl.uniform1i(u.source, 0);
        gl.uniform1f(u.seed, this.grainSeed);
        gl.uniform1f(u.grain, Math.max(1, (H / 1000) * dpr));
        gl.uniform2f(u.res, this.canvas.width, this.canvas.height);
        const layers = [[fine, H / 280], [coarse, H / 96]];
        layers.forEach(([marks, crumble], i) => {
            if (!marks.length) return;
            upload(gl, this.tex[i], this.flat[i]);
            gl.uniform1f(u.radius, Math.max(2, crumble) * dpr);
            draw(gl);
        });
    }
}
