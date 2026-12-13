// The song, its lyrics and the lyric clock. A port of ilovelyrics' LyricBackend.qml (GPL-3.0).
//
// State comes from the helper over a WebSocket (connection.js); the clock is stepped by the shell's
// frame loop. Times are in nanoseconds, like the widget, as plain Numbers (exact up to ~104 days).
// Wall time is performance.now() (monotonic) rather than Date.now().

const MS = 1e6;
const SEC = 1e9;
export const TRACK_OFFSET_LIMIT_MS = 30000;

export const PROVIDER_NAMES = {
    lyricsplus: "LyricsPlus", betterlyrics: "Better Lyrics", lrclib: "LRCLIB", "lrclib-search": "LRCLIB",
    netease: "NetEase", kugou: "Kugou", simpmusic: "SimpMusic", file: "a file next to the music",
};

const now = () => performance.now();

// ---- Profanity filter (same word list as the widget) ------------------------------------------

const LETTER = "[\\p{L}\\p{N}_]";
const PROFANITY = new RegExp("(^|(?!" + LETTER + ").)("
    + "(?:mother|bull|horse|dumb|jack|bad)?(?:fuck|shit)" + LETTER + "*|(?:dumb|jack|bad)?ass(?:es|holes?)?|"
    + "bitch" + LETTER + "*|nigg(?:as?|az|ers?)|cunts?|dick(?:s|heads?)?|cocks?|cocksuck" + LETTER + "*|"
    + "puss(?:y|ies)|whores?|sluts?|bastards?|fag(?:s|gots?)?|wank" + LETTER + "*|twats?|pricks?|tits|titties|"
    + "goddamn" + LETTER + "*)(?!" + LETTER + ")", "giu");

export function censorText(text, mode) {
    if ((mode !== "partial" && mode !== "full") || text === "") {
        return text;
    }
    return text.replace(PROFANITY, (m, before, word) => before + (mode === "full"
        ? "*".repeat(word.length)
        : word.charAt(0) + "*".repeat(Math.max(1, word.length - 2)) + word.charAt(word.length - 1)));
}

// ---- Lyric lines -------------------------------------------------------------------------------

// Raw lines from the helper ([{time, line, words?: [{start, end, word}]}]) to display lines with
// word tokens. Line-synced lyrics get estimated word timings across the line's window.
export function normalizeLines(rawLines, totalLengthNs, profanity = "none") {
    if (!Array.isArray(rawLines) || rawLines.length === 0) {
        return { lines: [], hasWordSync: false };
    }
    let anyWordSync = false;
    const out = [];
    for (let i = 0; i < rawLines.length; i++) {
        const item = rawLines[i] || {};
        const timeNs = Number(item.time || 0);
        const nextTimeNs = i + 1 < rawLines.length
            ? Number(rawLines[i + 1].time || 0)
            : (totalLengthNs > timeNs ? totalLengthNs : timeNs + 5 * SEC);
        const lineText = censorText(String(item.line || "").trim(), profanity);
        const rawWords = Array.isArray(item.words) ? item.words : [];

        const realWords = [];
        for (let j = 0; j < rawWords.length; j++) {
            const w = rawWords[j] || {};
            if (Number(w.start) === -1 && Number(w.end) === -1) {
                continue;
            }
            const rawStr = String(w.word || "");
            const trimmed = rawStr.replace(/\s+$/, "");
            if (trimmed === "") {
                continue;
            }
            const nextIsSep = j + 1 < rawWords.length && Number(rawWords[j + 1].start) === -1
                && Number(rawWords[j + 1].end) === -1;
            const hasSpaceAfter = /\s$/.test(rawStr) || (nextIsSep && !trimmed.endsWith("-"));
            realWords.push({
                text: censorText(trimmed, profanity),
                startNs: Number(w.start ?? timeNs),
                rawEndNs: Number(w.end || 0),
                hasSpaceAfter,
            });
        }

        const tokens = [];
        if (realWords.length > 0) {
            anyWordSync = true;
            for (let k = 0; k < realWords.length; k++) {
                const rw = realWords[k];
                let endNs = rw.rawEndNs;
                if (endNs <= rw.startNs) {
                    if (k + 1 < realWords.length && realWords[k + 1].startNs > rw.startNs) {
                        endNs = realWords[k + 1].startNs;
                    } else {
                        const maxTail = Math.max(280 * MS, Math.min(nextTimeNs - rw.startNs, 3500 * MS));
                        endNs = rw.startNs + maxTail;
                    }
                }
                tokens.push({
                    text: rw.text,
                    startNs: rw.startNs,
                    endNs: Math.max(rw.startNs + 120 * MS, endNs),
                    hasSpaceAfter: rw.hasSpaceAfter && k + 1 < realWords.length,
                });
            }
        } else if (lineText !== "") {
            // Line-synced fallback: span the line window, weighted by word length.
            const parts = lineText.split(/\s+/).filter((p) => p.length > 0);
            const rawGap = Math.max(400 * MS, nextTimeNs - timeNs);
            const usableGap = rawGap > 600 * MS ? rawGap - 180 * MS : rawGap;
            let totalChars = 0;
            let totalWeight = 0;
            for (const p of parts) {
                totalChars += p.length;
                totalWeight += p.length + 1.5;
            }
            const estCap = Math.max(4500 * MS, Math.min(11000 * MS, totalChars * 160 * MS + 800 * MS));
            const span = rawGap > 11000 * MS ? Math.min(usableGap, estCap) : usableGap;
            let acc = 0;
            for (let k = 0; k < parts.length; k++) {
                const w = parts[k].length + 1.5;
                const s = timeNs + (span * acc) / totalWeight;
                acc += w;
                const e = timeNs + (span * acc) / totalWeight;
                tokens.push({ text: parts[k], startNs: s, endNs: Math.max(s + 120 * MS, e), hasSpaceAfter: k + 1 < parts.length });
            }
        }

        const lineEndNs = tokens.length > 0
            ? Math.max(tokens[tokens.length - 1].endNs, Math.min(nextTimeNs, timeNs + 8 * SEC))
            : nextTimeNs;
        out.push({ index: i, timeNs, nextTimeNs, endNs: lineEndNs, text: lineText, tokens });
    }
    return { lines: out, hasWordSync: anyWordSync };
}

