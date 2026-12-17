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
        if (t === "tunnel" && (await page.evaluate(() => window.lovelylyrics.theme.constructor.id)) !== "tunnel") {
            check("tunnel: loads", false, consoleErrors.slice(-4).join(" | "));
        } else if (t === "tunnel") {
            const state = () => page.evaluate(() => {
                const th = window.lovelylyrics.theme;
                const v = th.video;
                const b = window.lovelylyrics.backend;
                const car = th.videoNs / 1e9 * (th.track?.speed || 0);
                const up = (th.road?.up || []).filter((s) => s.gone === null).sort((x, y) => x.at - y.at);
                return {
                    gl: Boolean(th.gl), track: Boolean(th.track), ready: v.readyState, time: v.currentTime,
                    frame: th.lastFrame, loops: th.loops, pos: b.displayPosNs / 1e6, car, inView: th.inView,
                    signs: up.map((s) => ({ ahead: Math.round((s.at - car) * 10) / 10, at: s.at, line: s.group?.line, words: s.group ? s.group.words.map((w) => w.text).join(" ") : s.text,
                        // When it should be at its `lead` (a sign: leaving the picture) in song time, and when it will, at this speed.
                        due: s.group ? s.group.endNs / 1e6 : 0, leaves: (th.road.drawn?.songNs || 0) / 1e6 + (s.at - car - (s.lead ?? 9.3)) / th.track.speed * 1000 })),
                    groups: th.groups.length,
                };
            });
            const ready = await waitFor(page, () => {
                const th = window.lovelylyrics.theme;
                return th.video.readyState >= 2 && th.lastFrame >= 0 && th.road?.up.some((s) => s.group);
            }, 12000);
            // Remember what each video frame was drawn with: in software rendering the song's clock is
            // well past the last frame by the time anyone asks.
            await page.evaluate(() => {
                const road = window.lovelylyrics.theme.road, step = road.step;
                road.step = function (videoNs, songNs, playing) { this.drawn = { videoNs, songNs }; return step.call(this, videoNs, songNs, playing); };
            });
            await waitFor(page, () => window.lovelylyrics.theme.road.drawn, 5000);
            await sleep(700);
            const s1 = await state();
            check("tunnel: draws through WebGL2", s1.gl && s1.track, JSON.stringify({ gl: s1.gl, track: s1.track }));
            check("tunnel: the drive plays", ready && s1.ready >= 2, `readyState ${s1.ready}, frame ${s1.frame}`);
            const lyric = s1.signs.filter((s) => s.line !== undefined);
            check("tunnel: signs carry the song's words", lyric.length > 2 && s1.inView > 0, JSON.stringify(s1.signs.slice(0, 3)));
            check("tunnel: the signs' words come in the song's order", lyric.every((s, i) => i === 0 || s.due >= lyric[i - 1].due), JSON.stringify(lyric.map((s) => s.due)));
            check("tunnel: signs keep their distance", s1.signs.every((s, i) => i === 0 || s.at - s1.signs[i - 1].at > 8.5), JSON.stringify(s1.signs.map((s) => s.ahead)));
            // (The video hiccups in software rendering; the signs need a moment to make up for it.)
            let late;
            for (let i = 0; i < 10; i++) {
                late = (await state()).signs.filter((s) => s.line !== undefined).map((s) => Math.round(s.leaves - s.due)).sort((a, b) => a - b);
                if (Math.abs(late[Math.floor(late.length / 2)]) < 60) break;
                await sleep(500);
            }
            check("tunnel: a sign leaves as its words end", Math.abs(late[Math.floor(late.length / 2)]) < 60, `${late.join(", ")} ms`);
            Object.assign(s1, await state());
            await sleep(1500);
            const s2 = await state();
            check("tunnel: the video moves on", s2.frame !== s1.frame || s2.loops !== s1.loops, `${s1.frame} -> ${s2.frame}`);
            const moved = s1.signs.map((s) => s2.signs.find((x) => x.due === s.due && x.words === s.words && Math.abs(x.at - s.at) < 5)).map((x, i) => (x ? Math.abs(x.at - s1.signs[i].at) : 0));
            check("tunnel: signs stay where they were put up", s2.signs.length > 0 && Math.max(...moved) < 1.5, `moved ${moved.map((m) => m.toFixed(2)).join(", ")} m`);
            // The canvas is cleared after each frame: measure a screenshot instead.
            const shot = await page.screenshot({ encoding: "base64" });
            const lit = await page.evaluate(async (b64) => {
                const img = new Image();
                img.src = "data:image/png;base64," + b64;
                await img.decode();
                const k = document.createElement("canvas");
                k.width = 64; k.height = 36;
                const g = k.getContext("2d");
                g.drawImage(img, 0, 0, 64, 36);
                const d = g.getImageData(0, 0, 64, 36).data;
                let sum = 0;
                for (let i = 0; i < d.length; i += 4) sum += d[i] + d[i + 1] + d[i + 2];
                return sum / (d.length / 4) / 3;
            }, shot);
            check("tunnel: the picture is drawn", lit > 8, `mean ${lit.toFixed(1)}`);
            // The phone on the dashboard: its play button is where the picture shows it, and works.
            // (It shakes with the car: the drive stands still for each tap, as a slow browser would miss.)
            const tap = async (id, along) => {
                await page.evaluate(() => window.lovelylyrics.theme.video.pause());
                await sleep(150);
                const at = await onPhone(id, along);
                if (at) await page.mouse.click(at[0], at[1]);
                await page.evaluate(() => window.lovelylyrics.theme.video.play());
                return at;
            };
            const onPhone = (id, along = 0) => page.evaluate(([id, along]) => {
                const th = window.lovelylyrics.theme;
                const r = th.canvas.getBoundingClientRect();
                const scan = (x0, y0, x1, y1, step) => {
                    const out = [];
                    for (let y = y0; y < y1; y += step) for (let x = x0; x < x1; x += step) {
                        const p = th.phoneAt({ clientX: x, clientY: y });
                        if (p?.id === id) out.push([x, y, p.along]);
                    }
                    return out;
                };
                const rough = scan(r.left, r.top, r.right, r.bottom, 8);
                if (!rough.length) return null;
                const xs = rough.map((p) => p[0]), ys = rough.map((p) => p[1]);
                const at = scan(Math.min(...xs) - 8, Math.min(...ys) - 8, Math.max(...xs) + 8, Math.max(...ys) + 8, 2);
                if (id === "seek") return at.reduce((a, p) => Math.abs(p[2] - along) < Math.abs(a[2] - along) ? p : a);
                const mean = (k) => at.reduce((s, p) => s + p[k], 0) / at.length;
                return [mean(0), mean(1)];
            }, [id, along]);
            const spot = await onPhone("play");
            check("tunnel: the phone has a play button", Boolean(spot), JSON.stringify(spot));
            const row = await page.evaluate(() => {
                const th = window.lovelylyrics.theme;
                const at = (id) => th.phoneHits.find((h) => h.id === id);
                // The rows and columns of the screen with white writing left of the buttons, above the bar.
                const left = at("previous").x, d = th.phonePen.getImageData(0, 0, left, 300).data;
                let top = 999, bottom = 0, right = 0;
                for (let i = 0; i < d.length; i += 4) if (d[i] > 90) {
                    const y = Math.floor(i / 4 / left), x = i / 4 % left;
                    top = Math.min(top, y); bottom = Math.max(bottom, y); right = Math.max(right, x);
                }
                const p = at("play");
                return { words: (top + bottom) / 2, buttons: p.y + p.h / 2, right, left, bar: at("seek").y, below: bottom };
            });
            check("tunnel: the phone's buttons are beside the title", Math.abs(row.words - row.buttons) < 12 && row.right < row.left && row.below < row.bar, JSON.stringify(row));
            if (spot) {
                const was = await page.evaluate(() => window.lovelylyrics.backend.isPlaying);
                await tap("play");
                const toggled = await waitFor(page, (w) => window.lovelylyrics.backend.isPlaying !== w, 5000, was);
                check("tunnel: tapping it plays or pauses", toggled, `was ${was}`);
                if (toggled) {
                    await tap("play");
                    await waitFor(page, (w) => window.lovelylyrics.backend.isPlaying === w, 5000, was);
                }
                // While the song is paused the drive goes on, and no new signs come.
                await page.mouse.move(5, 5);
                control({ set: { status: "Paused" } });
                await waitFor(page, () => !window.lovelylyrics.backend.clockRunning, 5000);
                const p1 = await state();
                await sleep(1200);
                const p2 = await state();
                check("tunnel: paused, the drive goes on without new signs", p2.car > p1.car && p2.signs.length <= p1.signs.length
                    && p2.signs.every((s) => p1.signs.some((x) => x.at === s.at)), `${p1.signs.length} -> ${p2.signs.length} signs, ${(p2.car - p1.car).toFixed(0)} m`);
                control({ set: { status: "Playing" } });
                await waitFor(page, () => window.lovelylyrics.backend.clockRunning, 5000);
                const back = await waitFor(page, (n) => window.lovelylyrics.theme.road.up.filter((s) => s.gone === null && s.born > 0).length > n, 5000, 2);
                check("tunnel: resumed, new signs come up", back, JSON.stringify((await state()).signs.slice(0, 3)));
                // Halfway along the seek bar is halfway through the song.
                const half = await tap("seek", 0.5);
                const sought = Boolean(half) && await waitFor(page, () => {
                    const b = window.lovelylyrics.backend;
                    return Math.abs(b.audioPosNs / b.lengthNs - 0.5) < 0.03;
                }, 5000);
                const went = await page.evaluate(() => window.lovelylyrics.backend.audioPosNs / window.lovelylyrics.backend.lengthNs);
                check("tunnel: tapping the phone's seek bar seeks", sought, `${JSON.stringify(half)} went to ${went.toFixed(3)}`);
                // The bar can be held and dragged, also when the pointer slips off it on the way.
                const from = await onPhone("seek", 0.5), to = await onPhone("seek", 0.25);
                await page.mouse.move(from[0], from[1]);
                await page.mouse.down();
                await page.mouse.move((from[0] + to[0]) / 2, from[1] - 60, { steps: 4 });
                await page.mouse.move(to[0], to[1], { steps: 4 });
                await page.mouse.up();
                const dragged = await waitFor(page, () => {
                    const b = window.lovelylyrics.backend;
                    return Math.abs(b.audioPosNs / b.lengthNs - 0.25) < 0.04;
                }, 5000);
                const end = await page.evaluate(() => window.lovelylyrics.backend.audioPosNs / window.lovelylyrics.backend.lengthNs);
                check("tunnel: the phone's seek bar can be dragged", dragged, `went to ${end.toFixed(3)}`);
                await page.mouse.move(5, 5);
            }
            // A new song changes the words, not the drive.
            const before = await page.evaluate(() => window.lovelylyrics.theme.video.currentSrc);
            control({ set: { title: "Second Song", url: `file://${outDir}/music/second.mp3`, position_ms: 4000 } });
            const swapped = await waitFor(page, () => {
                const th = window.lovelylyrics.theme;
                return th.road.up.some((s) => s.gone === null && s.group?.words.some((w) => w.text.includes("zebra")));
            }, 10000);
            const old = () => window.lovelylyrics.theme.road.up.every((s) => s.gone !== null || !s.group || s.group.words.length > 0 && window.lovelylyrics.theme.groups.includes(s.group));
            check("tunnel: none of the old song's signs stay", await page.evaluate(old), "");
            const after = await page.evaluate(() => window.lovelylyrics.theme.video.currentSrc);
            check("tunnel: a new song's words reach the signs", swapped, JSON.stringify((await state()).signs.slice(0, 2)));
            check("tunnel: the video is not reloaded for a new song", before === after && before.endsWith("tunnel.mp4"), after);
            await sleep(900);
            await page.screenshot({ path: `${outDir}/tunnel.png` });
            // The browser takes the graphics context away (the driver was reset) and gives it back.
            const again = await page.evaluate(async () => {
                const th = window.lovelylyrics.theme, x = th.gl.getExtension("WEBGL_lose_context");
                const wait = (ms) => new Promise((r) => setTimeout(r, ms));
                x.loseContext();
                await wait(300);
                x.restoreContext();
                await wait(1500);
                return { gl: Boolean(th.gl) && !th.gl.isContextLost(), matte: th.hasMatte, inView: th.inView, error: th.gl?.getError() };
            });
            check("tunnel: comes back after a lost graphics context", again.gl && again.matte && again.inView > 0 && again.error === 0, JSON.stringify(again));
            // The browser drops the video (its graphics process restarted): it goes on where it was.
            const resumed = await page.evaluate(async () => {
                const th = window.lovelylyrics.theme, v = th.video, was = th.lastMedia;
                v.src = "media/tunnel/missing.mp4";
                await new Promise((r) => v.addEventListener("error", r, { once: true }));
                for (let i = 0; i < 50 && !(v.readyState >= 2 && th.lastMedia > was); i++) await new Promise((r) => setTimeout(r, 100));
                return { was, now: th.lastMedia, ready: v.readyState, note: th.note.hidden };
            });
            check("tunnel: comes back after the video was dropped", resumed.ready >= 2 && resumed.note && resumed.now > resumed.was && resumed.now < resumed.was + 6, JSON.stringify(resumed));
            // The end of the loop: the second video takes over, already at the start.
            const lap = await page.evaluate(async () => {
                const th = window.lovelylyrics.theme, first = th.video, loops = th.loops;
                first.currentTime = first.duration - 3;
                for (let i = 0; i < 80 && !(th.loops > loops && th.lastMedia > 0.2 && th.lastMedia < 10); i++) await new Promise((r) => setTimeout(r, 100));
                return { other: th.video !== first, loops: th.loops - loops, at: th.lastMedia, playing: !th.video.paused, spare: th.spare.paused };
            });
            check("tunnel: the loop goes round without a jump back", lap.other && lap.loops === 1 && lap.at < 10 && lap.playing && lap.spare, JSON.stringify(lap));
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
