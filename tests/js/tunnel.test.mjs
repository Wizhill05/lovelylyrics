// The Tunnel theme: when the song's words come up on signs, that the signs stay put on the road,
// what the tunnel's walls hide, and where the phone's screen is. All lyrics here are made up.
// Run: node tests/js/tunnel.test.mjs
import assert from "node:assert/strict";
import { SignRoad, cabinAt, layLyrics, leadAt, lensAt, quadToUnit, roadAt, shownAhead, sightRoom, songGroups, songSigns, stationsTo, unitToQuad } from "../../web/js/themes/tunnel.js";

const MS = 1e6, SEC = 1e9, SPEED = 33.75;
const line = (index, t0, words, gap) => ({
    index,
    endNs: (t0 + words.length * gap + 400) * MS,
    tokens: words.map((text, k) => ({ text, startNs: (t0 + k * gap) * MS, endNs: (t0 + (k + 1) * gap) * MS })),
});
const text = (g) => g.words.map((w) => w.text + (w.bg ? "*" : "")).join(" ");
const rows = (gs) => gs.map((g) => [g.startNs / MS, Math.round(g.endNs / MS), text(g)]);
const gaps = (signs) => signs.slice(1).map((s, i) => (s.t - signs[i].t) / SEC * SPEED);
const near = (a, b, eps, what) => assert.ok(Math.abs(a - b) <= eps, `${what || ""}: ${a} is not ${b}`);

// ---- groups: at least 500 ms, never across lines, over when the next one starts or a pause comes

const groups = songGroups([line(0, 1000, ["Hello,", "(oh)", "my", "dear."], 200), line(1, 3000, ["Slow", "words"], 900)]);
assert.deepEqual(rows(groups), [[1000, 1600, "Hello oh* my"], [1600, 2200, "dear"], [3000, 3900, "Slow"], [3900, 5200, "words"]]);
assert.ok(groups.every((g, i) => i === 0 || g.startNs >= groups[i - 1].startNs));
assert.deepEqual(songGroups([]), []);
assert.deepEqual(songGroups(null), []);

// A short silence is no pause: the sign stays until the next words.
assert.deepEqual(rows(songGroups([line(0, 0, ["one", "two"], 600), line(1, 1900, ["three"], 600)]))[1], [600, 1900, "two"]);
// A pause inside a line ends the sign too.
{
    const l = line(0, 1000, ["wait", "for", "it"], 600);
    l.tokens[2].startNs = 6000 * MS;
    l.tokens[2].endNs = 6500 * MS;
    assert.deepEqual(rows(songGroups([l])), [[1000, 1600, "wait"], [1600, 2600, "for"], [6000, 6900, "it"]]);
}
// Syllables make words; scripts without spaces are cut into characters without gaps.
{
    const l = line(0, 1000, ["be", "fore", "dawn"], 300);
    l.tokens[0].hasSpaceAfter = false;
    l.tokens[1].hasSpaceAfter = true;
    assert.equal(songGroups([l]).map(text).join(" / "), "before / dawn");
    const wide = songGroups([line(1, 0, ["夜空の星"], 2000)]);
    assert.deepEqual(wide.map((g) => g.words.map((w) => w.text).join("")), ["夜", "空", "の", "星"]);
}
// Notes and stray marks make no sign; brackets over several words are background vocals.
assert.deepEqual(songGroups([line(0, 0, ["♪"], 900)]), []);
assert.equal(text(songGroups([line(0, 0, ["go", "(la", "la", "la)", "on"], 100)])[0]), "go la* la* la* on");