export function activeLineAt(lines, posNs) {
    if (!lines || lines.length === 0) {
        return -1;
    }
    const target = posNs + 60 * MS;
    if (target < lines[0].timeNs) {
        return -1;
    }
    let lo = 0;
    let hi = lines.length - 1;
    let ans = 0;
    while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (lines[mid].timeNs <= target) {
            ans = mid;
            lo = mid + 1;
        } else {
            hi = mid - 1;
        }
    }
    return ans;
}

export function formatTimeNs(ns) {
    const totalSecs = Math.max(0, Math.floor(ns / SEC));
    const mins = Math.floor(totalSecs / 60);
    const secs = totalSecs % 60;
    return mins + ":" + (secs < 10 ? "0" : "") + secs;
}

export function formatOffset(ms) {
    const v = Math.round(ms);
    return (v > 0 ? "+" : (v < 0 ? "−" : "±")) + Math.abs(v) + " ms";
}

// ---- The backend -------------------------------------------------------------------------------

export class Backend extends EventTarget {
    constructor(settings) {
        super();
        this.settings = settings;     // { profanityFilter, globalOffsetMs, ... } (settings.js)
        this.send = () => false;      // set by the connection: send(obj) -> bool

        this.connected = false;
        this.bridge = "starting";     // helper's player bridge: starting | ok | missing | failing

        this.trackId = "";
        this.player = "";
        this.title = "";
        this.artist = "";
        this.artists = [];
        this.artistsDisplay = "";
        this.album = "";
        this.coverUrl = "";
        this.lengthNs = 0;
        this.sourceStatus = "Stopped"; // what the player says
        this.statusHold = "";          // requested by a click, not confirmed yet
        this.statusHoldTimer = 0;

        this.rawLines = "";
        this.lines = [];
        this.hasWordSync = false;
        this.lyricState = "";          // getting | found | missing | offline
        this.provider = "";
        this.origin = "";
        this.retrying = false;
        this.activeLineIndex = -1;

        this.serverPosNs = 0;          // position reported by the player ...
        this.serverStamp = now();      // ... and when (ms, monotonic)
        this.displayPosNs = 0;         // the lyric clock: audio position + offset
        this.lastStep = now();

        this.trackOffsetMs = 0;
        this.trackOffsetFor = "";
        this.appliedOffsetNs = 0;
        this.offsetSaveTimer = 0;
        this.pendingOffset = null;
        this.tapSamples = [];
        this.offsetSerial = 0;

        this.seq = 0;
        this.lastSeq = "";

        // Sharing on the local network; null on pages that are not on the playing device.
        this.lan = null;
    }

    // ---- derived state ----------------------------------------------------------------------

