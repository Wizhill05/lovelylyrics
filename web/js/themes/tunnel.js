// "Tunnel": a night drive through a road tunnel, with the lyrics glowing white high up in it, under the ceiling.
// The green signs overhead carry only messages ("fetching lyrics"). The drive is a pre-rendered loop (tools/tunnel/build_scene.py, Blender Cycles) with no
// signs in it. Signs and lyrics are drawn here, in 3D, at places the song decides, so changing songs never
// touches the video.
//
// When they come ("sign" here means either: a piece of lyrics on the ceiling is placed like one):
//   - The song is cut into groups the Brat way, but at least 500 ms long and never across two lines.
//     Each group has its own place, such that it leaves the top of the picture the moment the
//     group stops being sung. Nothing shows there before its words are sung: each word lights up
//     as it is, a short way ahead of the car (CEILING_AHEAD: so lyrics pass overhead a moment after
//     they are sung). So quick words come close together, slow ones far apart, and an instrumental
//     break has none. Nothing comes twice. Lyrics whose place is still far off (words held long, a
//     slow song) hang no further ahead than CEILING_FLOAT, drifting slowly towards the car as they are
//     sung, and pass overhead when they are over: on screen they stay as long as they are sung.
//   - A sign stays where it was put up. The song's clock and the video's drift apart a little; that
//     is taken up by sliding the signs so slowly that nobody sees it. A seek, a new song or a resume
//     fades the old signs out and new ones in.
//
// How they get into the picture:
//   - track.json has the camera's pose for every quarter frame of the loop, the road's centre line
//     and the tunnel's cross-section. For each video frame on screen (requestVideoFrameCallback
//     gives its exact time) the signs are projected with the camera of that very frame, several
//     times across the shutter, so they smear like everything else in the render. Each sign is
//     blurred on its own and then laid over those behind it, far to near, in linear light.
//   - Where the road bends, the sight line to each point of a far sign is checked against the walls.
//   - Then a lens pass (slight barrel, colour fringes, vignette, grain, dirt on the glass) runs over
//     picture and signs together. A matte keeps them behind the dashboard.
//
// The car's sounds (tunnelSound.js) are off unless the settings turn them on; they follow the video.

import { statusText } from "../status.js";
import { createGL, program, texture, fitCanvas } from "../gl.js";
import { CarSound, LEVELS } from "./tunnelSound.js";

const MEDIA = "media/tunnel/";
const SPARE_LEAD_S = 12;    // the second video gets ready this long before the loop's end
const MS = 1e6;
const SEC = 1e9;

// ---- when the signs come
const SPEED = 33.75;                // m/s, if the track does not say
const MIN_GROUP_NS = 500 * MS;      // like Brat's 200 ms, but a sign needs a little more
const MIN_SPACING = 12;             // metres between two pieces of lyrics; closer ones share a place
const HELD_NS = 700 * MS;           // a last word held this long gets a sign of its own: "a", "beat"
const MAX_HOLD_NS = 9 * SEC;        // nobody sings one word for longer than this
const TAIL_NS = 400 * MS;           // before a pause the last sign stays this much longer
const PAUSE_NS = 900 * MS;          // shorter silences are no pause: the sign stays until the next words
const OVERLAP_NS = 300 * MS;        // an end this little after the next line's start is just sloppy
const GUESSED_END_NS = 3500 * MS;   // what backend.js gives a last word without an end of its own
const STATUS_SPACING = 72;          // metres between signs that only say what is going on
const STATUS_WAIT_NS = 700 * MS;    // ... and they do not come up for anything shorter
const RESET_NS = 400 * MS;          // a clock jump this big (seek, resume) puts up new signs
const MAX_SLEW = 0.02;              // a sign 50 m ahead slides by at most this share of the speed
const FADE_OUT_NS = 280 * MS, FADE_WAIT_NS = 180 * MS, FADE_IN_NS = 450 * MS;   // the old ones go first

// ---- the lyrics on the ceiling
const CEILING_W = 7.0;                  // metres across the road: wider would reach over the lamps
const CEILING_TILT = 45 * Math.PI / 180; // towards the car: the near edge is highest, the far one hangs lower
const CEILING_STRETCH = 0.95;           // their height along that slope (lying flat they would need about 3)
const CEILING_H = 3.6;                // their height before that
const CEILING_GAP = 0.55;               // how far under the ceiling the near edge is: they hang in the middle of the space over the traffic
const CEILING_D = CEILING_H * CEILING_STRETCH;
const CEILING_RUN = CEILING_D * Math.cos(CEILING_TILT), CEILING_DROP = CEILING_D * Math.sin(CEILING_TILT);
const CEILING_AHEAD = 14;               // metres further up the road than the signs' timing would put them
const CEILING_FLOAT = 58;               // metres: lyrics due further off hang about this far ahead until they come
const CEILING_LIGHT = [0.56, 0.555, 0.53];       // linear, added to what is behind them
const WORD_IN_NS = 130 * MS;            // a word comes up this fast

const SIGN_LIGHT = 0.42;                // the signs are drawn, not filmed: this makes them as dark as the drive, linear

// ---- how the signs look
const SAMPLES = 24;                     // motion blur steps across the shutter, for the nearest
const FADE_NEAR = 170, FADE_FAR = 230;  // metres: tiny far signs fade in
const CEILING_SAMPLES = 12;             // ... and for lyrics, whose light is soft anyway
const STATIONS = 16;                    // cross-sections checked along a sight line
const SIGN_SCALE = 2.0;                 // most pixels the signs get per pixel of the video
const SIGN_FINER = 1.5;                 // and per pixel of the screen: the lens pass takes some of it away
const SIGN_SHUTTER = 0.35;              // they smear less than the rest of the picture, to stay readable
const RIM = 0.04, DEPTH = 0.2;          // the box behind the plate: how far it sticks out, how deep it is
const HANGER_IN = 1.0, HANGER_W = 0.05; // the hangers: from the plate's end, half their width
// Display colours measured on the old baked signs (before the lens pass).
const GREEN = [0.100, 0.314, 0.172];
const GREEN_DARK = [0.055, 0.250, 0.138];
const BORDER = [0.585, 0.580, 0.540];
const INK = [0.655, 0.675, 0.622];
const STEEL = [0.115, 0.078, 0.048];
const BACK = [0.070, 0.046, 0.028];
const LEVEL_PAST = 0.3, LEVEL_NEXT = 0.55, LEVEL_NOW = 1.0;
const TEX_W = 1280;

const MIN_WIDTH = 0.6;                  // of the picture, shown on tall (phone) screens
const BARREL = 0.045;                   // the lens, as in the shader (K)
const FRINGE = 0.0035;                  // and its colour fringe (CA)
// The phone on the dashboard is part of the video, its screen dark; the song and its controls are
// drawn on it here. track.json says where its corners are (it never moves in the picture).
const PHONE_W = 880, PHONE_H = 400;
const FONT = '"Tunnel Overpass", "Overpass", "Noto Sans", "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';

const LYRIC_FONT = '"Tunnel Montserrat", "Montserrat", ' + FONT;

// ---- lyrics into groups ------------------------------------------------------------------------

const EDGE_PUNCT = /^[\s"“”„«»‹›(\[{,.;:…—–~♪♫♬♩-]+|[\s"“”„«»‹›)\]},.;:…—–~♪♫♬♩-]+$/g;
const WIDE = /[⺀-ヿ㐀-鿿가-힯豈-﫿＀-￯]/;   // written without spaces
const RTL = /[֐-ࣿיִ-﷿ﹰ-﻿]/;

function signWord(text) {
    return String(text || "").replace(/[()（）]/g, "").replace(EDGE_PUNCT, "").trim();
}

// A line's words with their times: syllables joined, scripts without spaces cut into characters
// (`glue`: no space before it), times that are missing or run backwards mended.
function lineWords(line) {
    const out = [];
    const toks = line && line.tokens ? line.tokens : [];
    const lineAt = Number(line && line.timeNs);
    let last = Number.isFinite(lineAt) ? lineAt : 0;
    let inParen = false;
    let open = null;
    toks.forEach((tok, i) => {
        const raw = String(tok.text || "").trim();
        if (!raw) return;
        let start = Number(tok.startNs ?? NaN);
        if (!Number.isFinite(start) || start < (out.length ? last : last - 2 * SEC)) start = last;
        let end = Number(tok.endNs ?? NaN);
        if (!(end > start)) end = start;
        if (i + 1 === toks.length && end - start === GUESSED_END_NS) end = start + (400 + 70 * raw.length) * MS;
        last = start;
        const bg = inParen || /^[(（]/.test(raw);
        for (const ch of raw) {
            if (ch === "(" || ch === "（") inParen = true;
            else if (ch === ")" || ch === "）") inParen = false;
        }
        const spaced = tok.hasSpaceAfter !== false;
        if (WIDE.test(raw)) {
            const chars = Array.from(raw);
            chars.forEach((c, k) => out.push({
                raw: c, bg, glue: k > 0 || Boolean(open),
                startNs: start + (end - start) * k / chars.length, endNs: start + (end - start) * (k + 1) / chars.length,
            }));
            open = spaced ? null : out[out.length - 1];
        } else if (open && !WIDE.test(open.raw)) {
            open.raw += raw;
            open.endNs = Math.max(open.endNs, end);
            if (spaced) open = null;
        } else {
            out.push({ raw, bg, glue: Boolean(open), startNs: start, endNs: end });
            open = spaced ? null : out[out.length - 1];
        }
    });
    return out.map((w) => ({ text: signWord(w.raw), bg: w.bg, glue: w.glue, startNs: w.startNs, endNs: w.endNs }));
}

// Every line's words in groups lasting at least MIN_GROUP_NS:
// [{startNs, endNs, words: [{text, bg, glue, startNs}], line}], sorted by start. A group is being
// sung from startNs to endNs, which is when the next one starts, or a little after its own end when
// a pause follows. Groups whose signs would come too close together are joined, within their line,
// and a last word that is held gets a group of its own.
export function songGroups(lines, speed = SPEED) {
    let groups = [];
    for (const line of lines || []) {
        const words = lineWords(line);
        let cur = null, prev = null;
        words.forEach((w, i) => {
            const isLast = i + 1 === words.length;
            if (!cur) cur = { startNs: w.startNs, endNs: 0, words: [], line: line.index, next: null };
            if (w.text) cur.words.push({ text: w.text, bg: w.bg, glue: w.glue && cur.words.length > 0, startNs: w.startNs });
            cur.endNs = Math.max(cur.endNs, w.endNs);
            if (!isLast && words[i + 1].startNs - cur.startNs < MIN_GROUP_NS) return;
            if (cur.words.length) {
                if (prev) prev.next = cur;
                groups.push(cur);
                prev = cur;
            }
            cur = null;
        });
    }
    groups.sort((a, b) => a.startNs - b.startNs);

    groups.forEach((g, i) => {
        let end = g.endNs;
        let next = g.next ? g.next.startNs : Infinity;
        if (!g.next) {
            const other = groups.slice(i + 1, i + 50).find((o) => o.line !== g.line);
            if (other) next = other.startNs;
            if (end - next > OVERLAP_NS) next = end;        // two lines sung over each other
        }
        end = next - end > PAUSE_NS ? end + TAIL_NS : next;
        g.endNs = Math.min(Math.max(end, g.startNs + 120 * MS), g.startNs + MAX_HOLD_NS);
    });

    // Too close together: one of the two shares the sign of the words after it.
    const least = MIN_SPACING / speed * SEC;
    for (let again = true; again;) {
        again = false;
        groups.sort((a, b) => a.endNs - b.endNs);
        for (let i = 1; i < groups.length; i++) {
            if (groups[i].endNs - groups[i - 1].endNs >= least) continue;
            const span = (g) => g.next.endNs - g.startNs;
            const g = [groups[i - 1], groups[i]].filter((x) => x.next).sort((a, b) => span(a) - span(b))[0];
            if (!g) continue;
            const eaten = g.next;
            g.words.push(...eaten.words);
            g.endNs = Math.max(g.endNs, eaten.endNs);
            g.next = eaten.next;
            groups = groups.filter((x) => x !== eaten);
            again = true;
            break;
        }
    }
    for (const g of groups.slice()) {
        delete g.next;
        const held = g.words[g.words.length - 1];
        if (g.words.length < 2 || g.endNs - held.startNs < HELD_NS || held.startNs - g.startNs < least) continue;
        groups.push({ startNs: held.startNs, endNs: g.endNs, words: [{ ...held, glue: false }], line: g.line });
        g.words.pop();
        g.endNs = held.startNs;
    }
    groups.sort((a, b) => a.startNs - b.startNs);
    groups.forEach((g, i) => { g.order = i; });
    return groups;
}

// The places of a song's lyrics, in the order they pass: [{t, from, group}], where t is the song time at
// which they leave the picture and `from` when the first word is sung. One per group.
export function songSigns(groups, speed = SPEED) {
    if (!groups.length) return [];
    const least = MIN_SPACING / speed * SEC;
    // Words held long are far off as they are sung: they hang ahead until then (see shownAhead).
    const out = groups.map((g) => ({ t: g.endNs, from: g.startNs, group: g })).sort((a, b) => a.t - b.t);
    for (let i = 1; i < out.length; i++) out[i].t = Math.max(out[i].t, out[i - 1].t + least);
    return out;
}

// How far ahead lyrics are seen when their place is `d` metres ahead: there, near the car; no further
// than CEILING_FLOAT while it is far off, so that they hang there, drifting slowly nearer, and then
// come on smoothly.
export function shownAhead(d) { return CEILING_FLOAT * Math.tanh(d / CEILING_FLOAT); }

// First index whose value is after t, in a sorted list.
function firstAfter(list, t, value = (v) => v) {
    let lo = 0, hi = list.length;
    while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (value(list[mid]) <= t) lo = mid + 1;
        else hi = mid;
    }
    return lo;
}

