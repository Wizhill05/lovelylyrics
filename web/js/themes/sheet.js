// "Lyric sheet": the whole song, the sung line glowing word by word, the cover beside it. Click a
// line to jump there; scroll to read ahead (it follows the song again after a few seconds). A port
// of ilovelyrics' FullRepresentation.qml (the widget's popup) to a full page (GPL-3.0).

import { WordLine } from "../wordline.js";
import { statusText } from "../status.js";

const GLOW_FADE_MS = 450;
const RESUME_MS = 5500;

function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
}

export default class SheetTheme {
    static id = "sheet";
    static label = "Lyric sheet";
    static sublabel = "The whole song, line by line";
    static light = false;
    static ownsWheel = true; // the wheel scrolls the lyrics here

    constructor(root, { backend, conn, requestRender }) {
        this.b = backend;
        this.conn = conn;
        this.requestRender = requestRender;
        this.root = root;
        root.classList.add("theme-sheet");
        root.replaceChildren();

        this.bg = el("img", "sheet-bg");
        this.bg.alt = "";
        const side = el("aside", "sheet-side");
        this.cover = el("img", "sheet-cover");
        this.cover.alt = "";
        this.coverBlank = el("div", "sheet-cover sheet-cover-blank", "♪");
        this.title = el("h1", "sheet-title");
        this.artist = el("p", "sheet-artist");
        this.source = el("p", "sheet-source");
        side.append(this.cover, this.coverBlank, this.title, this.artist, this.source);

        this.scroller = el("div", "sheet-scroller");
        this.list = el("div", "sheet-list");
        this.scroller.append(this.list);
        this.status = el("div", "sheet-status");
        this.statusText = el("p", "", "");
        this.retry = el("button", "pill", "Try again");
        this.retry.type = "button";
        this.retry.addEventListener("click", () => this.b.retrySync());
        this.status.append(this.statusText, this.retry);
        this.resume = el("button", "sheet-resume", "Back to the song");
        this.resume.type = "button";
        this.resume.hidden = true;
        this.resume.addEventListener("click", () => this.follow(true));

        const main = el("section", "sheet-main");
        main.append(this.scroller, this.status, this.resume);
        root.append(this.bg, side, main);

        this.lineOpts = {};        // WordLine options (Classic sets its own glow)
        this.lines = null;
        this.rows = [];
        this.active = -2;
        this.fading = [];          // { row, from } lines whose halo is fading out
        this.autoFollow = true;
        this.resumeTimer = 0;
        this.coverUrl = null;

        const stopFollowing = () => {
            if (!this.rows.length) return;
            this.autoFollow = false;
            this.resume.hidden = false;
            clearTimeout(this.resumeTimer);
            this.resumeTimer = setTimeout(() => this.follow(true), RESUME_MS);
        };
        this.scroller.addEventListener("wheel", stopFollowing, { passive: true });
        this.scroller.addEventListener("touchmove", stopFollowing, { passive: true });
        this.scroller.addEventListener("keydown", stopFollowing);
        this.list.addEventListener("click", (e) => {
            const row = e.target.closest(".wl-row");
            if (!row) return;
            this.autoFollow = true;
            this.resume.hidden = true;
            this.b.seekToLine(Number(row.dataset.index));
        });
        this.ro = new ResizeObserver(() => this.scrollToActive(false));
        this.ro.observe(this.scroller);
    }

    destroy() {
        this.ro.disconnect();
        clearTimeout(this.resumeTimer);
        this.root.classList.remove("theme-sheet");
        this.root.replaceChildren();
    }

    wantsFrames() { return this.fading.length > 0; }

    follow(smooth) {
        this.autoFollow = true;
        this.resume.hidden = true;
        clearTimeout(this.resumeTimer);
        this.scrollToActive(smooth);
    }

    build() {
        this.list.replaceChildren();
        this.rows = this.b.lines.map((line, i) => {
            const wl = new WordLine(line, this.lineOpts);
            const row = el("div", "wl-row");
            row.dataset.index = String(i);
            if (!line.text) row.classList.add("wl-gap");
            row.append(wl.el);
            this.list.append(row);
            wl.row = row;
            return wl;
        });
        this.active = -2;
        this.fading = [];
        this.autoFollow = true;
        this.resume.hidden = true;
    }

    update() {
        const b = this.b;
        if (b.lines !== this.lines) {
            this.lines = b.lines;
            this.build();
        }
        this.title.textContent = b.title || "Nothing playing";
        this.artist.textContent = b.artistsDisplay;
        this.source.textContent = b.lines.length
            ? `Lyrics: ${b.providerName || "?"}${b.fromStore ? " (saved)" : ""}${b.hasWordSync ? "" : ", timed by line"}`
            : "";
        const url = this.conn.resolve(b.coverUrl);
        if (url !== this.coverUrl) {
            this.coverUrl = url;
            if (url) {
                this.cover.src = url;
                this.bg.src = url;
            } else {
                this.cover.removeAttribute("src");
                this.bg.removeAttribute("src");
            }
            this.cover.hidden = !url;
            this.bg.hidden = !url;
            this.coverBlank.hidden = Boolean(url);
        }
        const empty = b.lines.length === 0;
        this.status.hidden = !empty;
        this.scroller.hidden = empty;
        if (empty) {
            this.statusText.textContent = statusText(b);
            this.retry.hidden = !(b.hasTrack && (b.lyricState === "missing" || b.lyricState === "offline"));
        }
        this.frame(performance.now());
    }

    frame(t) {
        const b = this.b;
        const idx = b.activeLineIndex;
        if (idx !== this.active) {
            const old = this.rows[this.active];
            if (old) this.fading.push({ row: old, from: t });
            this.active = idx;
            this.rows.forEach((wl, i) => {
                const dist = Math.abs(i - Math.max(0, idx));
                wl.row.dataset.dist = String(Math.min(dist, 3));
                wl.setState(i === idx ? "active" : idx >= 0 && i < idx ? "past" : "future");
                if (dist <= 1) wl.prepare();
                else if (!this.fading.some((f) => f.row === wl)) wl.unprepare();
            });
            this.scrollToActive(true);
        }
        const cur = this.rows[idx];
        if (cur) cur.update(b.displayPosNs, 1);
        this.fading = this.fading.filter((f) => {
            if (f.row === cur) return false;
            const k = 1 - (t - f.from) / GLOW_FADE_MS;
            if (k <= 0) {
                f.row.update(f.row.state === "past" ? 1e18 : -1e18, 0);
                return false;
            }
            f.row.update(b.displayPosNs, k);
            return true;
        });
    }

    // The sung line sits a little above the middle, like the widget (28-42 % of the height).
    scrollToActive(smooth) {
        if (!this.autoFollow || !this.rows.length) return;
        const row = this.rows[Math.max(0, this.active)]?.row;
        if (!row) return;
        const top = row.offsetTop - this.scroller.clientHeight * 0.34 + row.offsetHeight / 2;
        const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        this.scroller.scrollTo({ top: Math.max(0, top), behavior: smooth && !reduce ? "smooth" : "auto" });
    }
}
