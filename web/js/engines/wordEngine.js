// From ilovelyrics (GPL-3.0), package/contents/ui/WordEngine.js at ca7535b. Only the QML
// pragma/import lines were changed into an ES module import and export list.
import * as Font from "./wordFont.js";
import * as Grammar from "./wordGrammar.js";

// Engine of the "Word" full-screen theme: lays the whole song out as a document
// (rows and pages), plans every keystroke ahead of time, including the typing
// mistakes on a few of the words that are held long enough to fix them, and asks the
// proofreader for the red and green underlines.
//
// buildDocument() does all of that once per song; stateAt() then only looks up
// what is on screen at a moment, so seeking and pausing work by themselves.
// Sizes are in pixels of the simulated screen, times in nanoseconds.

const MS = 1000000;

// ---- page geometry ----------------------------------------------------------------
const ROW_H = 31, TITLE_H = 44;
const PAGE_W = 616, MARGIN_X = 84, MARGIN_Y = 40, PAGE_GAP = 16;
const ROWS_PER_PAGE = 12;
const TEXT_W = PAGE_W - 2 * MARGIN_X;
const PAGE_H = 2 * MARGIN_Y + ROWS_PER_PAGE * ROW_H;

// ---- bitmap text --------------------------------------------------------------------
function canDraw(text, font) {
    const glyphs = Font[font].glyphs;
    for (const ch of text) {
        if (glyphs[ch] === undefined) return false;
    }
    return true;
}

// Glyphs as rectangles [x, y, w, h]: runs of pixels, merged over equal rows.
const glyphCache = {};
function glyph(ch, font) {
    const key = font + ch;
    if (glyphCache[key]) {
        return glyphCache[key];
    }
    const f = (Font[font].glyphs[ch] || Font[font].glyphs["?"]).split(",");
    const left = +f[1], top = +f[2], w = +f[3], digits = Math.ceil(w / 4);
    const rects = [];
    let open = {};
    for (let y = 0; digits > 0 && y * digits < f[4].length; y++) {
        const row = f[4].substr(y * digits, digits);
        const bits = [];
        for (let x = 0; x < w; x++) bits.push(parseInt(row[x >> 2], 16) >> (3 - (x & 3)) & 1);
        const still = {};
        for (let x = 0; x < w; x++) {
            if (!bits[x]) continue;
            let end = x;
            while (end < w && bits[end]) end++;
            const run = x + ":" + (end - x);
            if (open[run]) {
                open[run][3]++;
                still[run] = open[run];
            } else {
                still[run] = [left + x, top + y, end - x, 1];
                rects.push(still[run]);
            }
            x = end;
        }
        open = still;
    }
    return glyphCache[key] = { advance: +f[0], rects: rects };
}

function ascent(font) { return Font[font].ascent; }
function fontHeight(font) { return Font[font].height; }

function textWidth(text, font) {
    let w = 0;
    for (const ch of text) w += glyph(ch, font).advance;
    return w;
}

// Text as an SVG path of whole pixels, top left corner at (0, 0).
function textPath(text, font) {
    let x = 0, path = "";
    for (const ch of text) {
        const g = glyph(ch, font);
        for (const r of g.rects) {
            path += "M" + (x + r[0]) + " " + r[1] + "h" + r[2] + "v" + r[3] + "h" + -r[2] + "z";
        }
        x += g.advance;
    }
    return path;
}

// `text` cut to `width`, with an ellipsis when it does not fit.
function fit(text, font, width) {
    if (textWidth(text, font) <= width) {
        return text;
    }
    const chars = Array.from(text);
    while (chars.length > 0 && textWidth(chars.join("") + "...", font) > width) chars.pop();
    return chars.join("") + "...";
}

// The wavy underline, `w` pixels wide. `phase` keeps neighbouring waves in step.
function wavePath(w, phase) {
    const height = [0, 1, 2, 1];
    let path = "";
    for (let x = 0; x < w; x++) {
        path += "M" + x + " " + height[(x + phase) & 3] + "h1v1h-1z";
    }
    return path;
}