// ---- signs on the road ---------------------------------------------------------------------------

// Which signs stand where. Distances are metres driven since the first frame of the first loop.
// leadAt(car, lyrics) is how far ahead of the car a sign, or lyrics on the ceiling, are when they
// leave the top of the picture.
export class SignRoad {
    constructor(speed, leadAt) {
        this.speed = speed;
        this.leadAt = leadAt;
        this.list = [];             // the song's signs, from songSigns()
        this.next = 0;              // the first of them not put up yet
        this.status = "";
        this.up = [];               // the signs standing: {at, t, from, lead, group, text, born, gone}
        this.anchor = null;         // song ns minus video ns
        this.drift = 0;             // how far the two clocks have moved apart since, smoothed
        this.lastNs = 0;
        this.freshNs = 0;           // until then the newest signs are too faint to be seen moving
    }

    // A new song, other lyrics, or a message instead of them: the old signs go.
    show(list, status, videoNs) {
        this.list = list;
        this.status = list.length ? "" : status;
        this.clear(videoNs);
    }

    clear(videoNs) {
        for (const s of this.up) if (s.gone === null) s.gone = videoNs;
        this.anchor = null;
    }

    step(videoNs, songNs, playing) {
        const dt = Math.max(0, Math.min(250 * MS, videoNs - this.lastNs));
        this.lastNs = videoNs;
        const car = videoNs / SEC * this.speed;
        if (this.status) this.placeStatus(car, videoNs);
        else if (playing && this.list.length) {
            const a = songNs - videoNs;
            const off = this.anchor === null ? Infinity : a - this.anchor;
            if (Math.abs(off) > RESET_NS) {
                this.clear(videoNs);
                this.anchor = a;
                this.drift = 0;
                // What would be gone again at once is not worth putting up.
                this.next = firstAfter(this.list, songNs + 150 * MS, (s) => s.t);
                this.place(car, videoNs + FADE_WAIT_NS);
                this.freshNs = videoNs + FADE_WAIT_NS + 100 * MS;
            } else {
                // The clocks' jitter is smoothed away; what is left moves the signs' due places, and the
                // signs follow. How far one may slide grows with the square of its distance: on the
                // screen that is the same few pixels a second for all of them. (The video often stutters
                // as it starts: that is taken up at once, while the new signs are still unseen.)
                const unseen = videoNs < this.freshNs;
                if (unseen) {
                    this.anchor = a;
                    this.drift = 0;
                } else this.drift += (off - this.drift) * (1 - Math.exp(-dt / (400 * MS)));
                const slip = this.drift * dt / SEC;
                this.anchor += slip;
                this.drift -= slip;
                for (const s of this.up) {
                    if (s.gone !== null) continue;
                    const most = unseen ? Infinity : MAX_SLEW * this.speed * dt / SEC * Math.max(1, ((s.at - car) / 50) ** 2);
                    s.at += Math.max(-most, Math.min(most, this.due(s.t) + s.lead - s.at));
                }
                this.place(car, -Infinity);
            }
        }
        this.up = this.up.filter((s) => s.at - car > 2 && (s.gone === null || videoNs - s.gone < FADE_OUT_NS));
    }

    // Where the car is at a time of the song.
    due(t) { return (t - this.anchor) / SEC * this.speed; }

    place(car, born) {
        for (; this.next < this.list.length; this.next++) {
            const s = this.list[this.next];
            const leaves = this.due(s.t);
            // (Lyrics held long have their place far off: they go up just before their first word.)
            if (leaves - car > FADE_FAR && !(s.group && this.due(s.from) - car < this.speed)) break;
            const lead = this.leadAt(leaves, Boolean(s.group));
            this.add({ at: leaves + lead, t: s.t, from: s.from, lead, group: s.group || null, text: s.text || "", born });
        }
    }

    placeStatus(car, videoNs) {
        const live = this.up.filter((s) => s.gone === null);
        const born = live.length ? -Infinity : videoNs + FADE_WAIT_NS;
        let at = live.length ? Math.max(...live.map((s) => s.at)) + STATUS_SPACING : (Math.floor(car / STATUS_SPACING) + 1) * STATUS_SPACING;
        for (; at - car < FADE_FAR + 10; at += STATUS_SPACING) this.add({ at, group: null, text: this.status, born });
    }

    add(s) {
        s.gone = null;
        s.seed = Math.abs(Math.sin(s.at * 12.9898) * 43758.5453) % 1;
        this.up.push(s);
    }

    // How solid a sign is: far ones come up slowly, replaced ones fade.
    alpha(s, car, videoNs) {
        const far = s.group ? 1 : 1 - clamp01((s.at - car - FADE_NEAR) / (FADE_FAR - FADE_NEAR));      // (lyrics come up as they are sung)
        const ease = (x) => x * x * (3 - 2 * x);
        const born = ease(clamp01((videoNs - s.born) / FADE_IN_NS));
        const gone = s.gone === null ? 1 : 1 - ease(clamp01((videoNs - s.gone) / FADE_OUT_NS));
        return far * born * gone;
    }
}

// ---- the road and the camera -----------------------------------------------------------------------

function clamp01(x) { return Math.max(0, Math.min(1, x)); }
function lerp(a, b, t) { return a + (b - a) * t; }

// The road's centre line at s: where it is, and its heading's cosine and sine. Across the road
// (to the right) is (cos, sin), ahead is (-sin, cos).
export function roadAt(track, s) {
    const { start, step, points } = track.path;
    const x = (s - start) / step;
    const i = Math.max(0, Math.min(points.length - 2, Math.floor(x)));
    const t = Math.max(0, Math.min(1, x - i));
    const a = points[i], b = points[i + 1];
    const h = lerp(a[2], b[2], t);
    return { x: lerp(a[0], b[0], t), y: lerp(a[1], b[1], t), c: Math.cos(h), s: Math.sin(h) };
}

// Cross-sections of the tunnel between the camera and a sign at s, as seen from the camera:
// [x, y, cos, sin] each.
export function stationsTo(track, eye, carS, s) {
    const out = [];
    for (let i = 1; i <= STATIONS; i++) {
        const r = roadAt(track, carS + (s - carS) * i / (STATIONS + 1));
        out.push([r.x - eye[0], r.y - eye[1], r.c, r.s]);
    }
    return out;
}

// How much room the sight line to a point has to the walls where it is tightest (metres); below
// zero it is hidden. The shader does the same for every pixel.
export function sightRoom(section, stations, eye, p) {
    const q = [p[0] - eye[0], p[1] - eye[1], p[2] - eye[2]];
    let room = Infinity;
    for (const [x, y, c, s] of stations) {
        const t = (-s * x + c * y) / (-s * q[0] + c * q[1]);
        if (!(t > 0 && t < 1)) continue;
        const z = eye[2] + q[2] * t;
        const up = Math.max(0, (z - section.wallTop) / (section.ceilZ - section.wallTop));
        const half = lerp(section.wallX, section.ceilX, up);
        room = Math.min(room, half - Math.abs((q[0] * t - x) * c + (q[1] * t - y) * s));
    }
    return room;
}

// The camera at frame f (fractional): where it is and its axes, on the road, or in the car with
// `cam` = track.head (x right, y forward, z up).
function cameraAt(track, f, cam = track.cam) {
    const x = (f - track.camStart) / track.camStep;
    const i = Math.max(0, Math.min(cam.length - 2, Math.floor(x)));
    const t = Math.max(0, Math.min(1, x - i));
    const a = cam[i], b = cam[i + 1];
    const px = lerp(a[0], b[0], t), py = lerp(a[1], b[1], t), pz = lerp(a[2], b[2], t);
    // nlerp of the quaternions (they are never far apart)
    let qx = lerp(a[3], b[3], t), qy = lerp(a[4], b[4], t), qz = lerp(a[5], b[5], t), qw = lerp(a[6], b[6], t);
    const n = Math.hypot(qx, qy, qz, qw) || 1;
    qx /= n; qy /= n; qz /= n; qw /= n;
    // Rotation matrix (camera to world); its columns are the camera's axes in the world.
    const r00 = 1 - 2 * (qy * qy + qz * qz), r01 = 2 * (qx * qy - qz * qw), r02 = 2 * (qx * qz + qy * qw);
    const r10 = 2 * (qx * qy + qz * qw), r11 = 1 - 2 * (qx * qx + qz * qz), r12 = 2 * (qy * qz - qx * qw);
    const r20 = 2 * (qx * qz - qy * qw), r21 = 2 * (qy * qz + qx * qw), r22 = 1 - 2 * (qx * qx + qy * qy);
    return { p: [px, py, pz], right: [r00, r10, r20], up: [r01, r11, r21], back: [r02, r12, r22] };
}

// Clip-space position (x, y, 0, w) of a world point for a camera; w is the distance in front.
function project(track, cam, q, out, o) {
    const dx = q[0] - cam.p[0], dy = q[1] - cam.p[1], dz = q[2] - cam.p[2];
    const cx = dx * cam.right[0] + dy * cam.right[1] + dz * cam.right[2];
    const cy = dx * cam.up[0] + dy * cam.up[1] + dz * cam.up[2];
    const cz = dx * cam.back[0] + dy * cam.back[1] + dz * cam.back[2];
    out[o] = cx / track.tanHalfX;
    out[o + 1] = cy / track.tanHalfY;
    out[o + 2] = 0;
    out[o + 3] = -cz;
    return -cz;
}

// What is fixed to the car, seen from the driver's head, which moves: where the phone's screen is in
// frame f (picture -> screen, 0..1), and which point of matte.png (made with the head at rest) each
// point of the picture is.
export function cabinAt(track, f) {
    const seen = (points, cam) => points.map((p) => {
        const at = [0, 0, 0, 0];
        project(track, cam, p, at, 0);
        return [at[0] / at[3] / 2 + 0.5, at[1] / at[3] / 2 + 0.5];
    });
    const cam = cameraAt(track, f, track.head), rest = cameraAt(track, track.camStart, [track.matte.head, track.matte.head]);
    return {
        phone: quadToUnit(seen(track.phone.points, cam)),
        matte: times(unitToQuad(seen(track.matte.points, rest)), quadToUnit(seen(track.matte.points, cam))),
    };
}

// How far ahead of the car a sign is when its lower edge leaves the top of the picture, with the car
// at `carS` metres. `top` is the top of what is shown, 1 being the top of the video; `z` is how high
// above the road to look instead.
export function leadAt(track, carS, top = 1, z = track.board.z - track.board.height / 2) {
    const s = ((carS % track.distance) + track.distance) % track.distance;
    const cam = cameraAt(track, s / track.speed * track.fps);
    const at = new Float64Array(4);
    let lo = 2, hi = 80;
    for (let i = 0; i < 18; i++) {
        const mid = (lo + hi) / 2;
        const r = roadAt(track, s + mid);
        const w = project(track, cam, [r.x, r.y, z], at, 0);
        if (w < 0.2 || at[1] / w > top) lo = mid;
        else hi = mid;
    }
    return (lo + hi) / 2;
}