// Missing, equal or backward word times: every word shows once, in order, at a sane time.
{
    const l = { index: 0, timeNs: 5000 * MS, tokens: [
        { text: "all" }, { text: "at", startNs: NaN, endNs: NaN }, { text: "once", startNs: 0, endNs: 0 }, { text: "now", startNs: 5600 * MS, endNs: 5900 * MS }] };
    const gs = songGroups([l]);
    assert.equal(gs.map(text).join(" "), "all at once now");
    assert.ok(gs.every((g) => g.startNs >= 5000 * MS && g.endNs > g.startNs && Number.isFinite(g.endNs)));
}
// A last word without an end of its own gets 3.5 s from backend.js; nobody holds it that long.
{
    const l = line(0, 1000, ["so", "long"], 600);
    l.tokens[1].endNs = l.tokens[1].startNs + 3500 * MS;
    const g = songGroups([l, line(1, 20000, ["again"], 600)])[1];
    assert.ok(g.endNs - g.startNs < 1500 * MS);
}

// ---- the rows on the ceiling: every word once, inside, none over another, and no two pieces alike

{
    const W = 1280, H = 483, em = (t) => t.length * 0.78;
    const say = (n, k) => Array.from({ length: n }, (_, i) => ({ text: "ABCDEFGHIJKLMNOP".slice(0, 1 + (i * 5 + k) % 10), bg: (i + k) % 7 === 0, glue: false, start: i / n }));
    const starts = [], counts = new Set();
    for (let k = 0; k < 400; k++) {
        const words = say(1 + k % 9, k);
        const out = layLyrics(words, k, W, H, em);
        assert.deepEqual(out, layLyrics(words, k, W, H, em));
        assert.deepEqual(out.map((w) => [w.text, w.start]), words.map((w) => [w.text, w.start]));
        for (const w of out) assert.ok(w.x >= 0 && w.x + w.width <= W && w.y - 0.7 * w.px >= 0 && w.y <= H && w.px > 20, JSON.stringify([k, w]));
        out.forEach((a, i) => out.slice(i + 1).forEach((b) => assert.ok(
            a.x + a.width <= b.x + 0.01 || b.x + b.width <= a.x + 0.01 || a.y < b.y - 0.7 * b.px, `piece ${k}: words overlap`)));
        starts.push(out[0].x / W);
        counts.add(new Set(out.map((w) => w.y)).size);
    }
    assert.deepEqual([...counts].sort(), [1, 2, 3]);
    assert.ok(starts.some((x) => x === 0.5) && starts.some((x) => x < 0.1) && new Set(starts.map((x) => x.toFixed(2))).size > 25);
    assert.deepEqual(layLyrics([], 0, W, H, em), []);
}

// ---- signs