    get status() { return this.statusHold || this.sourceStatus; }
    get isPlaying() { return this.status === "Playing"; }
    get hasTrack() { return this.trackId !== "" && this.status !== "Stopped"; }
    // The lyrics only move while the music really does, never on the strength of a click.
    get clockRunning() { return this.isPlaying && this.sourceStatus === "Playing"; }
    get globalOffsetMs() { return Number(this.settings.get("globalOffsetMs")) || 0; }
    get offsetMs() { return this.globalOffsetMs + this.trackOffsetMs; }
    get offsetNs() { return this.offsetMs * MS; }
    get audioPosNs() { return Math.max(0, this.displayPosNs - this.offsetNs); }
    get providerName() { return PROVIDER_NAMES[this.provider] || this.provider; }
    get fromStore() { return this.origin === "store" || this.origin === "file"; }

    get alt() {
        if (!this.hasTrack) return "";
        if (this.lines.length === 0) {
            return this.lyricState === "getting" || this.lyricState === "" ? "getting" : "no_lyric";
        }
        if (!this.isPlaying) return "paused";
        const cur = this.activeLineIndex >= 0 ? this.lines[this.activeLineIndex] : null;
        return cur && cur.text !== "" ? "lyric" : "music";
    }

    // Between two far-apart lines, a little after the current one ended.
    get inInterlude() {
        if (this.alt === "music") return true;
        const line = this.lines[this.activeLineIndex];
        if (!line) return false;
        return line.nextTimeNs - line.endNs > 3500 * MS && this.displayPosNs > line.endNs + 900 * MS;
    }

    emit(kind) {
        this.dispatchEvent(new CustomEvent("change", { detail: kind }));
    }

    // ---- messages from the helper -----------------------------------------------------------

    handle(msg) {
        switch (msg.type) {
        case "hello":
            break;
        case "status":
            this.bridge = String(msg.bridge || "");
            this.lan = msg.lan && typeof msg.lan === "object" ? msg.lan : null;
            this.emit("status");
            break;
        case "tick":
            this.onTick(msg);
            break;
        case "lyrics":
            this.onLyrics(msg);
            break;
        case "offset":
            this.onOffset(msg);
            break;
        case "cmd_result":
            this.onCmdResult(msg);
            break;
        }
    }

    onTick(msg) {
        const id = String(msg.id || "");
        const info = msg.info && typeof msg.info === "object" ? msg.info : {};
        const trackChanged = id !== this.trackId;
        if (trackChanged) {
            this.flushOffsetSave();
            this.tapSamples = [];
            this.retrying = false;
            this.setLines([], ""); // never point into the old song's lines
            this.provider = "";
            this.origin = "";
            this.lyricState = id ? "getting" : "";
            this.trackOffsetFor = id;
            this.applyTrackOffset(0); // the saved one follows from the helper
        }
        this.trackId = id;
        this.player = String(msg.player || "");
        this.title = String(info.title || "");
        this.artist = String(info.artist || "");
        this.artists = Array.isArray(info.artists) ? info.artists.map(String) : [];
        this.artistsDisplay = this.artists.length > 0 ? this.artists.join(", ") : this.artist;
        this.album = String(info.album || "");
        this.coverUrl = String(info.cover || "");
        this.lengthNs = Number(info.length || 0);
        const status = id ? String(info.status || "Stopped") : "Stopped";
        if (this.statusHold === status || trackChanged) {
            this.dropStatusHold(false);
        }
        this.sourceStatus = status;

        // A pause that is not confirmed yet keeps the lyrics where they stopped.
        if (!(this.statusHold === "Paused" && status === "Playing")) {
            this.serverPosNs = Number(info.position || 0);
            this.serverStamp = now();
            const target = this.expectedPosNs();
            if (trackChanged || !this.clockRunning || Math.abs(this.displayPosNs - target) > 400 * MS) {
                this.displayPosNs = target;
            }
        }
        this.activeLineIndex = activeLineAt(this.lines, this.displayPosNs);
        this.emit(trackChanged ? "track" : "tick");
    }

    onLyrics(msg) {
        if (String(msg.trackId || "") !== this.trackId) {
            return;
        }
        const status = String(msg.status || "");
        if (status === "found" && Array.isArray(msg.lines)) {
            this.setLines(msg.lines, JSON.stringify(msg.lines));
            this.provider = String(msg.provider || "");
            this.origin = String(msg.origin || "");
        } else if (status === "getting" && this.lines.length) {
            // a retry in progress: keep the current lyrics on screen until new ones arrive
        } else {
            this.setLines([], "");
            this.provider = "";
            this.origin = "";
        }
        this.lyricState = status;
        if (msg.final) {
            this.retrying = false;
        }
        this.emit("lyrics");
    }