// What the lens magnifies `c` by, a point of a screen `aspect` wide and 1 high, from its middle. It
// takes in no more than the corners of the screen need: past the edge of the video there is only its
// last column of pixels, drawn out sideways.
export function lensAt(aspect, cx, cy) {
    return (1 + BARREL * (cx * cx + cy * cy)) / (1 + BARREL * 0.42) / lensZoom(aspect);
}

function lensZoom(aspect) {
    const k = BARREL + FRINGE;
    return Math.max(1, (1 + k * (aspect * aspect + 1) / 4) / (1 + k * 0.42));
}

// ---- shaders -------------------------------------------------------------------------------------

const SIGN_VS = `#version 300 es
in vec4 pos;
in vec3 at;                // on the sign, metres: across from its middle, above the road, part
out vec3 vAt;
void main() {
    vAt = at;
    gl_Position = pos;
}`;

// One sign at one moment, in linear light, premultiplied. Everything on it is worked out from the
// place on the plate in metres, so its edges are equally soft at any distance.
const SIGN_FS = `#version 300 es
precision highp float;
in vec3 vAt;
uniform sampler2D words;   // red: ink, green: ink times when the word is sung (0..1 of the group)
uniform sampler2D dirt;    // red: blotches, green: runs, blue: specks
uniform vec4 plate;        // half width, half height, middle above the road, ceiling
uniform vec4 inner;        // border: how far in, its inner side; the text area: half width, half height
uniform vec3 song;         // how far the group is sung (0..1), how long a word takes to light up, over
uniform vec4 light;        // all of it, metres to the lamps before the sign, the same for the next pair, glow only
uniform vec2 spot;         // this sign's piece of the dirt
uniform float weight;
uniform int stations;      // cross-sections to check; 0 for a sign in plain sight
uniform vec4 road[${STATIONS}];
uniform vec4 wall;         // wallX, wallTop, ceilX, ceilZ
uniform vec4 base;         // the sign's middle seen from the camera (x, y); across it (x, y)
uniform float eyeZ;
uniform vec3 green, greenDark, border, ink, steel, back;
out vec4 color;

const float SOFT = 0.6;    // half an edge's width in pixels

float box(vec2 p, vec2 size, vec2 px) {
    vec2 c = smoothstep(-px, px, size - abs(p));
    return c.x * c.y;
}

// The same as sightRoom() in the script.
float sight(vec2 p) {
    vec3 q = vec3(base.xy + p.x * base.zw, p.y - eyeZ);
    float room = 50.0;
    for (int i = 0; i < stations; i++) {
        vec4 r = road[i];
        vec2 ahead = vec2(-r.w, r.z);
        float t = dot(r.xy, ahead) / dot(q.xy, ahead);
        if (t <= 0.0 || t >= 1.0) continue;
        float z = eyeZ + q.z * t;
        float side = mix(wall.x, wall.z, max(0.0, (z - wall.y) / (wall.w - wall.y)));
        room = min(room, side - abs(dot(q.xy * t - r.xy, r.zw)));
    }
    float px = max(fwidth(room), 1e-4);
    return smoothstep(-px, px, room);
}

void main() {
    vec2 p = vAt.xy - vec2(0.0, plate.z);
    vec2 px = max(fwidth(vAt.xy), 1e-5) * SOFT;
    if (vAt.z > 0.5) {
        // The bottom of the box behind the plate.
        float c = smoothstep(-px.x, px.x, plate.x + ${RIM.toFixed(3)} - abs(vAt.x)) * weight * (1.0 - light.w);
        color = vec4(back * light.x * 0.8, 1.0) * c;
        return;
    }
    float face = box(p, plate.xy, px);
    float body = box(p, plate.xy + ${RIM.toFixed(3)}, px);
    // The hangers, from the top of the plate to the ceiling.
    vec2 h = vec2(abs(p.x) - (plate.x - ${HANGER_IN.toFixed(2)}), vAt.y - 0.5 * (plate.w + plate.z + plate.y));
    float rod = box(h, vec2(${HANGER_W.toFixed(3)}, 0.5 * (plate.w - plate.z - plate.y) + 0.02), px);

    vec4 t = texture(words, p / (2.0 * inner.zw) + 0.5, -0.6) * box(p, inner.zw, px);
    float start = t.g / max(t.r, 1e-3);
    float lit = clamp((song.x - start) / song.y, 0.0, 1.0) * (1.0 - song.z);
    float seen = stations > 0 ? sight(vAt.xy) : 1.0;
    if (light.w > 0.5) {
        color = vec4(vec3(t.r * lit), 1.0) * face * seen * weight;
        return;
    }

    vec3 g = texture(dirt, vAt.xy * vec2(0.085, 0.17) + spot).rgb;
    // The lamps before the sign throw their light on its ends, warm and slanting.
    float dx = 6.35 - abs(p.x), dz = 6.2 - vAt.y;
    float k1 = inversesqrt(light.y * light.y + dx * dx + dz * dz), k2 = inversesqrt(light.z * light.z + dx * dx + dz * dz);
    float beam = light.y * k1 * k1 * k1 + light.z * k2 * k2 * k2;
    float bright = light.x * (1.0 - 0.07 * p.y / plate.y) * (0.94 + 1.6 * beam);

    vec3 c = mix(green, greenDark, clamp(g.r * 0.62 + g.g * 0.25, 0.0, 1.0));
    float ring = box(p, plate.xy - inner.x, px) - box(p, plate.xy - inner.y, px);
    c = mix(c, border * (1.0 - 0.18 * g.g - 0.14 * g.r), ring);
    float level = mix(mix(${LEVEL_NEXT.toFixed(2)}, ${LEVEL_NOW.toFixed(2)}, lit), ${LEVEL_PAST.toFixed(2)}, song.z);
    c = mix(c, ink * pow(mix(0.8, 1.12, level), 2.2) * (1.0 - 0.10 * g.g), min(t.r, 1.0));
    c = mix(c, vec3(0.030, 0.021, 0.012), 0.12 * g.g * g.g + 0.35 * g.b);
    c = c * bright + vec3(0.20, 0.10, 0.026) * beam * light.x;

    float a = max(body, rod);
    c = mix(mix(steel, back, body), c, face);
    color = vec4(c, 1.0) * a * seen * weight;
}`;

// Lyrics on the ceiling at one moment: light thrown on it, so it only adds (alpha stays 0). A word is
// not there until it is sung.
const CEILING_FS = `#version 300 es
precision highp float;
in vec3 vAt;               // metres: across from the middle, along the road from the middle
uniform sampler2D words;   // as for the signs
uniform vec2 area;         // half width, half depth
uniform vec2 song;         // how far the group is sung (0..1), how long a word takes to come up
uniform vec3 light;
uniform float weight;
uniform float glowOnly;
out vec4 color;

float lit(vec4 t) { return clamp((song.x - t.g / max(t.r, 1e-3)) / song.y, 0.0, 1.0) * min(t.r, 1.0); }

void main() {
    vec2 uv = vec2(vAt.x, -vAt.y) / (2.0 * area) + 0.5;
    vec2 e = smoothstep(vec2(0.0), vec2(0.02), uv) * smoothstep(vec2(0.0), vec2(0.02), 1.0 - uv);
    float on = lit(texture(words, uv, -0.5));
    if (glowOnly > 0.5) {
        color = vec4(vec3(on * e.x * e.y * weight * light.g), 0.0);
        return;
    }
    // A little of the beam spills around the letters.
    // (Few samples: each step of the motion blur does this again.)
    float spill = 0.0;
    for (int i = 0; i < 7; i++) {
        float a = float(i) * 2.39996, r = sqrt((float(i) + 0.5) / 7.0);
        spill += lit(textureLod(words, uv + r * vec2(cos(a), sin(a)) * vec2(0.055, 0.13), 4.0)) * (1.0 - 0.6 * r);
    }
    spill = pow(spill / 7.0, 1.8) * 0.16;
    color = vec4(light * (on + spill * (1.0 - on)) * e.x * e.y * weight, 0.0);
}`;

const FULL_VS = `#version 300 es
in vec2 pos;
void main() { gl_Position = vec4(pos, 0.0, 1.0); }`;

// One sign, its blur done, over those behind it.
const OVER_FS = `#version 300 es
precision highp float;
uniform sampler2D one;
uniform float alpha;
out vec4 color;
void main() {
    vec4 s = texelFetch(one, ivec2(gl_FragCoord.xy), 0);
    color = s / max(s.a, 1.0) * alpha;
}`;

// The picture with the signs in it, small, for everything that blurs it: scattered light in the
// glass, reflections, the lamps' glare. Alpha: how much of a lamp is there.
const SCENE_FS = `#version 300 es
precision highp float;
uniform sampler2D video;
uniform sampler2D signs;
uniform sampler2D matte;
uniform vec2 res;
uniform float hasMatte;
uniform mat3 cabinMap;    // picture -> the picture matte.png was made for: the head has moved since
out vec4 color;
void main() {
    vec2 uv = gl_FragCoord.xy / res;
    vec3 v = textureLod(video, uv, 2.0).rgb;
    vec3 q = cabinMap * vec3(uv, 1.0);
    vec4 s = textureLod(signs, uv, 2.0) * (hasMatte > 0.5 ? 1.0 - textureLod(matte, q.xy / q.z, 0.0).a : 1.0);
    vec3 c = pow(v, vec3(2.2)) * (1.0 - min(s.a, 1.0)) + s.rgb;
    float lamp = smoothstep(0.45, 0.95, min(v.r, v.g)) * (1.0 - min(s.a, 1.0));
    color = vec4(pow(c, vec3(1.0 / 2.2)), lamp);
}`;

