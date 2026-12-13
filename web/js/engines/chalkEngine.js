// Ported from ilovelyrics (GPL-3.0), commit ca7535b: package/contents/ui/ChalkEngine.js. Only the QML module lines changed.
import * as Doodles from "./chalkDoodles.js";

// Drawing engine of the "Chalk" full-screen theme: a hand-lettered single-stroke
// alphabet, the warps ("expressions") that bend it, and the phrase layouts.
//
// Letters are center-line strokes, not font outlines, so a word can be stretched,
// bent or squashed while the chalk line keeps an even width. Everything is a pure
// function of (phrase, position): seeking and pausing need no special handling.

// ---- alphabet ---------------------------------------------------------------
// y: 0 = cap line, 1 = baseline. "L" = straight segments, "C" = smooth curve
// through the points. First entry is the advance width.
const G = {
    "A": [.60, ["L", 0,1, .29,0, .61,1], ["L", .10,.66, .52,.60]],
    "B": [.54, ["L", .07,.02, .04,1], ["C", .0,.06, .26,-.02, .46,.13, .37,.38, .10,.47], ["C", .10,.47, .42,.48, .55,.72, .38,.95, .04,1]],
    "C": [.55, ["C", .54,.14, .37,0, .13,.16, .01,.52, .12,.88, .35,1, .56,.85]],
    "D": [.58, ["L", .07,.03, .04,1], ["C", 0,.05, .30,.01, .56,.24, .57,.62, .34,.92, .04,1]],
    "E": [.50, ["L", .50,-.03, .08,.04, .04,.97, .52,.91], ["L", .06,.51, .42,.44]],
    "F": [.48, ["L", .52,-.03, .07,.04, .05,1], ["L", .06,.50, .42,.43]],
    "G": [.62, ["C", .56,.15, .38,0, .13,.14, .01,.52, .12,.89, .36,1, .56,.86, .60,.60], ["L", .34,.61, .66,.57]],
    "H": [.58, ["L", .05,-.02, .07,1], ["L", .54,0, .55,1.02], ["L", .07,.54, .54,.46]],
    "I": [.14, ["L", .08,0, .07,1]],
    "J": [.50, ["L", .12,.04, .58,0], ["C", .37,.02, .38,.45, .34,.84, .18,1, 0,.84]],
    "K": [.54, ["L", .06,0, .05,1], ["C", .52,.0, .28,.30, .07,.56], ["C", .20,.46, .36,.72, .58,1.01]],
    "L": [.46, ["L", .08,0, .04,.98, .49,.94]],
    "M": [.76, ["L", .02,1, .12,.02, .37,.68, .64,0, .76,1]],
    "N": [.58, ["L", .04,1, .07,.01, .50,1, .56,-.02]],
    "O": [.64, ["C", .40,.01, .14,.13, .01,.52, .12,.89, .33,1, .55,.87, .64,.48, .55,.13, .37,.0, .24,.04]],
    "P": [.52, ["L", .07,.02, .05,1], ["C", 0,.06, .28,-.03, .52,.14, .46,.42, .08,.56]],
    "Q": [.66, ["C", .40,.01, .14,.13, .01,.52, .12,.89, .33,1, .55,.87, .64,.48, .55,.13, .37,.0, .24,.04], ["L", .40,.74, .68,1.08]],
    "R": [.55, ["L", .07,.02, .05,1], ["C", 0,.06, .28,-.03, .50,.13, .44,.40, .08,.53], ["L", .18,.51, .57,1.01]],
    "S": [.50, ["C", .50,.12, .34,-.01, .10,.09, .07,.30, .28,.48, .48,.68, .42,.92, .20,1.01, .0,.87]],
    "T": [.56, ["L", 0,.04, .60,-.01], ["L", .31,.01, .29,1]],
    "U": [.58, ["C", .05,0, .04,.45, .09,.85, .28,1, .48,.85, .55,.42, .56,-.01]],
    "V": [.56, ["L", .01,0, .28,1, .57,-.02]],
    "W": [.82, ["L", .01,0, .20,1, .42,.30, .60,1, .83,-.02]],
    "X": [.56, ["L", .03,.01, .56,1], ["L", .54,-.01, 0,1]],
    "Y": [.54, ["L", .01,0, .28,.50], ["L", .56,-.02, .28,.50, .20,1.01]],
    "Z": [.54, ["L", .03,.04, .53,0, .02,.98, .56,.94]],
    "0": [.54, ["C", .34,.01, .12,.13, .02,.50, .10,.88, .28,1, .46,.87, .54,.48, .46,.13, .31,.0, .20,.04]],
    "1": [.26, ["L", .02,.22, .20,0, .19,1]],
    "2": [.52, ["C", .03,.20, .20,0, .46,.10, .44,.40, .22,.72, .02,.98], ["L", .02,.98, .54,.94]],
    "3": [.50, ["C", .04,.10, .28,-.02, .46,.18, .34,.42, .14,.47], ["C", .14,.47, .44,.52, .50,.78, .28,1.01, .0,.90]],
    "4": [.56, ["L", .36,0, .02,.66, .58,.62], ["L", .42,.36, .40,1]],
    "5": [.52, ["L", .50,0, .10,.03, .07,.44], ["C", .07,.44, .34,.36, .52,.62, .38,.94, .02,.94]],
    "6": [.52, ["C", .42,0, .14,.26, .03,.66, .16,.98, .42,.94, .50,.70, .34,.50, .08,.62]],
    "7": [.50, ["L", .0,.04, .52,0, .18,1]],
    "8": [.52, ["C", .44,.12, .24,0, .07,.18, .22,.42, .44,.64, .42,.92, .22,1, .04,.84, .14,.58, .40,.36, .46,.16, .40,.07]],
    "9": [.52, ["C", .46,.28, .28,.02, .06,.16, .08,.44, .28,.52, .46,.28], ["C", .46,.22, .48,.60, .34,1]],
    "'": [.14, ["C", .09,-.02, .11,.10, .03,.22]],
    "-": [.40, ["L", .05,.55, .36,.51]],
    "!": [.18, ["L", .12,-.04, .08,.68], ["L", .07,.93, .08,.98]],
    "?": [.46, ["C", .02,.18, .18,-.02, .42,.10, .40,.34, .22,.50, .20,.70], ["L", .19,.93, .20,.98]],
    "&": [.64, ["C", .62,.98, .34,.62, .12,.24, .24,.0, .40,.16, .24,.42, .03,.70, .16,1, .40,.92, .60,.58]],
    "$": [.50, ["C", .50,.18, .34,.07, .10,.14, .07,.32, .28,.48, .48,.66, .42,.86, .20,.93, .0,.82], ["L", .28,-.08, .24,1.08]],
    "%": [.64, ["L", .56,0, .06,1], ["C", .14,.04, .02,.18, .14,.34, .26,.18, .14,.04], ["C", .50,.66, .38,.80, .50,.96, .62,.80, .50,.66]],
    "+": [.46, ["L", .03,.55, .44,.52], ["L", .24,.32, .23,.76]],
    "#": [.60, ["L", .22,.10, .14,.92], ["L", .46,.08, .38,.90], ["L", .03,.36, .60,.32], ["L", .0,.68, .56,.64]],
    "/": [.40, ["L", .40,-.02, .0,1.02]]
};

