// "Classic": the cover blurred into two slowly turning glows behind everything, the cover, song and
// controls on the left, and the lyrics scrolling word by word on the right. A port of ilovelyrics'
// ClassicCinemaTheme.qml (GPL-3.0). The lyric list itself is the lyric sheet's (sheet.js).
//
// The glows turn with the music (seconds of playback, not wall time), so a paused song draws
// nothing. Each glow is the cover blurred once into a small canvas and scaled up by the browser,
// so turning it costs a transform, not a blur.

import SheetTheme from "./sheet.js";
import { formatTimeNs } from "../backend.js";

const SEC = 1e9;
const ORB_PX = 256;          // cover size inside the glow
const ORB_BLUR = 32;         // blur in those pixels
const ORB_PAD = ORB_BLUR * 2; // room for the blur to fade out, so the turning picture has no edges
const PLAY_ICON = "M8 5v14l11-7z";
const PAUSE_ICON = "M6 5h4v14H6zm8 0h4v14h-4z";

// The two glows: where they sit, how big, how bright, how fast they turn (negative: the other way).
const ORBS = [
    { x: -0.16, y: -0.10, span: 1.15, sat: 1.15, bright: 0.72, opacity: 0.44, secondsPerTurn: 46 },
    { x: 0.18, y: 0.14, span: 1.05, sat: 1.05, bright: 0.66, opacity: 0.30, secondsPerTurn: -58 },
];

const SVG_NS = "http://www.w3.org/2000/svg";

function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
}

function iconButton(cls, title, d) {
    const b = el("button", cls);
    b.type = "button";
    b.title = title;
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.append(path);
    b.append(svg);
    b.path = path;
    return b;
}

// The status pill under the artist: "WORD", "SAVED • LINE", "SYNCING", "NO LYRICS"...
export function pillText(b) {
    if (!b.hasTrack) return "";
    const offline = b.lyricState === "offline";
    if (b.retrying || b.alt === "getting") return "SYNCING";
    if (b.lines.length === 0) {
        if (offline) return "OFFLINE";
        return "NO LYRICS";
    }
    let mode = b.hasWordSync ? "WORD" : "LINE";
    if (b.fromStore) mode = "SAVED • " + mode;
    if (offline) mode = "OFFLINE • " + mode;
    return mode;
}

export default class ClassicTheme extends SheetTheme {
    static id = "classic";
    static label = "Classic";
    static sublabel = "Cover, controls and the lyric sheet";
    static light = false;
    static ownsWheel = true;
    static ownTransport = true; // the shell hides its own controls (except on narrow screens)

    constructor(root, ctx) {
        super(root, ctx);
        root.classList.add("theme-classic");
        this.lineOpts = { glowStrength: 0.95, sungGlow: 0.42, glowRadius: 16 };

        // Backdrop: two glows and a dark vignette, behind the sheet's layout.
        this.backdrop = el("div", "classic-backdrop");
        this.orbs = ORBS.map((o) => {
            const wrap = el("div", "classic-orb");
            wrap.style.left = `${50 + o.x * 100}%`;
            wrap.style.top = `${50 + o.y * 100}%`;
            wrap.style.setProperty("--span", String(o.span));
            wrap.style.opacity = String(o.opacity);
            const canvas = el("canvas");
            canvas.width = canvas.height = ORB_PX + 2 * ORB_PAD;
            wrap.append(canvas);
            this.backdrop.append(wrap);
            return { ...o, wrap, canvas, angle: NaN };
        });
        this.backdrop.append(el("div", "classic-vignette"));
        root.prepend(this.backdrop);
        this.bg.remove();
        this.turned = 0;          // seconds of music so far
        this.turnedAt = 0;
        this.orbUrl = null;
        this.orbImg = null;

        // Left column: the status pill and the controls go under the artist.
        const side = this.title.parentElement;
        this.source.remove();
        this.pill = el("div", "classic-pill");
        this.pillDot = el("span", "classic-pill-dot");
        this.pillText = el("span", "", "");
        this.pill.append(this.pillDot, this.pillText);

        this.controls = el("div", "classic-controls");
        this.seek = el("div", "classic-seek");
        this.seek.setAttribute("role", "slider");
        this.seek.setAttribute("aria-label", "Position");
        this.seek.tabIndex = -1;
        this.seekFill = el("div", "classic-seek-fill");
        this.seekKnob = el("div", "classic-seek-knob");
        this.seek.append(this.seekFill, this.seekKnob);
        this.seek.addEventListener("click", (e) => {
            if (!(this.b.lengthNs > 0)) return;
            const r = this.seek.getBoundingClientRect();
            const frac = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
            this.b.seekToNs(this.b.lengthNs * frac);
        });
        const row = el("div", "classic-row");
        this.pos = el("span", "classic-time", "0:00");
        this.len = el("span", "classic-time", "0:00");
        const buttons = el("div", "classic-buttons");
        const prev = iconButton("classic-skip", "Previous (P)", "M6 5h2v14H6zm3.5 7L19 5v14z");
        this.play = iconButton("classic-play", "Play / pause (Space)", PLAY_ICON);
        const next = iconButton("classic-skip", "Next (N)", "M16 5h2v14h-2zM5 5l9.5 7L5 19z");
        prev.addEventListener("click", () => this.b.previousTrack());
        this.play.addEventListener("click", () => this.b.playPause());
        next.addEventListener("click", () => this.b.nextTrack());
        buttons.append(prev, this.play, next);
        row.append(this.pos, buttons, this.len);
        this.controls.append(this.seek, row);
        side.append(this.pill, this.controls);

        // Breathing dots during a long instrumental break.
        this.dots = el("div", "classic-dots");
        this.dotEls = [0, 1, 2].map(() => this.dots.appendChild(el("span")));
        this.dots.hidden = true;
        this.scroller.parentElement.append(this.dots);

        this.resume.textContent = "Resume sync";
        this.shownSecond = -1;
        this.shownRatio = -1;
    }

