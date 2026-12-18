// The car's sounds for the Tunnel theme, made in the browser (WebAudio) and kept in step with the
// video: the engine (a flat six: its revs, and how hard it works), the tyres and the wind, a knock at every joint
// in the road, the indicator's relay, the cars we pass and the fans overhead. All of it comes from
// the "drive" part of track.json; nothing is recorded. Off unless the settings turn it on.

export const LEVELS = { off: 0, quiet: 0.2, on: 0.45 };
const AHEAD = 0.3;          // seconds of events put on the audio clock ahead of the picture
const PASS_PRE = 1.4;       // a passing car is heard this long before it is level with us
const FAN_PRE = 0.9;
const RESYNC = 0.12;        // the picture this far from where the sound expects it: a seek or a stall

// Events after a and up to b (video seconds; b may be past the loop's end, a run of the loop
// later), each as [its time in that run, the event]. `time` says when an event starts.
export function eventsBetween(list, a, b, loop, time = (e) => e[0]) {
    const out = [];
    if (!(b > a)) return out;
    for (let k = Math.floor(a / loop) - 1; k <= Math.floor(b / loop) + 1; k++) {
        for (const e of list) {
            const t = time(e) + k * loop;
            if (t > a && t <= b) out.push([t, e]);
        }
    }
    return out.sort((x, y) => x[0] - y[0]);
}

// The indicator's lamp goes on and off: [time, lit], from its blinks ([from, to, side]).
export function blinkEdges(blinks, hz) {
    const out = [];
    for (const [a, b] of blinks) {
        const n = Math.floor((b - a) * 2 * hz + 1e-9);
        for (let k = 0; k <= n; k++) out.push([a + k / (2 * hz), k % 2 === 0]);
        if (n % 2 === 0) out.push([b, false]);
    }
    return out;
}

// A curve sampled `rate` times a second over the loop, at time t (it repeats).
export function curveAt(values, rate, t) {
    const n = values.length;
    const x = ((t * rate) % n + n) % n;
    const i = Math.floor(x), u = x - i;
    return values[i] * (1 - u) + values[(i + 1) % n] * u;
}

// How loud a passing car is around the moment it is level with us (dt seconds away): its noise
// spreads out as it comes nearer, and it is nearer when it is in the next lane.
export function passLoudness(dt, across, slower) {
    const d = Math.max(1.6, Math.abs(across));
    return (3.5 / d) / (1 + (slower * dt / d) ** 2);
}