const FINAL_FS = `#version 300 es
precision highp float;
uniform sampler2D video;
uniform sampler2D signs;    // the signs, linear and premultiplied
uniform sampler2D glow;     // the words being sung, small
uniform sampler2D scene;    // picture and signs, small (a quarter each way)
uniform sampler2D matte;
uniform vec2 res;          // canvas pixels
uniform vec2 cover;        // canvas (0..1) -> video uv scale around the centre
uniform float aspect;      // canvas width / height
uniform float zoom;        // lensZoom in the script
uniform float seed;
uniform float hasMatte;
uniform sampler2D phone;
uniform mat3 phoneMap;     // picture -> the phone's screen (0..1, y up)
uniform mat3 cabinMap;     // picture -> the picture matte.png was made for
uniform float hasPhone;
uniform float pictureAspect;
out vec4 outColor;

const float K = 0.045;     // barrel (BARREL in the script)
const float CA = 0.0035;   // colour fringe (FRINGE)
const vec2 PHONE_BLUR = vec2(0.0042, 0.0093);   // radius, in screen widths and heights

vec2 toVideo(vec2 c, float k) {
    vec2 d = c * (1.0 + k * dot(c, c)) / (1.0 + k * 0.42) / zoom;
    d.x /= aspect;
    return (d * cover) + 0.5;
}

float hash(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

float vnoise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}

float fbm(vec2 p) {
    float v = 0.0, a = 0.5;
    for (int i = 0; i < 4; i++) { v += a * vnoise(p); p = p * 2.03 + 17.1; a *= 0.5; }
    return v;
}

// Dirt on the windscreen (fixed to the car): film, dust, and the arcs the wipers leave.
float grime(vec2 g) {
    float film = fbm(g * 3.0);
    float dust = pow(fbm(g * 22.0 + 3.0), 3.0) * 2.0 + step(0.998, hash(floor(g * 300.0))) * 0.3;
    float arcs = 0.0;
    for (int w = 0; w < 2; w++) {
        vec2 pivot = w == 0 ? vec2(0.42, -0.32) : vec2(1.22, -0.32);
        vec2 d = g - pivot;
        float r = length(d);
        float sweep = smoothstep(0.42, 0.5, r) * smoothstep(1.12, 1.02, r) * smoothstep(-0.05, 0.25, d.y);
        // Soft concentric smears, coarse enough not to shimmer.
        float smear = smoothstep(0.35, 0.9, fbm(vec2(r * 60.0, atan(d.y, d.x) * 2.0 + float(w) * 5.0)));
        arcs += sweep * (0.3 + smear * 1.4);
    }
    return film * 0.4 + dust + arcs * 0.6;
}

void main() {
    vec2 p = gl_FragCoord.xy / res;
    vec2 c = p - 0.5;
    c.x *= aspect;
    vec2 uvR = toVideo(c, K + CA), uvG = toVideo(c, K), uvB = toVideo(c, K - CA);
    vec3 vid = vec3(texture(video, uvR).r, texture(video, uvG).g, texture(video, uvB).b);
    // Beyond the picture's top and bottom (tall screens): fade to black.
    float inside = smoothstep(-0.04, 0.0, uvG.y) * smoothstep(1.04, 1.0, uvG.y);

    vec3 q = cabinMap * vec3(uvG, 1.0);
    vec2 inCar = q.xy / q.z;        // what is fixed to the car stays put in these
    float hidden = hasMatte > 0.5 ? texture(matte, inCar).a : 0.0;
    vec4 sg = texture(signs, uvG);
    vec4 sr = texture(signs, uvR), sb = texture(signs, uvB);
    vec3 solid = clamp(vec3(sr.a, sg.a, sb.a), 0.0, 1.0) * (1.0 - hidden);
    vec3 s = vec3(sr.r, sg.g, sb.b) * (1.0 - hidden);
    vec3 any = max(solid, s);       // (light on the ceiling covers nothing)
    if (max(any.r, max(any.g, any.b)) > 0.0) {
        // The glare around the lamps is in the video, so it ends where a sign begins: carry it on.
        float veil = textureLod(scene, uvG, 2.0).a * 0.20 + textureLod(scene, uvG, 3.0).a * 0.35 + textureLod(scene, uvG, 4.0).a * 0.45;
        s += solid * vec3(0.30, 0.13, 0.03) * veil;
        vid = pow(pow(vid, vec3(2.2)) * (1.0 - solid) + s, vec3(1.0 / 2.2));
    }
    // A soft glow around the words being sung.
    float halo = textureLod(glow, uvG, 1.5).r * 0.5 + textureLod(glow, uvG, 3.0).r * 0.5;
    vid += vec3(0.70, 0.72, 0.66) * halo * 0.16 * (1.0 - hidden);

    // The phone: its screen shines on top of what little the dark glass reflects.
    if (hasPhone > 0.5) {
        q = phoneMap * vec3(uvG, 1.0);
        vec2 s = q.xy / q.z;
        vec2 edge = max(fwidth(s), 1e-4);
        vec2 near = smoothstep(-edge, edge, s) * smoothstep(-edge, edge, 1.0 - s);
        if (q.z > 0.0) {
            // A touch out of focus, like the dials but less, so the small text stays readable: an even
            // disc of samples, about 2.5 px across in the 1600 px picture.
            vec3 lit = vec3(0.0);
            for (int i = 0; i < 20; i++) {
                float a = float(i) * 2.39996;
                vec2 o = sqrt((float(i) + 0.5) / 20.0) * vec2(cos(a), sin(a)) * PHONE_BLUR;
                lit += textureLod(phone, clamp(s + o, 0.0, 1.0), 1.0).rgb;
            }
            vid += lit / 20.0 * near.x * near.y * 0.86;
            // A little of its light spills over its edge.
            vec2 off = (s - clamp(s, 0.0, 1.0)) * vec2(2.2, 1.0);
            vid += textureLod(phone, clamp(s, 0.02, 0.98), 6.0).rgb * 0.05 * exp(-dot(off, off) * 40.0) * (1.0 - near.x * near.y);
        }
    }
    // Bright light behind dirty glass scatters in it.
    vec2 glass = vec2(inCar.x * pictureAspect, inCar.y);
    // Glass is wherever the cabin (dashboard, cowl, wheel, pillars) isn't.
    float onGlass = hasMatte > 0.5 ? 1.0 - textureLod(matte, inCar, 0.0).a : smoothstep(0.30, 0.32, inCar.y);
    vec3 behind = textureLod(scene, uvG, 1.0).rgb * 0.6 + textureLod(scene, uvG, 3.0).rgb * 0.6;
    // (By brightness, not per channel: the warm walls would leave only their red.)
    float glare = dot(behind, vec3(0.2126, 0.7152, 0.0722));
    vec3 scatter = behind * smoothstep(0.2, 0.75, glare);
    vid += scatter * grime(glass) * 0.5 * onGlass;
    // The ceiling lamps passing overhead, reflected (via the dashboard top) in the lower glass: one
    // smooth sheen down each side that swells and drifts as they go by. The upper picture is
    // averaged over a tall, wide bell of samples, so no single lamp keeps a shape of its own.
    // Only warm light counts (red over blue): not the green signs or their white borders.
    float low = onGlass * smoothstep(0.60, 0.30, uvG.y);
    if (low > 0.001) {
        vec2 up = vec2(0.5 + (uvG.x - 0.5) * 0.92, 0.80 - (uvG.y - 0.31) * 0.5);
        float refl = 0.0, total = 0.0;
        for (int j = -4; j <= 4; j++) {
            for (int i = -3; i <= 3; i++) {
                vec2 o = vec2(float(i) / 3.0, float(j) / 4.0);
                float w = exp(-2.2 * dot(o, o));
                vec3 s = textureLod(scene, up + o * vec2(0.085, 0.2), 2.5).rgb;
                refl += w * max(s.r - 0.8 * s.b - 0.03, 0.0);
                total += w;
            }
        }
        vid += vec3(1.0, 0.72, 0.45) * (refl / total) * 0.34 * low;
    }
    // Laminated glass at a slant: each lamp leaves a faint second image just above itself.
    vec2 below = uvG - vec2(0.0, 0.006);
    vec3 lamp = max(textureLod(video, below, 1.0).rgb - 0.45, 0.0) * (1.0 - min(textureLod(signs, below, 1.0).a, 1.0));
    vid += lamp * 0.14 * onGlass;
    vid *= inside;

    float r = length(c / vec2(aspect, 1.0) * vec2(1.0, 0.8));
    vid *= mix(1.0, 0.6, smoothstep(0.32, 0.85, r));
    float n = hash(gl_FragCoord.xy + seed) + hash(gl_FragCoord.xy * 1.37 + seed * 1.91) - 1.0;
    float l = dot(vid, vec3(0.333));
    vid += n * 0.009 * (0.25 + sqrt(max(l, 0.0)));
    outColor = vec4(clamp(vid, 0.0, 1.0), 1.0);
}`;

// ---- the theme -------------------------------------------------------------------------------------

let fontReady = null;
function loadFont() {
    if (!fontReady) {
        fontReady = (async () => {
            if (typeof FontFace === "undefined") return;
            const sign = ["Tunnel Overpass", "600", "vendor/overpass/overpass-600-"];
            const lyric = ["Tunnel Montserrat", "900", "vendor/montserrat/montserrat-900-"];
            const faces = [
                [...sign, "latin", "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+2000-206F, U+20AC, U+2122, U+2212, U+FEFF, U+FFFD"],
                [...sign, "latin-ext", "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+1E00-1EFF, U+2C60-2C7F, U+A720-A7FF"],
                // (Where two have a letter, the later one is asked first.)
                [...lyric, "cyrillic-ext", "U+0460-052F, U+1C80-1C8A, U+20B4, U+2DE0-2DFF, U+A640-A69F, U+FE2E-FE2F"],
                [...lyric, "cyrillic", "U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116"],
                [...lyric, "vietnamese", "U+0102-0103, U+0110-0111, U+0128-0129, U+0168-0169, U+01A0-01A1, U+01AF-01B0, U+0300-0301, U+0303-0304, U+0308-0309, U+0323, U+0329, U+1EA0-1EF9, U+20AB"],
                [...lyric, "latin-ext", "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF"],
                [...lyric, "latin", "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD"],
            ];
            await Promise.all(faces.map(async ([name, weight, url, set, range]) => {
                try {
                    const f = new FontFace(name, `url(${url}${set}.woff2) format("woff2")`, { weight, unicodeRange: range });
                    document.fonts.add(await f.load());
                } catch (e) { /* the fallback fonts will do */ }
            }));
        })();
    }
    return fontReady;
}

export default class TunnelTheme {
    static id = "tunnel";
    static label = "Tunnel";
    static sublabel = "Night drive, lyrics on the ceiling";
    static light = false;
    static ownTransport = true; // the song, its buttons and the seek bar are on the phone

    constructor(root, { backend, requestRender, settings }) {
        this.b = backend;
        this.requestRender = requestRender;
        this.settings = settings;
        this.root = root;
        root.classList.add("theme-tunnel");
        root.replaceChildren();

        // Two of them: one is on show, the other waits at the loop's start and takes over at its end.
        // A browser's own looping stops for a few frames while it jumps back.
        this.video = this.makeVideo();
        this.spare = this.makeVideo();
        this.spare.classList.add("tunnel-spare");
        this.canvas = document.createElement("canvas");
        this.canvas.className = "theme-canvas";
        this.note = document.createElement("div");
        this.note.className = "tunnel-note";
        this.note.hidden = true;
        root.append(this.video, this.spare, this.canvas, this.note);

        // The phone's screen: drawn in 2D, shown by the lens pass, clickable.
        this.phoneCanvas = document.createElement("canvas");
        this.phoneCanvas.width = PHONE_W;
        this.phoneCanvas.height = PHONE_H;
        this.phonePen = this.phoneCanvas.getContext("2d");
        this.phoneKey = "";
        this.phoneHits = [];
        this.phoneMap = null;         // picture -> screen in the frame on show, row by row
        this.hover = "";
        this.pointer = null;          // where it is: the phone moves under it, too
        this.pressed = null;          // what was under it when it went down
        this.onMove = (e) => {
            this.pointer = { clientX: e.clientX, clientY: e.clientY };
            // Once the seek bar is held, it follows the pointer wherever that goes.
            if (this.pressed?.id === "seek") this.pressed.along = this.phoneAt(e, "seek")?.along ?? this.pressed.along;
            this.followPointer();
        };
        this.onLeave = () => { this.pointer = null; this.followPointer(); };
        this.onDown = (e) => {
            this.pressed = this.phoneAt(e);
            if (this.pressed?.id === "seek") {
                try { this.canvas.setPointerCapture(e.pointerId); } catch (err) { /* the click alone will do */ }
            }
        };
        this.onCancel = () => { this.pressed = null; };
        this.onUp = () => { setTimeout(this.onCancel, 0); };        // (after the click)
        this.onClick = (e) => {
            const b = this.b;
            const at = this.pressed || this.phoneAt(e);
            this.pressed = null;
            if (!at) return;
            const hit = at.id;
            e.stopPropagation();
            if (hit === "previous") b.previousTrack();
            else if (hit === "play") b.playPause();
            else if (hit === "next") b.nextTrack();
            else if (hit === "seek" && b.lengthNs > 0) b.seekToNs(b.lengthNs * at.along);
        };
        this.canvas.addEventListener("pointermove", this.onMove);
        this.canvas.addEventListener("pointerleave", this.onLeave);
        this.canvas.addEventListener("pointerdown", this.onDown);
        this.canvas.addEventListener("pointercancel", this.onCancel);
        this.canvas.addEventListener("pointerup", this.onUp);
        this.canvas.addEventListener("click", this.onClick);

        this.track = null;
        this.groups = [];
        this.lines = null;
        this.road = null;             // the signs standing on it (SignRoad)
        this.status = "";             // what the signs say when there are no lyrics
        this.statusNs = 0;            // since when (the video's time)
        this.words = new Map();       // the words' textures, by sign key
        this.cover = null;
        this.videoNs = 0;
        this.loops = 0;
        this.lastMedia = -1;
        this.lastFrame = -1;
        this.songKey = "";
        this.gl = null;
        this.alive = true;
        this.frameCb = 0;
        this.pool = [];

        try {
            this.setupGL();
        } catch (e) {
            console.warn("lovelylyrics: Tunnel theme cannot use WebGL2", e);
            this.gl = null;
        }
        if (!this.gl) this.root.classList.add("tunnel-plain");

        this.onVisibility = () => {
            if (this.video.error && !document.hidden) this.startVideo();
            else this.playOrPause();
            if (document.hidden) this.sound?.pause();
            else this.sound?.resume();
        };
        document.addEventListener("visibilitychange", this.onVisibility);
        // The car's sounds: a browser lets them start only after a click or a key.
        this.sound = null;
        this.onSetting = (e) => { if (e.detail === "tunnelSound" || e.detail === "tunnelEngine") this.applySound(); };
        this.settings?.addEventListener("change", this.onSetting);
        this.onGesture = () => this.sound?.resume();
        for (const k of ["pointerdown", "keydown"]) document.addEventListener(k, this.onGesture, true);
        this.failures = 0;
        this.failedAt = 0;
        this.retryTimer = 0;
        this.spareAsked = false;

        loadFont().then(() => { this.invalidateText(); this.phoneKey = ""; this.redraw(); });
        this.load();
    }

