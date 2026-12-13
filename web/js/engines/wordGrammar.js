// From ilovelyrics (GPL-3.0), package/contents/ui/WordGrammar.js at ca7535b. Only the QML
// pragma/import lines were changed into an ES module import and export list.
import * as List from "./wordList.js";

// Proofreader of the "Word" full-screen theme: a spelling checker and a small
// rule-based grammar checker in the spirit of Word 2003, including its taste for
// pedantry. Everything is a pure function of the lyrics.
//
// check(lines) takes one array of words per lyric line and returns one array of
// marks per line:
//   { a, b, kind: "spelling" | "grammar", rule, fix }
// a..b are the (inclusive) words to underline. Spelling errors and repeated words
// are red, everything else is green.

// ---- word list ------------------------------------------------------------------
const NOUN = 1, VERB = 2, ADJ = 4;

// Classes of a word exactly as listed, or -1 (binary search in one sorted string).
function listed(word) {
    const s = List.WORDS;
    let lo = 0, hi = s.length - 1;
    while (lo < hi) {
        const mid = (lo + hi) >> 1;
        const from = s.lastIndexOf("\n", mid) + 1;
        const to = s.indexOf("\n", from);
        if (to < 0) {
            hi = from - 1;
            continue;
        }
        const entry = s.substring(from, to - 1);
        if (entry === word) {
            return s.charCodeAt(to - 1) - 48;
        }
        if (entry < word) {
            lo = to;
        } else {
            hi = from - 1;
        }
    }
    return -1;
}

function set(words) {
    const out = {};
    for (const w of words.split(/\s+/)) {
        if (w !== "") out[w] = true;
    }
    return out;
}
function has(table, w) { return table.hasOwnProperty(w); }

// base past participle
const IRREGULAR = `arise arose arisen|awake awoke awoken|beat beat beaten|become became become|begin began begun
|bend bent bent|bet bet bet|bite bit bitten|bleed bled bled|blow blew blown|break broke broken|bring brought brought
|build built built|burst burst burst|buy bought bought|catch caught caught|choose chose chosen|come came come
|cost cost cost|creep crept crept|cut cut cut|deal dealt dealt|dig dug dug|do did done|draw drew drawn
|drink drank drunk|drive drove driven|eat ate eaten|fall fell fallen|feed fed fed|feel felt felt|fight fought fought
|find found found|flee fled fled|fly flew flown|forget forgot forgotten|forgive forgave forgiven|freeze froze frozen
|get got gotten|give gave given|go went gone|grow grew grown|hang hung hung|have had had|hear heard heard
|hide hid hidden|hit hit hit|hold held held|hurt hurt hurt|keep kept kept|kneel knelt knelt|know knew known
|lead led led|leave left left|lend lent lent|let let let|lie lay lain|light lit lit|lose lost lost|make made made
|mean meant meant|meet met met|pay paid paid|put put put|quit quit quit|read read read|ride rode ridden
|ring rang rung|rise rose risen|run ran run|say said said|see saw seen|seek sought sought|sell sold sold
|send sent sent|set set set|shake shook shaken|shine shone shone|shoot shot shot|show showed shown|shut shut shut
|sing sang sung|sink sank sunk|sit sat sat|sleep slept slept|slide slid slid|speak spoke spoken|spend spent spent
|spin spun spun|stand stood stood|steal stole stolen|stick stuck stuck|strike struck struck|swear swore sworn
|sweep swept swept|swim swam swum|swing swung swung|take took taken|teach taught taught|tear tore torn
|tell told told|think thought thought|throw threw thrown|understand understood understood|wake woke woken
|wear wore worn|weep wept wept|win won won|write wrote written`.split("|").map(v => v.trim().split(/\s+/));

const IRR_BASE = {}, IRR_FORM = {}, PARTICIPLE = {};
for (const v of IRREGULAR) {
    IRR_BASE[v[0]] = v;
    IRR_FORM[v[1]] = v;
    IRR_FORM[v[2]] = v;
    PARTICIPLE[v[2]] = v;
}

// The words `w` may be an inflected form of, undoing one regular ending.
function stems(w, ending) {
    if (!w.endsWith(ending) || w.length - ending.length < 2) {
        return [];
    }
    const s = w.slice(0, -ending.length), n = s.length;
    const out = [s, s + "e"];
    if (s[n - 1] === "i") out.push(s.slice(0, -1) + "y");
    if (n > 2 && s[n - 1] === s[n - 2]) out.push(s.slice(0, -1));
    return out;
}

// Classes of a word or of the word it is formed from, or -1 when it is unknown.
const classCache = {};
function classOf(word) {
    const key = "_" + word;
    if (classCache[key] === undefined) {
        classCache[key] = findClass(word, 2);
    }
    return classCache[key];
}