// ---- repeatable randomness ------------------------------------------------------------
// The same song gets the same mistakes every time, also after seeking.
function randomizer(seed) {
    let a = seed | 0;
    return () => {
        a = a + 0x6D2B79F5 | 0;
        let t = Math.imul(a ^ a >>> 15, 1 | a);
        t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
        return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
}

function hash(text) {
    let h = 7;
    for (let i = 0; i < text.length; i++) h = Math.imul(h, 31) + text.charCodeAt(i) | 0;
    return h;
}

// ---- typing mistakes ---------------------------------------------------------------------
const NEAR = { q: "wa", w: "qes", e: "wrd", r: "etf", t: "ryg", y: "tuh", u: "yij", i: "uok", o: "ipl", p: "ol",
    a: "qsz", s: "adw", d: "sfe", f: "dgr", g: "fht", h: "gjy", j: "hku", k: "jli", l: "kop",
    z: "xa", x: "zcs", c: "xvd", v: "cbf", b: "vng", n: "bmh", m: "nk" };

// A slip of the fingers inside `part` (the rest of the word, `before`, is already
// typed): { wrong, keep } with the number of characters that were still right.
function slip(before, part, random) {
    const chars = Array.from(part);
    const spots = [];
    chars.forEach((c, i) => { if (/[A-Za-zÀ-ɏͰ-ӿ]/.test(c)) spots.push(i); });
    if (spots.length < 2) {
        return null;
    }
    for (let attempt = 0; attempt < 10; attempt++) {
        // Not the first letter, and preferably not the last one either
        const pick = 1 + Math.floor(random() * Math.max(1, spots.length - (spots.length > 3 ? 2 : 1)));
        const i = spots[Math.min(pick, spots.length - 1)], c = chars[i];
        const out = chars.slice();
        const kind = random();
        const near = NEAR[c.toLowerCase()];
        if (kind < .5 && near) {
            const n = near[Math.floor(random() * near.length)];
            out[i] = c === c.toLowerCase() ? n : n.toUpperCase();
        } else if (kind < .75 && i + 1 < chars.length && spots.indexOf(i + 1) >= 0 && chars[i + 1] !== c) {
            out[i] = chars[i + 1];
            out[i + 1] = c;
        } else if (kind < .88 && spots.length > 3) {
            out.splice(i, 1);
        } else {
            out.splice(i, 0, c);
        }
        const wrong = out.join("");
        const letters = (before + wrong).replace(/^[^A-Za-zÀ-ɏͰ-ӿ]+|[^A-Za-zÀ-ɏͰ-ӿ]+$/g, "");
        if (wrong === part || Grammar.known(letters)) {
            continue; // not a mistake the spelling checker would notice
        }
        let keep = 0;
        while (keep < out.length && keep < chars.length && out[keep] === chars[keep]) keep++;
        return { wrong: wrong, keep: keep };
    }
    return null;
}

const KEY = 78 * MS, ERASE = 55 * MS, NOTICE = 430 * MS, WAVE_DELAY = 110 * MS;

// Keystrokes for one mistake and its correction: [delay, text, misspelled]
function slipSteps(before, part, mistake) {
    const steps = [];
    const wrong = Array.from(mistake.wrong), right = Array.from(part);
    for (let i = 1; i <= wrong.length; i++) steps.push([i === 1 ? 0 : KEY, before + wrong.slice(0, i).join(""), false]);
    steps.push([WAVE_DELAY, before + mistake.wrong, true]);
    for (let i = wrong.length - 1; i >= mistake.keep; i--) {
        steps.push([i === wrong.length - 1 ? NOTICE : ERASE, before + wrong.slice(0, i).join(""), i > mistake.keep]);
    }
    for (let i = mistake.keep + 1; i <= right.length; i++) {
        steps.push([i === mistake.keep + 1 ? KEY * 1.6 : KEY, before + right.slice(0, i).join(""), false]);
    }
    return steps;
}

function duration(steps) { return steps.reduce((sum, s) => sum + s[0], 0); }

// Keystrokes for getting `part` wrong first, or null without the time to fix it.
function planMistake(before, part, room, random) {
    const mistake = slip(before, part, random);
    if (!mistake) {
        return null;
    }
    const steps = slipSteps(before, part, mistake);
    const squeeze = Math.min(1, room * .85 / duration(steps));
    return squeeze < .62 ? null : steps.map(s => [s[0] * squeeze, s[1], s[2]]);
}

// Types `part` into `out`, with the planned mistake if there is one.
function typePart(out, before, part, start, sung, plan, random) {
    let steps = plan;
    if (!steps) {
        const chars = Array.from(part);
        const key = Math.min(120 * MS, sung * .7 / chars.length);
        steps = chars.map((c, i) => [i === 0 ? 0 : key * (.75 + random() * .5), before + chars.slice(0, i + 1).join(""), false]);
    }
    let t = start;
    for (const s of steps) {
        t += s[0];
        out.push({ t: t, text: s[1], wrong: s[2] });
    }
}

const HELD = 650 * MS;                 // a word sung this long counts as held
const MIN_MISTAKES = 4, MAX_MISTAKES = 8; // per song

// Times every syllable of the song and picks the few words that go wrong. The number
// per song is about the same, so with many held words each one rarely fails, and with
// few of them it is likely. They are spread over the song.
function planTyping(song, seed) {
    const all = [].concat.apply([], song);
    const candidates = [];
    all.forEach((w, n) => {
        const until = n + 1 < all.length ? Math.max(w.parts[0].start, all[n + 1].parts[0].start) : Infinity;
        w.parts.forEach((p, i) => {
            const last = i + 1 === w.parts.length;
            const to = last ? until : w.parts[i + 1].start;
            p.sung = Math.max(60 * MS, Math.min(p.end, to) - p.start);
            // After the word there may be a pause that leaves time for the correction
            p.room = Math.min(to - p.start - 60 * MS, p.sung + (last ? 700 : 250) * MS);
        });
        const held = w.parts.reduce((a, b) => b.sung > a.sung ? b : a);
        if (canDraw(w.text, "body")) {
            const before = w.parts.slice(0, w.parts.indexOf(held)).map(p => p.text).join("");
            const steps = planMistake(before, held.text, held.room, randomizer(hash(w.text) ^ n * 7919));
            if (steps) candidates.push({ part: held, steps: steps, order: n });
        }
    });
    const random = randomizer(seed);
    const count = Math.min(MIN_MISTAKES + Math.floor(random() * (MAX_MISTAKES - MIN_MISTAKES + 1)),
        Math.ceil(all.length / 25)); // fewer when there are hardly any lyrics
    let pool = candidates.filter(c => c.part.sung >= HELD);
    if (pool.length < count) { // hardly any held words: the longest ones have to do
        pool = candidates.sort((a, b) => b.part.sung - a.part.sung).slice(0, count * 3).sort((a, b) => a.order - b.order);
    }
    const picks = Math.min(count, pool.length);
    let previous = -Infinity;
    for (let i = 0; i < picks; i++) {
        const group = pool.slice(Math.floor(i * pool.length / picks), Math.floor((i + 1) * pool.length / picks));
        const apart = group.filter(c => c.part.start - previous > 8000 * MS);
        const from = apart.length > 0 ? apart : group;
        const pick = from[Math.floor(random() * from.length)];
        pick.part.plan = pick.steps;
        previous = pick.part.start;
    }
}

// ---- words ----------------------------------------------------------------------------
const WIDE = /[\u2E80-\u30FF\u3400-\u9FFF\uAC00-\uD7AF\uF900-\uFAFF\uFF00-\uFFEF]/; // written without spaces
const RTL = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]/;