    setLines(raw, rawKey) {
        if (rawKey === this.rawLines && rawKey !== "") {
            return; // the same lyrics again (checked against other sources): keep what is on screen
        }
        this.rawLines = rawKey;
        const norm = normalizeLines(raw, this.lengthNs, this.settings.get("profanityFilter"));
        this.lines = norm.lines;
        this.hasWordSync = norm.hasWordSync;
        this.activeLineIndex = activeLineAt(this.lines, this.displayPosNs);
    }

    // Settings changed that affect how lines are built (the profanity filter).
    rebuildLines() {
        if (this.rawLines) {
            const raw = JSON.parse(this.rawLines);
            this.rawLines = "";
            this.setLines(raw, JSON.stringify(raw));
            this.emit("lyrics");
        }
    }

    onOffset(msg) {
        const id = String(msg.trackId || "");
        if (id !== this.trackId) return;
        // A value the user is still changing wins over an older one coming back.
        if (this.pendingOffset && this.pendingOffset.trackId === id) return;
        this.trackOffsetFor = id;
        this.applyTrackOffset(Number(msg.ms) || 0);
    }

    // ---- the lyric clock --------------------------------------------------------------------

    // Where the lyric clock should be now, according to the player.
    expectedPosNs(t = now()) {
        const run = this.clockRunning ? (t - this.serverStamp) * MS : 0;
        const pos = this.serverPosNs + run + this.offsetNs;
        return this.lengthNs > 0 ? Math.min(this.lengthNs + Math.max(0, this.offsetNs), pos) : pos;
    }

    // Where the audio is right now, from the player clock (not the smoothed display clock).
    liveAudioPosNs() {
        return this.clockRunning ? this.serverPosNs + (now() - this.serverStamp) * MS : this.audioPosNs;
    }

    // One frame: move the display clock by the time that passed and ease it towards the player's
    // clock, jumping when it is more than 0.4 s off. Returns true if the active line changed.
    stepClock(t = now()) {
        const dt = Math.max(0, Math.min(250, t - this.lastStep));
        this.lastStep = t;
        if (!this.clockRunning) {
            this.displayPosNs = this.expectedPosNs(t);
        } else {
            const expected = this.expectedPosNs(t);
            let next = this.displayPosNs + dt * MS;
            const err = expected - next;
            next = Math.abs(err) > 400 * MS ? expected : next + err * Math.min(1, dt * 0.003);
            this.displayPosNs = next;
        }
        const idx = activeLineAt(this.lines, this.displayPosNs);
        if (idx !== this.activeLineIndex) {
            this.activeLineIndex = idx;
            return true;
        }
        return false;
    }

    // Views coming back (tab shown again) start with the clock where it should be.
    resync() {
        this.lastStep = now();
        this.displayPosNs = this.expectedPosNs();
        this.activeLineIndex = activeLineAt(this.lines, this.displayPosNs);
    }

    // ---- timing offsets ---------------------------------------------------------------------

    applyTrackOffset(ms) {
        const before = this.offsetNs;
        this.trackOffsetMs = ms;
        this.afterOffsetChange(before);
    }

    // Offset changes move the lyric clock at once (no glide), also while paused.
    afterOffsetChange(beforeNs) {
        const d = this.offsetNs - beforeNs;
        if (d !== 0) {
            this.displayPosNs += d;
            this.activeLineIndex = activeLineAt(this.lines, this.displayPosNs);
        }
        this.offsetSerial += 1;
        this.emit("offset");
    }

    setGlobalOffset(ms) {
        const before = this.offsetNs;
        this.settings.set("globalOffsetMs", Math.max(-5000, Math.min(5000, Math.round(ms))));
        this.afterOffsetChange(before);
    }

    // Per-song correction on top of the global one, saved by the helper for next time.
    setTrackOffset(ms) {
        if (!this.trackId) return;
        const v = Math.max(-TRACK_OFFSET_LIMIT_MS, Math.min(TRACK_OFFSET_LIMIT_MS, Math.round(ms)));
        this.applyTrackOffset(v);
        this.pendingOffset = { trackId: this.trackId, ms: v };
        clearTimeout(this.offsetSaveTimer);
        this.offsetSaveTimer = setTimeout(() => this.flushOffsetSave(), 700);
    }

    adjustOffset(deltaMs) { this.setTrackOffset(this.trackOffsetMs + deltaMs); }

    resetTrackOffset() {
        this.tapSamples = [];
        this.setTrackOffset(0);
    }