    makeVideo() {
        const v = document.createElement("video");
        v.className = "tunnel-video";
        v.muted = true;
        v.defaultMuted = true;
        v.playsInline = true;
        v.setAttribute("playsinline", "");
        v.preload = "auto";
        v.disablePictureInPicture = true;
        v.addEventListener("error", () => { if (v === this.video) this.videoFailed(); });
        v.addEventListener("timeupdate", () => {
            if (v === this.video && this.alive && v.duration - v.currentTime < SPARE_LEAD_S) this.prepareSpare();
        });
        v.addEventListener("ended", () => { if (v === this.video) this.nextLap(); });
        return v;
    }

    prepareSpare() {
        if (this.spareAsked) return;    // once a lap
        this.spareAsked = true;
        const s = this.spare;
        if (s.error || !s.getAttribute("src")) s.src = MEDIA + "tunnel.mp4";
        else if (s.currentTime > 0) s.currentTime = 0;
    }

    nextLap() {
        if (!this.alive) return;
        this.spareAsked = false;
        const s = this.spare;
        if (s.readyState >= 2 && !s.error && !s.seeking && s.currentTime === 0) {
            this.unwatchFrames();
            this.spare = this.video;
            this.video = s;
            this.video.classList.remove("tunnel-spare");
            this.spare.classList.add("tunnel-spare");
            this.spare.pause();
            this.watchFrames();
            this.playOrPause();
            this.onVideoFrame(0);   // it has this one already
        } else {
            this.video.currentTime = 0;
            this.playOrPause();
        }
    }

    async load() {
        try {
            const r = await fetch(MEDIA + "track.json");
            if (!r.ok) throw new Error("HTTP " + r.status);
            const track = await r.json();
            if (!track.path || !track.head) throw new Error("made for an older version");
            this.track = track;
            this.shutter = track.shutter * SIGN_SHUTTER;
        } catch (e) {
            console.warn("lovelylyrics: Tunnel track", e);
            this.showNote("The tunnel's track could not be loaded.");
            return;
        }
        if (!this.alive) return;
        const t = this.track;
        this.applySound();
        if (!this.road) this.road = new SignRoad(t.speed, (car, lyrics) => (lyrics
            ? leadAt(t, car, this.pictureTop(), t.section.ceilZ - CEILING_GAP - CEILING_DROP / 2) + CEILING_AHEAD : leadAt(t, car, this.pictureTop())));
        this.songKey = "";
        this.update();              // the song may have been here first
        if (this.gl) this.loadMatte();
        this.startVideo();
    }

    // Sets the video going, from where it was if it was on show already.
    startVideo() {
        const v = this.video;
        const at = v.currentTime || Math.max(0, this.lastMedia);
        clearTimeout(this.retryTimer);
        this.unwatchFrames();
        v.src = MEDIA + "tunnel.mp4";
        if (at > 0) v.currentTime = at;
        this.playOrPause();
        this.watchFrames();
    }

    // A browser drops the video when its graphics process restarts (the computer slept, the driver
    // was reset), and when the helper restarts in the middle of it. A few tries bring it back.
    videoFailed() {
        if (!this.alive || !this.track) return;
        const now = performance.now();
        if (now - this.failedAt > 60000) this.failures = 0;
        this.failedAt = now;
        if (this.failures >= 6) {
            this.showNote("The tunnel video could not be loaded.");
            return;
        }
        this.retryTimer = setTimeout(() => this.startVideo(), 250 * 2 ** this.failures++);
    }

    loadMatte() {
        const img = new Image();
        img.onload = () => {
            const gl = this.gl;
            if (!gl) return;
            gl.activeTexture(gl.TEXTURE2);
            gl.bindTexture(gl.TEXTURE_2D, this.matteTex);
            gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
            gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
            this.hasMatte = true;
        };
        img.src = MEDIA + "matte.png";
    }

    applySound() {
        const level = LEVELS[this.settings?.get("tunnelSound")] ?? 0;
        if (!this.track?.drive || !this.alive) return;
        if (!this.sound && level > 0) this.sound = new CarSound(this.track.drive, this.track.duration);
        this.sound?.setEngine(this.settings?.get("tunnelEngine") !== false);
        this.sound?.setLevel(level);
    }

    showNote(text) {
        this.note.textContent = text;
        this.note.hidden = false;
    }

    playOrPause() {
        if (!this.alive) return;
        if (document.hidden) {
            this.video.pause();
        } else {
            const p = this.video.play();
            if (p && p.catch) p.catch(() => {});
        }
    }

    watchFrames() {
        const v = this.video;
        if (v.requestVideoFrameCallback) {
            const cb = (now, meta) => {
                if (!this.alive) return;
                this.frameCb = v.requestVideoFrameCallback(cb);
                this.onVideoFrame(meta.mediaTime);
            };
            this.frameCb = v.requestVideoFrameCallback(cb);
        } else {
            // Older browsers: follow currentTime from animation frames.
            const tick = () => {
                if (!this.alive) return;
                this.frameCb = requestAnimationFrame(tick);
                if (v.readyState >= 2 && !v.paused) this.onVideoFrame(v.currentTime);
            };
            this.frameCb = requestAnimationFrame(tick);
        }
    }

    unwatchFrames() {
        const v = this.video;
        if (v.cancelVideoFrameCallback) v.cancelVideoFrameCallback(this.frameCb);
        else cancelAnimationFrame(this.frameCb);
    }

    destroy() {
        this.alive = false;
        clearTimeout(this.retryTimer);
        document.removeEventListener("visibilitychange", this.onVisibility);
        this.settings?.removeEventListener("change", this.onSetting);
        for (const k of ["pointerdown", "keydown"]) document.removeEventListener(k, this.onGesture, true);
        this.sound?.close();
        this.sound = null;
        this.canvas.removeEventListener("pointermove", this.onMove);
        this.canvas.removeEventListener("pointerleave", this.onLeave);
        this.canvas.removeEventListener("pointerdown", this.onDown);
        this.canvas.removeEventListener("pointercancel", this.onCancel);
        this.canvas.removeEventListener("pointerup", this.onUp);
        this.canvas.removeEventListener("click", this.onClick);
        this.unwatchFrames();
        for (const v of [this.video, this.spare]) {
            v.pause();
            v.removeAttribute("src");
            v.load();
        }
        const lose = this.gl && this.gl.getExtension("WEBGL_lose_context");
        if (lose) lose.loseContext();
        this.gl = null;
        this.root.classList.remove("theme-tunnel", "tunnel-plain");
        this.root.replaceChildren();
    }

    // The picture moves on the video's own clock; the main loop only keeps the song clock going.
    wantsFrames() { return false; }

    update() {
        const b = this.b;
        if (b.lines !== this.lines) {
            this.lines = b.lines;
            this.groups = songGroups(b.lines, this.track?.speed);
            this.songKey = "";
        }
        const key = [this.groups.length, b.title, b.artistsDisplay || b.artist].join("\u0000");
        if (key !== this.songKey && this.road) {
            this.songKey = key;
            this.status = "";
            this.road.show(songSigns(this.groups, this.track.speed), "", this.videoNs);
        }
        if (!this.gl) this.plainText();
    }

    // With no lyrics the signs say why, once that has lasted a moment.
    followStatus() {
        const text = this.b.lines.length ? "" : statusText(this.b);
        if (text !== this.status) {
            this.status = text;
            this.statusNs = this.videoNs;
            if (this.road.status) this.road.show(this.road.list, "", this.videoNs);
        }
        if (text && !this.road.status && this.videoNs - this.statusNs >= STATUS_WAIT_NS) this.road.show([], text, this.videoNs);
    }

    frame() {
        if (!this.gl) this.plainText();
    }

    invalidateText() {
        for (const w of this.words.values()) w.drawn = false;
    }

    // ---- GL ---------------------------------------------------------------------------------------

