// Headless browser check of the web app against a running helper and fake player.
// Started by tests/browser/run.sh inside a private D-Bus session; see there.
//
//   node check.mjs <helper port> <fake player control fifo> <fake player log> <out dir> [theme...]
//
// Headless Chrome renders in software: frame rates seen here mean nothing for real screens.

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import puppeteer from "puppeteer-core";
// Shared CI runners are slow and noisy; loosen timing limits there only.
const CLOCK_MS = process.env.CI ? 80 : 40;
const POS_MS = process.env.CI ? 300 : 120;

const [port, fifo, playerLog, outDir, ...themeArgs] = process.argv.slice(2);
const themes = themeArgs.length ? themeArgs : ["brat"];
const base = `http://127.0.0.1:${port}/`;
const chrome = process.env.CHROME || "/usr/bin/google-chrome";
const results = [];
let failed = 0;

function check(name, ok, detail = "") {
    results.push(`${ok ? "ok  " : "FAIL"} ${name}${detail ? "  (" + detail + ")" : ""}`);
    if (!ok) failed += 1;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const playerSaw = (word) => fs.readFileSync(playerLog, "utf8").split("\n").some((l) => l.includes(word));
const control = (obj) => fs.appendFileSync(fifo, JSON.stringify(obj) + "\n");

async function waitFor(page, fn, timeout = 6000, arg) {
    try {
        await page.waitForFunction(fn, { timeout, polling: 50 }, arg);
        return true;
    } catch (e) {
        return false;
    }
}

const browser = await puppeteer.launch({
    executablePath: chrome,
    headless: true,
    args: ["--no-sandbox", "--autoplay-policy=no-user-gesture-required", "--window-size=1280,800"],
});

try {
    const page = await browser.newPage();
    await page.setViewport({ width: 1280, height: 800 });
    const consoleErrors = [];
    page.on("console", async (m) => {
        if (m.type() !== "error" && m.type() !== "warning") return;
        // Error objects print as "JSHandle@error": ask the page for their message.
        const parts = await Promise.all(m.args().map((a) => a.evaluate((v) => (v instanceof Error ? `${v.name}: ${v.message}` : String(v))).catch(() => "?")));
        consoleErrors.push(parts.length ? parts.join(" ") : m.text());
    });
    page.on("pageerror", (e) => consoleErrors.push(String(e)));
    await page.evaluateOnNewDocument((theme) => {
        localStorage.setItem("lovelylyrics.settings.v1", JSON.stringify({ theme }));
    }, themes[0]);
    await page.goto(base, { waitUntil: "load" });

    const connected = await waitFor(page, () => window.lovelylyrics?.backend.connected);
    check("connects to the helper", connected, connected ? "" : consoleErrors.slice(0, 4).join(" | "));
    if (!connected) throw new Error("not connected: " + consoleErrors.join(" | "));
    check("shows the song", await waitFor(page, () => document.getElementById("t-title").textContent === "Made Up Song"),
        await page.$eval("#t-title", (e) => e.textContent));
    check("has the lyrics", await waitFor(page, () => window.lovelylyrics.backend.lines.length > 3));

    // ---- sync: the lyric clock follows the player ---------------------------------------------
    const samples = [];
    for (let i = 0; i < 10; i++) {
        samples.push(await page.evaluate(() => {
            const b = window.lovelylyrics.backend;
            return { display: b.displayPosNs / 1e6, expected: b.expectedPosNs() / 1e6, line: b.activeLineIndex };
        }));
        await sleep(150);
    }
    const worst = Math.max(...samples.map((s) => Math.abs(s.display - s.expected)));
    check(`display clock within ${CLOCK_MS} ms of the player clock`, worst < CLOCK_MS, `worst ${worst.toFixed(1)} ms`);

    // The page's position against the player's own Position, read over D-Bus.
    const busPos = () => {
        const out = execFileSync("dbus-send", ["--print-reply", "--dest=org.mpris.MediaPlayer2.lovelyfake",
            "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties.Get",
            "string:org.mpris.MediaPlayer2.Player", "string:Position"], { encoding: "utf8" });
        return Number(out.match(/int64 (-?\d+)/)[1]) / 1000;
    };
    let worstPos = 0;
    for (let i = 0; i < 5; i++) {
        const a = await page.evaluate(() => window.lovelylyrics.backend.audioPosNs / 1e6);
        const truth = busPos();
        const b2 = await page.evaluate(() => window.lovelylyrics.backend.audioPosNs / 1e6);
        worstPos = Math.max(worstPos, Math.abs((a + b2) / 2 - truth));
        await sleep(200);
    }
    // The bridge (ilovelyrics) re-anchors only when a reading is > 40 ms ahead of its clock, and the
    // Python fake player answers slowly while starting: this catches real drift (0.1 s and more).
    check("page position matches the player's", worstPos < POS_MS, `worst ${worstPos.toFixed(1)} ms`);

    // ---- Brat ---------------------------------------------------------------------------------
    if (themes[0] === "brat") {
        const words = new Set();
        for (let i = 0; i < 30; i++) {
            const w = await page.$eval(".brat-word", (e) => e.textContent).catch(() => "");
            if (w) words.add(w);
            await sleep(100);
        }
        check("Brat shows changing words", words.size >= 3, [...words].slice(0, 8).join(", "));
        const lower = [...words].every((w) => w === w.toLowerCase() && !/[.,!?']/.test(w));
        check("Brat words are lowercase without punctuation", lower);
        const current = await page.evaluate(() => {
            const b = window.lovelylyrics.backend;
            const line = b.lines[b.activeLineIndex];
            return { shown: document.querySelector(".brat-word").textContent.trim(),
                line: line ? line.text.toLowerCase().replace(/[^\p{L}\p{N} ]/gu, "") : "" };
        });
        check("Brat word belongs to the current line", current.line.split(" ").some((w) => current.shown.split(" ").includes(w)),
            `"${current.shown}" in "${current.line}"`);
        const bg = await page.$eval("#stage", (e) => getComputedStyle(e).backgroundColor);
        check("Brat background is lime", bg === "rgb(138, 206, 0)", bg);
        await page.screenshot({ path: `${outDir}/brat.png` });
    }

    // ---- controls -----------------------------------------------------------------------------
    await page.mouse.move(400, 400);
    await page.mouse.move(420, 410);
    await page.click("#t-play");
    await sleep(600);
    check("pause button reaches the player", playerSaw("Pause"));
    check("page shows paused", await waitFor(page, () => window.lovelylyrics.backend.sourceStatus === "Paused"));
    const frozen1 = await page.evaluate(() => window.lovelylyrics.backend.displayPosNs);
    await sleep(500);
    const frozen2 = await page.evaluate(() => window.lovelylyrics.backend.displayPosNs);
    check("lyric clock stands still while paused", Math.abs(frozen2 - frozen1) < 1e6, `${(frozen2 - frozen1) / 1e6} ms`);
    const rafWhilePaused = await page.evaluate(() => new Promise((res) => {
        let n = 0;
        const orig = window.lovelylyrics.backend.stepClock.bind(window.lovelylyrics.backend);
        window.lovelylyrics.backend.stepClock = (t) => { n += 1; return orig(t); };
        setTimeout(() => { window.lovelylyrics.backend.stepClock = orig; res(n); }, 1000);
    }));
    check("no frames drawn while paused", rafWhilePaused <= 2, `${rafWhilePaused} frames in 1 s`);

    await page.keyboard.press("Space");
    await sleep(600);
    check("Space resumes the player", playerSaw("Play"));
    check("page shows playing", await waitFor(page, () => window.lovelylyrics.backend.sourceStatus === "Playing"));

    await page.keyboard.press("ArrowRight");
    await sleep(500);
    check("→ seeks the player", playerSaw("SetPosition") || playerSaw("Seek"));

    await page.keyboard.press("n");
    await sleep(400);
    check("N skips to the next song", playerSaw("Next"));

    // Frame cap: count clock steps over one second at 30 fps.
    await page.evaluate(() => window.lovelylyrics.settings.set("maxFps", 30));
    const steps = await page.evaluate(() => new Promise((res) => {
        let n = 0;
        const b = window.lovelylyrics.backend;
        const orig = b.stepClock.bind(b);
        b.stepClock = (t) => { n += 1; return orig(t); };
        setTimeout(() => { b.stepClock = orig; res(n); }, 1000);
    }));
    check("frame cap of 30 is respected", steps <= 33, `${steps} frames in 1 s`);
    await page.evaluate(() => window.lovelylyrics.settings.set("maxFps", 60));

    // ---- timing panel --------------------------------------------------------------------------
    await page.keyboard.press("o");
    check("O opens the timing panel", await waitFor(page, () => !document.querySelector(".sync-panel").hidden));
    const before = await page.evaluate(() => window.lovelylyrics.backend.trackOffsetMs);
    await page.keyboard.press("ArrowUp");
    await page.keyboard.down("Shift");
    await page.keyboard.press("ArrowUp");
    await page.keyboard.up("Shift");
    const after = await page.evaluate(() => window.lovelylyrics.backend.trackOffsetMs);
    check("↑ and Shift+↑ nudge the timing", after - before === 110, `${before} -> ${after}`);
    await sleep(1000);
    const saved = fs.existsSync(`${outDir}/offsets.json`) ? fs.readFileSync(`${outDir}/offsets.json`, "utf8") : "";
    check("the per-song timing is saved by the helper", saved.includes(`"ms": ${after}`), saved.slice(0, 120));
    await page.screenshot({ path: `${outDir}/timing.png` });
    await page.keyboard.press("Backspace");
    check("Backspace resets the song's timing", await waitFor(page, () => window.lovelylyrics.backend.trackOffsetMs === 0));
    await page.keyboard.press("Escape");

    // ---- song change -------------------------------------------------------------------------
    control({ set: { title: "Second Made Up Song", url: `file://${outDir}/music/second.mp3`, position_ms: 0 } });
    check("follows a song change", await waitFor(page, () => document.getElementById("t-title").textContent === "Second Made Up Song"));
    check("loads the new song's lyrics", await waitFor(page, () => window.lovelylyrics.backend.lines.some((l) => l.text.includes("zebra"))));

    // ---- hostile metadata is shown as text ----------------------------------------------------
    control({ set: { title: '<img src=x onerror="window.pwned=1">', url: "" } });
    await waitFor(page, () => document.getElementById("t-title").textContent.startsWith("<img"));
    const pwned = await page.evaluate(() => Boolean(window.pwned) || document.querySelectorAll("img[src='x']").length > 0);
    check("song titles are never inserted as HTML", !pwned);

    // The reset above was saved after the song had already changed: it must still count.
    control({ set: { title: "Made Up Song", url: `file://${outDir}/music/song.mp3`, position_ms: 3000 } });
    await waitFor(page, () => document.getElementById("t-title").textContent === "Made Up Song");
    await sleep(800);
    const back = await page.evaluate(() => window.lovelylyrics.backend.trackOffsetMs);
    check("a timing change saved just as the song changed is kept", back === 0, `offset ${back}`);

    const cspErrors = consoleErrors.filter((e) => /Content Security Policy|Refused to/.test(e));
    check("no CSP violations", cspErrors.length === 0, cspErrors.slice(0, 2).join(" | "));
    const otherErrors = consoleErrors.filter((e) => !/Content Security Policy|Refused to|favicon|ERR_|404/.test(e));
    check("no script errors", otherErrors.length === 0, otherErrors.slice(0, 3).join(" | "));

    // ---- other themes -------------------------------------------------------------------------
    for (const t of themes.slice(1)) {
        control({ set: { title: "Made Up Song", url: `file://${outDir}/music/song.mp3`, position_ms: 4000 } });
        await page.evaluate((id) => window.lovelylyrics.settings.set("theme", id), t);
        const ok = await waitFor(page, (id) => window.lovelylyrics.theme?.constructor.id === id, 6000, t);
        await waitFor(page, () => window.lovelylyrics.backend.lines.length > 3);
        await sleep(2500);
        check(`theme ${t} loads`, ok);
        await page.screenshot({ path: `${outDir}/${t}.png` });
        if (t === "sheet") {
            const s1 = await page.evaluate(() => {
                const b = window.lovelylyrics.backend;
                const row = document.querySelector(".wl-row .wl-active")?.closest(".wl-row");
                return { idx: row ? Number(row.dataset.index) : -9, want: b.activeLineIndex,
                    lit: [...(row?.querySelectorAll(".wl-ch") || [])].filter((c) => c.style.color === "rgb(255, 255, 255)").length };
            });
            check("sheet: the sung line is the active one", s1.idx === s1.want, `${s1.idx} vs ${s1.want}`);
            check("sheet: letters of the sung line light up", s1.lit > 0, `${s1.lit} lit letters`);
            const offBefore = await page.evaluate(() => window.lovelylyrics.backend.trackOffsetMs);
            await page.mouse.move(900, 400);
            await page.mouse.wheel({ deltaY: 300 });
            await sleep(300);
            const offAfter = await page.evaluate(() => window.lovelylyrics.backend.trackOffsetMs);
            check("sheet: the wheel scrolls instead of changing the timing", offBefore === offAfter);
            check("sheet: scrolling shows 'Back to the song'", await page.$eval(".sheet-resume", (e) => !e.hidden));
            const target = await page.evaluate(() => {
                const rows = [...document.querySelectorAll(".wl-row")];
                const b = window.lovelylyrics.backend;
                const r = rows[Math.min(rows.length - 1, b.activeLineIndex + 6)];
                r.click();
                return Number(r.dataset.index);
            });
            await sleep(700);
            const now = await page.evaluate(() => window.lovelylyrics.backend.activeLineIndex);
            check("sheet: clicking a line seeks there", Math.abs(now - target) <= 1, `clicked ${target}, now ${now}`);
        }
        if (t === "classic") {
            control({ set: { art: `file://${outDir}/music/cover.png` } });
            await waitFor(page, () => document.querySelector(".sheet-cover")?.complete && document.querySelector(".sheet-cover").naturalWidth > 0);
            await sleep(800);
            await page.screenshot({ path: `${outDir}/classic.png` });
            const c = await page.evaluate(() => {
                const b = window.lovelylyrics.backend;
                const row = document.querySelector(".wl-row .wl-active")?.closest(".wl-row");
                const orb = document.querySelector(".classic-orb canvas");
                return {
                    idx: row ? Number(row.dataset.index) : -9, want: b.activeLineIndex,
                    shellHidden: getComputedStyle(document.querySelector(".transport")).display === "none",
                    pill: document.querySelector(".classic-pill")?.textContent,
                    orbDrawn: orb ? orb.getContext("2d").getImageData(orb.width / 2, orb.height / 2, 1, 1).data[3] > 0 : false,
                    angle: document.querySelector(".classic-orb").style.transform,
                };
            });
            check("classic: the sung line is the active one", c.idx === c.want, `${c.idx} vs ${c.want}`);
            check("classic: the shell's controls give way to the theme's own", c.shellHidden);
            check("classic: the status pill says word sync", /WORD/.test(c.pill || ""), c.pill);
            check("classic: the cover glow is drawn", c.orbDrawn);
            await sleep(500);
            const angle2 = await page.$eval(".classic-orb", (e) => e.style.transform);
            check("classic: the glow turns while the song plays", angle2 !== c.angle, `${c.angle} -> ${angle2}`);
            await page.click(".classic-play");
            await waitFor(page, () => !window.lovelylyrics.backend.isPlaying);
            await sleep(400);
            const a1 = await page.$eval(".classic-orb", (e) => e.style.transform);
            await sleep(600);
            const a2 = await page.$eval(".classic-orb", (e) => e.style.transform);
            check("classic: its play button pauses, and the glow stops", a1 === a2 && !(await page.evaluate(() => window.lovelylyrics.backend.isPlaying)), `${a1} vs ${a2}`);
            await page.click(".classic-play");
            await waitFor(page, () => window.lovelylyrics.backend.isPlaying);
            const box = await page.$eval(".classic-seek", (e) => { const r = e.getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height }; });
            await page.mouse.click(box.x + box.w * 0.5, box.y + box.h / 2);
            const ok2 = await waitFor(page, () => Math.abs(window.lovelylyrics.backend.audioPosNs / 1e9 - 100) < 3, 4000);
            check("classic: clicking the seek bar seeks", ok2, `${(await page.evaluate(() => window.lovelylyrics.backend.audioPosNs / 1e9)).toFixed(1)} s`);
            await page.setViewport({ width: 600, height: 800 });
            await sleep(300);
            check("classic: narrow screens get the shell's controls back", await page.$eval(".transport", (e) => getComputedStyle(e).display !== "none"));
            await page.screenshot({ path: `${outDir}/classic-narrow.png` });
            await page.setViewport({ width: 1280, height: 800 });
        }
        if (t === "word" && (await page.evaluate(() => window.lovelylyrics.theme.constructor.id)) !== "word") {
            console.log("word did not load:", consoleErrors.join(" | "));
        }
        if (t === "word") {
            const w = await page.evaluate(() => {
                const th = window.lovelylyrics.theme;
                if (!th.doc) return { id: th.constructor.id, err: "no doc" };
                const step = th.step;
                if (!step) return { id: th.constructor.id, err: "no step", steps: th.doc.steps.length, idx: th.stepIndex };
                return { gl: Boolean(th.gl), vw: th.vw, vh: th.vh, text: step.text, row: step.row, rows: th.doc.rows.length,
                    shown: th.doc.rows[step.row]?.words?.map((x) => x.text).join(" ") };
            });
            if (w.err) results.push("info word state: " + JSON.stringify(w));
            check("word: draws through WebGL2 (the CRT)", w.gl);
            check("word: the simulated screen is a few hundred pixels high", w.vh >= 320 && w.vh < 700, `${w.vw}x${w.vh}`);
            check("word: types the current line", w.rows > 3 && w.text !== "", `row ${w.row}: "${w.text}" of "${w.shown}"`);
            // The middle of the screen is not black: the page shows through the tube.
            // The middle of the screen is not black: the page shows through the tube. Read right after
            // drawing a frame, before the browser presents (and clears) the WebGL picture.
            const lit = await page.evaluate(() => {
                const th = window.lovelylyrics.theme;
                const gl = th.gl;
                th.drawnKey = "";
                th.frame(performance.now());
                const d = new Uint8Array(64 * 64 * 4);
                gl.readPixels(gl.drawingBufferWidth / 2 - 32, gl.drawingBufferHeight / 2 - 32, 64, 64, gl.RGBA, gl.UNSIGNED_BYTE, d);
                let sum = 0;
                for (let i = 0; i < d.length; i += 4) sum += d[i] + d[i + 1] + d[i + 2];
                return sum / (64 * 64 * 3);
            });
            check("word: the tube shows the picture", lit > 60, `mean ${lit.toFixed(0)}`);
            const s1 = await page.evaluate(() => window.lovelylyrics.theme.stepIndex);
            await sleep(1200);
            const s2 = await page.evaluate(() => window.lovelylyrics.theme.stepIndex);
            check("word: keeps typing with the song", s2 > s1, `${s1} -> ${s2}`);
            await page.keyboard.press("Space");
            await waitFor(page, () => !window.lovelylyrics.backend.isPlaying);
            await sleep(2200); // the switch-on animation ends
            const pausedFrames = await page.evaluate(() => new Promise((res) => {
                const th = window.lovelylyrics.theme;
                let n = 0;
                const orig = th.frame.bind(th);
                th.frame = (t) => { n += 1; return orig(t); };
                setTimeout(() => { th.frame = orig; res(n); }, 1000);
            }));
            check("word: nothing is drawn while paused", pausedFrames <= 2, `${pausedFrames} frames in 1 s`);
            await page.keyboard.press("Space");
            await waitFor(page, () => window.lovelylyrics.backend.isPlaying);
            // The toolbar's play button, found through the tube's bulge (toDesk mirrors crt.frag).
            const playAt = await page.evaluate(() => {
                const th = window.lovelylyrics.theme;
                for (let y = 0; y < 300; y += 2) for (let x = 0; x < 1280; x += 2) {
                    if (th.targetAt(th.toDesk(x, y)) === "play") return { x: x + 3, y: y + 3 };
                }
                return null;
            });
            if (playAt) {
                await page.mouse.click(playAt.x, playAt.y);
                await waitFor(page, () => !window.lovelylyrics.backend.isPlaying, 3000);
            }
            check("word: the toolbar's play button pauses", playAt && !(await page.evaluate(() => window.lovelylyrics.backend.isPlaying)), JSON.stringify(playAt));
            await page.keyboard.press("Space");
            await waitFor(page, () => window.lovelylyrics.backend.isPlaying);
            await page.evaluate(() => window.lovelylyrics.settings.set("wordLowRes", true));
            await sleep(800);
            const low = await page.evaluate(() => { const c = document.querySelector(".theme-word canvas"); return [c.width, c.clientWidth]; });
            check("word: the lower-resolution setting draws fewer pixels", low[0] <= low[1] / 2 + 1, `${low[0]} px for ${low[1]} css px`);
            await page.screenshot({ path: `${outDir}/word-lowres.png` });
            await page.evaluate(() => window.lovelylyrics.settings.set("wordLowRes", false));
        }
        const fps = await page.evaluate(() => window.lovelylyrics.fps);
        results.push(`info theme ${t}: ~${fps.toFixed(0)} fps in headless software rendering (not meaningful for real screens)`);
    }
    const lateErrors = consoleErrors.filter((e) => !/favicon|ERR_|404/.test(e));
    check("no errors after switching themes", lateErrors.length === 0, lateErrors.slice(0, 3).join(" | "));
} finally {
    await browser.close();
}

console.log(results.join("\n"));
console.log(failed ? `\n${failed} check(s) failed` : "\nall browser checks passed");
process.exit(failed ? 1 : 0);
