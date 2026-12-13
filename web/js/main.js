// The shell: connection, frame loop, theme switching, shortcuts and the controls shared by every
// theme. A port of ilovelyrics' CinemaWindow.qml (GPL-3.0); the themes live in themes/.

import { Backend, formatOffset, formatTimeNs } from "./backend.js";
import { Connection, servedByHelper } from "./connection.js";
import { Settings } from "./settings.js";
import { THEMES, loadTheme } from "./themes/index.js";
import { SyncPanel } from "./panels/sync.js";
import { SettingsPanel } from "./panels/settings.js";

const $ = (id) => document.getElementById(id);
const SEC = 1e9;

const settings = new Settings();
const backend = new Backend(settings);
const conn = new Connection(backend, settings);

const stage = $("stage");
let theme = null;
let themeId = "";
let themeLoading = 0;

// ---- frame loop ------------------------------------------------------------------------------
// Frames run only while something moves: the lyric clock (playing) or a theme's own animation.
// They are capped at maxFps and stop when the tab is hidden (browsers pause rAF there anyway).

let raf = 0;
let lastFrame = 0;
let dirty = true;
let fpsEstimate = 60;

function wantFrames() {
    if (document.hidden) return false;
    return backend.clockRunning || (theme && theme.wantsFrames()) || sync.open;
}

function requestRender() {
    dirty = true;
    if (!raf && !document.hidden) raf = requestAnimationFrame(frame);
}

function frame(t) {
    raf = 0;
    const cap = settings.get("maxFps");
    // A small tolerance so a 60 Hz screen with a 60 fps cap does not drop every other frame.
    if (cap > 0 && !dirty && t - lastFrame < 1000 / cap - 2) {
        raf = requestAnimationFrame(frame);
        return;
    }
    const dt = t - lastFrame;
    if (dt > 0 && dt < 200) fpsEstimate = fpsEstimate * 0.95 + (1000 / dt) * 0.05;
    lastFrame = t;
    dirty = false;
    backend.stepClock(t);
    if (theme) theme.frame(t);
    updateTransportClock();
    if (sync.open) sync.draw();
    if (wantFrames()) raf = requestAnimationFrame(frame);
}

document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
        backend.resync();
        conn.sync();
        requestRender();
    }
});

// ---- themes ----------------------------------------------------------------------------------

async function setTheme(id) {
    if (!THEMES.find((t) => t.id === id)) id = "brat";
    if (id === themeId && theme) return;
    const ticket = ++themeLoading;
    let Cls;
    try {
        Cls = await loadTheme(id);
    } catch (e) {
        console.error("lovelylyrics: theme failed to load", id, e);
        if (id !== "brat") return setTheme("brat");
        return;
    }
    if (ticket !== themeLoading) return;
    if (theme) theme.destroy();
    stage.className = "";
    themeId = id;
    theme = new Cls(stage, { backend, settings, conn, requestRender, wake });
    document.body.classList.toggle("light", Boolean(Cls.light));
    document.body.classList.toggle("own-transport", Boolean(Cls.ownTransport));
    $("theme-label").textContent = Cls.label;
    buildThemeMenu();
    theme.update("all");
    requestRender();
}

function buildThemeMenu() {
    const menu = $("theme-menu");
    menu.replaceChildren();
    for (const t of THEMES) {
        const b = document.createElement("button");
        b.type = "button";
        b.setAttribute("role", "menuitemradio");
        b.setAttribute("aria-checked", String(t.id === themeId));
        const label = document.createElement("span");
        label.className = "m-label";
        label.textContent = t.label;
        const sub = document.createElement("span");
        sub.className = "m-sub";
        sub.textContent = t.sublabel;
        const check = document.createElement("span");
        check.className = "m-check";
        check.textContent = "✓";
        b.append(label, check, sub);
        b.addEventListener("click", () => {
            settings.set("theme", t.id);
            closeMenu();
        });
        menu.append(b);
    }
}

function openMenu() {
    $("theme-menu").hidden = false;
    $("theme-btn").setAttribute("aria-expanded", "true");
    const cur = $("theme-menu").querySelector('[aria-checked="true"]');
    if (cur) cur.focus();
}

function closeMenu() {
    $("theme-menu").hidden = true;
    $("theme-btn").setAttribute("aria-expanded", "false");
}

// ---- idle controls ---------------------------------------------------------------------------

let idleTimer = 0;
let lastPointer = { x: -1, y: -1 };