// Lyric tokens are syllables: join them to words, and split scripts without
// spaces into characters so they can wrap.
function wordsOf(line) {
    const words = [];
    let open = null;
    for (const token of line.tokens) {
        const chars = Array.from(token.text);
        if (WIDE.test(token.text) && chars.length > 1) {
            const step = (token.endNs - token.startNs) / chars.length;
            chars.forEach((c, i) => words.push({ text: c, parts: [{ text: c, start: token.startNs + i * step, end: token.startNs + (i + 1) * step }],
                space: token.hasSpaceAfter && i === chars.length - 1 }));
            open = null;
            continue;
        }
        const part = { text: token.text, start: token.startNs, end: token.endNs };
        if (open && !WIDE.test(token.text) && !WIDE.test(open.text)) {
            open.text += token.text;
            open.parts.push(part);
            open.space = token.hasSpaceAfter;
        } else {
            open = { text: token.text, parts: [part], space: token.hasSpaceAfter };
            words.push(open);
        }
        if (token.hasSpaceAfter) open = null;
    }
    return words;
}

// ---- document ---------------------------------------------------------------------------
// lines: from LyricBackend; info: { title, byline }; measure(text, font) returns the
// width of text in scripts the bitmap font lacks.
//
// rows: { page, y, h, font, words, rtl, marks } and words { text, font, width, space }
// steps: everything that changes on screen, in order:
//   { t, row, word, text, wrong, marks, tip }
function buildDocument(lines, info, measure) {
    const rows = [];
    const keys = [];  // { t, row, word, text, wrong, enter }
    let page = 0, used = 0;

    const addRow = (kind, font, h) => {
        if (rows.length > 0 && used + h > PAGE_H - 2 * MARGIN_Y) {
            page++;
            used = 0;
        }
        rows.push({ index: rows.length, page: page, y: page * (PAGE_H + PAGE_GAP) + MARGIN_Y + used, h: h, line: 0,
            font: font, kind: kind, words: [], width: 0, rtl: false, marks: [], text: "" });
        used += h;
        rows[rows.length - 1].line = Math.round(used / ROW_H);
        return rows[rows.length - 1];
    };
    // Breaks words into rows and returns them; every word learns its place.
    const layout = (words, kind, font, h) => {
        const made = [addRow(kind, font, h)];
        const rtl = words.some(w => RTL.test(w.text));
        const gap = textWidth(" ", font);
        let x = 0;
        for (const w of words) {
            w.font = canDraw(w.text, font) ? font : "";
            w.width = w.font !== "" ? textWidth(w.text, font) : Math.ceil(measure(w.text, font));
            let row = made[made.length - 1];
            if (x + w.width > TEXT_W && row.words.length > 0) {
                row = addRow(kind, font, h);
                made.push(row);
                x = 0;
            }
            w.row = row.index;
            w.index = row.words.length;
            w.gap = w.space ? gap : 0;
            row.words.push(w);
            row.rtl = rtl;
            row.width = x + w.width;
            x += w.width + w.gap;
        }
        return made;
    };
    const plain = text => text.split(/\s+/).filter(s => s !== "").map(s => ({ text: s, parts: [], space: true }));

    const song = lines.map(wordsOf);
    planTyping(song, hash(info.title));
    const proof = Grammar.check(song.map(words => words.map(w => w.text)));
    const marked = []; // [word..word] marks waiting for the moment their last word is typed

    // ---- heading: typed during the intro, if there is one
    const firstAt = lines.reduce((t, l) => Math.min(t, l.tokens.length > 0 ? l.tokens[0].startNs : Infinity), Infinity);
    const heading = [["title", "title", TITLE_H, info.title], ["artist", "body", ROW_H, info.byline]];
    let letters = 0;
    for (const h of heading) letters += Array.from(h[3] || "").length;
    const intro = firstAt - 700 * MS;
    const pace = Math.min(75 * MS, (intro - 400 * MS) / Math.max(1, letters));
    const typed = pace > 18 * MS;
    let t = typed ? 400 * MS : -1;
    for (const h of heading) {
        const words = plain(h[3] || "");
        if (words.length === 0) continue;
        if (rows.length > 0) t += typed ? pace * 4 : 0;
        const made = layout(words, h[0], h[1], h[2]);
        keys.push({ t: t, row: made[0].index, word: 0, text: "", wrong: false });
        const random = randomizer(hash(h[3]));
        for (const w of words) {
            const chars = Array.from(w.text);
            chars.forEach((c, i) => {
                t += typed ? pace * (.6 + random() * .6) : 0;
                keys.push({ t: t, row: w.row, word: w.index, text: chars.slice(0, i + 1).join(""), wrong: false });
            });
            w.done = t;
        }
        if (!proof.foreign) {
            for (const m of Grammar.checkSpelling(words.map(w => w.text))) marked.push({ m: m, words: words });
        }
    }
    {
        const blank = addRow("blank", "body", ROW_H);
        t += typed ? pace * 4 : 0;
        keys.push({ t: t, row: blank.index, word: 0, text: "", wrong: false });
    }

    // ---- lyrics
    let previousEnd = null;
    lines.forEach((line, li) => {
        const words = song[li];
        if (words.length === 0) {
            return;
        }
        const start = words[0].parts[0].start;

        // A pause between verses becomes an empty paragraph
        const pause = previousEnd !== null && start - previousEnd > 3800 * MS;
        if (pause && used > 0) {
            const blank = addRow("blank", "body", ROW_H);
            if (blank.page > 0 && used === ROW_H) {
                rows.pop(); // no empty paragraph at the top of a page
                used = 0;
            } else {
                keys.push({ t: previousEnd + 350 * MS, row: blank.index, word: 0, text: "", wrong: false });
            }
        }
        const made = layout(words, "line", "body", ROW_H);
        // Enter: shortly after the last word, but never late for the next one
        const enter = previousEnd === null ? start - 400 * MS
            : pause ? previousEnd + 650 * MS : Math.min(previousEnd + 350 * MS, start - 30 * MS);
        keys.push({ t: enter, row: made[0].index, word: 0, text: "", wrong: false });

        words.forEach((w, wi) => {
            const random = randomizer(hash(w.text) ^ li * 7919 ^ wi * 104729);
            const before = keys.length;
            let typedSoFar = "";
            for (const p of w.parts) {
                typePart(keys, typedSoFar, p.text, p.start, p.sung, p.plan, random);
                typedSoFar += p.text;
            }
            for (let k = before; k < keys.length; k++) {
                keys[k].row = w.row;
                keys[k].word = w.index;
            }
            w.done = keys[keys.length - 1].t;
        });
        previousEnd = Math.max(words[words.length - 1].done, words[words.length - 1].parts[words[words.length - 1].parts.length - 1].end);
        for (const m of proof.lines[li]) marked.push({ m: m, words: words });
    });

    // Never run backwards (lines of different voices can overlap).
    for (let i = 1; i < keys.length; i++) keys[i].t = Math.max(keys[i].t, keys[i - 1].t);

    // ---- underlines, switched on once the words they cover are there
    const changes = keys.slice();
    for (const x of marked) {
        const from = x.words[x.m.a], to = x.words[x.m.b];
        const at = to.done + (x.m.kind === "spelling" ? 130 : 260) * MS;
        const tip = x.m.rule === "Spelling" ? (x.m.fix !== "" ? x.m.fix + "?" : "") : x.m.rule + (x.m.fix !== "" ? ": " + x.m.fix : "");
        for (let r = from.row; r <= to.row; r++) {
            rows[r].marks.push({ t: at, a: r === from.row ? from.index : 0, b: r === to.row ? to.index : rows[r].words.length - 1, red: x.m.kind === "spelling" });
        }
        changes.push({ t: at, mark: true, tip: tip, red: x.m.kind === "spelling", at: to });
        changes.push({ t: at + 2400 * MS, mark: true, tip: "" });
    }
    changes.forEach((c, i) => c.order = i);
    changes.sort((a, b) => a.t - b.t || a.order - b.order);

    const steps = [];
    let now = { t: -Infinity, row: 0, word: 0, text: "", wrong: false, tip: "", tipRed: false, tipWord: 0, tipUntil: 0, key: -Infinity };
    steps.push(now);
    for (const c of changes) {
        now = Object.assign({}, now, { t: c.t });
        if (!c.mark) {
            if (c.row !== now.row) now.tip = "";
            Object.assign(now, { row: c.row, word: c.word, text: c.text, wrong: c.wrong, key: c.t });
        } else if (c.tip !== "") {
            if (c.at.row === now.row) Object.assign(now, { tip: c.tip, tipRed: c.red, tipWord: c.at.index, tipUntil: c.t + 2400 * MS });
        } else if (c.t >= now.tipUntil) {
            now.tip = "";
        }
        steps.push(now);
    }
    for (const row of rows) row.text = row.words.map(w => w.text + (w.gap > 0 ? " " : "")).join("").trim();
    return { rows: rows, steps: steps, pages: page + 1, foreign: proof.foreign };
}