function findClass(w, depth) {
    let c = listed(w);
    w = w.toLowerCase();
    if (c < 0) c = listed(w);
    if (c >= 0) {
        return c;
    }
    if (w.endsWith("'s") || w.endsWith("s'")) {
        return findClass(w.slice(0, w.endsWith("'s") ? -2 : -1), depth);
    }
    if (depth <= 0) {
        return -1;
    }
    for (const s of stems(w, "s").concat(w.endsWith("es") ? stems(w, "es") : [])) {
        if (s.endsWith("s") && !s.endsWith("ss")) continue;
        c = s === w.slice(0, -1) + "e" ? -1 : findClass(s, depth - 1);
        if (c >= 0) return c;
    }
    for (const e of ["ed", "ing"]) {
        for (const s of stems(w, e)) {
            c = findClass(s, 0);
            if (c >= 0 && ((c & VERB) || (e === "ing" && has(IRR_BASE, s)))) return VERB;
        }
    }
    for (const e of ["er", "est", "ly", "ness", "less", "able", "ment", "ion", "ions", "ive", "y", "ful"]) {
        for (const s of stems(w, e)) {
            if (s.length > 2 && findClass(s, 0) >= 0) return e === "er" || e === "est" ? ADJ : e === "ly" ? 0 : NOUN;
        }
    }
    const pre = /^(un|re|dis|de|in)(.{4,})$/.exec(w);
    if (pre) {
        return findClass(pre[2], depth - 1);
    }
    return -1;
}