    destroy() {
        super.destroy();
        this.root.classList.remove("theme-classic");
    }

    update(kind) {
        super.update(kind);
        const b = this.b;
        this.title.textContent = b.title || "No music playing";
        this.artist.hidden = !b.artistsDisplay;
        const text = pillText(b);
        this.pill.hidden = !text;
        this.pillText.textContent = text;
        this.pill.classList.toggle("bad", b.lyricState === "offline" && b.lines.length === 0);
        this.pillDot.hidden = !b.hasTrack;
        this.play.path.setAttribute("d", b.isPlaying ? PAUSE_ICON : PLAY_ICON);
        this.play.title = b.isPlaying ? "Pause (Space)" : "Play (Space)";
        this.len.textContent = formatTimeNs(b.lengthNs);
        this.seek.classList.toggle("off", !(b.lengthNs > 0));

        const url = this.conn.resolve(b.coverUrl);
        if (url !== this.orbUrl) this.loadOrbs(url);
    }

    // Blur the cover once into each glow's canvas; the frames only turn them.
    loadOrbs(url) {
        this.orbUrl = url;
        this.backdrop.classList.toggle("no-cover", !url);
        if (!url) return;
        const img = new Image();
        this.orbImg = img;
        img.decoding = "async";
        img.onload = () => {
            if (this.orbImg !== img) return;
            for (const o of this.orbs) {
                const g = o.canvas.getContext("2d");
                g.clearRect(0, 0, o.canvas.width, o.canvas.height);
                const filter = `blur(${ORB_BLUR}px) saturate(${o.sat}) brightness(${o.bright})`;
                if ("filter" in g) {
                    g.filter = filter;
                    o.canvas.style.filter = "";
                } else {
                    o.canvas.style.filter = filter; // Safari: let CSS blur the small canvas
                }
                // Cover-crop into a square.
                const s = Math.min(img.naturalWidth, img.naturalHeight) || 1;
                g.drawImage(img, (img.naturalWidth - s) / 2, (img.naturalHeight - s) / 2, s, s, ORB_PAD, ORB_PAD, ORB_PX, ORB_PX);
            }
        };
        img.src = url;
    }

    frame(t) {
        super.frame(t);
        const b = this.b;
        const now = t;
        if (b.clockRunning) this.turned += Math.max(0, Math.min(300, now - this.turnedAt)) / 1000;
        this.turnedAt = now;

        for (const o of this.orbs) {
            const a = ((this.turned / o.secondsPerTurn) * 360) % 360;
            if (Math.abs(a - o.angle) < 0.01) continue;
            o.angle = a;
            o.wrap.style.transform = `translate(-50%, -50%) rotate(${a.toFixed(2)}deg)`;
        }

        const interlude = b.inInterlude && b.hasTrack && b.lines.length > 0;
        this.dots.hidden = !interlude;
        if (interlude) {
            this.dotEls.forEach((d, i) => {
                d.style.opacity = (0.625 - 0.375 * Math.cos(((this.turned - i * 0.18) * 2 * Math.PI) / 1.08)).toFixed(3);
            });
        }

        const pos = Math.min(b.audioPosNs, b.lengthNs || Infinity);
        const ratio = b.lengthNs > 0 ? Math.max(0, Math.min(1, pos / b.lengthNs)) : 0;
        if (Math.abs(ratio - this.shownRatio) > 0.0005) {
            this.shownRatio = ratio;
            this.seek.style.setProperty("--p", (ratio * 100).toFixed(2) + "%");
        }
        const sec = Math.floor(pos / SEC);
        if (sec !== this.shownSecond) {
            this.shownSecond = sec;
            this.pos.textContent = formatTimeNs(pos);
        }
    }
}