function rng(seed) {
    let s = seed >>> 0;
    return () => {
        s = (s + 0x6d2b79f5) >>> 0;
        let t = Math.imul(s ^ (s >>> 15), 1 | s);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

function noiseBuffer(ctx, seconds, kind, seed) {
    const n = Math.floor(seconds * ctx.sampleRate);
    const buf = ctx.createBuffer(1, n, ctx.sampleRate);
    const d = buf.getChannelData(0);
    const r = rng(seed);
    let b0 = 0, b1 = 0, b2 = 0, last = 0;
    for (let i = 0; i < n; i++) {
        const w = r() * 2 - 1;
        if (kind === "brown") {
            last = (last + 0.02 * w) / 1.02;
            d[i] = last * 3.5;
        } else if (kind === "pink") {
            b0 = 0.99765 * b0 + w * 0.099;
            b1 = 0.963 * b1 + w * 0.2965;
            b2 = 0.57 * b2 + w * 1.0526;
            d[i] = (b0 + b1 + b2 + w * 0.1848) * 0.2;
        } else {
            d[i] = w;
        }
    }
    // The ends meet without a click when it loops.
    const m = Math.min(n >> 1, Math.floor(0.02 * ctx.sampleRate));
    for (let i = 0; i < m; i++) {
        const u = i / m;
        d[i] = d[i] * u + d[n - m + i] * (1 - u);
    }
    return buf;
}

function reverb(ctx, seconds, decay, seed) {
    const n = Math.floor(seconds * ctx.sampleRate);
    const buf = ctx.createBuffer(2, n, ctx.sampleRate);
    for (let c = 0; c < 2; c++) {
        const d = buf.getChannelData(c);
        const r = rng(seed + c);
        for (let i = 0; i < n; i++) {
            const t = i / ctx.sampleRate;
            d[i] = (r() * 2 - 1) * Math.exp(-t / decay) * Math.min(1, t / 0.012);
        }
    }
    return buf;
}

// The engine, a flat six, made from its firings: each cylinder's exhaust pulse in turn (1-6-2-4-3-5,
// so the two banks take turns), no two alike. The banks' pipes differ a little, which gives the growl
// at one and a half times the crank's speed; each cylinder is a little stronger or weaker, which gives
// the lumpy undertone at half of it; the crank and what turns with it shake the car once and twice a
// turn; and every firing differs from the last, which makes it rough rather than a hum. Heard inside,
// a pulse is soft (the car takes its edge off): the measure was a 911 recorded from its seat on the
// autobahn, whose engine orders these follow. Made once at ENGINE_RPM, played faster or slower for
// other revs.
export const ENGINE_RPM = 4500;
const CYLINDERS = [1.0, 0.86, 1.12, 0.93, 1.06, 0.84];  // in firing order; odd places are the other bank
const OTHER_BANK = 0.88;
const SHAKE = [0.08, 0.095];                           // once and twice a turn
const ROUGH = 0.6;                                     // how much of a pulse is noise

// `cycles` engine cycles (two turns each) at `rate` samples a second, looping without a seam:
// { body, rasp }, the pressure pulses and shaking, and the noise of the burning.
export function engineFirings(rate, cycles = 240, seed = 21) {
    const n = Math.round(cycles * 120 / ENGINE_RPM * rate);
    const body = new Float32Array(n), rasp = new Float32Array(n);
    const r = rng(seed);
    const gauss = () => (r() + r() + r() + r() - 2) * 1.73;     // about normal, spread 1
    const step = n / (cycles * 6);                               // samples from one firing to the next
    const width = 0.21 * step;                                   // a pulse's spread
    const ring = 2 * Math.PI * 1150 / rate, ringFor = 0.0012 * rate, burn = 0.0013 * rate;
    const reach = Math.ceil(3.5 * width);
    for (let j = 0; j < cycles * 6; j++) {
        const k = j % 6, bank = k % 2;
        const at = j * step + bank * 0.00025 * rate + gauss() * 0.05 * step;
        const a = CYLINDERS[k] * (bank ? OTHER_BANK : 1) * (1 + 0.2 * gauss());
        const ph = r() * 2 * Math.PI;
        for (let i = Math.ceil(at - reach); i < at + 4 * reach; i++) {
            const t = i - at, w = ((i % n) + n) % n;
            if (t < reach) body[w] += a * Math.exp(-0.5 * (t / width) ** 2) * (1 + ROUGH * (r() * 2 - 1));
            if (t >= 0) {
                body[w] += a * 0.06 * Math.exp(-t / ringFor) * Math.sin(ring * t + ph);
                rasp[w] += a * Math.exp(-t / burn) * (r() * 2 - 1);
            }
        }
    }
    // The shaking, each turn a little different (it repeats with the loop: whole turns).
    const turn = n / (cycles * 2);
    for (const [h, size] of SHAKE.entries()) {
        const sway = Array.from({ length: cycles * 2 }, () => 1 + 0.3 * gauss());
        const ph = r() * 2 * Math.PI;
        for (let i = 0; i < n; i++) {
            const x = i / turn, q = Math.floor(x), u = x - q;
            const m = sway[q] * (1 - u) + sway[(q + 1) % sway.length] * u;
            body[i] += size * m * Math.sin(2 * Math.PI * (h + 1) * x + ph);
        }
    }
    for (const d of [body, rasp]) {
        let mean = 0;
        for (let i = 0; i < n; i++) mean += d[i];
        mean /= n;
        let sq = 0;
        for (let i = 0; i < n; i++) { d[i] -= mean; sq += d[i] * d[i]; }
        const k = 0.25 / Math.sqrt(sq / n);
        for (let i = 0; i < n; i++) d[i] *= k;
    }
    return { body, rasp };
}

function node(ctx, kind, props = {}) {
    const n = kind === "gain" ? ctx.createGain() : kind === "filter" ? ctx.createBiquadFilter()
        : kind === "pan" ? ctx.createStereoPanner() : kind === "osc" ? ctx.createOscillator() : null;
    for (const [k, v] of Object.entries(props)) {
        if (n[k] instanceof AudioParam) n[k].value = v;
        else n[k] = v;
    }
    return n;
}

function chain(...nodes) {
    for (let i = 1; i < nodes.length; i++) nodes[i - 1].connect(nodes[i]);
    return nodes[nodes.length - 1];
}

// Everything that makes the sound, on one audio context, into `out`.
export class CarVoices {
    constructor(ctx, out) {
        this.ctx = ctx;
        this.out = out;
        this.random = rng(5);
        const white = noiseBuffer(ctx, 3, "white", 1), pink = noiseBuffer(ctx, 4, "pink", 2), brown = noiseBuffer(ctx, 5, "brown", 3);
        this.white = white;
        const loop = (buf, rate = 1) => {
            const s = ctx.createBufferSource();
            s.buffer = buf;
            s.loop = true;
            s.playbackRate.value = rate;
            s.start(0);
            return s;
        };
        // Inside, what comes from outside is muffled by the car; in the tunnel it rings.
        const room = ctx.createConvolver();
        room.buffer = reverb(ctx, 1.6, 0.42, 7);
        this.outside = node(ctx, "filter", { type: "lowpass", frequency: 2600, Q: 0.5 });
        const wet = node(ctx, "gain", { gain: 0.35 });
        this.outside.connect(out);
        chain(this.outside, room, wet, out);

        // The engine, behind us and heard through the car: its body muffled more the less it works,
        // and the rasp of the burning coming through when it works hard. `engine` switches it.
        const { body, rasp } = engineFirings(ctx.sampleRate);
        const firings = ctx.createBuffer(2, body.length, ctx.sampleRate);
        firings.copyToChannel(body, 0);
        firings.copyToChannel(rasp, 1);
        this.firings = loop(firings);
        const split = ctx.createChannelSplitter(2);
        this.firings.connect(split);
        const shaper = ctx.createWaveShaper();
        shaper.curve = Float32Array.from({ length: 1025 }, (_, i) => Math.tanh(1.4 * (i / 512 - 1)) / Math.tanh(1.4));
        this.engine = node(ctx, "gain", { gain: 1 });
        this.engine.connect(out);
        this.engineTone = node(ctx, "filter", { type: "lowpass", frequency: 600, Q: 0.7 });
        this.engineGain = node(ctx, "gain", { gain: 0.2 });
        split.connect(shaper, 0);
        chain(shaper, node(ctx, "filter", { type: "highpass", frequency: 28, Q: 0.7 }),
            node(ctx, "filter", { type: "lowshelf", frequency: 150, gain: 4 }), this.engineTone,
            node(ctx, "filter", { type: "lowpass", frequency: 1100, Q: 0.5 }), this.engineGain, this.engine);
        this.raspGain = node(ctx, "gain", { gain: 0.02 });
        const raspBand = node(ctx, "filter", { type: "bandpass", frequency: 800, Q: 0.6 });
        split.connect(raspBand, 1);
        chain(raspBand, node(ctx, "filter", { type: "lowpass", frequency: 1300, Q: 0.5 }), this.raspGain, this.engine);

        // Tyres on concrete, and the wind round the windscreen.
        chain(loop(brown), node(ctx, "filter", { type: "lowpass", frequency: 380, Q: 0.6 }), node(ctx, "gain", { gain: 0.55 }), out);
        chain(loop(pink), node(ctx, "filter", { type: "bandpass", frequency: 850, Q: 0.7 }), node(ctx, "gain", { gain: 0.16 }), out);
        this.wind = node(ctx, "gain", { gain: 0.05 });
        chain(loop(white, 0.93), node(ctx, "filter", { type: "bandpass", frequency: 1700, Q: 0.6 }), this.wind, out);
        const gust = node(ctx, "osc", { frequency: 0.17 });
        gust.start(0);
        chain(gust, node(ctx, "gain", { gain: 0.018 }), this.wind.gain);

        // The relay sits in the dashboard, left of the middle.
        this.relayOut = node(ctx, "pan", { pan: -0.3 });
        this.relayOut.connect(out);
    }

    // The engine at revs (x1000 rpm) and load (0..1), from audio time `at`.
    steer(at, revs, load) {
        this.firings.playbackRate.setTargetAtTime(revs * 1000 / ENGINE_RPM, at, 0.06);
        this.engineTone.frequency.setTargetAtTime(320 + 1100 * load, at, 0.08);
        this.engineGain.gain.setTargetAtTime(0.21 + 0.4 * load, at, 0.08);
        this.raspGain.gain.setTargetAtTime(0.016 + 0.08 * load * load, at, 0.08);
    }

    // The engine heard or not (the rest of the car's sounds stay).
    hearEngine(on, at) {
        this.engine.gain.setTargetAtTime(on ? 1 : 0, at, 0.1);
    }

    // White noise into `into`, for a while from `at`.
    burst(at, seconds, into) {
        const s = this.ctx.createBufferSource();
        s.buffer = this.white;
        s.connect(into);
        s.start(at, this.random() * (this.white.duration - seconds - 0.1), seconds + 0.05);
    }

    // A joint in the road under a wheel: a thud through the car, and a slap from the tyre outside.
    knock(at, size) {
        const ctx = this.ctx;
        const o = node(ctx, "osc", { type: "sine", frequency: 75 });
        o.frequency.setValueAtTime(78, at);
        o.frequency.exponentialRampToValueAtTime(42, at + 0.14);
        const g = node(ctx, "gain", { gain: 0 });
        g.gain.setValueAtTime(0, at);
        g.gain.linearRampToValueAtTime(0.55 * size, at + 0.006);
        g.gain.setTargetAtTime(0, at + 0.006, 0.05);
        chain(o, g, this.out);
        o.start(at);
        o.stop(at + 0.4);
        const f = node(ctx, "filter", { type: "bandpass", frequency: 340, Q: 0.9 });
        const n = node(ctx, "gain", { gain: 0 });
        n.gain.setValueAtTime(0, at);
        n.gain.linearRampToValueAtTime(0.5 * size, at + 0.003);
        n.gain.setTargetAtTime(0, at + 0.003, 0.035);
        f.connect(n);
        this.burst(at, 0.3, f);
        n.connect(this.outside);
    }

    // The indicator's relay: a click as the lamp goes on, a softer one as it goes off.
    relay(at, lit) {
        const ctx = this.ctx;
        const f = node(ctx, "filter", { type: "bandpass", frequency: lit ? 3200 : 2500, Q: 1.4 });
        const g = node(ctx, "gain", { gain: 0 });
        g.gain.setValueAtTime(0, at);
        g.gain.linearRampToValueAtTime(lit ? 0.9 : 0.6, at + 0.0008);
        g.gain.setTargetAtTime(0, at + 0.0008, 0.006);
        f.connect(g);
        g.connect(this.relayOut);
        this.burst(at, 0.05, f);
        const o = node(ctx, "osc", { type: "sine", frequency: lit ? 1850 : 1450 });
        const og = node(ctx, "gain", { gain: 0 });
        og.gain.setValueAtTime(0, at);
        og.gain.linearRampToValueAtTime(0.05, at + 0.001);
        og.gain.setTargetAtTime(0, at + 0.001, 0.012);
        chain(o, og, this.relayOut);
        o.start(at);
        o.stop(at + 0.1);
    }

    // A curve for an AudioParam, fn(seconds from `at`), over at-pre .. at+pre: only what is still to
    // come if that began already. null if it is over.
    curve(at, pre, fn, steps) {
        const t0 = Math.max(at - pre, this.ctx.currentTime), long = at + pre - t0;
        if (long < 0.05) return null;
        const v = new Float32Array(steps);
        for (let k = 0; k < steps; k++) v[k] = fn(t0 - at + long * k / (steps - 1));
        return { t0, long, v };
    }

    // A car going by: `at` is when it is level with us, `across` how far to the side (m, + right).
    pass(at, across, slower) {
        const ctx = this.ctx;
        const most = passLoudness(0, across, slower);
        const loud = this.curve(at, PASS_PRE, (dt) => 0.22 * passLoudness(dt, across, slower), 64);
        if (!loud) return;
        // Panned hardest when it is level.
        const pan = this.curve(at, PASS_PRE, (dt) => Math.sign(across) * 0.7 * (0.4 + 0.6 * passLoudness(dt, across, slower) / most), 64);
        const { t0, long } = loud;
        const f = node(ctx, "filter", { type: "bandpass", frequency: 700, Q: 0.8 });
        f.frequency.setValueAtTime(950 - 430 * (t0 - (at - PASS_PRE)) / (2 * PASS_PRE), t0);
        f.frequency.exponentialRampToValueAtTime(520, t0 + long);
        const g = node(ctx, "gain", { gain: 0 });
        g.gain.setValueCurveAtTime(loud.v, t0, long);
        const p = node(ctx, "pan", { pan: 0 });
        p.pan.setValueCurveAtTime(pan.v, t0, long);
        chain(f, g, p, this.outside);
        this.burst(t0, long, f);
    }

    // A jet fan overhead: a roar that swells and goes.
    fan(at) {
        const ctx = this.ctx;
        const loud = this.curve(at, FAN_PRE, (dt) => 0.10 / (1 + (dt / 0.28) ** 2), 32);
        if (!loud) return;
        const { t0, long } = loud;
        const f = node(ctx, "filter", { type: "lowpass", frequency: 300, Q: 0.7 });
        const g = node(ctx, "gain", { gain: 0 });
        g.gain.setValueCurveAtTime(loud.v, t0, long);
        chain(f, g, this.outside);
        this.burst(t0, long, f);
        const o = node(ctx, "osc", { type: "triangle", frequency: 96 });
        const og = node(ctx, "gain", { gain: 0 });
        og.gain.setValueCurveAtTime(loud.v.map((v) => v * 0.35), t0, long);
        chain(o, og, this.outside);
        o.start(t0);
        o.stop(t0 + long + 0.05);
    }
}

// What happens when, from the track: [time it is scheduled from, what, ...].
export function driveEvents(drive) {
    const out = [];
    for (const [t, size] of drive.knocks || []) out.push([t, "knock", size]);
    for (const [t, lit] of blinkEdges(drive.blinks || [], drive.blinkHz || 1.5)) out.push([t, "relay", lit]);
    for (const [t, across, slower] of drive.passes || []) out.push([t - PASS_PRE, "pass", t, across, slower]);
    for (const t of drive.fans || []) out.push([t - FAN_PRE, "fan", t]);
    return out.sort((a, b) => a[0] - b[0]);
}

function play(voices, at, e, shift) {
    if (e[1] === "knock") voices.knock(at, e[2]);
    else if (e[1] === "relay") voices.relay(at, e[2]);
    else if (e[1] === "pass") voices.pass(e[2] + shift, e[3], e[4]);
    else if (e[1] === "fan") voices.fan(e[2] + shift);
}

// Live: follows the video's clock.
export class CarSound {
    constructor(drive, loop) {
        this.drive = drive;
        this.loop = loop;
        this.events = driveEvents(drive);
        this.ctx = null;
        this.level = 0;
        this.engineOn = true;
        this.offset = null;         // audio time minus video time
        this.until = 0;             // video time scheduled up to
        this.lastVideo = null;
    }

    setLevel(level) {
        this.level = level;
        if (level > 0 && !this.ctx) {
            const AC = window.AudioContext || window.webkitAudioContext;
            if (!AC) return;
            this.ctx = new AC();
            this.master = node(this.ctx, "gain", { gain: 0 });
            const squash = this.ctx.createDynamicsCompressor();
            squash.threshold.value = -12;
            squash.ratio.value = 4;
            chain(this.master, squash, this.ctx.destination);
            this.voices = new CarVoices(this.ctx, this.master);
            this.voices.hearEngine(this.engineOn, 0);
        }
        if (!this.ctx) return;
        const now = this.ctx.currentTime;
        this.master.gain.cancelScheduledValues(now);
        this.master.gain.setTargetAtTime(level, now, 0.15);
        if (level > 0) this.resume();
        else setTimeout(() => { if (this.level === 0) this.ctx?.suspend(); }, 600);
    }

    // The engine can be left out, the rest kept.
    setEngine(on) {
        this.engineOn = on;
        this.voices?.hearEngine(on, this.ctx.currentTime);
    }

    // Browsers start sound only after a click or a key: the page calls this on one, too.
    resume() {
        if (this.ctx && this.level > 0 && this.ctx.state !== "running") this.ctx.resume().catch(() => {});
    }

    pause() {
        if (this.ctx && this.ctx.state === "running") this.ctx.suspend().catch(() => {});
        this.offset = null;
    }

    // The video is at v seconds (counting on over the loops); called for each frame shown.
    follow(v) {
        const ctx = this.ctx;
        if (!ctx || this.level === 0 || ctx.state !== "running") return;
        const now = ctx.currentTime;
        // What is put on the audio clock now is heard this much later.
        const at = now - (ctx.outputLatency || 0) - (ctx.baseLatency || 0);
        const expected = this.offset === null ? null : at - this.offset;
        if (expected === null || Math.abs(expected - v) > RESYNC || v < (this.lastVideo ?? v)) {
            this.offset = at - v;           // a jump: start again from here
            this.until = v;
        } else {
            this.offset += 0.05 * ((at - v) - this.offset);     // follow it gently
        }
        this.lastVideo = v;
        const to = v + AHEAD;
        for (const [t, e] of eventsBetween(this.events, this.until, to, this.loop)) {
            play(this.voices, Math.max(now, t + this.offset), e, t - e[0] + this.offset);
        }
        this.until = Math.max(this.until, to);
        const d = this.drive;
        this.voices.steer(now, curveAt(d.revs, d.rate, v), curveAt(d.load, d.rate, v));
    }

    close() {
        this.level = 0;
        this.ctx?.close().catch(() => {});
        this.ctx = null;
    }
}

// The same sounds, made all at once for a stretch of the video: an AudioBuffer.
export async function renderCarSound(drive, loop, from, seconds, level = LEVELS.on, rate = 48000, engine = true) {
    const ctx = new OfflineAudioContext(2, Math.ceil(seconds * rate), rate);
    const master = node(ctx, "gain", { gain: level });
    const squash = ctx.createDynamicsCompressor();
    squash.threshold.value = -12;
    squash.ratio.value = 4;
    chain(master, squash, ctx.destination);
    const voices = new CarVoices(ctx, master);
    voices.hearEngine(engine, 0);
    for (let k = 0; k <= seconds * 20; k++) {
        const t = k / 20;
        voices.steer(t, curveAt(drive.revs, drive.rate, from + t), curveAt(drive.load, drive.rate, from + t));
    }
    for (const [t, e] of eventsBetween(driveEvents(drive), from - PASS_PRE, from + seconds, loop)) {
        play(voices, Math.max(0, t - from), e, t - e[0] - from);
    }
    return ctx.startRendering();
}

// 16-bit WAV bytes of an AudioBuffer.
export function wavBytes(buf) {
    const ch = buf.numberOfChannels, n = buf.length, rate = buf.sampleRate;
    const out = new DataView(new ArrayBuffer(44 + n * ch * 2));
    const text = (at, s) => { for (let i = 0; i < s.length; i++) out.setUint8(at + i, s.charCodeAt(i)); };
    text(0, "RIFF"); out.setUint32(4, 36 + n * ch * 2, true); text(8, "WAVE");
    text(12, "fmt "); out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, ch, true);
    out.setUint32(24, rate, true); out.setUint32(28, rate * ch * 2, true); out.setUint16(32, ch * 2, true); out.setUint16(34, 16, true);
    text(36, "data"); out.setUint32(40, n * ch * 2, true);
    const data = [...Array(ch)].map((_, c) => buf.getChannelData(c));
    for (let i = 0, at = 44; i < n; i++) {
        for (let c = 0; c < ch; c++, at += 2) out.setInt16(at, Math.max(-1, Math.min(1, data[c][i])) * 32767, true);
    }
    return new Uint8Array(out.buffer);
}