// One per group, in order, leaving as the group ends: quick words close, slow ones far apart.
{
    const gs = songGroups([line(0, 10000, ["a1", "a2", "a3", "a4", "a5", "a6"], 250), line(1, 11500, ["b1", "b2", "b3"], 1000)]);
    const signs = songSigns(gs);
    assert.deepEqual(signs.map((s) => s.t), gs.map((g) => g.endNs));
    assert.ok(Math.max(...gaps(signs).slice(0, 2)) < 18 && Math.min(...gaps(signs).slice(2)) > 33, gaps(signs).join());
}
// A word held long shows once, and stays until it is let go: its place is far off as it is sung, so
// it hangs ahead, drifting nearer, and comes on when it is over.
{
    const l = line(0, 10000, ["hold", "on"], 600);
    l.tokens[1].endNs = (10600 + 3600) * MS;
    const gs = songGroups([l, line(1, 14200, ["next"], 600)]);
    const held = songSigns(gs).filter((s) => s.group === gs[1]);
    assert.deepEqual(held.map((s) => [s.from / MS, s.t / MS]), [[10600, 14200]]);
    const lead = 25, ahead = (secs) => shownAhead(lead + secs * 45);       // at 162 km/h, `secs` before it is due
    assert.ok(ahead(3.6) < 58 && ahead(3.6) > 50, "far off: it hangs ahead");
    assert.ok(ahead(3.6) - ahead(2.6) < 4, "drifting nearer, slowly");
    near(ahead(0), lead, 0.06 * lead, "and about in its place when it is due");
    near(shownAhead(12), 12, 0.2, "where it leaves the picture, all but exactly");
    for (let d = 0; d < 300; d += 1) assert.ok(shownAhead(d + 1) > shownAhead(d), "never the wrong way");
}
// Words too quick for a sign each, but the last one held: "a", "beat", not "a beat" twice.
{
    const l = line(0, 10000, ["a", "beat"], 440);
    l.tokens[1].endNs = 11730 * MS;
    const signs = songSigns(songGroups([l, line(1, 11730, ["next"], 600)]));
    assert.deepEqual(signs.map((s) => [text(s.group), s.t / MS]), [["a", 10440], ["beat", 11730], ["next", 12730]]);
    // No room for a sign of its own: they stay together.
    l.tokens[1].startNs = l.tokens[0].endNs = 10150 * MS;
    assert.deepEqual(songGroups([l]).map(text), ["a beat"]);
}
// ... once, even if it is never let go: for nine seconds at the most.
{
    const l = line(0, 10000, ["aaah"], 600);
    l.tokens[0].endNs = 40000 * MS;
    const signs = songSigns(songGroups([l]));
    assert.deepEqual(signs.map((s) => s.t / MS), [19000]);
}
// Repeated lyrics get their own sign each time.
assert.equal(songSigns(songGroups([0, 1, 2].map((i) => line(i, 5000 + i * 600, ["again"], 600)))).length, 3);
// No signs in an instrumental break.
{
    const signs = songSigns(songGroups([line(0, 5000, ["verse"], 600), line(1, 25000, ["chorus"], 600)]));
    assert.ok(gaps(signs)[0] > 19 * SPEED);
}
// Nothing but lyrics: no title and no artist before the first words.
{
    const signs = songSigns(songGroups([line(0, 8000, ["first"], 600)]));
    assert.deepEqual(signs.map((s) => text(s.group)), ["first"]);
    assert.deepEqual(songSigns([]), []);
}
// Very fast passages and lines sung over each other: never closer than 9 m, no word lost or doubled,
// no sign with words of two lines.
{
    let seed = 7;
    const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    for (let round = 0; round < 40; round++) {
        const lines = [];
        let t = 3000;
        for (let i = 0; i < 30; i++) {
            const n = 1 + Math.floor(rnd() * 9);
            const gap = [60, 110, 240, 500, 1400][Math.floor(rnd() * 5)];
            lines.push(line(i, t, Array.from({ length: n }, (_, k) => `w${i}x${k}`), gap));
            t += Math.max(150, n * gap * (rnd() < 0.3 ? 0.5 : 1) + (rnd() < 0.1 ? 8000 : 0));
        }
        const gs = songGroups(lines);
        assert.deepEqual(gs.flatMap((g) => g.words.map((w) => w.text)).sort(), lines.flatMap((l) => l.tokens.map((k) => k.text)).sort());
        for (const g of gs) assert.ok(g.words.every((w) => w.text.startsWith(`w${g.line}x`)));
        const signs = songSigns(gs);
        assert.ok(Math.min(...gaps(signs)) >= 9 - 1e-6, `round ${round}: ${Math.min(...gaps(signs))}`);
        // Signs pushed back to keep their distance are never far behind their words.
        for (const s of signs) if (s.group) assert.ok(s.t - s.group.endNs < 1200 * MS, `round ${round}: ${(s.t - s.group.endNs) / MS} ms late`);
        for (const g of gs) assert.equal(signs.filter((s) => s.group === g).length, 1);
    }
}

// ---- the signs on the road