// "I" needs its bars to read as a letter when it starts a very short word (I, I'M, IT).
const I_BARS = [.36, ["L", .20,.02, .17,.98], ["L", .02,.04, .37,0], ["L", 0,1, .35,.96]];

// Combining marks, centered on the letter.
const MARKS = {
    "̀": ["L", -.12,-.30, .06,-.14],
    "́": ["L", .12,-.30, -.06,-.14],
    "̂": ["L", -.15,-.13, 0,-.30, .15,-.13],
    "̃": ["C", -.18,-.16, -.08,-.27, .06,-.16, .18,-.26],
    "̄": ["L", -.16,-.19, .16,-.21],
    "̈": ["L", -.12,-.22, -.11,-.18, -.12,-.22, "M", .12,-.22, .13,-.18],
    "̊": ["C", 0,-.34, -.09,-.24, 0,-.14, .09,-.24, 0,-.34],
    "̌": ["L", -.15,-.30, 0,-.13, .15,-.30],
    "̧": ["C", .02,1.0, .08,1.12, -.06,1.20]
};
const FOLD = { "Ø": "O", "Æ": "AE", "Œ": "OE", "Ł": "L", "Đ": "D", "Ð": "D", "Þ": "TH", "ẞ": "SS", "ß": "SS", "ı": "I" };

// ---- helpers ------------------------------------------------------------------
function hash(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
        h = Math.imul(h ^ str.charCodeAt(i), 16777619);
    }
    return h >>> 0;
}