    flushOffsetSave() {
        clearTimeout(this.offsetSaveTimer);
        const p = this.pendingOffset;
        this.pendingOffset = null;
        if (p) {
            this.send({ cmd: "offset", trackId: p.trackId, ms: p.ms });
        }
    }

    // The line whose start is closest to `shownNs` (within 5 s), or -1.
    nearestLineStart(shownNs) {
        let best = -1;
        let bestDist = 5 * SEC;
        for (let i = 0; i < this.lines.length; i++) {
            if (!this.lines[i].text) continue;
            const dist = Math.abs(this.lines[i].timeNs - shownNs);
            if (dist < bestDist) {
                bestDist = dist;
                best = i;
            }
        }
        return best;
    }

    // Tap sync: called the moment the user hears a line begin. Sets the offset that makes the
    // nearest line start now; up to five taps are combined (median).
    tapSync() {
        if (!this.trackId || this.lines.length === 0) return { ok: false, text: "" };
        const audio = this.liveAudioPosNs();
        const idx = this.nearestLineStart(audio + this.offsetNs);
        if (idx < 0) return { ok: false, text: "" };
        const needMs = (this.lines[idx].timeNs - audio) / MS - this.globalOffsetMs;
        const t = now();
        const samples = this.tapSamples.filter((s) => t - s.at < 45000);
        samples.push({ ms: needMs, at: t });
        while (samples.length > 5) samples.shift();
        this.tapSamples = samples;
        const sorted = samples.map((s) => s.ms).sort((a, b) => a - b);
        const mid = sorted.length >> 1;
        const median = sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
        this.setTrackOffset(median);
        return { ok: true, text: this.lines[idx].text, count: samples.length };
    }

    // ---- lyrics -----------------------------------------------------------------------------

    // "Retry": look again, at another source than the one the shown lyrics came from.
    retrySync() {
        if (!this.trackId) return;
        if (this.send({ cmd: "retry" })) {
            this.retrying = true;
            this.emit("lyrics");
        }
    }

    // ---- transport --------------------------------------------------------------------------

    command(action, posMs = 0) {
        if (!this.player) return false;
        this.seq += 1;
        this.lastSeq = "s" + this.seq;
        return this.send({ cmd: action, player: this.player, posMs: Math.max(0, Math.round(posMs)), seq: this.lastSeq });
    }

    onCmdResult(msg) {
        if (msg.ok || String(msg.seq) !== this.lastSeq) return;
        this.dropStatusHold(true);
    }

    dropStatusHold(notify) {
        clearTimeout(this.statusHoldTimer);
        if (this.statusHold) {
            this.statusHold = "";
            if (notify) {
                this.resync();
                this.emit("tick");
            }
        }
    }

    // Always says which of the two it wants: a toggle turns the wrong way whenever the page and
    // the player disagree.
    playPause() {
        if (!this.hasTrack) return;
        const pause = this.isPlaying;
        if (pause && this.clockRunning) {
            this.serverPosNs = this.liveAudioPosNs(); // stop right here
            this.serverStamp = now();
        }
        if (this.command(pause ? "pause" : "play")) {
            this.statusHold = pause ? "Paused" : "Playing";
            clearTimeout(this.statusHoldTimer);
            this.statusHoldTimer = setTimeout(() => this.dropStatusHold(true), 4000);
            this.resync();
            this.emit("tick");
        }
    }

    nextTrack() { this.command("next"); }
    previousTrack() { this.command("previous"); }

    seekToNs(posNs) {
        posNs = Math.max(0, this.lengthNs > 0 ? Math.min(this.lengthNs, posNs) : posNs);
        if (!this.command("seek", posNs / MS)) return;
        // Move the visible clock at once; the player catches up with its next report.
        this.serverPosNs = posNs;
        this.serverStamp = now();
        this.displayPosNs = posNs + this.offsetNs;
        this.activeLineIndex = activeLineAt(this.lines, this.displayPosNs);
        this.emit("tick");
    }

    seekBy(seconds) { this.seekToNs(this.audioPosNs + seconds * SEC); }

    seekToLine(i) {
        if (i >= 0 && i < this.lines.length) {
            // The line is sung at (lyric time - offset) in the audio.
            this.seekToNs(Math.max(0, this.lines[i].timeNs - this.offsetNs));
        }
    }

    // ---- connection -------------------------------------------------------------------------

    setConnected(ok) {
        this.connected = ok;
        if (!ok) {
            this.bridge = "starting";
        }
        this.emit("connection");
    }
}