    setupGL() {
        const gl = createGL(this.canvas, { alpha: false });
        if (!gl) return;
        this.sign = program(gl, SIGN_FS, SIGN_VS);
        this.atLoc = gl.getAttribLocation(this.sign.program, "at");
        this.ceiling = program(gl, CEILING_FS, SIGN_VS);
        this.over = program(gl, OVER_FS, FULL_VS);
        this.small = program(gl, SCENE_FS, FULL_VS);
        this.final = program(gl, FINAL_FS, FULL_VS);

        this.fsVao = gl.createVertexArray();
        gl.bindVertexArray(this.fsVao);
        const fsBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, fsBuf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

        this.signVao = gl.createVertexArray();
        gl.bindVertexArray(this.signVao);
        this.signBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.signBuf);
        this.verts = new Float32Array(SAMPLES * 12 * 7);
        gl.bufferData(gl.ARRAY_BUFFER, this.verts.byteLength, gl.DYNAMIC_DRAW);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 28, 0);
        gl.enableVertexAttribArray(this.atLoc);
        gl.vertexAttribPointer(this.atLoc, 3, gl.FLOAT, false, 28, 16);
        gl.bindVertexArray(null);

        this.videoTex = texture(gl);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        this.phoneTex = texture(gl);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        this.phoneKey = "";
        this.matteTex = texture(gl);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
        this.hasMatte = false;
        this.dirtTex = texture(gl);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, DIRT_W, DIRT_H, 0, gl.RGBA, gl.UNSIGNED_BYTE, makeDirt());
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        gl.generateMipmap(gl.TEXTURE_2D);
        this.float = Boolean(gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float"));
        this.aniso = gl.getExtension("EXT_texture_filter_anisotropic");
        this.targets = null;
        this.words.clear();
        this.pool = [];
        this.gl = gl;

        if (!this.watchingLoss) {
            this.watchingLoss = true;
            this.canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
            this.canvas.addEventListener("webglcontextrestored", () => {
                try { this.setupGL(); } catch (err) { this.gl = null; }
                this.videoReady = false;
                if (!this.gl) this.root.classList.add("tunnel-plain");
                if (this.track && this.gl) this.loadMatte();
            });
        }
    }

    makeTarget(w, h, float, mips) {
        const gl = this.gl;
        const tex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, tex);
        const levels = mips ? Math.min(mips, Math.floor(Math.log2(Math.max(w, h))) + 1) : 1;
        gl.texStorage2D(gl.TEXTURE_2D, levels, float && this.float ? gl.RGBA16F : gl.RGBA8, w, h);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, mips ? gl.LINEAR_MIPMAP_LINEAR : gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, mips ? gl.LINEAR : gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        const fb = gl.createFramebuffer();
        gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
        const ok = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        if (!ok && !gl.isContextLost()) throw new Error("tunnel: framebuffer");
        return { tex, fb, w, h };
    }

    // The signs, somewhat finer than the screen, one sign while its blur
    // adds up, and two small ones: the words that glow, and the picture with the signs in it.
    ensureTargets(w, h) {
        const gl = this.gl;
        if (this.targets && this.targets.signs.w === w && this.targets.signs.h === h) return this.targets;
        if (this.targets) for (const t of Object.values(this.targets)) { gl.deleteTexture(t.tex); gl.deleteFramebuffer(t.fb); }
        this.targets = null;
        const qw = Math.max(1, Math.round(w / 4)), qh = Math.max(1, Math.round(h / 4));
        this.targets = {
            signs: this.makeTarget(w, h, true, 4),
            one: this.makeTarget(w, h, true, 0),
            glow: this.makeTarget(qw, qh, false, 5),
            scene: this.makeTarget(qw, qh, false, 7),
        };
        return this.targets;
    }

    // ---- per video frame -----------------------------------------------------------------------------

    onVideoFrame(mediaTime) {
        const track = this.track;
        if (!track || !this.gl || !this.road) return;
        if (mediaTime + track.duration / 2 < this.lastMedia) this.loops++;
        this.lastMedia = mediaTime;
        const f = Math.round(mediaTime * track.fps) % track.frames;
        this.lastFrame = f;
        this.videoNs = (this.loops * track.duration + f / track.fps) * SEC;
        this.sound?.follow(this.loops * track.duration + mediaTime);
        this.frameCover();
        this.followStatus();
        const b = this.b;
        this.road.step(this.videoNs, b.displayPosNs, b.clockRunning && b.lines.length > 0);
        this.render(f, true);
    }

    redraw() {
        if (this.lastFrame >= 0 && this.gl && this.track) this.render(this.lastFrame, false);
    }

    // Cover the canvas with the video, like object-fit: cover, but on a tall screen keep at least
    // MIN_WIDTH of the picture's width (the signs are wide) and let the night above and below be black.
    frameCover() {
        fitCanvas(this.canvas);
        const ca = this.canvas.width / this.canvas.height, va = this.track.width / this.track.height;
        const fx = Math.max(ca / va, MIN_WIDTH);
        this.cover = ca > va ? [1, va / ca] : [fx, fx * va / ca];
    }

    // The top edge of what is shown, 1 being the top of the video (through the lens).
    pictureTop() {
        return Math.min(1, (this.cover ? this.cover[1] * lensAt(this.canvas.width / this.canvas.height, 0, 0.5) : 1));
    }

    render(f, newFrame) {
        const gl = this.gl;
        const track = this.track;
        const video = this.video;
        if (video.readyState < 2 || gl.isContextLost()) return;
        this.frameCover();
        const cw = this.canvas.width, ch = this.canvas.height;
        const cabin = cabinAt(track, f);
        this.phoneMap = cabin.phone;
        this.followPointer();

        if (newFrame || !this.videoReady) {
            gl.activeTexture(gl.TEXTURE0);
            gl.bindTexture(gl.TEXTURE_2D, this.videoTex);
            gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
            gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, video);
            gl.generateMipmap(gl.TEXTURE_2D);
            this.videoReady = true;
        }

        const cover = this.cover;
        const ca = cw / ch, va = track.width / track.height;
        const shown = ca > va ? cw / track.width : ch / (track.height * cover[1]);
        const s = Math.max(0.5, Math.min(SIGN_SCALE, shown * SIGN_FINER));
        const targets = this.ensureTargets(Math.round(track.width * s), Math.round(track.height * s));
        this.drawSigns(f, targets);

        // ---- the small picture
        gl.bindVertexArray(this.fsVao);
        gl.bindFramebuffer(gl.FRAMEBUFFER, targets.scene.fb);
        gl.viewport(0, 0, targets.scene.w, targets.scene.h);
        gl.useProgram(this.small.program);
        const bind = (unit, tex) => { gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, tex); };
        bind(0, this.videoTex);
        bind(1, targets.signs.tex);
        bind(2, this.matteTex);
        gl.uniform1i(this.small.u.video, 0);
        gl.uniform1i(this.small.u.signs, 1);
        gl.uniform1i(this.small.u.matte, 2);
        gl.uniform2f(this.small.u.res, targets.scene.w, targets.scene.h);
        gl.uniform1f(this.small.u.hasMatte, this.hasMatte ? 1 : 0);
        gl.uniformMatrix3fv(this.small.u.cabinMap, true, cabin.matte);
        gl.drawArrays(gl.TRIANGLES, 0, 3);

        // ---- picture and signs through the lens
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, cw, ch);
        const u = this.final.u;
        gl.useProgram(this.final.program);
        this.drawPhone();
        bind(3, this.phoneTex);
        bind(4, targets.scene.tex);
        gl.generateMipmap(gl.TEXTURE_2D);
        bind(5, targets.glow.tex);
        gl.uniform1i(u.video, 0);
        gl.uniform1i(u.signs, 1);
        gl.uniform1i(u.matte, 2);
        gl.uniform1i(u.phone, 3);
        gl.uniform1i(u.scene, 4);
        gl.uniform1i(u.glow, 5);
        gl.uniform1f(u.hasPhone, 1);
        gl.uniformMatrix3fv(u.phoneMap, true, cabin.phone);
        gl.uniformMatrix3fv(u.cabinMap, true, cabin.matte);
        gl.uniform1f(u.pictureAspect, track.width / track.height);
        gl.uniform2f(u.res, cw, ch);
        gl.uniform2f(u.cover, cover[0], cover[1]);
        gl.uniform1f(u.aspect, ca);
        gl.uniform1f(u.zoom, lensZoom(ca));
        gl.uniform1f(u.seed, (f * 7.31) % 97);
        gl.uniform1f(u.hasMatte, this.hasMatte ? 1 : 0);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        gl.bindVertexArray(null);
    }

    // ---- the signs ---------------------------------------------------------------------------------------

    // The signs to draw in frame f, far to near, with everything the shader needs to know of them.
    signsInView(f) {
        const track = this.track;
        const B = track.board;
        const car = this.videoNs / SEC * track.speed;
        const ahead = this.loops * track.distance;
        const cam = cameraAt(track, f);
        const hw = B.width / 2, z0 = B.z - B.height / 2, z1 = B.z + B.height / 2;
        const top = this.pictureTop() * 1.02;
        const at = new Float64Array(4);
        const out = [];
        for (const s of this.road.up) {
            // Where it is seen, `df` frames from now: lyrics may hang ahead of their place (shownAhead).
            const placeAt = (df = 0) => {
                if (!s.group) return s.at - ahead;
                const c = car + df / track.fps * track.speed;
                return c + shownAhead(s.at - c) - ahead;
            };
            const dist = placeAt() + ahead - car;
            const alpha = this.road.alpha(s, car, this.videoNs);
            if (alpha < 0.004 || dist < 2) continue;
            const spotAt = (df) => {
                const r = roadAt(track, placeAt(df));
                return (x, z, d = 0) => [r.x + x * r.c - d * r.s, r.y + x * r.s + d * r.c, z];
            };
            const r = roadAt(track, placeAt()), spot = spotAt(0);
            if (s.group) {
                // Lyrics: not before their time, and gone when their far end has passed overhead.
                const song = this.sungness(s);
                if (song[0] <= 0 || song[3] <= 0) continue;
                const w = project(track, cam, spot(0, track.section.ceilZ - CEILING_GAP - CEILING_DROP, CEILING_RUN / 2), at, 0);
                if (w < 0.2 || at[1] / w > top) continue;
                out.push({ s, r, spot, spotAt, dist, alpha: alpha * song[3], stations: null, eye: cam.p,
                    pts: this.ceilingPoints(placeAt()), ptsAt: (df) => this.ceilingPoints(placeAt(df)) });
                continue;
            }
            // Passed overhead: nothing of it left in the picture.
            const low = [-1, 1].map((k) => { const w = project(track, cam, spot(k * hw, z0 - RIM, DEPTH), at, 0); return w > 0.2 ? at[1] / w : 9; });
            if (Math.min(...low) > top) continue;
            // Do the walls hide it? Most signs are in plain sight and need no checking per pixel.
            let stations = null;
            if (dist > 30) {
                const all = stationsTo(track, cam.p, car - ahead, s.at - ahead);
                const rooms = [];
                for (const x of [-hw - 0.3, 0, hw + 0.3]) for (const z of [z0, B.z, z1, track.section.ceilZ - 0.05]) rooms.push(sightRoom(track.section, all, cam.p, spot(x, z)));
                if (Math.max(...rooms) < -0.5) continue;
                if (Math.min(...rooms) < 0.3) stations = all;
            }
            out.push({ s, r, spot, spotAt, dist, alpha, stations, eye: cam.p });
        }
        return out.sort((a, b) => b.dist - a.dist);
    }

    // The corners of a piece of lyrics seen at `place` on the road: [place, across, along, 0]. Its top is
    // the end nearest the car, which is uppermost in the picture, so the rows read down and pass in the
    // order they are sung.
    ceilingPoints(place) {
        const hw = CEILING_W / 2, hd = CEILING_D / 2, top = this.track.section.ceilZ - CEILING_GAP;
        return [[-hw, -1], [hw, -1], [hw, 1], [-hw, 1]].map(([x, k]) => {
            const r = roadAt(this.track, place + k * CEILING_RUN / 2);
            return [[r.x + x * r.c, r.y + x * r.s, top - CEILING_DROP * (k + 1) / 2], x, k * hd, 0];
        });
    }

    // Puts a sign's two faces into the vertex buffer once per camera: the plate with its hangers,
    // and the bottom of the box behind it. Returns the number of vertices and the pixels they cover.
    signVerts(v, cams, w, h) {
        const track = this.track;
        const B = track.board;
        const z0 = B.z - B.height / 2 - RIM;
        const m = 0.02 + 3 * 2 * track.tanHalfX * v.dist / w;       // room for soft edges: three pixels
        const hw = B.width / 2 + RIM + m, under = !v.pts && v.dist < 60;
        const ceil = track.section.ceilZ;
        const pts = v.pts || [[-hw, ceil, 0], [hw, ceil, 0], [hw, z0 - m, 0], [-hw, z0 - m, 0]].map(([x, z]) => [v.spot(x, z), x, z, 0]);
        if (under) for (const [x, d] of [[-hw, 0], [hw, 0], [hw, DEPTH], [-hw, DEPTH]]) pts.push([v.spot(x, z0, d), x, z0, 1]);
        const order = under ? [0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7] : [0, 1, 2, 0, 2, 3];
        const clip = new Float64Array(pts.length * 4);
        const verts = this.verts;
        let n = 0, x0 = 1, x1 = -1, y0 = 1, y1 = -1;
        for (const cam of cams) {
            const at = v.ptsAt ? v.ptsAt(cam.df) : pts;
            at.forEach((p, k) => {
                const d = Math.max(0.1, project(track, cam, p[0], clip, k * 4));
                if (d < 1) { x0 = -1; x1 = y1 = 1; return; }       // beside or behind the camera
                x0 = Math.min(x0, clip[k * 4] / d); x1 = Math.max(x1, clip[k * 4] / d);
                y0 = Math.min(y0, clip[k * 4 + 1] / d); y1 = Math.max(y1, clip[k * 4 + 1] / d);
            });
            for (const k of order) {
                for (let i = 0; i < 4; i++) verts[n++] = clip[k * 4 + i];
                verts[n++] = at[k][1];
                verts[n++] = at[k][2];
                verts[n++] = at[k][3];
            }
        }
        const px = (c, size) => Math.max(0, Math.min(size, Math.round((c + 1) / 2 * size)));
        const bx = px(x0, w), by = px(y0, h);
        return { count: n / 7, n, box: [Math.max(0, bx - 1), Math.max(0, by - 1), px(x1, w) - bx + 2, px(y1, h) - by + 2] };
    }

    // How many camera poses across the shutter a sign needs: one per pixel and a half it moves.
    stepsFor(v, f, w) {
        if (!this.float) return 1;      // too few shades to add up a blur in
        const track = this.track;
        const at = new Float64Array(8);
        const open = cameraAt(track, f - this.shutter / 2), shut = cameraAt(track, f + this.shutter / 2);
        let far = 0;
        // (Of lyrics only the part still in the picture counts: the near end may be beside the car.)
        const points = (spot) => v.pts ? [-1, 1].map((x) => spot(x * CEILING_W / 2, track.section.ceilZ - CEILING_GAP - CEILING_DROP / 2, Math.max(0, 11 - v.dist)))
            : [-1, 1].flatMap((x) => [-1, 1].map((z) => spot(x * track.board.width / 2, track.board.z + z * track.board.height / 2)));
        const first = points(v.spotAt(-this.shutter / 2)), last = points(v.spotAt(this.shutter / 2));
        for (let i = 0; i < first.length; i++) {
            const a = project(track, open, first[i], at, 0), b = project(track, shut, last[i], at, 4);
            far = Math.max(far, Math.hypot(at[0] / a - at[4] / b, (at[1] / a - at[5] / b) * track.height / track.width) * w / 2);
        }
        return far < 0.7 ? 1 : Math.max(3, Math.min(v.pts ? CEILING_SAMPLES : SAMPLES, Math.ceil(far / (v.pts ? 2.5 : 1.5)) + 1));
    }

    drawSigns(f, targets) {
        const gl = this.gl;
        const track = this.track;
        const { signs, one, glow } = targets;
        const { w, h } = signs;
        gl.clearColor(0, 0, 0, 0);
        gl.bindFramebuffer(gl.FRAMEBUFFER, glow.fb);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.bindFramebuffer(gl.FRAMEBUFFER, signs.fb);
        gl.clear(gl.COLOR_BUFFER_BIT);
        const view = this.road ? this.signsInView(f) : [];
        this.inView = view.length;
        // Make the words ready first: that changes textures and buffers.
        gl.activeTexture(gl.TEXTURE6);
        for (const v of view) v.tex = this.wordsTexture(v.s);
        this.freeWords();
        if (view.length) {
            const B = track.board, S = track.section;
            const u = this.sign.u;
            const camsFor = new Map();
            const cams = (n) => {
                if (!camsFor.has(n)) camsFor.set(n, Array.from({ length: n }, (_, i) => {
                    const df = this.shutter * ((i + 0.5) / n - 0.5);
                    return Object.assign(cameraAt(track, f + df), { df });
                }));
                return camsFor.get(n);
            };
            gl.useProgram(this.sign.program);
            gl.uniform1i(u.words, 6);
            gl.uniform1i(u.dirt, 7);
            gl.activeTexture(gl.TEXTURE7);
            gl.bindTexture(gl.TEXTURE_2D, this.dirtTex);
            gl.uniform4f(u.plate, B.width / 2, B.height / 2, B.z, S.ceilZ);
            gl.uniform4f(u.inner, B.borderInset, B.borderInset + B.border, B.width / 2 - B.textInset, B.height / 2 - B.textInset);
            gl.uniform4f(u.wall, S.wallX, S.wallTop, S.ceilX, S.ceilZ);
            for (const [name, c] of [["green", GREEN], ["greenDark", GREEN_DARK], ["border", BORDER], ["ink", INK], ["steel", STEEL], ["back", BACK]]) {
                gl.uniform3fv(u[name], c.map((x) => x ** 2.2));
            }
            const c = this.ceiling.u;
            gl.useProgram(this.ceiling.program);
            gl.uniform1i(c.words, 6);
            gl.uniform2f(c.area, CEILING_W / 2, CEILING_D / 2);
            gl.uniform3fv(c.light, CEILING_LIGHT);
            gl.useProgram(this.over.program);
            gl.uniform1i(this.over.u.one, 5);
            gl.enable(gl.BLEND);
            for (const v of view) {
                const steps = this.stepsFor(v, f, w);
                const g = this.signVerts(v, cams(steps), w, h);
                if (g.box[2] <= 2 || g.box[3] <= 2) continue;
                const kind = v.pts ? this.ceiling : this.sign;
                gl.useProgram(kind.program);
                gl.bindVertexArray(this.signVao);
                gl.bindBuffer(gl.ARRAY_BUFFER, this.signBuf);
                gl.bufferSubData(gl.ARRAY_BUFFER, 0, this.verts, 0, g.n);
                gl.activeTexture(gl.TEXTURE6);
                gl.bindTexture(gl.TEXTURE_2D, v.tex);
                const song = this.sungness(v.s);
                if (!v.pts) gl.uniform2f(kind.u.spot, v.s.seed, v.s.seed * 7.13);
                if (v.pts) {
                    gl.uniform2f(c.song, song[0], song[1]);
                    gl.uniform1f(c.glowOnly, 0);
                } else {
                    gl.uniform3fv(u.song, song.slice(0, 3));
                    // The light of the place: the lamps before the sign, and a little from our headlights.
                    const L = track.lamps;
                    const lamp = (((v.s.at - L.offset) % L.step) + L.step) % L.step;
                    const place = 1 + 0.06 * Math.cos(2 * Math.PI * (lamp / L.step - 0.2));
                    const ours = 0.10 * Math.exp(-Math.max(0, v.dist - 10) / 22);
                    gl.uniform4f(u.light, (place + ours) * SIGN_LIGHT, Math.max(0.6, lamp), lamp + L.step, 0);
                    gl.uniform1i(u.stations, v.stations ? STATIONS : 0);
                    if (v.stations) {
                        gl.uniform4fv(u.road, v.stations.flat());
                        gl.uniform4f(u.base, v.r.x - v.eye[0], v.r.y - v.eye[1], v.r.c, v.r.s);
                        gl.uniform1f(u.eyeZ, v.eye[2]);
                    }
                }
                if (steps === 1) {
                    // It hardly moves: straight onto the others.
                    gl.bindFramebuffer(gl.FRAMEBUFFER, signs.fb);
                    gl.viewport(0, 0, w, h);
                    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
                    gl.uniform1f(kind.u.weight, v.alpha);
                    gl.drawArrays(gl.TRIANGLES, 0, g.count);
                } else {
                    gl.bindFramebuffer(gl.FRAMEBUFFER, one.fb);
                    gl.viewport(0, 0, w, h);
                    gl.enable(gl.SCISSOR_TEST);
                    gl.scissor(...g.box);
                    gl.clear(gl.COLOR_BUFFER_BIT);
                    gl.blendFunc(gl.ONE, gl.ONE);
                    gl.uniform1f(kind.u.weight, 1 / steps);
                    gl.drawArrays(gl.TRIANGLES, 0, g.count);
                    gl.bindFramebuffer(gl.FRAMEBUFFER, signs.fb);
                    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
                    gl.useProgram(this.over.program);
                    gl.uniform1f(this.over.u.alpha, v.alpha);
                    gl.activeTexture(gl.TEXTURE5);
                    gl.bindTexture(gl.TEXTURE_2D, one.tex);
                    gl.bindVertexArray(this.fsVao);
                    gl.drawArrays(gl.TRIANGLES, 0, 3);
                    gl.disable(gl.SCISSOR_TEST);
                    gl.bindTexture(gl.TEXTURE_2D, null);
                }
                // The words being sung, for their glow: small, and one pose is enough.
                gl.useProgram(kind.program);
                gl.bindVertexArray(this.signVao);
                gl.bindFramebuffer(gl.FRAMEBUFFER, glow.fb);
                gl.viewport(0, 0, glow.w, glow.h);
                if (v.pts) gl.uniform1f(c.glowOnly, 1);
                else gl.uniform4f(u.light, 1, 1, 1, 1);
                gl.uniform1f(kind.u.weight, v.alpha);
                const each = g.count / steps;
                gl.drawArrays(gl.TRIANGLES, Math.floor(steps / 2) * each, each);
            }
            gl.disable(gl.BLEND);
            gl.bindVertexArray(null);
        }
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_2D, signs.tex);
        gl.generateMipmap(gl.TEXTURE_2D);
        gl.activeTexture(gl.TEXTURE5);
        gl.bindTexture(gl.TEXTURE_2D, glow.tex);
        gl.generateMipmap(gl.TEXTURE_2D);
    }

    // How far a sign's group is sung: for the shaders, see `song` there; last, whether it is its turn.
    sungness(s) {
        const g = s.group;
        if (!g) return [-1, 1, 0, 1];
        // One that is fading out keeps the light it had: the song is somewhere else by now.
        if (s.gone === null || !s.song) {
            const span = g.endNs - g.startNs;
            const pos = this.b.displayPosNs;
            s.song = [(pos - g.startNs) / span, WORD_IN_NS / span, 0, clamp01((pos - s.from) / WORD_IN_NS)];
        }
        return s.song;
    }

    // What a sign says, as words for drawWords().
    wordsOn(s) {
        const g = s.group;
        if (g) return g.words.map((w) => ({ ...w, text: w.text.toUpperCase(), start: (w.startNs - g.startNs) / (g.endNs - g.startNs) }));
        return s.text.split(/\s+/).filter(Boolean).map((text) => ({ text, bg: false, glue: false, start: 0 }));
    }

    // Signs with the same words share a texture.
    wordsTexture(s) {
        const key = s.group || s.text;
        let entry = this.words.get(key);
        if (!entry) {
            entry = { tex: this.pool.pop() || this.newTexture(), drawn: false };
            this.words.set(key, entry);
        }
        entry.used = true;
        if (entry.drawn) return entry.tex;
        const gl = this.gl;
        const B = this.track.board;
        const W = TEX_W, H = Math.round(TEX_W * (s.group ? CEILING_H / CEILING_W : (B.height - 2 * B.textInset) / (B.width - 2 * B.textInset)));
        if (!this.paper) {
            this.paper = document.createElement("canvas");
            this.pen = this.paper.getContext("2d");
        }
        if (this.paper.width !== W) this.paper.width = W;
        if (this.paper.height !== H) this.paper.height = H;
        if (s.group) drawLyrics(this.pen, W, H, this.wordsOn(s), s.group.order);
        else drawWords(this.pen, W, H, this.wordsOn(s));
        gl.bindTexture(gl.TEXTURE_2D, entry.tex);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, this.paper);
        gl.generateMipmap(gl.TEXTURE_2D);
        entry.drawn = true;
        return entry.tex;
    }

    newTexture() {
        const gl = this.gl;
        const tex = texture(gl);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        if (this.aniso) gl.texParameterf(gl.TEXTURE_2D, this.aniso.TEXTURE_MAX_ANISOTROPY_EXT, Math.min(8, gl.getParameter(this.aniso.MAX_TEXTURE_MAX_ANISOTROPY_EXT)));
        return tex;
    }

    // Textures nothing in view has used go back for the next signs.
    freeWords() {
        for (const [key, entry] of this.words) {
            if (!entry.used) {
                this.words.delete(key);
                this.pool.push(entry.tex);
            }
            entry.used = false;
        }
    }

    // ---- the phone -------------------------------------------------------------------------------------

    // An OLED screen: pure black, and on it only the song, the artist, three buttons and the seek bar.
    drawPhone() {
        const b = this.b;
        const title = b.hasTrack ? b.title || "Unknown song" : "No song playing";
        const x0 = 60, x1 = PHONE_W - 60, barY = 340;
        // The song on the left and its buttons on the right, in one row; the seek bar below.
        const rowY = 168, buttonsX = x1 - 218, buttonW = 100, buttonH = 256;    // (big: the phone shakes)
        const textW = buttonsX - buttonW / 2 - x0;
        const held = this.pressed?.id === "seek" ? this.pressed.along : null;
        const played = held ?? (b.lengthNs > 0 ? Math.min(1, Math.max(0, b.audioPosNs / b.lengthNs)) : 0);
        const x = Math.round(x0 + (x1 - x0) * played);
        const artist = b.hasTrack ? b.artistsDisplay || b.artist || "" : "";
        const key = [title, artist, x, b.isPlaying, this.hover, b.hasTrack].join("\u0000");
        if (key === this.phoneKey) return;
        this.phoneKey = key;
        const g = this.phonePen;
        g.fillStyle = "#000";
        g.fillRect(0, 0, PHONE_W, PHONE_H);

        g.textAlign = "left";
        g.textBaseline = "alphabetic";
        g.fillStyle = "#fff";
        g.font = `600 46px ${FONT}`;
        // (Baselines: the two lines together, or the title alone, are centred on rowY.)
        g.fillText(fit(g, title, textW), x0, artist ? rowY - 8 : rowY + 16);
        if (artist) {
            g.fillStyle = "#9a9a9a";
            g.font = `500 36px ${FONT}`;
            g.fillText(fit(g, artist, textW), x0, rowY + 42);
        }

        const bar = (to, r, color) => {
            g.fillStyle = color;
            g.beginPath();
            g.roundRect(x0, barY - r, Math.max(2 * r, to - x0), 2 * r, r);
            g.fill();
        };
        const grown = this.hover === "seek" || held !== null;
        bar(x1, grown ? 6 : 4, "#3a3a3a");
        if (b.lengthNs > 0) {
            bar(x, grown ? 6 : 4, "#fff");
            g.beginPath();
            g.arc(x, barY, grown ? 17 : 12, 0, 2 * Math.PI);
            g.fill();
        }
        const hits = [{ id: "seek", x: x0 - 40, y: barY - 42, w: x1 - x0 + 80, h: 140, from: x0, to: x1 }];

        const icon = (id, cx, draw) => {
            g.fillStyle = !b.hasTrack ? "#555" : this.hover === id ? "#fff" : "#d2d2d2";
            g.save();
            g.translate(cx, rowY);
            draw();
            g.restore();
            hits.push({ id, x: cx - buttonW / 2, y: rowY - buttonH / 2, w: buttonW, h: buttonH });
        };
        const tri = (tx, dir, h) => { g.beginPath(); g.moveTo(tx, -h); g.lineTo(tx + dir * h * 1.5, 0); g.lineTo(tx, h); g.closePath(); g.fill(); };
        // Right-aligned: the last one's bar ends where the seek bar does.
        icon("previous", buttonsX, () => { g.fillRect(-18, -17, 6, 34); tri(15, -1, 17); });
        icon("play", x1 - 118, () => {
            if (b.isPlaying) { g.fillRect(-15, -22, 10, 44); g.fillRect(5, -22, 10, 44); }
            else tri(-14, 1, 22);
        });
        icon("next", x1 - 18, () => { tri(-15, 1, 17); g.fillRect(12, -17, 6, 34); });
        this.phoneHits = hits;

        const gl = this.gl;
        if (!gl) return;
        gl.activeTexture(gl.TEXTURE3);
        gl.bindTexture(gl.TEXTURE_2D, this.phoneTex);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, this.phoneCanvas);
        gl.generateMipmap(gl.TEXTURE_2D);
    }

    followPointer() {
        const h = this.pressed?.id === "seek" ? "seek" : this.pointer ? this.phoneTarget(this.pointer) : "";
        if (h === this.hover) return;
        this.hover = h;
        this.canvas.style.cursor = h ? "pointer" : "";
    }

    // What on the phone is under the pointer: the same lens and framing as the shader, backwards.
    phoneTarget(e) { return this.phoneAt(e)?.id || ""; }

    // `held` is what is being dragged: that one, wherever the pointer is.
    phoneAt(e, held = "") {
        const M = this.phoneMap;
        if (!this.cover || !M) return null;
        const r = this.canvas.getBoundingClientRect();
        const aspect = r.width / r.height;
        const cx = ((e.clientX - r.left) / r.width - 0.5) * aspect;
        const cy = 0.5 - (e.clientY - r.top) / r.height;
        const k = lensAt(aspect, cx, cy);
        const u = (cx * k / aspect) * this.cover[0] + 0.5;
        const v = (cy * k) * this.cover[1] + 0.5;
        const w = M[6] * u + M[7] * v + M[8];
        const x = (M[0] * u + M[1] * v + M[2]) / w * PHONE_W;
        const y = (1 - (M[3] * u + M[4] * v + M[5]) / w) * PHONE_H;
        for (const h of this.phoneHits) {
            if (h.id === held || (!held && x >= h.x && x <= h.x + h.w && y >= h.y && y <= h.y + h.h)) {
                return { id: h.id, along: h.to ? Math.min(1, Math.max(0, (x - h.from) / (h.to - h.from))) : 0 };
            }
        }
        return null;
    }

    // ---- without WebGL: the video and the current group as plain text --------------------------------------

    plainText() {
        const b = this.b;
        let text = "";
        if (b.lines.length === 0) text = statusText(b);
        else {
            const g = this.groups[firstAfter(this.groups, b.displayPosNs, (x) => x.startNs) - 1];
            if (g && b.displayPosNs < g.endNs) text = g.words.map((w) => (w.glue ? "" : " ") + w.text).join("").trim();
        }
        if (this.note.textContent !== text) this.note.textContent = text;
        this.note.hidden = !text;
        this.note.classList.toggle("tunnel-lyric", b.lines.length > 0);
        if (this.video.paused && this.video.src) this.playOrPause();
    }
}

