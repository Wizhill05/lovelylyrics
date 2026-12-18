// The Tunnel theme's car sounds: when things happen (the sound itself needs a browser).
import assert from "node:assert/strict";
import { eventsBetween, blinkEdges, curveAt, passLoudness, driveEvents, engineFirings, ENGINE_RPM } from "../../web/js/themes/tunnelSound.js";

const near = (a, b, eps = 1e-9) => Math.abs(a - b) < eps;

// Events in (a, b], also across the loop's end, at their time in that run of the loop.
{
    const list = [[1, "a"], [63, "b"]];
    assert.deepEqual(eventsBetween(list, 62.5, 65.5, 64).map(([t, e]) => [t, e[1]]), [[63, "b"], [65, "a"]]);
    assert.deepEqual(eventsBetween(list, 0, 1, 64).map(([t]) => t), [1]);
    assert.deepEqual(eventsBetween(list, 1, 2, 64), []);
    assert.deepEqual(eventsBetween(list, 130, 129, 64), []);
    // One that starts before the loop does (a car heard coming at its very beginning).
    assert.deepEqual(eventsBetween([[-0.9, "c"]], 62.9, 63.2, 64).map(([t]) => t), [63.1]);
    assert.deepEqual(eventsBetween([[-0.9, "c"]], 191.0, 191.2, 64).map(([t]) => Math.round(t * 10) / 10), [191.1]);
    // Nothing twice when the windows follow one another.
    const all = [];
    for (let a = 0; a < 200; a += 0.3) all.push(...eventsBetween(list, a, a + 0.3, 64).map(([t]) => t));
    assert.deepEqual(all.map((t) => Math.round(t)), [1, 63, 65, 127, 129, 191, 193]);
}

// The relay clicks as the lamp goes on and off, and the lamp is off at the end.
{
    const e = blinkEdges([[10, 11, 1]], 1.5);
    assert.deepEqual(e.map(([t, on]) => [Math.round(t * 1000), on]), [[10000, true], [10333, false], [10667, true], [11000, false]]);
    const f = blinkEdges([[0, 0.9, -1]], 1.5);
    assert.deepEqual(f.map(([t, on]) => [Math.round(t * 1000), on]), [[0, true], [333, false], [667, true], [900, false]]);
    assert.equal(f.at(-1)[1], false);
}

// Curves repeat with the loop.
{
    assert.ok(near(curveAt([0, 10], 1, 0.5), 5));
    assert.ok(near(curveAt([0, 10], 1, 1.5), 5));
    assert.ok(near(curveAt([0, 10], 1, 2), 0));
    assert.ok(near(curveAt([0, 10, 20, 30], 2, -0.25), 15));
}

// A passing car is loudest when level, the same either side of that, and louder in the next lane.
{
    assert.ok(passLoudness(0, 3.5, 30) > passLoudness(0.2, 3.5, 30));
    assert.ok(near(passLoudness(-0.3, 3.5, 30), passLoudness(0.3, 3.5, 30)));
    assert.ok(passLoudness(0, -3.5, 30) > passLoudness(0, 7, 30));
    assert.ok(passLoudness(0.3, 3.5, 35) < passLoudness(0.3, 3.5, 29));
}

// Everything from the track, in order.
{
    const drive = { knocks: [[5, 1], [1, 0.5]], blinks: [[2, 3, 1]], blinkHz: 1.5, passes: [[4, 3.5, 30]], fans: [6] };
    const ev = driveEvents(drive);
    assert.deepEqual(ev.map((e) => e[1]), ["knock", "relay", "relay", "pass", "relay", "relay", "knock", "fan"]);
    assert.ok(ev.every((e, i) => i === 0 || e[0] >= ev[i - 1][0]));
    assert.equal(ev.find((e) => e[1] === "pass")[2], 4);
    assert.deepEqual(driveEvents({}), []);
}


// The engine: whole cycles, so it loops without a seam; no offset; and an engine, not a hum: the
// firing (three a turn) loudest, the half and whole orders under it, and rough in between.
{
    const rate = 8000, cycles = 40;
    const { body, rasp } = engineFirings(rate, cycles);
    assert.equal(body.length, Math.round(cycles * 120 / ENGINE_RPM * rate));
    assert.equal(rasp.length, body.length);
    const mean = body.reduce((a, b) => a + b, 0) / body.length;
    assert.ok(Math.abs(mean) < 1e-4 && body.every(Number.isFinite));
    const n = body.length, seconds = n / rate;
    const at = (hz) => {
        const k = Math.round(hz * seconds);
        let re = 0, im = 0;
        for (let i = 0; i < n; i++) { re += body[i] * Math.cos(2 * Math.PI * k * i / n); im -= body[i] * Math.sin(2 * Math.PI * k * i / n); }
        return Math.hypot(re, im);
    };
    const turn = ENGINE_RPM / 60;
    const firing = at(3 * turn);
    for (const o of [0.5, 1, 1.5, 2, 4.5, 6]) {
        const v = at(o * turn);
        assert.ok(v < firing, `order ${o} under the firing`);
        if (o <= 2) assert.ok(v > firing * 0.03, `order ${o} there`);
    }
    assert.ok(at(3.1 * turn) > firing * 0.002, "rough between the orders");
}

console.log("tunnel car sounds: ok");
