// Page settings, kept in this browser (localStorage). Nothing here reaches the helper except the
// helper port, which only picks the address to connect to.

const KEY = "lovelylyrics.settings.v1";

export const DEFAULTS = {
    theme: "brat",            // brat | chalk | classic | word | sheet
    maxFps: 60,               // frame cap; 0 = every frame
    profanityFilter: "none",  // none | partial | full
    globalOffsetMs: 0,        // added to every song (per-song fixes are kept by the helper)
    helperPort: 47523,        // used when this page is not served by the helper itself
    wordLowRes: false,        // Word theme: render at reduced resolution
    showTransport: true,      // song, seek bar and play/pause while the mouse moves
};

const CHOICES = {
    theme: ["brat", "chalk", "classic", "word", "sheet"],
    profanityFilter: ["none", "partial", "full"],
};

function clean(key, value) {
    const def = DEFAULTS[key];
    if (CHOICES[key]) return CHOICES[key].includes(value) ? value : def;
    if (typeof def === "boolean") return typeof value === "boolean" ? value : def;
    if (typeof def === "number") {
        const n = Number(value);
        if (!Number.isFinite(n)) return def;
        if (key === "maxFps") return Math.max(0, Math.min(240, Math.round(n)));
        if (key === "helperPort") return n >= 1024 && n <= 65535 ? Math.round(n) : def;
        if (key === "globalOffsetMs") return Math.max(-5000, Math.min(5000, Math.round(n)));
        return n;
    }
    return def;
}

export class Settings extends EventTarget {
    constructor() {
        super();
        this.values = { ...DEFAULTS };
        try {
            const saved = JSON.parse(localStorage.getItem(KEY) || "{}");
            for (const k of Object.keys(DEFAULTS)) {
                if (k in saved) this.values[k] = clean(k, saved[k]);
            }
        } catch (e) {
            // private window or blocked storage: defaults it is
        }
    }

    get(key) { return this.values[key]; }

    set(key, value) {
        if (!(key in DEFAULTS)) return;
        const v = clean(key, value);
        if (v === this.values[key]) return;
        this.values[key] = v;
        try {
            localStorage.setItem(KEY, JSON.stringify(this.values));
        } catch (e) {
            // not saved, still applied
        }
        this.dispatchEvent(new CustomEvent("change", { detail: key }));
    }
}