function known(word) {
    if (word === "" || /\d/.test(word) || word.length === 1) {
        return true;
    }
    return word.split("-").every(part => part === "" || part.length === 1 || /^(un|non|ex|re)$/.test(part)
        || classOf(part) >= 0 || (/in'$/.test(part) && classOf(part.slice(0, -1) + "g") >= 0));
}

function isBaseVerb(w) { return has(IRR_BASE, w) || ((listed(w) > 0) && (listed(w) & VERB) !== 0); }
function isThird(w) {
    if (w === "has" || w === "does" || w === "goes") return true;
    if (!w.endsWith("s") || w.endsWith("ss") || w.endsWith("'s")) return false;
    return isBaseVerb(w.slice(0, -1)) || (w.endsWith("es") && isBaseVerb(w.slice(0, -2)))
        || (w.endsWith("ies") && isBaseVerb(w.slice(0, -3) + "y"));
}
function isIng(w) {
    if (w === "goin'" || w === "going") return true;
    const full = /in'$/.test(w) ? w.slice(0, -1) + "g" : w;
    return full.length > 4 && stems(full, "ing").some(isBaseVerb);
}
function isParticiple(w) {
    return has(PARTICIPLE, w) || (w.endsWith("ed") && stems(w, "ed").some(isBaseVerb));
}
function isPlural(w) {
    return /[^su']s$/.test(w) && listed(w) < 0
        && [w.slice(0, -1), w.slice(0, -2), w.slice(0, -3) + "y"].some(s => s.length > 1 && listed(s) > 0 && (listed(s) & NOUN));
}
function isComparative(w) {
    return w === "better" || w === "worse"
        || (listed(w) <= 0 && stems(w, "er").some(s => listed(s) > 0 && (listed(s) & ADJ)));
}

// ---- vocabulary of the rules ------------------------------------------------------
const AUX = set(`am is are was were be been being do does did have has had can could will would shall should may might
    must don't doesn't didn't haven't hasn't hadn't can't couldn't won't wouldn't shouldn't mustn't isn't aren't
    wasn't weren't ain't cannot gonna wanna gotta gimme lemme tryna dunno let's`);
const SUBJECT = set("i you he she it we they");
const SUBJECT_CONTRACTED = /^(i|you|he|she|it|we|they|that|there|what|who|where|here|how)'(m|re|s|ve|ll|d)$/;
// A pronoun right after one of these starts a clause (so it is a subject).
const STARTERS = set(`and but or if when where while because 'cause cause cuz 'cuz that what how why since so than like
    as until till 'til before after then now maybe oh yeah well baby girl boy though although once whenever wherever
    whatever hey ooh no yes see`);
const DETERMINER = set("the a an my your his her our their this that these those every each no some any");
const ADVERB = set("never always just really still only ever also even already probably truly almost finally");
const PREPOSITION = set("for with to about of from between without behind beside around near like by at on in");
const S3_VERBS = set(`go want need make take come know say see feel look love like give get live think turn call keep
    run leave hold move mean seem start stop walk talk drive hate miss wait break burn sing play believe try try
    smile cry dance tell bring ride work pay`);
const PERCEIVED = set("love want need call trust see know hate blame kiss choose miss leave hold touch tell ask");
const PLAIN_ADVERB = { slow: "slowly", quick: "quickly", real: "really", different: "differently", serious: "seriously",
    easy: "easily", bad: "badly", careful: "carefully", gentle: "gently", tender: "tenderly" };
const UNINFLECTED = set("people children men women police feet teeth folks");
const VOCAL = /^(o+h*|a+h*|u+h+|h+u+h|h+m+|m+|e+h|h+e+y+|y+e+a*h*|y+a+h*|n+a+h*|l+a+h*|d+a+h*|d+oo+|w+h*o+a*h*|o+o+h*|ay+|uh-huh|ha(ha)*|sha|ba|ra|bam|pa|ah-.*|oh-.*)$/;

const INFORMAL = {
    "gonna": "going to", "wanna": "want to", "gotta": "have to", "gimme": "give me", "lemme": "let me",
    "kinda": "kind of", "sorta": "sort of", "outta": "out of", "tryna": "trying to", "ain't": "is not",
    "'cause": "because", "cuz": "because", "'cuz": "because", "y'all": "you all", "dunno": "do not know",
    "'em": "them", "'til": "until", "ya": "you", "gon'": "going to", "'bout": "about", "c'mon": "come on",
    "ma'am": "madam", "yeah": "", "'round": "around", "gotcha": "got you", "betcha": "bet you",
    "coulda": "could have", "shoulda": "should have", "woulda": "would have", "imma": "I am going to", "finna": "about to"
};
const NEGATIVE = set(`don't didn't doesn't ain't can't won't never isn't wasn't couldn't wouldn't nobody not cannot
    haven't hasn't hadn't shouldn't aren't weren't`);
const SECOND_NEGATIVE = { "no": "any", "nothing": "anything", "nothin'": "anything", "nobody": "anybody",
    "none": "any", "never": "ever", "nowhere": "anywhere" };
const MISSPELLED = {
    dont: "don't", cant: "can't", im: "I'm", ive: "I've", youre: "you're", thats: "that's", didnt: "didn't",
    doesnt: "doesn't", isnt: "isn't", wasnt: "wasn't", aint: "ain't", couldnt: "couldn't", wouldnt: "wouldn't",
    shouldnt: "shouldn't", whats: "what's", theres: "there's", alot: "a lot", alright: "all right", thru: "through",
    nite: "night", tho: "though", luv: "love", til: "until", "till": "", wont: "won't", lets: "", hes: "he's", shes: "she's",
    youll: "you'll", theyre: "they're", ur: "your", u: "you", r: "are", wit: "", da: "the", dat: "that", em: "them",
    fo: "for", mo: "more", "lil'": "little", lil: "little", bout: "about", tonite: "tonight", definately: "definitely",
    recieve: "receive", seperate: "separate", untill: "until", wierd: "weird", "o'": "of", "ol'": "old", "n'": "and",
    woah: "whoa", hm: "hmm", yeh: "yeah", favourite: "favorite", colour: "color", colours: "colors"
};

// ---- tokens -----------------------------------------------------------------------
function token(raw) {
    const s = String(raw).replace(/[‘’ʼ`´]/g, "'").replace(/[‐‑]/g, "-");
    const m = /^([^A-Za-zÀ-ʯͰ-ӿ\d']*)(.*?)([^A-Za-zÀ-ʯͰ-ӿ\d']*)$/.exec(s);
    let core = m[2];
    let open = m[1], close = m[3];
    if (/^'.*[^sn]'$/.test(core) || core === "'") { // quoted word, not an elision
        core = core.slice(1, -1);
        open += "'";
    }
    return { raw: raw, word: core, w: core.toLowerCase(), open: open, close: close };
}

// Punctuation or a bracket between word i and the next.
function stopAfter(t, i) {
    return i >= t.length - 1 || /[,.;:!?)\]—–"”…-]/.test(t[i].close) || /[(\["“—–-]/.test(t[i + 1].open)
        || t[i].w === "" || t[i + 1].w === "";
}

function clauseStart(t, i) { return i === 0 || stopAfter(t, i - 1) || has(STARTERS, t[i - 1].w); }

// Index of the next word of the same clause, skipping adverbs like "just"; -1 if none.
function nextWord(t, i) {
    while (!stopAfter(t, i)) {
        i++;
        if (!has(ADVERB, t[i].w)) return i;
    }
    return -1;
}

function looksLikeVerb(t, i) {
    const w = t[i].w, before = i > 0 && !stopAfter(t, i - 1) ? t[i - 1].w : "";
    if (has(AUX, w) || SUBJECT_CONTRACTED.test(w)) return true;
    if (has(DETERMINER, before) || /.'s$/.test(before) || before === "to") return false; // "my love", "to fall"
    return isBaseVerb(w) || has(IRR_FORM, w) || isThird(w) || (w.endsWith("ed") && isParticiple(w));
}

// ---- spelling ---------------------------------------------------------------------
const LETTERS = "etaoinshrdlucmfwygpbvkxqjz'";
const fixCache = {};

// Best guess for an unknown word, or "".
function suggestion(word) {
    const w = word.toLowerCase();
    const key = "_" + w;
    if (fixCache[key] !== undefined) {
        return fixCache[key];
    }
    let best = has(MISSPELLED, w) ? MISSPELLED[w] : "";
    const open = /^(.+)in'?$/.exec(w);
    if (best === "" && open && classOf(open[1] + "ing") >= 0) {
        best = open[1] + "ing";
    }
    // "loooove" -> "love"
    const squeezed = w.replace(/(.)\1{2,}/g, "$1"), doubled = w.replace(/(.)\1{2,}/g, "$1$1");
    if (best === "" && squeezed !== w) {
        best = listed(doubled) >= 0 ? doubled : listed(squeezed) >= 0 ? squeezed : "";
    }
    if (best === "" && w.length > 3 && w.length < 14) {
        const tries = [];
        for (let i = 0; i < w.length - 1; i++) tries.push(w.slice(0, i) + w[i + 1] + w[i] + w.slice(i + 2));
        for (let i = 1; i < w.length; i++) tries.push(w.slice(0, i) + w.slice(i + 1));
        for (let i = 1; i < w.length; i++) for (const l of LETTERS) tries.push(w.slice(0, i) + l + w.slice(i + 1));
        for (let i = 1; i <= w.length; i++) for (const l of LETTERS) tries.push(w.slice(0, i) + l + w.slice(i));
        for (const t of tries) {
            if (listed(t) >= 0) {
                best = t;
                break;
            }
        }
    }
    if (best !== "" && /^[A-ZÀ-Þ]/.test(word)) {
        best = best[0].toUpperCase() + best.slice(1);
    }
    fixCache[key] = best;
    return best;
}

function misspelled(tok) {
    const w = tok.w;
    if (w === "" || !/[a-zà-ʯ]/.test(w)) return false;
    if (has(INFORMAL, w)) return false; // green, see "Colloquialism"
    if (/[-*_]$/.test(tok.open) || /[*_]/.test(tok.raw)) return false; // censored
    if (tok.word.length > 1 && /^[A-Z]{2,}s$|^[^a-z]+$/.test(tok.word)) return false; // Word skips capitals too
    if (has(MISSPELLED, w)) return MISSPELLED[w] !== "";
    if (/in'$/.test(w)) return true;
    return !known(tok.word.replace(/^'+|'+$/g, ""));
}

// ---- grammar ----------------------------------------------------------------------
const VOWEL_SOUND = /^([aeiou](?!$)|hour|honest|honou?r|heir)/;
const CONSONANT_SOUND = /^(uni(?!n[^aiou]|m)|us[aeiu]|uti|eu|ew|one|once|ouija|ur[aeiou]|uk)/;

function grammar(t, next, capitals, add) {
    const n = t.length;
    const at = i => i >= 0 && i < n ? t[i].w : "";
    // Words i..i+k-1 without punctuation in between.
    const joined = (i, k) => {
        for (let j = i; j < i + k - 1; j++) {
            if (j + 1 >= n || stopAfter(t, j)) return false;
        }
        return i + k <= n;
    };

    for (let i = 0; i < n; i++) {
        const w = at(i);
        if (w === "") continue;
        const one = joined(i, 2) ? at(i + 1) : "", two = joined(i, 3) ? at(i + 2) : "";
        const prev = i > 0 && !stopAfter(t, i - 1) ? at(i - 1) : "";

        if (one === w && w !== "that" && w !== "had") add(i + 1, i + 1, "Repeated Word", "delete one", "spelling");
        if (t[i].word === "i" || /^i'(m|ve|ll|d)$/.test(t[i].word)) add(i, i, "Capitalization", t[i].word.replace("i", "I"));
        if (INFORMAL[w]) add(i, i, "Colloquialism", INFORMAL[w]);

        // Articles
        if (w === "a" && one.length > 1 && VOWEL_SOUND.test(one) && !CONSONANT_SOUND.test(one)) add(i, i + 1, "Article", "an " + one);
        if (w === "an" && one.length > 1 && (!VOWEL_SOUND.test(one) || CONSONANT_SOUND.test(one))) add(i, i + 1, "Article", "a " + one);

        // Commonly confused words
        if (w === "your" && (/^(the|a|an|so|not|my|gonna|welcome|too|always|never)$/.test(one) || (isIng(one) && two !== "" && one !== "king"))) {
            add(i, i + 1, "Commonly Confused Words", "you're " + one);
        }
        if (w === "you're" && /^(eyes|heart|name|hands|body|lips|mind|own|face|arms|voice)$/.test(one)) add(i, i + 1, "Commonly Confused Words", "your " + one);
        if (w === "its" && /^(a|an|the|been|not|all|so|gonna|my|your|just|too|time|over|like|never|always|hard|ok|okay|me)$/.test(one)) {
            add(i, i + 1, "Commonly Confused Words", "it's " + one);
        }
        if (w === "it's" && one === "own") add(i, i + 1, "Commonly Confused Words", "its own");
        if (w === "their" && /^(is|are|was|were|will|ain't|isn't)$/.test(one)) add(i, i + 1, "Commonly Confused Words", "there " + one);
        if (/^(there|they're)$/.test(w) && /^(own|eyes|hearts?|names?|lives)$/.test(one)) add(i, i + 1, "Commonly Confused Words", "their " + one);
        if (w === "to" && /^(much|many|late|soon|bad)$/.test(one) && two !== "to") add(i, i + 1, "Commonly Confused Words", "too " + one);
        if (one === "then" && two !== "" && (isComparative(w) || w === "more" || w === "less" || w === "rather")) {
            add(i, i + 1, "Commonly Confused Words", w + " than");
        }
        if (one === "loose" && /^(to|gonna|don't|will|can't|i'll|you'll|never|could)$/.test(w)) add(i + 1, i + 1, "Commonly Confused Words", "lose");
        if (/^(could|should|would|might|must|coulda)$/.test(w) && one === "of") add(i, i + 1, "Verb Form", w + " have");
        if (/^(to|gonna|i|we|you|just|and|wanna|i'll|can|let's)$/.test(prev) && w === "lay" && /^(here|with|beside|in|on|awake|there|around|next|still)$/.test(one)) {
            add(i, i, "Commonly Confused Words", "lie");
        }
        if (/^(laying|layin')$/.test(w) && /^(here|with|beside|in|on|awake|there|around|next|still|down|by)$/.test(one)) {
            add(i, i, "Commonly Confused Words", "lying");
        }
        if (w === "less" && isPlural(one)) add(i, i + 1, "Number Agreement", "fewer " + one);

        // Wordiness
        if (w === "off" && one === "of") add(i, i + 1, "Wordiness", "off");
        if (w === "inside" && one === "of") add(i, i + 1, "Wordiness", "inside");
        if (w === "outside" && one === "of") add(i, i + 1, "Wordiness", "outside");
        if (w === "try" && one === "and" && two !== "try" && isBaseVerb(two)) add(i, i + 2, "Verb Form", "try to " + two);
        if (w === "could" && one === "care" && two === "less") add(i, i + 2, "Negation", "couldn't care less");

        // Comparison
        if ((w === "more" || w === "most") && (isComparative(one) || /^(best|worst)$/.test(one))) add(i, i + 1, "Comparative Use", one);

        // Adverbs
        if (w === "real" && one !== "" && (listed(one) & ADJ) && !has(DETERMINER, prev)) add(i, i + 1, "Adverb Use", "really " + one);
        if (/^(doing|doin'|done|did)$/.test(w) && one === "good" && stopAfter(t, i + 1)) add(i, i + 1, "Adverb Use", w + " well");
        if (/^(think|act|drive|move|walk|run|go|dance|talk|play|breathe|treat)$/.test(w) && has(PLAIN_ADVERB, one) && stopAfter(t, i + 1)) {
            add(i, i + 1, "Adverb Use", w + " " + PLAIN_ADVERB[one]);
        }
        if (w === "to" && /^(really|never|always|truly|just|finally|ever|only|slowly)$/.test(one) && isBaseVerb(two)
                && (listed(two) & NOUN) === 0) {
            add(i, i + 2, "Split Infinitive", "");
        }

        // Demonstratives
        if (w === "them" && /^(boys|girls|haters|days|nights|eyes|things|people|streets|kids|cars|ones|dudes|guys|lights|jeans|shoes|boots|hands|lips|words|diamonds|bottles)$/.test(one)) {
            add(i, i + 1, "Pronoun Use", "those " + one);
        }
        if (w === "this" && isPlural(one) && !isThird(one)) add(i, i + 1, "Number Agreement", "these " + one);
        if ((w === "these" || w === "those") && /^(kind|type|sort|thing|girl|boy|night|day|song|word)$/.test(one)) add(i, i + 1, "Number Agreement", w + " " + one + "s");
        if ((w === "every" || w === "each") && isPlural(one)) add(i, i + 1, "Number Agreement", w + " " + one.slice(0, -1));
        if (/^(there's|here's|where's)$/.test(w)) {
            let j = i + 1, many = false;
            while (joined(i, j - i + 1) && /^(no|some|all|so|always|still|only|just|too|these|those|many|two|three|four|five|ten|a|million|thousand|hundred)$/.test(at(j))) {
                if (/^(many|two|three|four|five|ten|these|those|million|thousand|hundred)$/.test(at(j))) many = true;
                j++;
            }
            if (joined(i, j - i + 1) && (many || (j > i + 1 && at(j - 1) !== "a" && isPlural(at(j))))) {
                add(i, j, "Subject-Verb Agreement", w.slice(0, -2) + " are");
            }
        }

        // Pronouns
        if ((w === "me" || w === "him" || w === "her") && one === "and" && two !== "" && (i === 0 || prev === "")
                && !isBaseVerb(two) && !has(SUBJECT, two)) {
            add(i, i + 2, "Pronoun Use", w === "me" ? "... and I" : w === "him" ? "he and ..." : "she and ...");
        }
        if (has(PREPOSITION, w) && two === "and" && joined(i, 4) && at(i + 3) === "i" && (joined(i, 5) ? !looksLikeVerb(t, i + 4) : true)) {
            add(i, i + 3, "Pronoun Use", one + " and me");
        }
        if (w === "who" && /^(do|did|does|can|will|could|would|should)$/.test(one) && has(SUBJECT, two) && joined(i, 4) && has(PERCEIVED, at(i + 3))) {
            add(i, i, "Pronoun Use", "whom");
        }
        if (w === "like" && has(SUBJECT, one) && /^(do|did|does|said|was|am|used)$/.test(two) && prev !== "i" && prev !== "you") {
            add(i, i + 2, "Commonly Confused Words", "as " + (one === "i" ? "I" : one) + " " + two);
        }

        // Negation
        if (has(NEGATIVE, w)) {
            for (let j = i + 1; j < n && j <= i + 5 && !stopAfter(t, j - 1) && !has(STARTERS, at(j).replace(/^no$/, "-")); j++) {
                if (has(SECOND_NEGATIVE, at(j)) && !(w === "never" && at(j) === "never")) {
                    add(i, j, "Double Negation", SECOND_NEGATIVE[at(j)]);
                    break;
                }
            }
        }

        // Subject and verb
        if (has(SUBJECT, w) && clauseStart(t, i)) {
            const j = nextWord(t, i), v = j < 0 ? "" : at(j), third = w === "he" || w === "she" || w === "it";
            const I = w === "i" ? "I" : w, be = w === "i" ? "am" : third ? "is" : "are";
            const wishful = prev === "if" || at(i - 1) === "wish";
            const asked = prev === "that" || prev === "so"; // "that he be", "so it be"
            if (v === "") {
                // nothing follows the pronoun
            } else if (!third && /^(is|isn't)$/.test(v)) {
                add(i, j, "Subject-Verb Agreement", I + " " + be + (v === "isn't" ? " not" : ""));
            } else if (!third && w !== "i" && /^(was|wasn't)$/.test(v)) {
                add(i, j, "Subject-Verb Agreement", I + " " + v.replace("was", "were"));
            } else if (!third && /^(has|hasn't|does|doesn't)$/.test(v)) {
                add(i, j, "Subject-Verb Agreement", I + " " + { has: "have", "hasn't": "haven't", does: "do", "doesn't": "don't" }[v]);
            } else if (!third && isThird(v) && (!isPlural(v) || has(S3_VERBS, v.replace(/s$/, ""))) && listed(v) < 0) {
                add(i, j, "Subject-Verb Agreement", I + " " + v.replace(/ies$/, "y").replace(/s$/, ""));
            } else if (third && /^(don't|do|have|haven't|are|aren't)$/.test(v)) {
                add(i, j, "Subject-Verb Agreement", w + " " + { "don't": "doesn't", do: "does", have: "has", "haven't": "hasn't", are: "is", "aren't": "isn't" }[v]);
            } else if (third && has(S3_VERBS, v) && !asked && !wishful) {
                add(i, j, "Subject-Verb Agreement", w + " " + (v === "go" ? "goes" : /[^aeiou]y$/.test(v) ? v.slice(0, -1) + "ies" : /(ss|ch|sh)$/.test(v) ? v + "es" : v + "s"));
            } else if (v === "be" && !asked && !wishful) {
                add(i, j, "Verb Form", I + " " + be);
            } else if (v === "been") {
                add(i, j, "Verb Form", I + (third ? " has" : " have") + " been");
            } else if (v === "seen") {
                add(i, j, "Verb Form", I + " saw");
            } else if (v === "gone" || v === "gonna" || v === "gon'" || v === "tryna" || (isIng(v) && v !== "bring")) {
                const verb = " " + (v === "tryna" ? "trying to" : has(INFORMAL, v) ? "going to" : v);
                add(i, j, "Verb Form", /^(what|where|why|how|who|when)$/.test(prev) ? be + " " + I + verb : I + " " + be + verb);
            } else if (w !== "i" && w !== "it" && /^(so|too|the)$/.test(v) && prev !== "than" && prev !== "like" && j + 1 < n && !stopAfter(t, j)) {
                add(i, j, "Verb Form", I + " " + be + " " + v);
            }
            if (w !== "you" && w !== "we" && w !== "they" && v === "was"
                    && (at(i - 1) === "wish" || (prev === "if" && joined(j, 2) && /^(a|an|the|your|in|you|him|her)$/.test(at(j + 1))))) {
                add(i, j, "Subjunctive", I + " were");
            }
        } else if (has(SUBJECT, w) && at(i - 1) === "wish" && one === "was" && w !== "you") {
            add(i, i + 1, "Subjunctive", (w === "i" ? "I" : w) + " were");
        }
        // "my baby don't", "love don't"
        if (w === "don't" && one !== "" && prev !== "" && !has(SUBJECT, prev)) {
            const det = has(DETERMINER, at(i - 2)) && clauseStart(t, i - 2) && joined(i - 2, 3)
                && !/^(these|those|all|some|no)$/.test(at(i - 2)) && listed(prev) > 0 && (listed(prev) & NOUN) && !/[^s]s$/.test(prev) && !has(UNINFLECTED, prev);
            if (det || (clauseStart(t, i - 1) && /^(love|life|money|time|everybody|everyone|nobody|somebody|someone|this|that)$/.test(prev))) {
                add(i - 1, i, "Subject-Verb Agreement", prev + " doesn't");
            }
        }
        if (i === 0 && /^(what|where|why|how)$/.test(w) && has(SUBJECT, one) && isBaseVerb(two) && /\?/.test(t[n - 1].close)) {
            add(0, 2, "Verb Form", w + (/^(he|she|it)$/.test(one) ? " does " : " do ") + one + " " + two);
        }
        if (i === 0 && w === "where" && n > 2 && at(n - 1) === "at") add(n - 1, n - 1, "Wordiness", "delete \"at\"");

        // Passive voice, only with the agent spelled out ("was broken by")
        if (isParticiple(w) && one === "by" && i > 0) {
            for (let j = i - 1; j >= 0 && j >= i - 2 && !stopAfter(t, j); j--) {
                if (/^(is|are|was|were|am|be|been|being|got)$/.test(at(j)) || /'(m|re)$/.test(at(j))) {
                    add(j, i + 1, "Passive Voice", "");
                    break;
                }
            }
        }
    }

    sentence(t, next, capitals, add);
}

// Rules about the line as a whole.
function sentence(t, next, capitals, add) {
    const n = t.length;
    const first = t[0];
    const words = t.filter(x => x.w !== "" && !VOCAL.test(x.w));
    if (capitals && /^[a-zà-ÿ]/.test(first.word)) {
        add(0, 0, "Capitalization", first.word[0].toUpperCase() + first.word.slice(1));
    }
    const verbs = [];
    for (let i = 0; i < n; i++) {
        if (t[i].w !== "" && !VOCAL.test(t[i].w) && looksLikeVerb(t, i)) verbs.push(i);
    }
    // "The one that got away": the only verbs belong to a relative clause
    const rel = t.findIndex((x, i) => i > 0 && (x.w === "that" || x.w === "who") && !stopAfter(t, i - 1));
    const relative = rel > 0 && !/^(is|was|'s)$/.test(rel + 1 < n ? t[rel + 1].w : "") && !has(STARTERS, t[rel - 1].w)
        && has(DETERMINER, t.slice(0, rel).map(x => x.w).find(w => !has(STARTERS, w)) || "") && verbs.length === 1 && verbs[0] > rel;
    const distinct = {};
    for (const x of words) distinct[x.w] = !/^(no|yes|not)$/.test(x.w);
    if (Object.keys(distinct).filter(w => distinct[w]).length >= 3 && (verbs.length === 0 || relative)) {
        add(0, n - 1, "Fragment", "consider revising", "grammar", true);
        return;
    }
    // Two complete sentences joined by a comma only
    const subject = i => (has(SUBJECT, t[i].w) && i + 1 < n && !stopAfter(t, i) && verbs.indexOf(nextWord(t, i)) >= 0)
        || /^(i|you|he|she|it|we|they)'(m|re|s|ve|ll|d)$/.test(t[i].w);
    if (!has(STARTERS, first.w) && !/^(unless|who|when|if)$/.test(first.w)) {
        for (let i = 1; i < n; i++) {
            if (/,/.test(t[i - 1].close) && subject(i)) {
                // The part right before the comma has to be a sentence, not "when I sleep, ..."
                let from = i - 1;
                while (from > 0 && !stopAfter(t, from - 1)) from--;
                let whole = !/["“”]/.test(t[i].open);
                let before = false;
                for (let j = from; j < i; j++) {
                    if (/^(when|if|while|as|because|'cause|since|until|'til|though|unless|whenever|before|after|once|said)$/.test(t[j].w)) whole = false;
                    if (clauseStart(t, j) && subject(j)) before = true;
                }
                if (whole && before) {
                    add(i - 1, i, "Comma Splice", "use a semicolon", "grammar", true);
                    break;
                }
            }
        }
    }
    // A question without its mark (it may also end on the next line)
    const asks = /^(do|does|did|can|could|will|would|are|is|am|have|has|don't|didn't|won't|can't|should|shall|ain't)$/.test(first.w)
            && n > 2 && has(SUBJECT, t[1].w)
        || /^(what|why|where|how|who|when)$/.test(first.w) && n > 2 && /^(do|does|did|can|could|will|would|are|am|is|have|should)$/.test(t[1].w)
            && has(SUBJECT, t[2].w);
    const ends = /\?/.test(t.map(x => x.close).join("")) || (next.length > 0 && /\?/.test(next.map(x => x.close).join("")));
    if (asks && !ends) {
        add(n - 1, n - 1, "Punctuation", "add a question mark", "grammar", true);
    }
}

// ---- entry points -------------------------------------------------------------------
const OTHER_SCRIPT = /[\u0370-\u1DFF\u2E80-\uFEFF]/;

// Share of distinct words that are not English, ignoring "ooh", names and slang.
function foreignShare(tokens) {
    const seen = {};
    let all = 0, unknown = 0;
    for (const t of tokens) {
        if (t.w === "" || VOCAL.test(t.w) || has(seen, t.w) || /\d/.test(t.w)) continue;
        seen[t.w] = true;
        all++;
        if (!has(INFORMAL, t.w) && !has(MISSPELLED, t.w) && !/in'$/.test(t.w) && !known(t.word.replace(/^'+|'+$/g, ""))) unknown++;
    }
    return all > 0 ? unknown / all : 0;
}

function checkSpelling(words) {
    const out = [];
    words.forEach((raw, i) => {
        const tok = token(raw);
        if (misspelled(tok)) {
            out.push({ a: i, b: i, kind: "spelling", rule: "Spelling", fix: suggestion(tok.word) });
        }
    });
    return out;
}

// Returns { foreign, lines }. In a song that is largely not English, only its
// English lines are checked (Word switches the proofing language the same way).
function check(lines) {
    const tokens = lines.map(words => words.map(token));
    const foreign = foreignShare([].concat.apply([], tokens)) > .30;
    const started = tokens.filter(t => t.length > 0 && /^[A-Za-zÀ-ÿ]/.test(t[0].word));
    const capitals = started.filter(t => /^[A-ZÀ-Þ]/.test(t[0].word)).length > started.length * .7;
    const result = tokens.map((t, li) => {
        if (t.length === 0 || OTHER_SCRIPT.test(lines[li].join("")) || (foreign && (foreignShare(t) > .15 || t.length < 3))) {
            return [];
        }
        const marks = checkSpelling(lines[li]);
        const found = [];
        grammar(t, tokens[li + 1] || [], capitals, (a, b, rule, fix, kind, whole) => {
            found.push({ a: a, b: b, kind: kind || "grammar", rule: rule, fix: fix, whole: !!whole });
        });
        // Remarks about the whole line only when there is nothing more precise to say,
        // and a slang word inside a larger error is part of that error.
        const precise = found.filter(m => !m.whole);
        for (const m of found) {
            if (m.whole && precise.some(p => p.rule !== "Colloquialism")) continue;
            if (m.rule === "Colloquialism" && found.some(p => p !== m && p.a <= m.a && p.b >= m.b && p.b > p.a && p.kind === "grammar")) continue;
            marks.push(m);
        }
        return marks.sort((x, y) => x.b - y.b || x.a - y.a);
    });
    return { foreign: foreign, lines: result };
}

export { check, checkSpelling, known };