// The 3x3 matrix (row by row) that takes the unit square to a quad in the picture: corners are top
// left, top right, bottom right, bottom left, with y up in both (Heckbert).
export function unitToQuad([tl, tr, br, bl]) {
    const [x0, y0] = bl, [x1, y1] = br, [x2, y2] = tr, [x3, y3] = tl;
    const dx1 = x1 - x2, dx2 = x3 - x2, sx = x0 - x1 + x2 - x3;
    const dy1 = y1 - y2, dy2 = y3 - y2, sy = y0 - y1 + y2 - y3;
    const den = dx1 * dy2 - dx2 * dy1;
    const g = (sx * dy2 - dx2 * sy) / den, h = (dx1 * sy - sx * dy1) / den;
    return [x1 - x0 + g * x1, x3 - x0 + h * x3, x0, y1 - y0 + g * y1, y3 - y0 + h * y3, y0, g, h, 1];
}

// ... and the one that takes it back.
export function quadToUnit(quad) {
    const [a, b, c, d, e, f, g, h] = unitToQuad(quad);
    const m = [e - f * h, c * h - b, b * f - c * e, f * g - d, a - c * g, c * d - a * f, d * h - e * g, b * g - a * h, a * e - b * d];
    const det = a * m[0] + b * m[3] + c * m[6];
    return m.map((v) => v / det);
}