const lead = 9;
const drive = (road, from, to, song, playing = true, each = () => {}) => {
    for (let f = Math.round(from * 30); f < Math.round(to * 30); f++) {
        const v = f / 30 * SEC;
        road.step(v, song(v), playing);
        each(v, road.up.filter((s) => s.gone === null));
    }
};
const words60 = songGroups(Array.from({ length: 60 }, (_, i) => line(i, 4000 + i * 2400, ["some", "words", "for", "you"], 600)));
const newRoad = (v = 0) => {
    const road = new SignRoad(SPEED, () => lead);
    road.show(songSigns(words60), "", v);
    return road;
};
{
    // Put up once, a sign does not move; it is `lead` metres ahead when its group ends.
    const road = newRoad();
    const at = new Map(), left = new Map();
    drive(road, 0, 20, (v) => v + 2 * SEC, true, (v, up) => {
        for (const s of up) {
            if (at.has(s)) near(s.at, at.get(s), 1e-6, "stays put");
            at.set(s, s.at);
            if (s.at - v / SEC * SPEED > lead) left.set(s, v + 2 * SEC);
        }
        for (const s of up) assert.ok(s.at - v / SEC * SPEED < 240);
    });
    for (const [s, t] of left) if (s.group && t < 21.5 * SEC) near(t, s.group.endNs, 40 * MS, "leaves with its words");
    assert.ok(left.size > 25);
}
{
    // A slow song: a word held 6 s is up before it is sung and stays until it is let go, at 162 km/h.
    const l = line(0, 10000, ["stay"], 600);
    l.tokens[0].endNs = 16000 * MS;
    const road = new SignRoad(45, () => lead);
    road.show(songSigns(songGroups([l, line(1, 16000, ["go"], 600)])), "", 0);
    const seen = [];
    drive(road, 5, 16.5, (v) => v, true, (v, up) => { if (up.some((s) => text(s.group) === "stay")) seen.push(v / SEC); });
    assert.ok(seen[0] < 10 && seen.at(-1) > 15.9, `up from ${seen[0]} s to ${seen.at(-1)} s`);
}
{
    // The clocks drift (the video hiccups by 200 ms): signs slide very slowly, never jump, the near
    // ones slowest, and a moment later they leave with their words again.
    const road = newRoad();
    const at = new Map(), left = new Map();
    let most = 0;
    const song = (v) => v + (v > 8 * SEC ? 2.2 : 2) * SEC + (Math.round(v * 30 / SEC) % 2 ? 12 : -12) * MS;
    drive(road, 0, 40, song, true, (v, up) => {
        const car = v / SEC * SPEED;
        for (const s of up) {
            if (at.has(s) && v > 0.3 * SEC) most = Math.max(most, Math.abs(s.at - at.get(s)) * 30 / Math.max(1, ((s.at - car) / 50) ** 2));
            at.set(s, s.at);
            if (s.at - car > lead) left.set(s, v);
        }
        assert.ok(road.up.every((s) => s.gone === null));
    });
    assert.ok(most > 0.1 && most <= 0.0215 * SPEED, `slid at ${most} m/s`);
    for (const [s, v] of left) if (s.group && v > 11 * SEC && v < 39 * SEC) near(v + 2.2 * SEC, s.group.endNs, 60 * MS, "on time again");
    near(road.anchor, 2.2 * SEC, 25 * MS, "caught up");
}
{
    // The video stutters as it starts: put right at once, before the new signs can be seen.
    const road = newRoad();
    drive(road, 0, 4, (v) => v + (v > 0.1 * SEC ? 5.3 : 5) * SEC, true, (v, up) => {
        if (v > 0.15 * SEC) for (const s of up) near(s.at - lead, (s.t - v - 5.3 * SEC) / SEC * SPEED + v / SEC * SPEED, 0.01, "in its place");
    });
}
{
    // Pause: those standing stay, none come; they pass by. Resume: the old ones fade, new ones come.
    const road = newRoad();
    drive(road, 0, 10, (v) => v);
    const standing = [...road.up];
    const places = standing.map((s) => s.at);
    assert.ok(standing.length > 8);
    drive(road, 10, 13, () => 10 * SEC, false, (v, up) => assert.ok(up.every((s) => standing.includes(s))));
    assert.deepEqual(standing.map((s) => s.at), places);
    assert.ok(road.up.length > 0 && road.up.length < standing.length);
    const rest = [...road.up];
    road.step(13 * SEC, 10 * SEC, true);
    assert.ok(rest.every((s) => s.gone === 13 * SEC));
    const fresh = road.up.filter((s) => s.gone === null);
    assert.ok(fresh.length > 8 && fresh.every((s) => s.born >= 13 * SEC && s.born < 13.3 * SEC));
    const car = 13 * SPEED;
    assert.ok(fresh.every((s) => road.alpha(s, car, 13 * SEC) === 0), "nothing pops up");
    assert.ok(rest.every((s) => road.alpha(s, car, 13 * SEC) > 0.99 || s.at - car > (s.group ? 64 : 170)), "nothing vanishes");
    // Softly: never more than a fifth of the way in one frame.
    let last = new Map();
    drive(road, 13 + 1 / 30, 15, (v) => v - 3 * SEC, true, (v) => {
        for (const s of road.up) {
            const a = road.alpha(s, v / SEC * SPEED, v);
            if (last.has(s)) assert.ok(Math.abs(a - last.get(s)) < 0.2);
            last.set(s, a);
        }
    });
    assert.ok(road.up.every((s) => !rest.includes(s)));
    // A blink of a pause changes nothing.
    const before = [...road.up];
    drive(road, 15, 15.2, () => 12 * SEC, false);
    road.step(15.2 * SEC, 12 * SEC, true);
    assert.ok(before.filter((s) => s.at - 15.2 * SPEED > 2).every((s) => road.up.includes(s) && s.gone === null));
}
{
    // A seek puts up the signs of the new place; a new song, its own.
    const road = newRoad();
    drive(road, 0, 10, (v) => v);
    drive(road, 10, 11, (v) => v + 60 * SEC);
    const car = 11 * SPEED;
    for (const s of road.up) near((s.group.endNs - 71 * SEC) / SEC * SPEED + lead, s.at - car, 45, "the new place");
    road.show(songSigns(songGroups([line(0, 11000, ["zebra"], 600)])), "", 11 * SEC);
    drive(road, 11, 11.8, (v) => v - SEC);
    assert.deepEqual(road.up.map((s) => text(s.group)), ["zebra"]);
    // No lyrics: the message, again and again along the road, playing or not.
    road.show([], "No synced lyrics available yet", 12 * SEC);
    drive(road, 12, 30, () => 0, false);
    assert.ok(road.up.length >= 3 && road.up.every((s) => s.text === "No synced lyrics available yet"));
    const at = road.up.map((s) => s.at).sort((a, b) => a - b);
    assert.ok(at.slice(1).every((x, i) => Math.abs(x - at[i] - 72) < 1e-6));
}