function wake() {
    document.body.classList.remove("idle");
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
        if (!$("theme-menu").hidden || settingsPanel.open || document.activeElement?.closest?.(".transport")) {
            return wake();
        }
        document.body.classList.add("idle");
    }, 3200);
}

window.addEventListener("pointermove", (e) => {
    if (Math.abs(e.clientX - lastPointer.x) < 2 && Math.abs(e.clientY - lastPointer.y) < 2) return;
    lastPointer = { x: e.clientX, y: e.clientY };
    wake();
});
window.addEventListener("pointerdown", wake);

// ---- toast -----------------------------------------------------------------------------------

let toastTimer = 0;
function toast(text, ms = 1600) {
    const el = $("toast");
    el.textContent = text;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, ms);
}

// ---- transport -------------------------------------------------------------------------------

let seeking = false;
const PLAY_ICON = "M8 5v14l11-7z";
const PAUSE_ICON = "M6 5h4v14H6zm8 0h4v14h-4z";

function updateTransport() {
    const b = backend;
    $("t-title").textContent = b.title || (b.connected ? "Nothing playing" : "Not connected");
    $("t-artist").textContent = b.artistsDisplay || "";
    const cover = conn.resolve(b.coverUrl);
    const img = $("t-cover");
    if (cover) {
        if (img.getAttribute("src") !== cover) img.src = cover;
        img.hidden = false;
    } else {
        img.hidden = true;
        img.removeAttribute("src");
    }
    $("t-play-icon").setAttribute("d", b.isPlaying ? PAUSE_ICON : PLAY_ICON);
    $("t-play").title = b.isPlaying ? "Pause (Space)" : "Play (Space)";
    document.body.classList.toggle("no-track", !b.hasTrack);
    document.title = b.title ? `${b.title} · ${b.artistsDisplay || b.artist} · lovelylyrics` : "lovelylyrics";
    $("t-len").textContent = formatTimeNs(b.lengthNs);
    updateTransportClock();

    const offset = b.trackOffsetMs !== 0 || b.globalOffsetMs !== 0;
    $("sync-label").textContent = offset ? `Timing ${formatOffset(b.offsetMs)}` : "Timing";
    const busy = b.retrying || b.alt === "getting";
    $("retry-btn").classList.toggle("spin", busy);
    $("retry-btn").title = b.lines.length > 0 ? "Wrong lyrics? Try another source" : "Retry finding lyrics";
}

let lastShownSecond = -1;
function updateTransportClock() {
    if (seeking) return;
    const b = backend;
    const pos = Math.min(b.audioPosNs, b.lengthNs || Infinity);
    const sec = Math.floor(pos / SEC);
    const bar = $("t-bar");
    const v = b.lengthNs > 0 ? Math.round((pos / b.lengthNs) * 1000) : 0;
    if (String(v) !== bar.value) {
        bar.value = String(v);
        bar.style.setProperty("--p", v / 10 + "%");
    }
    if (sec !== lastShownSecond) {
        lastShownSecond = sec;
        $("t-pos").textContent = formatTimeNs(pos);
    }
}

$("t-play").addEventListener("click", () => backend.playPause());
$("t-prev").addEventListener("click", () => backend.previousTrack());
$("t-next").addEventListener("click", () => backend.nextTrack());
$("t-bar").addEventListener("input", () => {
    seeking = true;
    const v = Number($("t-bar").value);
    $("t-bar").style.setProperty("--p", v / 10 + "%");
    $("t-pos").textContent = formatTimeNs((v / 1000) * backend.lengthNs);
});
$("t-bar").addEventListener("change", () => {
    seeking = false;
    if (backend.lengthNs > 0) backend.seekToNs((Number($("t-bar").value) / 1000) * backend.lengthNs);
});

// ---- chips -----------------------------------------------------------------------------------

$("theme-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    if ($("theme-menu").hidden) openMenu();
    else closeMenu();
});
document.addEventListener("click", (e) => {
    if (!$("theme-menu").hidden && !e.target.closest(".chip-wrap")) closeMenu();
});
$("retry-btn").addEventListener("click", () => {
    backend.retrySync();
    toast(backend.lines.length ? "Looking at another source…" : "Looking again…");
});
$("full-btn").addEventListener("click", toggleFullscreen);
$("sync-btn").addEventListener("click", () => (sync.open && sync.pinned ? sync.close() : sync.show(true)));
$("settings-btn").addEventListener("click", () => settingsPanel.toggle());

function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else document.documentElement.requestFullscreen().catch(() => {});
}

