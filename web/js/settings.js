// Page settings, kept in this browser (localStorage). Nothing here reaches the helper.

const KEY = "lovelylyrics.settings.v1";

export const DEFAULTS = {
    theme: "brat",            // brat | chalk | word | sheet | tunnel
    maxFps: 60,               // frame cap; 0 = every frame
    profanityFilter: "none",  // none | partial | full
    globalOffsetMs: 0,        // added to every song (per-song fixes are kept by the helper)
    wordLowRes: false,        // Word theme: render at reduced resolution
    showTransport: true,      // song, seek bar and play/pause while the mouse moves
    tunnelSound: "off",       // Tunnel theme: the car's sounds, off | quiet | on
    tunnelEngine: true,       // Tunnel theme: the engine among them
};

const CHOICES = {
    theme: ["brat", "chalk", "word", "sheet", "tunnel"],
    profanityFilter: ["none", "partial", "full"],
    tunnelSound: ["off", "quiet", "on"],
};

function clean(key, value) {
    const def = DEFAULTS[key];
    if (key === "theme" && value === "classic") return "sheet";    // a theme there used to be, nearly the same
    if (CHOICES[key]) return CHOICES[key].includes(value) ? value : def;
    if (typeof def === "boolean") return typeof value === "boolean" ? value : def;
    if (typeof def === "number") {
        const n = Number(value);
        if (!Number.isFinite(n)) return def;
        if (key === "maxFps") return Math.max(0, Math.min(240, Math.round(n)));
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
