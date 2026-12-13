// The Word theme's shaders: ilovelyrics' shaders/crt.frag and shaders/glow.frag (GPL-3.0),
// converted from Vulkan GLSL to GLSL ES 3.00 by tools/convert_word_shaders.py: the uniform block
// became plain uniforms and qt_TexCoord0 a local. The maths is unchanged.

export const CRT_FS = `#version 300 es
precision highp float;
in vec2 uv;
out vec4 fragColor;

// A cathode ray tube filmed with a camera.
//
// The tube shows a low resolution picture as glowing pixels on a slightly bulging
// screen: scanlines, red/green/blue phosphor stripes, a plastic frame lit by the
// picture and a switch-on animation. The camera adds what a lens and a sensor do:
// bloom and halation, a veil of stray light, falloff towards the corners, color
// fringes, softer corners, the dark band of a shutter out of step with the tube,
// soft highlights and grain.
//
// aim() and warp() are repeated in word.js (toDesk) to find what the mouse points at.

uniform float bulge;
uniform float time;
uniform float power;
uniform float blurred;
uniform float margin;
uniform vec2 res;
uniform vec2 grid;
uniform vec4 shot;
uniform sampler2D source;
uniform sampler2D glow; // the picture, blurred a little
uniform sampler2D haze; // the picture, blurred a lot

const float PI = 3.14159265;

float hash(vec2 p) {
    vec3 q = fract(vec3(p.xyx) * 0.1031);
    q += dot(q, q.yzx + 33.33);
    return fract((q.x + q.y) * q.z);
}

float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x),
               mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}

// Where the camera points: -1..1 in the frame -> -1..1 on the monitor
vec2 aim(vec2 p) {
    float a = res.y / res.x;
    vec2 s = vec2(p.x, p.y * a);
    float cr = cos(shot.z), sr = sin(shot.z);
    s = vec2(cr * s.x - sr * s.y, sr * s.x + cr * s.y) * shot.w;
    return vec2(s.x, s.y / a) + shot.xy;
}

// -1..1 on the monitor -> -1..1 in the picture
vec2 warp(vec2 p) {
    float a = res.y / res.x;
    float r2 = p.x * p.x + p.y * p.y * a * a;
    return p * (1.0 + bulge * r2) / vec2(1.0 + bulge, 1.0 + bulge * a * a);
}

vec3 light(vec2 px) { return pow(texture(source, clamp(px / grid, 0.0, 1.0)).rgb, vec3(2.2)); }

// Hard-edged pixels, blended only within \`w\` of their border.
vec2 crisp(vec2 px, vec2 w) {
    vec2 f = fract(px);
    return floor(px) + clamp(f / w, 0.0, 0.5) + clamp((f - 1.0) / w + 0.5, 0.0, 0.5);
}

void main() {
    vec2 qt_TexCoord0 = vec2(uv.x, 1.0 - uv.y);
    vec2 frame = qt_TexCoord0 * 2.0 - 1.0;
    float a = res.y / res.x;
    // 0 in the middle of the frame, 1 in the corners
    float off2 = dot(frame * vec2(1.0, a), frame * vec2(1.0, a)) / (1.0 + a * a);

    vec2 q = warp(aim(frame));
    vec2 fw = max(fwidth(q) * 0.5 * grid, vec2(1e-4));
    vec2 glass = q; // before the switch-on animation changes the picture

    // Rounded edge of the glass: distance in units of half the screen height
    vec2 size = vec2(grid.x / grid.y, 1.0);
    vec2 d = abs(glass) * size - (size - 0.07);
    float edge = length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - 0.07;
    float aa = fwidth(edge);
    float inside = 1.0 - smoothstep(-aa, aa, edge);

    // Switching on: a bright line that opens up
    float open = smoothstep(0.25, 0.75, power);
    q.x /= max(0.02, smoothstep(0.0, 0.3, power));
    q.y /= max(0.006, open * open);
    vec2 px = (q * 0.5 + 0.5) * grid;

    // ---- tube ----
    // The lens is a little softer towards the corners
    float soft = clamp(off2 * off2 * 0.75 + blurred, 0.0, 1.0);
    vec2 w = min(fw * (1.0 + 4.0 * soft), vec2(1.0));
    vec2 fringe = glass * dot(glass, glass) * vec2(0.36, 0.16);
    vec3 c;
    c.r = light(crisp(px + fringe, w)).r;
    c.g = light(crisp(px, w)).g;
    c.b = light(crisp(px - fringe, w)).b;
    c *= step(abs(q.x), 1.004) * step(abs(q.y), 1.004); // dark around the opening picture

    float lum = dot(c, vec3(0.30, 0.59, 0.11));
    // Too few real pixels to draw the stripes: fade them instead of making moire
    float detail = smoothstep(1.8, 3.0, 1.0 / max(fw.x, fw.y)) * (1.0 - 0.55 * soft);

    // Scanlines: the beam is a soft line, wider where it is brighter
    float row = 0.5 + 0.5 * cos((fract(px.y) - 0.5) * 2.0 * PI);
    float scan = mix(1.0, row, mix(0.80, 0.52, lum) * detail);
    // One red, green and blue stripe for every pixel
    vec3 stripe = 0.5 + 0.5 * cos((vec3(px.x) - vec3(0.17, 0.5, 0.83)) * 2.0 * PI);
    vec3 mask = mix(vec3(1.0), stripe, 0.62 * detail);
    vec3 col = c * scan * mask * mix(0.92, 1.50, detail); // makes up for the dark gaps

    // ---- light around the picture ----
    vec2 spill = (q * 0.5) / margin + 0.5;
    vec3 near = texture(glow, spill).rgb * open;
    vec3 far = texture(haze, spill).rgb * open;
    col = mix(col, near, blurred * 0.85);

    // Shutter and tube are not in step: a broad dark band wanders through the picture,
    // and the picture flickers a little
    float band = fract(qt_TexCoord0.y * 0.75 - time * 0.085);
    float shutter = 1.0 - 0.085 * smoothstep(0.25, 0.5, band) * smoothstep(0.75, 0.5, band);
    shutter *= 0.988 + 0.012 * sin(time * 47.0);
    col *= shutter;

    // Switched on cold, the beam is far too strong
    float surge = smoothstep(0.0, 0.12, power) * (1.0 + 5.0 * (1.0 - open) + 0.6 * (1.0 - smoothstep(0.7, 1.0, power)));
    col *= surge;

    // Reflection of the room on the glass
    float pane = smoothstep(1.1, 0.0, length((glass - vec2(-0.5, -0.7)) * vec2(1.0, 1.4)));
    col += pane * pane * vec3(0.012, 0.014, 0.018);
    col *= 1.0 - 0.45 * smoothstep(-0.05, 0.0, edge); // shadow of the frame

    // ---- frame of the monitor: grainy dark plastic, lit by the picture ----
    vec2 at = glass * size * 160.0;
    float bumps = noise(at * 1.7) * 0.6 + noise(at * 4.1) * 0.4;
    float lip = smoothstep(0.030, 0.042, edge) * smoothstep(0.064, 0.050, edge); // rounded inner rim
    vec3 lit = far * 0.55 + near * 0.35;
    vec3 plastic = vec3(0.115, 0.108, 0.098) * (0.82 + 0.36 * bumps);
    plastic *= vec3(0.016, 0.018, 0.022) + lit * (0.55 + 2.2 * lip) * surge;
    plastic *= smoothstep(0.004, 0.034, edge); // gap between glass and frame
    col = mix(plastic, col, inside);

    // ---- lens ----
    // Bloom and halation (the red layer glows most), and a veil over everything. Held
    // back on the picture itself, where it would wash out the text.
    float flare = mix(1.7, 0.62, inside) * shutter * surge;
    col += near * vec3(0.074, 0.067, 0.064) * flare;
    col += far * vec3(0.060, 0.049, 0.044) * flare;

    // Natural falloff (cosine to the fourth) plus the barrel of the lens
    float cos2 = 1.0 / (1.0 + off2 * 0.90);
    float barrel = 1.0 - 0.34 * smoothstep(0.45, 1.25, off2);
    col *= cos2 * cos2 * barrel;

    // ---- sensor ----
    col *= vec3(1.015, 1.0, 0.965) * 1.22;             // white balance, exposure
    col = col * (1.0 + col * 0.16) / (1.0 + col * 0.42); // highlights roll off
    vec3 pic = pow(max(col, 0.0), vec3(1.0 / 2.2));
    pic = mix(pic, pic * pic * (3.0 - 2.0 * pic), 0.16); // a little contrast
    pic += vec3(0.010, 0.011, 0.015) * (1.0 - pic);      // blacks are never quite black

    float coarse = max(1.0, res.y / 900.0);
    vec2 cell = qt_TexCoord0 * res / coarse + fract(time * vec2(7.13, 3.71)) * 811.0;
    float grain = noise(cell) + noise(cell * 0.53 + 19.0) - 1.0;
    vec3 speck = vec3(noise(cell * 0.6 + 41.0), noise(cell * 0.6 + 83.0), noise(cell * 0.6 + 127.0)) - 0.5;
    float tone = dot(pic, vec3(0.30, 0.59, 0.11));
    pic += grain * mix(0.034, 0.018, tone) + speck * mix(0.034, 0.008, tone);

    fragColor = vec4(clamp(pic, 0.0, 1.0), 1.0);
}
`;

export const GLOW_FS = `#version 300 es
precision highp float;
in vec2 uv;
out vec4 fragColor;

// One direction of a Gaussian blur, for the light the CRT throws around (see
// crt.frag). The first pass reads the picture and adds a dark margin, so the glow can
// spill over the edge of the screen. Works on linear light.

uniform float margin;
uniform vec2 stride;
uniform sampler2D source;

vec3 light(vec2 uv) {
    vec3 c = texture(source, uv).rgb;
    if (margin <= 1.0) {
        return c;
    }
    vec2 in01 = step(vec2(0.0), uv) * step(uv, vec2(1.0));
    return pow(c, vec3(2.2)) * in01.x * in01.y;
}

void main() {
    vec2 qt_TexCoord0 = uv;
    vec2 p = (qt_TexCoord0 - 0.5) * margin + 0.5;
    vec3 sum = vec3(0.0);
    float total = 0.0;
    for (int i = -8; i <= 8; i++) {
        float w = exp(-float(i * i) / 24.0);
        sum += light(p + stride * float(i)) * w;
        total += w;
    }
    fragColor = vec4(sum / total, 1.0);
}
`;