function times(a, b) {
    return a.map((_, i) => { const r = i - i % 3, c = i % 3; return a[r] * b[c] + a[r + 1] * b[c + 3] + a[r + 2] * b[c + 6]; });
}

function fit(g, text, width) {
    if (g.measureText(text).width <= width) return text;
    let t = Array.from(text);
    while (t.length > 1 && g.measureText(t.join("") + "…").width > width) t.pop();
    return t.join("").trimEnd() + "…";
}

// Lays the words out on a sign: one to three centred rows, as big as they fit. Red = ink, green =
// when the word is sung (0 at the start of the group, 1 at its end), so the shader can light it.
function drawWords(g, W, H, words) {
    g.clearRect(0, 0, W, H);
    const pad = W * 0.03;
    const maxW = W - 2 * pad;
    const gap = (w, i, px) => (i && !w.glue ? px * 0.28 : 0);
    const size = (w, px) => (w.bg ? px * 0.72 : px);
    const widthOf = (row, px) => {
        let x = 0;
        row.forEach((w, i) => {
            g.font = `600 ${size(w, px)}px ${FONT}`;
            x += g.measureText(w.text).width + gap(w, i, px);
        });
        return x;
    };
    // Try 1, 2, 3 rows with the font size each allows; keep the biggest text.
    let best = null;
    for (let rows = 1; rows <= Math.min(3, words.length); rows++) {
        const pxMax = H * (rows === 1 ? 0.7 : rows === 2 ? 0.43 : 0.3);
        // Balanced split: the one whose widest row is narrowest.
        const splits = rows === 1 ? [[words]] : splitRows(words, rows);
        for (const split of splits) {
            const widest = Math.max(...split.map((r) => widthOf(r, pxMax)));
            const px = Math.min(pxMax, pxMax * maxW / Math.max(1, widest));
            if (!best || px > best.px * 1.02) best = { px, split };
        }
        if (best && best.px >= pxMax * 0.98) break;
    }
    if (!best) return;
    const { px, split } = best;
    const lineH = px * 1.08;
    let y = (H - lineH * split.length) / 2 + lineH * 0.5;
    g.textBaseline = "middle";
    g.textAlign = "left";
    for (const row of split) {
        const width = widthOf(row, px);
        const back = row.some((w) => RTL.test(w.text));
        let x = (W - width) / 2;
        row.forEach((w, i) => {
            g.font = `600 ${size(w, px)}px ${FONT}`;
            const own = g.measureText(w.text).width;
            x += gap(w, i, px);
            g.fillStyle = `rgb(255, ${Math.round(clamp01(w.start) * 255)}, 0)`;
            // Overpass sits a little high in its box; nudge it to the visual middle.
            g.fillText(w.text, back ? W - x - own : x, y + px * 0.06);
            x += own;
        });
        y += lineH;
    }
}

// Where the words of a piece of lyrics go on a W x H patch of ceiling: [{text, start, x, y, px}], y
// being the baseline. Not centred like a sign, but loose: one to three rows of uneven size, each
// starting somewhere else, often from the middle. `order` is the piece's number in the song: the same
// piece always looks the same, and the next one starts well away from it. `em(text)` is a text's
// width at size 1.
const CAP = 0.7;                        // height of a capital
export function layLyrics(words, order, W, H, em) {
    if (!words.length) return [];
    let seed = (order + 1) * 48271 % 2147483647;
    const rnd = () => (seed = seed * 48271 % 2147483647) / 2147483647;
    rnd();
    const size = (w) => (w.bg ? 0.75 : 1);
    const gap = (w, i) => (i && !w.glue ? 0.26 : 0);
    const wide = (row) => row.reduce((x, w, i) => x + gap(w, i) + em(w.text) * size(w), 0);
    // Every way to break it, with the uneven sizes its rows would get, as big as fits.
    const ways = [[words], ...splitRows(words, 2), ...(words.length > 2 ? splitRows(words, 3) : [])]
        .filter((rows) => rows.length === 1 || rows.every((row, i) => !i || !row[0].glue || WIDE.test(row[0].text)))
        .map((rows) => {
            const scale = rows.map(() => 0.78 + 0.22 * rnd());
            const tall = scale.reduce((h, k) => h + k * CAP, 0) + 0.26 * (rows.length - 1);
            // A long word may take the whole width; otherwise there is room left to move about.
            const px = Math.min(...rows.map((row, i) => W * (row.length > 1 ? 0.94 : 0.76) / (wide(row) * scale[i])), H * 0.8 / tall, H * 0.66);
            return { rows, scale, px, tall: tall * px };
        });
    // Any of those that stay big will do, but mostly one with rows.
    const most = Math.max(...ways.map((w) => w.px * (w.rows.length > 1 ? 1 : 0.8)));
    let good = ways.filter((w) => w.px >= most * 0.72);
    const broken = good.filter((w) => w.rows.length > 1);
    if (broken.length && rnd() < 0.75) good = broken;
    const { rows, scale, px, tall } = good[Math.floor(rnd() * good.length)];

    const out = [];
    let at = (order * 0.618034 + 0.07) % 1;         // steps that never settle into a pattern
    let top = H * 0.12 + (H * 0.84 - tall) * rnd();
    rows.forEach((row, i) => {
        const p = px * scale[i], width = wide(row) * p, room = W * 0.98 - width;
        let x = W * 0.01 + room * at;
        if (Math.abs(at - 0.5) < 0.2 && width < W * 0.48) x = W / 2;   // from half the line
        at = (at + 0.35 + 0.3 * rnd()) % 1;
        const y = top + CAP * p;
        top = y + 0.26 * px;
        const back = row.some((w) => RTL.test(w.text));
        let along = 0;
        row.forEach((w, k) => {
            along += gap(w, k) * p;
            const own = em(w.text) * size(w) * p;
            out.push({ text: w.text, start: w.start, x: back ? x + width - along - own : x + along, y, px: p * size(w), width: own });
            along += own;
        });
    });
    return out;
}

// The same two colours as drawWords().
function drawLyrics(g, W, H, words, order) {
    const font = (px) => `900 ${px}px ${LYRIC_FONT}`;
    g.clearRect(0, 0, W, H);
    g.textBaseline = "alphabetic";
    g.textAlign = "left";
    const em = (text) => { g.font = font(100); return g.measureText(text).width / 100; };
    for (const w of layLyrics(words, order, W, H, em)) {
        g.font = font(w.px);
        g.fillStyle = `rgb(255, ${Math.round(clamp01(w.start) * 255)}, 0)`;
        g.fillText(w.text, w.x, w.y);
    }
}

function splitRows(words, rows) {
    const n = words.length;
    const out = [];
    if (rows === 2) {
        for (let i = 1; i < n; i++) out.push([words.slice(0, i), words.slice(i)]);
    } else {
        for (let i = 1; i < n - 1; i++) {
            for (let j = i + 1; j < n; j++) out.push([words.slice(0, i), words.slice(i, j), words.slice(j)]);
        }
    }
    return out;
}

// The dirt on the plates, in a tile that repeats. Red: uneven paint, green: dirt that ran down,
// blue: specks.
const DIRT_W = 512, DIRT_H = 256;
function makeDirt() {
    const rnd = (x, y, k) => {
        const n = Math.sin(x * 127.1 + y * 311.7 + k * 74.7) * 43758.5453;
        return n - Math.floor(n);
    };
    const ease = (t) => t * t * (3 - 2 * t);
    const noise = (u, v, nx, ny, k) => {
        const x = u * nx, y = v * ny, i = Math.floor(x), j = Math.floor(y), a = ease(x - i), b = ease(y - j);
        const at = (p, q) => rnd((i + p) % nx, (j + q) % ny, k);
        return lerp(lerp(at(0, 0), at(1, 0), a), lerp(at(0, 1), at(1, 1), a), b);
    };
    const out = new Uint8Array(DIRT_W * DIRT_H * 4);
    for (let y = 0; y < DIRT_H; y++) {
        for (let x = 0; x < DIRT_W; x++) {
            const u = x / DIRT_W, v = y / DIRT_H, o = (y * DIRT_W + x) * 4;
            const blots = noise(u, v, 6, 4, 1) * 0.5 + noise(u, v, 14, 9, 2) * 0.3 + noise(u, v, 40, 26, 3) * 0.2;
            const runs = noise(u, v, 90, 2, 4) * 0.6 + noise(u, v, 34, 3, 5) * 0.4;
            const specks = Math.max(0, noise(u, v, 128, 64, 6) - 0.93) / 0.07;
            out[o] = blots * 255;
            out[o + 1] = clamp01((runs - 0.45) * 2.2) * 255;
            out[o + 2] = specks * 255;
            out[o + 3] = 255;
        }
    }
    return out;
}