// Index of the step at `pos`; `hint` is the previous result.
function stepAt(doc, pos, hint) {
    const s = doc.steps;
    if (hint < s.length && s[hint].t <= pos && (hint + 1 >= s.length || s[hint + 1].t > pos)) {
        return hint;
    }
    let lo = 0, hi = s.length - 1;
    while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (s[mid].t <= pos) lo = mid;
        else hi = mid - 1;
    }
    return lo;
}

// What to draw in one row: { words: [{ text, font, x, width }], marks: [{ x, w, red }], caret }.
// Finished rows are complete; in the current one only the words typed so far exist.
function rowView(doc, index, step, measure) {
    const row = doc.rows[index];
    const current = index === step.row;
    const shown = [];
    let x = 0, gap = 0;
    for (let i = 0; i < row.words.length && (!current || i <= step.word); i++) {
        const w = row.words[i];
        const partial = current && i === step.word;
        if (partial && step.text === "") break;
        const text = partial ? step.text : w.text;
        const width = text === w.text ? w.width : w.font !== "" ? textWidth(text, w.font) : Math.ceil(measure(text, row.font));
        x += gap;
        shown.push({ text: text, font: w.font, x: x, width: width });
        x += width;
        gap = w.gap;
    }
    const left = row.rtl ? TEXT_W - x : 0; // left aligned, right-to-left scripts on the right
    for (const s of shown) s.x = left + (row.rtl ? x - s.x - s.width : s.x);
    const marks = [];
    const line = (a, b, red) => {
        const p = shown[a], q = shown[b], from = Math.min(p.x, q.x);
        marks.push({ x: from, w: Math.max(p.x + p.width, q.x + q.width) - from, red: red });
    };
    for (const m of row.marks) {
        if (m.t <= step.t && m.b < shown.length) line(m.a, m.b, m.red);
    }
    if (current && step.wrong && shown.length > 0) line(shown.length - 1, shown.length - 1, true);
    marks.sort((a, b) => a.red - b.red); // red on top
    return { words: shown, marks: marks, caret: row.rtl ? left : left + x,
        column: shown.reduce((n, s) => n + Array.from(s.text).length + 1, 0) };
}

// Where the camera looks, as a distance from the left margin. It frames the line as a
// whole and leans towards the cursor: that starts left of the middle and ends right of
// it, further out the longer the line is. The beginning of the line stays in view.
// `half` is half the width of the window.
const LEAN = .35;

function cameraAt(row, caret, half) {
    const middle = row.rtl ? TEXT_W - row.width / 2 : row.width / 2;
    const x = middle + (caret - middle) * LEAN;
    const reach = half - 30; // room for the ruler and the scroll bar
    return row.rtl ? Math.max(x, TEXT_W - reach) : Math.min(x, reach);
}

export { buildDocument, stepAt, rowView, cameraAt, canDraw, glyph, textWidth, textPath, fit, wavePath, ascent, fontHeight, MARGIN_X, MARGIN_Y, PAGE_GAP, PAGE_H, PAGE_W, ROWS_PER_PAGE, ROW_H, TEXT_W };