// ---- the road, the walls, the camera

// A bend of 600 m radius to the right, and a camera 1.2 m over its middle lane, looking up it.
const R = 600;
const track = {
    fps: 30, speed: SPEED, distance: 2160, width: 1600, height: 900, tanHalfX: 0.75, tanHalfY: 0.421875, camStart: -2, camStep: 1,
    cam: Array.from({ length: 1925 }, (_, i) => {
        const s = (i - 2) / 30 * SPEED, h = -s / R;
        // Facing (-sin h, cos h): the camera's own -z; up stays up.
        const q = [Math.SQRT1_2, 0, 0, Math.SQRT1_2], c = Math.cos(h / 2), k = Math.sin(h / 2);
        return [R - R * Math.cos(s / R), R * Math.sin(s / R), 1.2, c * q[0] - k * q[1], c * q[1] + k * q[0], c * q[2] + k * q[3], c * q[3] - k * q[2]];
    }),
    path: { start: -140, step: 2, points: Array.from({ length: 1501 }, (_, i) => { const s = -140 + 2 * i; return [R - R * Math.cos(s / R), R * Math.sin(s / R), -s / R]; }) },
    section: { wallX: 6.9, wallTop: 5.4, ceilX: 5.8, ceilZ: 7.0 },
    board: { width: 8.4, height: 2.0, z: 5.75, border: 0.07, borderInset: 0.10, textInset: 0.24 },
};
{
    const r = roadAt(track, 101);
    near(Math.hypot(r.x - R, r.y), R, 0.01, "on the circle");
    // The sign's lower edge (4.75 m) leaves the top of the picture 3.55 / tanHalfY metres ahead.
    for (const s of [0, 500, 2159, 2160 * 3 + 77]) near(leadAt(track, s), 3.55 / 0.421875, 0.05, `lead at ${s}`);
    assert.ok(leadAt(track, 100, 0.75) > 11);       // cropped on a wide screen: sooner
    const eye = [0, 0, 1.2];
    const room = (s, x, z) => {
        const r = roadAt(track, s);
        return sightRoom(track.section, stationsTo(track, eye, 0, s), eye, [r.x + x * r.c, r.y + x * r.s, z]);
    };
    // The straight line to a point s metres on cuts the bend by about s^2 / 8R.
    assert.ok(room(60, 0, 5) > 5);
    near(room(120, 0, 2), 6.9 - 120 * 120 / 8 / R, 0.1, "half way");
    assert.ok(room(220, 4, 5) < 0 && room(220, -4, 5) < room(120, -4, 5));
    assert.ok(room(140, -4, 5) > room(140, 4, 5), "the inner end goes behind the wall first");
}