// Stateless random in [0, 1).
function rnd(seed, k) {
    let t = (seed + Math.imul(k + 1, 0x6D2B79F5)) | 0;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
function srnd(seed, k) { return rnd(seed, k) * 2 - 1; }
function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
function mix(a, b, t) { return a + (b - a) * t; }

// Densify a stroke into enough points for the warps to bend it smoothly.
function flatten(kind, p) {
    const out = [];
    const n = p.length / 2;
    for (let i = 0; i + 1 < n; i++) {
        const x1 = p[2 * i], y1 = p[2 * i + 1], x2 = p[2 * i + 2], y2 = p[2 * i + 3];
        const steps = Math.max(1, Math.ceil(Math.hypot(x2 - x1, y2 - y1) / .07));
        let x0 = x1, y0 = y1, x3 = x2, y3 = y2;
        if (kind === "C") {
            if (i > 0) { x0 = p[2 * i - 2]; y0 = p[2 * i - 1]; }
            if (i + 2 < n) { x3 = p[2 * i + 4]; y3 = p[2 * i + 5]; }
        }
        for (let s = (i === 0 ? 0 : 1); s <= steps; s++) {
            const t = s / steps;
            if (kind === "C") {
                const t2 = t * t, t3 = t2 * t;
                out.push(
                    .5 * (2 * x1 + (x2 - x0) * t + (2 * x0 - 5 * x1 + 4 * x2 - x3) * t2 + (3 * x1 - x0 - 3 * x2 + x3) * t3),
                    .5 * (2 * y1 + (y2 - y0) * t + (2 * y0 - 5 * y1 + 4 * y2 - y3) * t2 + (3 * y1 - y0 - 3 * y2 + y3) * t3));
            } else {
                out.push(mix(x1, x2, t), mix(y1, y2, t));
            }
        }
    }
    return out;
}

// Uppercase, keep only punctuation worth drawing.
function cleanWord(raw) {
    let s = String(raw || "").toUpperCase()
        .replace(/[’‘‛`´]/g, "'")
        .replace(/[‐-―]/g, "-")
        .replace(/[¿¡"“”„«»‹›()\[\]{}<>.,;:…·•‧*_~^|\\=@♪♫♬，。！？、；：（）【】《》〈〉「」『』〔〕]/g, "")
        .trim();
    return s.replace(/^[-'\/]+(?=.*[^-'\/])/, "").replace(/[-\/]+$/, "").replace(/^'+$/, "");
}

// Letter a word: { strokes: [{ i: letter, p: [x, y, ...] }], w, n } in cap heights,
// or null when a character has no chalk letter (other scripts use a normal font).
function letter(text, seed) {
    let s = "";
    for (const ch of text) s += FOLD[ch] || ch;
    s = s.normalize("NFD");
    const strokes = [];
    let x = 0, li = -1, cx = 0;
    for (const ch of s) {
        if (ch === " ") { x += .34; continue; }
        const mark = MARKS[ch];
        if (mark) {
            const cut = mark.indexOf("M");
            const parts = cut < 0 ? [mark.slice(1)] : [mark.slice(1, cut), mark.slice(cut + 1)];
            for (const m of parts) {
                strokes.push({ i: Math.max(0, li), p: flatten(mark[0], m.map((v, k) => k % 2 ? v : v + cx)) });
            }
            continue;
        }
        if (/[̀-ͯ]/.test(ch)) continue;
        const g = (ch === "I" && li < 0 && s.length <= 3) ? I_BARS : G[ch];
        if (!g) return null;
        li++;
        // No two letters of a hand-drawn word are the same size or sit level.
        const sc = 1 + .07 * srnd(seed, li * 7), dy = .035 * srnd(seed, li * 7 + 1);
        const slant = .05 * srnd(seed, li * 7 + 2), wd = 1 + .10 * srnd(seed, li * 7 + 3);
        for (let k = 1; k < g.length; k++) {
            const p = flatten(g[k][0], g[k].slice(1));
            const f = 6.28 * rnd(seed, li * 31 + k);
            for (let q = 0; q < p.length; q += 2) {
                const gx = p[q], gy = p[q + 1];
                p[q] = x + gx * wd + slant * (.5 - gy) + .012 * Math.sin(gy * 7 + f);
                p[q + 1] = 1 + (gy - 1) * sc + dy + .012 * Math.sin(gx * 9 + f);
            }
            strokes.push({ i: li, p: p });
        }
        cx = x + g[0] * wd / 2;
        x += g[0] * wd + .13;
    }
    return li < 0 ? null : { strokes: strokes, w: Math.max(.12, x - .13), n: li + 1 };
}

// ---- expressions ----------------------------------------------------------------
// sx/sy  stretch            size  overall size       rot    tilt (radians)
// shear  lean (+ = forward) fan   top wide / narrow  bow    strokes curve sideways
// splay  strokes peel apart arc   smile(+)/arch(-)   grow   taller to the right(+)
// bulge  tall middle(+)     wave  ripple             jag    letters hop up and down
// accel  letters widen to one side                   tw     letters twist
const BASE = { sx: 1, sy: 1, size: 1, rot: 0, shear: 0, fan: 0, bow: 0, splay: 0, arc: 0,
    grow: 0, bulge: 0, wave: 0, jag: 0, accel: 0, tw: 0 };
const KEYS = Object.keys(BASE);

const POSES = [
    { sx: .80, sy: 1.55, shear: -.12, fan: .12 },            // DON'T: tall and craning
    { sx: 1.22, sy: .82, splay: .30, fan: .28 },             // THINK: flattened, peeling
    { sx: .86, sy: 1.35, bow: -.26, shear: .10 },            // HAVE: bent strokes
    { sx: 1.30, sy: .88, bow: .20, shear: -.20, accel: -.3 },// YOU: leaning back
    { sy: 1.15, grow: .42, shear: .28 },                     // grows to the right
    { sy: 1.15, grow: -.42, shear: -.14 },                   // shrinks away
    { sx: 1.05, arc: .85, sy: 1.10 },                        // PLAN: smile
    { sx: 1.05, arc: -.80, sy: 1.10 },                       // arch
    { sx: .84, sy: 1.42, fan: .42 },                         // SORT: fans open
    { sx: .95, sy: 1.30, fan: -.40 },                        // DOES: wide feet
    { sx: 1.12, sy: 1.12, bulge: .55 },                      // fat middle
    { sx: 1.18, sy: 1.15, bulge: -.50 },                     // pinched
    { shear: .45, sx: 1.22, sy: 1.0, accel: .25 },           // THEN: sprinting
    { sx: 1.45, sy: .70, accel: .35 },                       // MINDSET: squashed wide
    { wave: .16, sx: 1.12, sy: 1.10, rot: -.05 },            // ripple
    { jag: .20, tw: .22, sx: 1.12 },                         // hopping letters
    { rot: -.16, sx: 1.05, sy: 1.22, grow: .25 }             // climbing
];

// Words that act out what they mean: [words, pose, motion]. What gets drawn next
// to a word is separate, see ChalkDoodles.js.
const MEANING = [
    [/^(UP|HIGH|HIGHER|RISE|RISING|SKY|FLY|FLYING|CLIMB|ABOVE|HEAVEN|JUMP|LIFT)$/, { sy: 1.45, sx: .92, rot: -.20, grow: .40 }, "rise"],
    [/^(DOWN|FALL|FALLS|FALLING|FELL|FALLEN|LOW|LOWER|DROP|DROWN|DROWNING|SINK|SINKING|UNDER|BELOW)$/, { sy: 1.10, rot: .22, grow: -.35, jag: .10, tw: .14 }, "fall"],
    [/^(SCREAM|SCREAMING|SHOUT|LOUD|LOUDER|YELL|BANG|BOOM|CRASH|HEY|ROAR|POWER)$/, { size: 1.35, sy: 1.30, fan: .34, bulge: .25 }, "shake"],
    [/^(WHISPER|QUIET|SILENCE|SILENT|HUSH|SOFT|SOFTLY|SMALL|LITTLE|TINY|SHY|SECRET)$/, { size: .52, sx: 1.15 }, ""],
    [/^(BIG|BIGGER|HUGE|GIANT|EVERYTHING|WORLD|UNIVERSE)$/, { size: 1.40, sy: 1.12, bulge: .35 }, "swell"],
    [/^(RUN|RUNNING|RAN|FAST|FASTER|GO|GOING|GONE|RUSH|RACE|RIDE|DRIVE|DRIVING|CHASE|HURRY)$/, { shear: .42, sx: 1.42, sy: .92, accel: .20 }, "dash"],
    [/^(SLOW|SLOWLY|LONG|FOREVER|WAIT|WAITING|ALWAYS|ENDLESS|STAY)$/, { sx: 1.75, sy: .78, accel: .30 }, "stretch"],
    [/^(SAD|CRY|CRYING|CRIES|TEAR|TEARS|LONELY|ALONE|SORRY|HURT|PAIN|MISS|GOODBYE|BLUE)$/, { arc: -1.05, sy: 1.18 }, "sag"],
    [/^(HAPPY|SMILE|SMILING|LAUGH|LAUGHING|JOY|FUN)$/, { arc: 1.20, sy: 1.12, sx: 1.08 }, "bounce"],
    [/^(LOVE|LOVES|LOVED|LOVER|LOVING|HEART|HEARTS|KISS|BABY|DARLING|PYAAR|PYAR|DIL|ISHQ|AMOR|CORAZON)$/, { bulge: .42, sy: 1.16, sx: 1.06 }, "beat"],
    [/^(STAR|STARS|SHINE|SHINING|DREAM|DREAMS|DREAMING|MAGIC|WISH|GOLD|DIAMOND|DIAMONDS)$/, { arc: -.55, sy: 1.18 }, "bounce"],
    [/^(NIGHT|TONIGHT|MOON|MIDNIGHT|SLEEP|SLEEPING)$/, { arc: -.45, sx: 1.12, shear: -.16 }, ""],
    [/^(SUN|SUNSHINE|MORNING|SUMMER|DAY|DAYLIGHT|LIGHT|LIGHTS)$/, { fan: .40, sy: 1.22 }, "swell"],
    [/^(FIRE|BURN|BURNING|BURNS|HOT|FLAME|FLAMES|HELL)$/, { sy: 1.38, wave: .05, jag: .08, fan: -.15 }, "flicker"],
    [/^(RAIN|RAINING|RAINS|WATER|OCEAN|SEA|RIVER|WAVE|WAVES|SWIM|STORM)$/, { wave: .24, sx: 1.25 }, "ripple"],
    [/^(COLD|COLDER|FREEZE|FROZEN|ICE|WINTER|SNOW|SCARED|AFRAID|FEAR|NERVOUS|SHAKE|SHAKING|SHIVER)$/, { sx: .88, sy: 1.20, jag: .06 }, "shake"],
    [/^(BREAK|BREAKS|BREAKING|BROKE|BROKEN|SHATTER|SHATTERED|APART|TORN|RUIN|RUINED|WAR|FIGHT|FIGHTING)$/, { jag: .34, tw: .50, sx: 1.20 }, ""],
    [/^(DANCE|DANCING|DANCED|MOVE|MOVING|SWAY|SWING|PARTY|GROOVE|SHAKIN|NAACH|NACHO)$/, { wave: .16, tw: .24, sx: 1.12, bow: .25 }, "dance"],
    [/^(SING|SINGING|SONG|SONGS|MUSIC|MELODY|RADIO|SOUND)$/, { wave: .18, sx: 1.15, grow: .20 }, "ripple"],
    [/^(AROUND|ROUND|CIRCLE|CIRCLES|SPIN|SPINNING|TURN|TURNING|DIZZY|CRAZY|WILD|MAD)$/, { arc: 2.6, sy: .95 }, "spin"],
    [/^(STOP|NO|NEVER|DON'T|CAN'T|WON'T|HATE|NOTHING)$/, { sx: .92, sy: 1.50, fan: .16, shear: -.10 }, "stomp"],
    [/^(DIE|DYING|DIED|DEAD|DEATH|GHOST|KILL|KILLING|GRAVE)$/, { rot: .26, sy: .92, shear: -.40, tw: .16 }, "fall"],
    [/^(OH|OOH|OOOH|AH|AAH|WOAH|WHOA|LA|NA|YEAH|HMM|MMM|UH|OHH|AHH)$/, { sx: 1.30, sy: .92, bulge: .30, accel: .20 }, "stretch"]
];

const ICONS = {
    prev: [["L", .34,-.36, -.26,0, .36,.36, .34,-.36], ["L", -.36,-.36, -.36,.36]],
    next: [["L", -.34,-.36, .26,0, -.36,.36, -.34,-.36], ["L", .36,-.36, .36,.36]],
    play: [["L", -.26,-.42, .40,0, -.28,.42, -.26,-.42]],
    pause: [["L", -.18,-.38, -.19,.38], ["L", .19,-.38, .18,.38]]
};

function posed(target, amount) {
    const o = {};
    for (const k of KEYS) {
        const b = BASE[k];
        o[k] = (target[k] === undefined) ? b : b + (target[k] - b) * amount;
    }
    return o;
}

function choosePose(text, seed, avoid) {
    const bare = text.replace(/[!?]+$/, "").replace(/(.)\1{2,}/g, "$1");   // "FOREVEEER" is still forever
    const doodle = Doodles.forWord(bare);
    for (const m of MEANING) {
        if (m[0].test(bare)) {
            return { pose: m[1], act: m[2] || "", idx: -1, doodle: doodle };
        }
    }
    let idx = Math.floor(rnd(seed, 900) * POSES.length);
    if (idx === avoid) idx = (idx + 1 + Math.floor(rnd(seed, 901) * (POSES.length - 1))) % POSES.length;
    const pose = Object.assign({}, POSES[idx]);
    // Single letters have nothing to bend along; stretch them instead.
    if (text.length < 2) { pose.arc = 0; pose.rot = .12 * srnd(seed, 5); pose.sy = 1.2; pose.sx = 1.1; }
    if (/!$/.test(text)) pose.size = 1.2;
    return { pose: pose, act: "", idx: idx, doodle: doodle };
}

// Motion on top of the pose. n = steps since the word hit, q = 0..1 through it.
function perform(o, act, n, q, seed) {
    // Motions ease in and out: anything that flips for a single step reads as a glitch.
    const settle = Math.max(0, 1 - n / 8);
    switch (act) {
    case "rise": o.dy = -.30 * q; o.rot -= .06 * q; break;
    case "fall": o.dy = .45 * q * q; o.rot += .10 * q; break;
    case "shake": o.dx = .05 * settle * srnd(seed, n * 3); o.dy = .05 * settle * srnd(seed, n * 3 + 1); o.rot += .03 * settle * srnd(seed, n * 3 + 2); break;
    case "swell": o.size *= 1 + .20 * q; break;
    case "dash": o.dx = -.15 + .55 * q; o.shear += .08 * q; break;
    case "stretch": o.sx *= 1 + .30 * q; o.sy *= 1 - .10 * q; break;
    case "sag": o.arc -= .35 * q; o.dy = .10 * q; break;
    case "bounce": o.dy = -.10 * Math.abs(Math.sin(n * .8)); break;
    case "beat": o.size *= 1.05 - .05 * Math.cos(n * .6); break;
    case "flicker": o.phase = n * .9; o.sy *= 1 + .05 * Math.sin(n * 1.1); break;
    case "ripple": o.phase = n * .85; break;
    case "dance": o.shear += .22 * Math.sin(n * .7); o.phase = n * .8; break;
    case "spin": o.rot += -.45 + .9 * q; break;
    case "stomp": o.sy *= [1, .72, 1.08, 1][Math.min(3, n)]; break;
    }
}

// Warp one lettered word and return an SVG path string in pixels.
// cap = cap height in px, (cx, cy) = center, o = expression, boil = wobble seed.
function drawWord(g, cap, cx, cy, o, seed, boil, maxW, maxH) {
    const w = g.w, pts = [];
    const wpx = w * o.sx;
    const cr = Math.cos(o.rot), sr = Math.sin(o.rot);
    // A bend is shared by the whole word; very short words only bend a little.
    const arc = o.arc * clamp(w / 1.6, .35, 1);
    const R = Math.abs(arc) > .02 ? Math.max(wpx / Math.abs(arc), .55 * o.sy) : 0;
    const ph = o.phase || 0;
    let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
    for (const s of g.strokes) {
        const lift = o.jag * ((s.i % 2 ? 1 : -1) * .6 + .6 * srnd(seed, 300 + s.i));
        const tw = o.tw * srnd(seed, 340 + s.i);
        const lc = w * (s.i + .5) / g.n;
        const bf = 6.28 * rnd(boil, s.i * 3);
        const p = s.p, out = new Array(p.length);
        for (let q = 0; q < p.length; q += 2) {
            let gx = p[q], gy = p[q + 1] - .5;
            if (tw) { const dx = gx - lc; gx = lc + dx - tw * gy; gy = gy + tw * dx; }
            let u = clamp(gx / w, -.1, 1.1);
            u += o.accel * u * (1 - u);
            const c = (u - .5) * 2;
            let X = (u - .5) * w;
            const hs = Math.max(.3, 1 + o.grow * c + o.bulge * (.5 - c * c));
            let Y = (gy - .5) * hs + .5 - (hs - 1) * (o.bulge ? -.5 : 0);
            X *= 1 - 1.4 * o.fan * gy;
            X += -o.shear * gy + (o.bow + o.splay * c) * (.5 - 2 * gy * gy) * -1;
            Y += lift + o.wave * Math.sin(6.28 * u * 1.15 + ph);
            X *= o.sx; Y *= o.sy;
            if (R) {
                const f = X / R;
                if (arc > 0) { X = (R + Y) * Math.sin(f); Y = (R + Y) * Math.cos(f) - R; }
                else { X = (R - Y) * Math.sin(f); Y = R - (R - Y) * Math.cos(f); }
            }
            X += .010 * Math.sin(gy * 8 + bf);
            Y += .010 * Math.sin(gx * 8 + bf * 1.7);
            const fx = X * cr - Y * sr, fy = X * sr + Y * cr;
            out[q] = fx; out[q + 1] = fy;
            if (fx < x0) x0 = fx; if (fx > x1) x1 = fx;
            if (fy < y0) y0 = fy; if (fy > y1) y1 = fy;
        }
        pts.push(out);
    }
    let k = cap * o.size;
    k = Math.min(k, maxW / Math.max(.01, x1 - x0), maxH / Math.max(.01, y1 - y0));
    // Keep the drawn shape centered on its spot whatever the warp did to it.
    const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
    const ox = cx + (o.dx || 0) * k, oy = cy + (o.dy || 0) * k;
    return {
        path: toPath(pts, k, ox - mx * k, oy - my * k), k: k,
        x0: ox + (x0 - mx) * k, x1: ox + (x1 - mx) * k, y0: oy + (y0 - my) * k, y1: oy + (y1 - my) * k
    };
}

function toPath(pts, k, ox, oy) {
    const a = [];
    for (const p of pts) {
        for (let q = 0; q < p.length; q += 2) {
            a.push((q ? "L" : "M") + (ox + p[q] * k).toFixed(1) + " " + (oy + p[q + 1] * k).toFixed(1));
        }
    }
    return a.join("");
}

function drawing(def, size, cx, cy, boil, rot) {
    const cr = Math.cos(rot || 0), sr = Math.sin(rot || 0);
    const pts = def.map((d, i) => {
        const p = flatten(d[0], d.slice(1));
        const f = 6.28 * rnd(boil, i);
        for (let q = 0; q < p.length; q += 2) {
            const x = p[q] + .018 * Math.sin(p[q + 1] * 8 + f), y = p[q + 1] + .018 * Math.sin(p[q] * 8 + f * 2);
            p[q] = x * cr - y * sr; p[q + 1] = x * sr + y * cr;
        }
        return p;
    });
    return toPath(pts, size, cx, cy);
}
function icon(name, size, cx, cy) { return drawing(ICONS[name], size, cx, cy, 7, 0); }

// ---- phrases --------------------------------------------------------------------
// Turn a lyric line into phrases of words. Syllable tokens ("be" + "fore") are
// joined into one word; each syllable gives that word a new push.
function makePhrases(line, lineIndex, measure) {
    const words = [];
    let cur = null, paren = false;
    const toks = (line && line.tokens) || [];
    for (let i = 0; i < toks.length; i++) {
        const raw = String(toks[i].text || "");
        const start = Number(toks[i].startNs || 0);
        if (!cur) cur = { raw: "", start: start, end: 0, hits: [], bg: paren || raw.trim().startsWith("(") };
        for (const ch of raw) { if (ch === "(" || ch === "（") paren = true; else if (ch === ")" || ch === "）") paren = false; }
        cur.raw += raw;
        cur.hits.push(start);
        cur.end = Math.max(start, Number(toks[i].endNs || 0));
        if (toks[i].hasSpaceAfter !== false || /\s$/.test(raw) || /[\u3040-\u30ff\u3400-\u9fff]/.test(raw) || i + 1 === toks.length) {
            cur.text = cleanWord(cur.raw);
            if (cur.text !== "") words.push(cur);
            else if (words.length) words[words.length - 1].end = cur.end;
            cur = null;
        }
    }
    let avoid = -1;
    words.forEach((w, i) => {
        w.until = i + 1 < words.length ? words[i + 1].start : Math.max(w.end, w.start + 4e8);
        w.seed = hash(w.text + "/" + lineIndex + "/" + i);
        w.g = letter(w.text, w.seed);
        w.w = w.g ? w.g.w : Math.max(.4, measure(w.text));
        const c = choosePose(w.text, w.seed, avoid);
        avoid = c.idx;
        w.pose = c.pose; w.act = c.act; w.acted = c.idx < 0; w.doodle = c.doodle;
        // Same word again ("yeah yeah yeah"): louder each time.
        w.rep = (i > 0 && words[i - 1].text === w.text) ? Math.min(4, words[i - 1].rep + 1) : 0;
    });

    // One doodle per line is plenty: the first word that names something.
    const drawn = words.findIndex(w => w.doodle !== "");
    words.forEach((w, i) => { if (i !== drawn) w.doodle = ""; });

    // Long lines are split where the singer pauses or the writer put a comma.
    const phrases = [];
    let rest = words;
    while (rest.length > 0) {
        let cut = rest.length;
        if (rest.length > 7) {
            let best = -1e18;
            for (let c = 3; c <= Math.min(7, rest.length - 2); c++) {
                const gap = (rest[c].start - rest[c - 1].end) / 1e9;
                const sc = gap * 4 + (/[,.;:!?)]["”']?\s*$/.test(rest[c - 1].raw) ? 1.2 : 0) - Math.abs(c - 5) * .16;
                if (sc > best) { best = sc; cut = c; }
            }
        }
        phrases.push(makePhrase(rest.slice(0, cut), lineIndex, phrases.length));
        rest = rest.slice(cut);
    }
    return phrases;
}

function makePhrase(words, lineIndex, part) {
    const n = words.length;
    const seed = hash(words.map(w => w.text).join(" ") + lineIndex + "." + part);
    const pace = (words[n - 1].until - words[0].start) / n / 1e9; // seconds per word
    const chalkable = words.every(w => w.g);
    const r = rnd(seed, 1);
    let mode = "build";
    if (n <= 2) mode = pace > .30 ? "swap" : "build";
    else if (pace > .28 && r < .55) mode = "swap";            // too fast to read one by one otherwise
    else if (chalkable && n >= 4 && r > .80) mode = "curve";
    return { words: words, start: words[0].start, line: lineIndex, voice: lineIndex % 2, mode: mode, seed: seed, slots: null, lw: 0, lh: 0 };
}

// Give every word of a phrase its place on a W x H stage.
function layout(ph, W, H) {
    if (ph.slots && ph.lw === W && ph.lh === H) return;
    ph.lw = W; ph.lh = H;
    const ws = ph.words, n = ws.length, seed = ph.seed;
    ph.slots = [];
    if (ph.mode === "swap") {
        const side = ph.voice === 0 ? -1 : 1;
        ws.forEach((w, i) => {
            ph.slots.push({ x: W * (.5 + side * .09 + .035 * srnd(w.seed, 11)), y: H * (.47 + .045 * srnd(w.seed, 12)),
                cap: H * .25, maxW: W * .68, maxH: H * .56, amt: 1, sx: 1, sy: 1, rot: .05 * srnd(w.seed, 13) });
        });
        return;
    }
    if (ph.mode === "curve") {
        const f = ws.map(w => w.bg ? .6 : .82 + .36 * rnd(w.seed, 21));
        const gap = .50;
        let total = 0;
        ws.forEach((w, i) => total += w.w * f[i] + (i ? gap : 0));
        const cap = Math.min(H * .17, W * .80 / total);
        const bend = (rnd(seed, 3) < .62 ? 1 : -1) * mix(.75, 1.35, rnd(seed, 4));
        const R = total * cap / Math.abs(bend);
        let s = -total * cap / 2;
        ws.forEach((w, i) => {
            const len = w.w * f[i] * cap, a = (s + len / 2) / R;
            const sag = R * (1 - Math.cos(Math.abs(bend) / 2)) / 2;
            const y = bend > 0 ? R * Math.cos(a) - R + sag : R - R * Math.cos(a) - sag;
            ph.slots.push({ x: W / 2 + R * Math.sin(a), y: H * .47 + y, cap: cap * f[i], maxW: len * 1.12 + cap * .1, maxH: cap * 2.2,
                amt: .45, sx: 1, sy: 1, rot: bend > 0 ? -a : a });
            s += len + gap * cap;
        });
        return;
    }
    // "build": a hand-lettered lockup. Rows share one width, so short rows come
    // out huge and long rows small; try every row count and keep the best fit.
    const BW = W * .72, BH = H * .64, gap = .56;
    let best = null;
    for (let mask = 0; mask < (1 << (n - 1)); mask++) {
        const rows = [[0]];
        for (let i = 1; i < n; i++) {
            if (mask & (1 << (i - 1))) rows.push([i]); else rows[rows.length - 1].push(i);
        }
        if (rows.length > 4) continue;
        const caps = rows.map(row => {
            let t = (row.length - 1) * gap;
            for (const i of row) t += ws[i].w * (ws[i].bg ? .7 : 1);
            return BW / t;
        });
        const lead = 1.32;
        const tall = caps.reduce((a, c) => a + Math.min(c, BH * .62) * lead, 0);
        const k = Math.min(1.25, BH / tall);
        let cost = Math.abs(Math.log(BH / tall)) * 1.4 + .12 * rows.length + .25 * rnd(seed, 50 + mask);
        const lo = Math.min(...caps), hi = Math.max(...caps);
        cost += .80 * Math.log(hi / lo);
        if (!best || cost < best.cost) best = { cost: cost, rows: rows, caps: caps, k: k, lead: lead };
    }
    const hgt = best.caps.map(c => Math.min(c, BH * .62) * best.k);
    let y = H * .47 - hgt.reduce((a, c) => a + c * best.lead, 0) / 2;
    best.rows.forEach((row, ri) => {
        const ch = hgt[ri];                               // row cap height
        let t = (row.length - 1) * gap;
        for (const i of row) t += ws[i].w * (ws[i].bg ? .7 : 1);
        const sx = clamp(BW / (t * ch), .70, 1.4);        // squeeze or widen to fill
        let x = W / 2 - t * ch * sx / 2;
        for (const i of row) {
            const f = ws[i].bg ? .7 : 1, len = ws[i].w * f * ch * sx;
            ph.slots[i] = { x: x + len / 2, y: y + ch * best.lead / 2 + ch * .05 * srnd(ws[i].seed, 31),
                cap: ch * f, maxW: len, row: ri + 1, maxH: ch * 1.24, amt: .40, sx: sx, sy: 1, rot: .035 * srnd(ws[i].seed, 32) };
            x += len + gap * ch * sx;
        }
        y += ch * best.lead;
    });
}

// ---- drawing a moment -------------------------------------------------------------
const STEP = 83333333;                                  // drawn "on twos": 12 poses a second
const PUSH = [.30, .82, 1.20, 1.08, 1];                 // how far into the pose, per step
const NUDGE = [1.08, 1.14, 1.05, 1];
const POP = [.80, 1.07, 1.02, 1];
const CAM = [.85, 1.04, 1];
let stageW = 1920, stageH = 1080;                       // board being drawn on (set by scene/interlude/notice)

function wordAt(ph, pos) {
    let i = 0;
    while (i + 1 < ph.words.length && ph.words[i + 1].start <= pos) i++;
    return i;
}
function lastHit(w, pos) {
    let h = w.hits[0];
    for (const t of w.hits) if (t <= pos) h = t;
    return h;
}

function renderWord(w, slot, pos, active, color, cam) {
    const hit = lastHit(w, pos);
    const n = Math.max(0, Math.floor((pos - hit) / STEP));
    const n0 = Math.max(0, Math.floor((pos - w.start) / STEP));
    const dur = Math.max(1.5e8, w.until - w.start);
    const q = clamp((pos - w.start) / dur, 0, 1);
    // A later syllable nudges the pose it is already in instead of starting over.
    const push = hit > w.start ? NUDGE : PUSH;
    const amt = push[Math.min(n, push.length - 1)];
    // In a layout with neighbors a word calms down once its moment has passed.
    const base = slot.amt === 1 ? 1.25 : (active ? .8 : slot.amt);
    const o = posed(w.pose, amt * (w.acted ? clamp(base, slot.amt * 1.3, 1) : base));
    if (slot.amt !== 1) { o.size = mix(1, o.size, .5); o.arc *= .6; }
    perform(o, w.act, n0, active ? q : 1, w.seed);
    // Held notes keep stretching, with a little vibrato.
    const held = clamp(((Math.min(pos, w.until) - w.start) / 1e9 - .7) / 2, 0, 1);
    if (held > 0 && slot.amt === 1) {
        o.sx *= 1 + .35 * held; o.accel += .25 * held;
        // Starts from the pose as it is and rests once the note is over.
        const last = Math.floor((w.until - w.start) / STEP);
        o.wave += .05 * held; o.phase = (o.phase || 0) + Math.max(0, Math.min(n0, last) - 8) * .6;
    }
    o.size *= POP[Math.min(n0, POP.length - 1)] * (1 + .13 * w.rep);
    if (w.bg && slot.amt === 1) o.size *= .62;
    // Wide poses suit short words; on a long one they would only make it tiny.
    const widest = 4.6 + 1.2 * held;
    if (slot.amt === 1 && w.w * o.sx > widest) {
        const sx = Math.max(.60, widest / w.w);
        if (o.sy < 1) o.sy = Math.min(1, o.sy * o.sx / sx);     // trade width for height gradually, no jump
        o.sx = sx;
    }
    o.sx *= slot.sx; o.rot += slot.rot;
    const boil = hash(w.text) + Math.floor(n0 / (active ? 2 : 4));
    const cap = slot.cap * cam.k, cx = cam.ox + slot.x * cam.k, cy = cam.oy + slot.y * cam.k;
    const out = [];
    let box;
    const grow = slot.amt === 1 ? 1 : (active ? 1.08 : 1);
    if (w.g) {
        const d = drawWord(w.g, cap, cx, cy, o, w.seed, boil, slot.maxW * cam.k * grow * (1 + .24 * held), slot.maxH * cam.k * grow);
        out.push({ path: d.path, color: color, sw: chalkWidth(d.k * Math.min(1, o.sy)), text: "" });
        box = d;
    } else {
        // Scripts without chalk letters: real font, same motion, as a matrix.
        const s = cap * o.size;
        const fit = Math.min(1, slot.maxW * cam.k * grow / (w.w * s * o.sx), slot.maxH * cam.k * grow / (1.5 * s * o.sy));
        out.push({ path: "", color: color, sw: 0, text: w.text, px: s * fit, sx: o.sx, sy: o.sy, shear: o.shear, rot: o.rot,
            x: cx + (o.dx || 0) * s, y: cy + (o.dy || 0) * s });
        const hw = w.w * s * fit * o.sx / 2, hh = s * fit * o.sy * .6;
        box = { x0: cx - hw, x1: cx + hw, y0: cy - hh, y1: cy + hh, k: s * fit };
    }
    return active ? out.concat(decorate(w, slot, box, n0, q, boil)) : out;
}

// Chalk keeps roughly its own width: small words only get a little thinner.
function chalkWidth(cap) { return stageH * clamp(.043 * Math.sqrt(cap / stageH), .0110, .027); }

// ---- doodles -----------------------------------------------------------------------
const WHITE = "#f4f1ea";

// `fine` marks go through a finer grain than the words, or small drawings clog up.
function doodle(name, size, x, y, boil, rot, color) {
    return { path: drawing(Doodles.DRAW[name], size, x, y, boil, rot), color: color,
        sw: stageH * clamp(size / stageH * .080, .0052, .017), text: "", fine: size < stageH * .17 };
}
// The word's drawing: one small white sketch beside it, only while it is sung.
function decorate(w, slot, b, n, q, boil) {
    if (!w.doodle) return [];
    const name = w.doodle;
    const size = clamp(b.k * .40, stageH * .055, stageH * .105) * POP[Math.min(n, POP.length - 1)];
    const left = name === "speed" && !slot.row, low = slot.row > 1;   // low: a row sits above, so stay beside the word
    const x = left ? Math.max(size * .6, b.x0 - size * .7) : Math.min(stageW - size * .6, b.x1 + size * (low ? .75 : .55));
    let y = left || low ? (b.y0 + b.y1) / 2 : b.y0;
    if (name === "tear") y += size * (.4 + q);
    return [doodle(name, size, x, Math.max(size * .55, y), boil + 5, .18 * srnd(w.seed, 77), WHITE)];
}

// Frame the words written so far, easing out as each new one lands.
function camera(ph, idx, W, H) {
    let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
    for (let i = 0; i <= idx; i++) {
        const s = ph.slots[i], hw = ph.words[i].w * s.cap * s.sx / 2, hh = s.cap * .6;
        x0 = Math.min(x0, s.x - hw); x1 = Math.max(x1, s.x + hw);
        y0 = Math.min(y0, s.y - hh); y1 = Math.max(y1, s.y + hh);
    }
    const k = clamp(Math.min(W * .66 / (x1 - x0), H * .56 / (y1 - y0)), 1, 1.7);
    return { k: k, ox: W / 2 - k * (x0 + x1) / 2, oy: H * .47 - k * (y0 + y1) / 2 };
}

const IDENTITY = { k: 1, ox: 0, oy: 0 };

// Everything on the board at `pos`: a list of { path | text, color, sw, ... }.
function scene(ph, pos, W, H, colors) {
    layout(ph, W, H);
    stageW = W; stageH = H;
    const idx = wordAt(ph, pos), ws = ph.words;
    // Lines take turns with the colors; backing vocals borrow the next one.
    const n = colors.length;
    const tint = w => !w.bg ? colors[ph.line % n] : n > 1 ? colors[(ph.line + 1) % n] : WHITE;
    if (ph.mode === "swap") {
        return renderWord(ws[idx], ph.slots[idx], pos, true, tint(ws[idx]), IDENTITY);
    }
    const a = camera(ph, Math.max(0, idx - 1), W, H), b = camera(ph, idx, W, H);
    const t = CAM[clamp(Math.floor((pos - ws[idx].start) / STEP), 0, CAM.length - 1)];
    const cam = idx === 0 ? b : { k: mix(a.k, b.k, t), ox: mix(a.ox, b.ox, t), oy: mix(a.oy, b.oy, t) };
    let out = [];
    for (let i = 0; i <= idx; i++) {
        out = out.concat(renderWord(ws[i], ph.slots[i], pos, i === idx, tint(ws[i]), cam));
    }
    return out;
}

// Instrumental part: a small note, moon and star hopping in turn.
function interlude(step, W, H, colors) {
    stageW = W; stageH = H;
    return ["note", "moon", "star"].map((name, i) => {
        const hop = Math.max(0, Math.sin((step - i * 3) * .52)) * H * .045;
        return doodle(name, H * .085, W / 2 + (i - 1) * H * .16, H * .47 - hop, step >> 1, .12 * Math.sin(step * .26 + i), colors[i % colors.length]);
    });
}

// ---- colors --------------------------------------------------------------------------
// Seven pastels of about equal lightness; `h` is their OKLCH hue.
const PALETTE = [
    { name: "coral", color: "#fe908d", h: 22 },
    { name: "peach", color: "#feb578", h: 60 },
    { name: "butter", color: "#f5de87", h: 95 },
    { name: "mint", color: "#8de9ae", h: 155 },
    { name: "sky", color: "#74ccfe", h: 235 },
    { name: "lavender", color: "#b3a2fa", h: 292 },
    { name: "pink", color: "#fe9fcc", h: 350 }
];
const DEFAULT_COLORS = [PALETTE[0].color, PALETTE[5].color];    // no cover, or a black and white one

// Pick the 1-3 pastels closest to an album cover. `px` is RGBA bytes. Each pixel
// votes for the nearest hue with its colorfulness, so greys and blacks stay silent.
function pickColors(px) {
    const lin = v => { v /= 255; return v <= .04045 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); };
    const votes = PALETTE.map(() => 0);
    let total = 0, count = 0;
    for (let i = 0; i + 3 < px.length; i += 4) {
        count++;
        if (px[i + 3] < 128) continue;
        const r = lin(px[i]), g = lin(px[i + 1]), b = lin(px[i + 2]);
        const l = Math.cbrt(.4122214708 * r + .5363325363 * g + .0514459929 * b);
        const m = Math.cbrt(.2119034982 * r + .6806995451 * g + .1073969566 * b);
        const s = Math.cbrt(.0883024619 * r + .2817188376 * g + .6299787005 * b);
        const L = .2104542553 * l + .7936177850 * m - .0040720468 * s;
        const A = 1.9779984951 * l - 2.4285922050 * m + .4505937099 * s, B = .0259040371 * l + .7827717662 * m - .8086757660 * s;
        const weight = Math.max(0, Math.hypot(A, B) - .025) * Math.min(1, L * 1.8);
        if (weight <= 0) continue;
        const h = (Math.atan2(B, A) * 57.29578 + 360) % 360;
        let best = 0, dist = 999;
        PALETTE.forEach((p, k) => { const d = Math.abs((h - p.h + 540) % 360 - 180); if (d < dist) { dist = d; best = k; } });
        votes[best] += weight;
        total += weight;
    }
    if (count === 0 || total / count < .004) return DEFAULT_COLORS;
    const order = votes.map((v, k) => k).sort((a, b) => votes[b] - votes[a]);
    const picked = [order[0]];
    if (votes[order[1]] > votes[order[0]] * .18) picked.push(order[1]);
    if (picked.length === 2 && votes[order[2]] > votes[order[0]] * .18) picked.push(order[2]);
    return picked.map(k => PALETTE[k].color);
}

// A written notice (no lyrics, offline, ...), fully drawn and still.
function notice(text, W, H, color, measure) {
    stageW = W; stageH = H;
    const words = text.split(/\s+/).filter(t => cleanWord(t) !== "");
    const line = { tokens: words.map((t, i) => ({ text: t, startNs: i, endNs: i + 1, hasSpaceAfter: true })) };
    const out = [], rows = [];
    const ws = line.tokens.map((t, i) => { const c = cleanWord(t.text), sd = hash(c + i); const g = letter(c, sd); return { g: g, t: c, sd: sd, w: g ? g.w : measure(c) }; });
    const cap = H * .09, lim = W * .74 / cap;
    let row = [], len = 0;
    for (const w of ws) {
        if (row.length && len + w.w + .45 > lim) { rows.push({ r: row, len: len }); row = []; len = 0; }
        len += w.w + (row.length ? .45 : 0); row.push(w);
    }
    if (row.length) rows.push({ r: row, len: len });
    rows.forEach((r, ri) => {
        let x = W / 2 - r.len * cap / 2;
        const y = H * .47 + (ri - (rows.length - 1) / 2) * cap * 1.55;
        for (const w of r.r) {
            const cx = x + w.w * cap / 2;
            if (w.g) out.push({ path: drawWord(w.g, cap, cx, y, posed({ shear: .08, rot: .03 * srnd(w.sd, 1) }, 1), w.sd, w.sd, 1e9, 1e9).path, color: color, sw: H * .0108, text: "" });
            else out.push({ path: "", text: w.t, color: color, sw: 0, px: cap, sx: 1, sy: 1, shear: 0, rot: 0, x: cx, y: y });
            x += (w.w + .45) * cap;
        }
    });
    return out;
}

export { STEP, DEFAULT_COLORS, PALETTE, makePhrases, wordAt, lastHit, scene, interlude, notice, pickColors, icon };