// ---- panels ----------------------------------------------------------------------------------

const panelHost = $("panel-host");
const sync = new SyncPanel(panelHost, { backend, requestRender, wake, toast });
const settingsPanel = new SettingsPanel(panelHost, { backend, settings, conn, onOpen: () => sync.close() });
sync.onOpen = () => settingsPanel.close();

// ---- keyboard and wheel ----------------------------------------------------------------------

function nudge(ms) {
    sync.show(false);
    backend.adjustOffset(ms);
    sync.interacted();
}

window.addEventListener("keydown", (e) => {
    if (e.target.closest && e.target.closest("input, select, textarea")) {
        if (e.key === "Escape") e.target.blur();
        return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    wake();
    const fine = e.shiftKey ? 100 : 10;
    let handled = true;
    switch (e.key) {
    case "Escape":
        if (!$("theme-menu").hidden) closeMenu();
        else if (settingsPanel.open) settingsPanel.close();
        else if (sync.open) sync.close();
        else handled = false;
        break;
    case "o": case "O":
        if (sync.open && sync.pinned) sync.close();
        else sync.show(true);
        break;
    case "t": case "T":
        sync.show(false);
        sync.tap();
        break;
    case "ArrowUp": nudge(fine); break;
    case "ArrowDown": nudge(-fine); break;
    case "Backspace":
        if (sync.open) {
            backend.resetTrackOffset();
            sync.interacted();
        } else handled = false;
        break;
    case " ":
        if (e.target.closest && e.target.closest("button")) { handled = false; break; }
        backend.playPause();
        break;
    case "ArrowLeft": backend.seekBy(-5); break;
    case "ArrowRight": backend.seekBy(5); break;
    case "n": case "N": backend.nextTrack(); break;
    case "p": case "P": backend.previousTrack(); break;
    case "f": case "F": case "F11": toggleFullscreen(); break;
    case "r": case "R": $("retry-btn").click(); break;
    case "s": case "S": settingsPanel.toggle(); break;
    default:
        if (/^[1-9]$/.test(e.key) && THEMES[Number(e.key) - 1]) settings.set("theme", THEMES[Number(e.key) - 1].id);
        else handled = false;
    }
    if (handled) e.preventDefault();
});

// Mouse wheel anywhere on the lyrics: timing nudge. Up = lyrics earlier. Shift 10 ms, Ctrl 250 ms.
let wheelAcc = 0;
stage.addEventListener("wheel", (e) => {
    if (theme && theme.constructor.ownsWheel) return; // this theme scrolls its lyrics instead
    if (e.ctrlKey && !e.deltaMode && Math.abs(e.deltaY) < 10) return; // pinch zoom on touchpads
    e.preventDefault();
    const delta = -(e.deltaY || e.deltaX) * (e.deltaMode === 1 ? 40 : 1);
    wheelAcc += delta;
    const step = e.shiftKey ? 10 : (e.ctrlKey ? 250 : 50);
    while (Math.abs(wheelAcc) >= 100) {
        nudge(wheelAcc > 0 ? step : -step);
        wheelAcc += wheelAcc > 0 ? -100 : 100;
    }
}, { passive: false });

// ---- wiring ----------------------------------------------------------------------------------

backend.addEventListener("change", (e) => {
    const kind = e.detail;
    if (theme) theme.update(kind);
    updateTransport();
    if (sync.open) sync.update(kind);
    requestRender();
});

settings.addEventListener("change", (e) => {
    const key = e.detail;
    if (key === "theme") setTheme(settings.get("theme"));
    if (key === "profanityFilter") backend.rebuildLines();
    if (key === "globalOffsetMs") updateTransport();
    if (key === "showTransport") document.body.classList.toggle("no-transport", !settings.get("showTransport"));
    if (theme && theme.settingChanged) theme.settingChanged(key);
    requestRender();
});

document.body.classList.toggle("no-transport", !settings.get("showTransport"));
setTheme(settings.get("theme"));
updateTransport();
wake();

if (servedByHelper()) {
    conn.start();
} else {
    // A public page may reach this computer only after the user asks for it.
    const card = $("connect");
    card.hidden = false;
    $("connect-port").value = String(settings.get("helperPort"));
    $("connect-go").addEventListener("click", () => {
        settings.set("helperPort", Number($("connect-port").value));
        card.hidden = true;
        conn.start();
    });
}

// For tests and debugging in the console.
window.lovelylyrics = { backend, settings, conn, get theme() { return theme; }, get fps() { return fpsEstimate; } };