// The phone's screen: its corners in the picture land on the corners of the unit square.
const quad = [[0.70, 0.42], [0.89, 0.41], [0.885, 0.25], [0.702, 0.28]];   // tl, tr, br, bl
const M = quadToUnit(quad);
const to = ([u, v]) => { const w = M[6] * u + M[7] * v + M[8]; return [(M[0] * u + M[1] * v + M[2]) / w, (M[3] * u + M[4] * v + M[5]) / w]; };
[[0, 1], [1, 1], [1, 0], [0, 0]].forEach((want, i) => to(quad[i]).forEach((v, k) => assert.ok(Math.abs(v - want[k]) < 1e-9)));
const inside = to([0.79, 0.34]);
assert.ok(inside.every((v) => v > 0.3 && v < 0.7));

// The driver's head moves in the car: the phone's screen and the matte move in the picture with it.
{
    const at = (m, [u, v]) => { const w = m[6] * u + m[7] * v + m[8]; return [(m[0] * u + m[1] * v + m[2]) / w, (m[3] * u + m[4] * v + m[5]) / w]; };
    const near = (a, b, e = 1e-6) => a.forEach((v, k) => assert.ok(Math.abs(v - b[k]) < e, `${a} is not ${b}`));
    [[0, 1], [1, 1], [1, 0], [0, 0]].forEach((c, i) => near(at(unitToQuad(quad), c), quad[i]));
    const ahead = Math.SQRT1_2;                             // looking along +y, z up
    const still = [0, 0, 1.2, ahead, 0, 0, ahead], moved = [0.1, 0, 1.2, ahead, 0, 0, ahead];
    const t = {
        camStart: 0, camStep: 1, tanHalfX: 0.9, tanHalfY: 0.5, head: [still, still, moved, moved],
        phone: { points: [[0.2, 1, 1.1], [0.4, 1, 1.1], [0.4, 1, 1.0], [0.2, 1, 1.0]] },
        matte: { head: still, points: [[-0.5, 1, 1.4], [0.5, 1, 1.4], [0.5, 1, 1.0], [-0.5, 1, 1.0]] },
    };
    const a = cabinAt(t, 0), b = cabinAt(t, 2);
    near(at(a.phone, [0.2 / 1.8 + 0.5, 0.4]), [0, 1]);          // top left of its screen: 0.2 right, 0.1 down, 1 m ahead
    near(at(b.phone, [0.1 / 1.8 + 0.5, 0.4]), [0, 1]);          // the head went 0.1 right, so it is further left
    near(at(a.matte, [0.3, 0.6]), [0.3, 0.6]);
    near(at(b.matte, [0.3, 0.6]), [0.3 + 0.1 / 1.8, 0.6]);      // what was there is now this much further left
}

// The lens never looks past the edge of the video, on any screen.
for (const aspect of [0.46, 1, 4 / 3, 16 / 9, 2.39, 3.56]) {
    for (let y = -0.5; y <= 0.501; y += 0.05) {
        const u = lensAt(aspect, aspect / 2, y) / 2;
        assert.ok(u <= 0.5 && u > 0.4, `aspect ${aspect}, height ${y}: ${u}`);
    }
}
console.log("tunnel signs, road and phone: ok");
