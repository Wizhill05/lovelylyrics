# Builds the "Tunnel" theme's background: a night drive through a road tunnel, seen from inside
# the car, as a seamless loop. Run with Blender 4.5 (Cycles):
#
#   blender -b --factory-startup -P tools/tunnel/build_scene.py -- --out OUT [options]
#
#   --render            render the frames to OUT/frames/0000.png ... (resumable)
#   --start N --end N   only these frames (default: the whole loop)
#   --res WxH           picture size (default 1920x1080)
#   --scale P           resolution percentage (default 100)
#   --samples N         Cycles samples (default 52)
#   --matte             render the cabin matte to OUT/matte.png (what hides the signs)
#   --export            write OUT/track.json: the camera for every frame, the road, the phone's screen
#   --light FILE        where the lamps' light is kept (default OUT/light.npy; made when missing)
#   --save FILE.blend   also save the scene
#
# Everything that moves repeats every LOOP seconds. The road winds (path() below) and its bends repeat
# every DIST metres, the distance driven in one loop, so the picture after one loop is the first
# picture again: every feature along the road is spaced by a whole fraction of DIST, the traffic is
# planned so that each car has a copy one loop earlier and later, and the shake is a sum of sines
# that fit the loop. Textures that vary along the road are noise read on a circle, so they repeat too.
#
# Light: the lamps never change, so their light on the road, the walls and the ceiling is worked out
# once, very cleanly (bake_light), and every frame reuses it. Rendering it again for every frame
# left noise that the denoiser smeared. Headlights, reflections, the cars and the cabin are still lit
# live.
#
# There are no overhead signs in the video: the web page draws them, at places decided by the
# lyrics, using the camera poses and the road in track.json.

import bpy
import bmesh
import json
import math
import numpy as np
import os
import random
import sys
from mathutils import Euler, Matrix, Quaternion, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cars  # noqa: E402

# ---- the loop ---------------------------------------------------------------------------------

FPS = 30
LOOP = 64.0                     # seconds
FRAMES = int(LOOP * FPS)        # 1920
SPEED = 33.75                   # m/s, about 121 km/h
DIST = SPEED * LOOP             # 2160 m driven per loop
S_MIN, S_MAX = -140.0, DIST + 700.0   # the stretch of tunnel that is built

# Cross-section (x across, right positive; z up). Three 3.5 m lanes, traffic keeps right.
ROAD_HALF = 6.0
CURB_TOP = 0.22
WALL_X = 6.9
WALL_TOP = 5.4
CEIL_X = 5.8
CEIL_Z = 7.0
LANES = (-3.5, 0.0, 3.5)

# Camera: behind the wheel of a left-hand-drive car.
CAM_SIDE = 0.05
CAM_Z = 1.2
CAM_PITCH = math.radians(-2.0)
# How much of the road's shaking, and of the leaning in bends and lane changes, reaches the car and the
# driver's head in it. The head's is what moves the phone in the picture: its seek bar has to be easy to hit.
SHAKE, SWAY = 0.65, 0.75
HEAD_SHAKE, HEAD_SWAY = 0.20, 0.40
LOOK, EXPOSURE = "AgX - Very High Contrast", -0.45
SHUTTER = 0.45                  # of a frame: the motion blur
FOCAL = 20.0                    # mm on a 36 mm wide sensor

CAR_AMBIENT = 0.5               # how much of the tunnel's own glow is on the other cars
HEADLIGHT_WATTS, OUR_BEAM_WATTS = 3000.0, 2200.0     # each lamp: the other cars', ours

# Repeating features (all divide DIST).
LIGHT_STEP = 6.0                # at this speed more than five lamps go by every second
LIGHT_FIRST = 0.5
LAMP_WATTS = 2300.0
LAMP_CONE, LAMP_EDGE = 74.0, 0.75  # its beam (degrees) and how soft it ends: pools of light, dark between
LAMP_AIM = 4.9                   # where it meets the road, from the middle
LAMP_GLOW = 40.0                 # of the lamps themselves
LAMP_ON = {"cars": 0.3, "cabin": 0.10}    # of it on the cars, and on the dashboard, so that flickers only a little
LAMPS_AHEAD, LAMPS_FADE, LAMPS_BEHIND = 90.0, 40.0, 24.0
GLARE, RED_GLARE = 0.30, 1.7     # around everything bright; around the red lights, on top
WINDSCREEN_DUST = 0.02
DIAL_GLOW = 9.0
CABIN_GLOW = 130.0             # the tunnel's glow on the dashboard, over what is real
CABIN_LIFT = 3.2                 # how much lighter than its texture the dashboard is
DASH_STEP, DASH_LEN = 8.0, 3.0
PANEL_STEP = 4.0
SLAB_STEP = 3.0                 # the concrete slabs of the ceiling
CEILING_GAIN = 3.2              # no lamp points at it: what light bounces up there, and this much more
UPPER_FROM = 4.3                # the wall panels end here
FAN_STEP = 120.0
EXIT_SIGN_STEP = 90.0
MARKER_STEP = 45.0
REFLECTOR_STEP = 6.0
# The overhead signs the page draws.
BOARD_W, BOARD_H = 8.4, 2.0
BOARD_Z = 5.75                  # centre height
BOARD_BORDER_INSET, BOARD_BORDER_W = 0.10, 0.07
TEXT_INSET = 0.24               # the text area, inside the border

TAU = 2.0 * math.pi


def arg(name, default=None, kind=str):
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if name in argv:
        i = argv.index(name)
        if kind is bool:
            return True
        return kind(argv[i + 1])
    return default if kind is not bool else False


# ---- the road -----------------------------------------------------------------------------------
# s metres along the tunnel's centre line, x across (right positive), z up.

PATH_STEP = 0.25
STRAIGHT = False                # bake_light works on a straight piece


def curvature(s):
    """1/m, positive to the right. Sines that fit DIST, so the bends repeat with the loop."""
    if STRAIGHT:
        return 0.0 * s
    w = TAU / DIST
    return 0.00022 + 0.00082 * np.sin(w * s + 0.9) + 0.00062 * np.sin(2 * w * s + 2.6) + 0.00022 * np.sin(3 * w * s + 0.4)


def make_path():
    global PATH
    n0, n1 = int(round((S_MIN - 60) / PATH_STEP)), int(round((S_MAX + 60) / PATH_STEP))
    s = np.arange(n0, n1 + 1) * PATH_STEP
    h = np.concatenate([[0.0], np.cumsum(-curvature((s[:-1] + s[1:]) / 2) * PATH_STEP)])
    h -= h[-n0]                                 # facing +y at s = 0
    mid = (h[:-1] + h[1:]) / 2
    x = np.concatenate([[0.0], np.cumsum(-np.sin(mid) * PATH_STEP)])
    y = np.concatenate([[0.0], np.cumsum(np.cos(mid) * PATH_STEP)])
    PATH = np.stack([x - x[-n0], y - y[-n0], h]), s[0]


def path(s):
    """(x, y, heading) of the centre line; s may be an array."""
    pts, s0 = PATH
    f = np.clip((np.asarray(s, float) - s0) / PATH_STEP, 0, pts.shape[1] - 1.001)
    i = f.astype(int)
    f = f - i
    return pts[:, i] * (1 - f) + pts[:, i + 1] * f


def bend(s, x, z):
    px, py, h = path(s)
    return Vector((px + x * math.cos(h), py + x * math.sin(h), z))


def heading(s):
    return float(path(s)[2])    # rotation about Z of something facing along the road


def place(obj, s, x, z, yaw=0.0):
    obj.location = bend(s, x, z)
    obj.rotation_euler = (0.0, 0.0, heading(s) + yaw)


def set_keys(ob, channel, values, first=0):
    """Keys every frame from `first` at once: values is (frames, components), joined by straight lines."""
    values = np.asarray(values, float)
    setattr(ob, channel, values[0])
    ob.keyframe_insert(channel, frame=first)
    act = ob.animation_data.action
    curves = getattr(act, "fcurves", None)
    if curves is None:
        curves = [fc for layer in act.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
    n = len(values)
    for fc in curves:
        if fc.data_path != channel:
            continue
        fc.keyframe_points.add(n - len(fc.keyframe_points))
        co = np.empty(2 * n)
        co[0::2] = np.arange(first, first + n)
        co[1::2] = values[:, fc.array_index]
        fc.keyframe_points.foreach_set("co", co)
        fc.keyframe_points.foreach_set("interpolation", np.ones(n, dtype=int))     # LINEAR
        fc.extrapolation = "LINEAR"
        fc.update()


def on_road(s, x, z=0.0, pitch=0.0, roll=0.0, yaw=0.0):
    """Places and turns (both as (frames, 3) arrays) for something driving at s, x."""
    px, py, h = path(s)
    one = np.ones_like(h)
    return (np.stack([px + x * np.cos(h), py + x * np.sin(h), z * one], axis=1),
            np.stack([pitch * one, roll * one, h + yaw], axis=1))


# ---- helpers ------------------------------------------------------------------------------------

def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def mesh_object(name, verts, faces, uvs=None, mat=None, smooth=False, collection=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], faces)
    if uvs is not None:
        layer = me.uv_layers.new(name="UVMap")
        for poly in me.polygons:
            for li in poly.loop_indices:
                layer.data[li].uv = uvs[me.loops[li].vertex_index]
    me.validate()
    me.update()
    if smooth:
        for p in me.polygons:
            p.use_smooth = True
    ob = bpy.data.objects.new(name, me)
    (collection or bpy.context.scene.collection).objects.link(ob)
    if mat:
        me.materials.append(mat)
    return ob


class Builder:
    """Collects boxes and quads into one mesh, already bent along the tunnel."""

    def __init__(self):
        self.verts, self.faces, self.uvs = [], [], []

    def quad(self, pts, uv=((0, 0), (1, 0), (1, 1), (0, 1))):
        i = len(self.verts)
        self.verts += pts
        self.uvs += list(uv)
        self.faces.append((i, i + 1, i + 2, i + 3))

    def box(self, s0, s1, x0, x1, z0, z1, frame=None):
        """An axis-aligned box in tunnel coordinates (s along, x across, z up), bent."""
        f = frame or (lambda s, x, z: bend(s, x, z))
        c = [f(s, x, z) for s in (s0, s1) for x in (x0, x1) for z in (z0, z1)]
        # index: s*4 + x*2 + z
        def v(si, xi, zi):
            return c[si * 4 + xi * 2 + zi]
        faces = [
            (v(0, 0, 0), v(0, 1, 0), v(0, 1, 1), v(0, 0, 1)),   # back (facing -s)
            (v(1, 1, 0), v(1, 0, 0), v(1, 0, 1), v(1, 1, 1)),   # front
            (v(0, 0, 0), v(0, 0, 1), v(1, 0, 1), v(1, 0, 0)),   # left
            (v(0, 1, 1), v(0, 1, 0), v(1, 1, 0), v(1, 1, 1)),   # right
            (v(0, 0, 1), v(0, 1, 1), v(1, 1, 1), v(1, 0, 1)),   # top
            (v(0, 1, 0), v(0, 0, 0), v(1, 0, 0), v(1, 1, 0)),   # bottom
        ]
        for fc in faces:
            self.quad(list(fc))

    def build(self, name, mat, smooth=False):
        return mesh_object(name, self.verts, self.faces, self.uvs, mat, smooth)


def sweep(name, profile, mat, step=2.0, s0=S_MIN, s1=S_MAX):
    """Sweeps a cross-section [(x, z), ...] along the tunnel. UV: u = s (m), v = length along the profile (m)."""
    vlen = [0.0]
    for a, b in zip(profile, profile[1:]):
        vlen.append(vlen[-1] + math.dist(a, b))
    n = int(round((s1 - s0) / step))
    verts, uvs, faces = [], [], []
    for i in range(n + 1):
        s = s0 + i * step
        for (x, z), v in zip(profile, vlen):
            verts.append(bend(s, x, z))
            uvs.append((s, v))
    m = len(profile)
    for i in range(n):
        for j in range(m - 1):
            a = i * m + j
            faces.append((a, a + m, a + m + 1, a + 1))
    return mesh_object(name, verts, faces, uvs, mat)


# ---- materials ----------------------------------------------------------------------------------

class Nodes:
    def __init__(self, name):
        self.mat = bpy.data.materials.new(name)
        self.mat.use_nodes = True
        self.nt = self.mat.node_tree
        self.nt.nodes.clear()
        self.out = self.new("ShaderNodeOutputMaterial")

    def new(self, kind, **props):
        n = self.nt.nodes.new(kind)
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def link(self, a, b):
        self.nt.links.new(a, b)

    def math(self, op, a, b=None, clamp=False):
        n = self.new("ShaderNodeMath", operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = v
            else:
                self.link(v, n.inputs[i])
        return n.outputs[0]

    def mix(self, fac, a, b):
        n = self.new("ShaderNodeMix", data_type="RGBA")
        for sock, v in ((n.inputs[0], fac), (n.inputs[6], a), (n.inputs[7], b)):
            if isinstance(v, (int, float)):
                sock.default_value = v
            elif isinstance(v, tuple):
                sock.default_value = v if len(v) == 4 else (*v, 1.0)
            else:
                self.link(v, sock)
        return n.outputs[2]

    def uv(self):
        n = self.new("ShaderNodeUVMap")
        sep = self.new("ShaderNodeSeparateXYZ")
        self.link(n.outputs[0], sep.inputs[0])
        return sep.outputs[0], sep.outputs[1]

    def loop_vector(self, u, v):
        """(u, v) -> a 3D point where u is read on a circle of circumference DIST, so it repeats."""
        r = DIST / TAU
        theta = self.math("MULTIPLY", u, TAU / DIST)
        cx = self.math("MULTIPLY", self.math("COSINE", theta), r)
        cy = self.math("MULTIPLY", self.math("SINE", theta), r)
        comb = self.new("ShaderNodeCombineXYZ")
        self.link(cx, comb.inputs[0])
        self.link(cy, comb.inputs[1])
        self.link(v, comb.inputs[2])
        return comb.outputs[0]

    def noise(self, vec, scale, detail=4.0, rough=0.55, w=None):
        n = self.new("ShaderNodeTexNoise", noise_dimensions="4D" if w is not None else "3D")
        self.link(vec, n.inputs["Vector"])
        n.inputs["Scale"].default_value = scale
        n.inputs["Detail"].default_value = detail
        n.inputs["Roughness"].default_value = rough
        if w is not None:
            n.inputs["W"].default_value = w
        return n.outputs["Fac"]

    def ramp(self, fac, stops):
        n = self.new("ShaderNodeValToRGB")
        self.link(fac, n.inputs[0])
        els = n.color_ramp.elements
        while len(els) > 2:
            els.remove(els[-1])
        for i, (pos, col) in enumerate(stops):
            e = els[i] if i < 2 else els.new(pos)
            e.position = pos
            e.color = col if len(col) == 4 else (*col, 1.0)
        return n.outputs[0]

    def principled(self, base=(0.5, 0.5, 0.5), rough=0.5, metal=0.0, **kw):
        p = self.new("ShaderNodeBsdfPrincipled")
        self.set(p, "Base Color", base)
        self.set(p, "Roughness", rough)
        self.set(p, "Metallic", metal)
        for k, v in kw.items():
            self.set(p, k.replace("_", " "), v)
        self.link(p.outputs[0], self.out.inputs["Surface"])
        return p

    def set(self, node, name, v):
        sock = node.inputs[name]
        if isinstance(v, (int, float)):
            sock.default_value = v
        elif isinstance(v, tuple):
            sock.default_value = v if len(v) == len(sock.default_value) else (*v, 1.0)
        else:
            self.link(v, sock)

    def bump(self, height, strength, distance=0.02):
        b = self.new("ShaderNodeBump")
        b.inputs["Strength"].default_value = strength
        b.inputs["Distance"].default_value = distance
        self.link(height, b.inputs["Height"])
        return b.outputs[0]


def plain(name, base, rough=0.5, metal=0.0, **kw):
    n = Nodes(name)
    n.principled(base, rough, metal, **kw)
    return n.mat


def emissive(name, color, strength, base=None):
    n = Nodes(name)
    n.principled(base or color, 0.4, 0.0, **{"Emission Color": color, "Emission Strength": strength})
    return n.mat


def blackbody(kelvin):
    """Rough blackbody colour (linear sRGB) for warm light."""
    t = kelvin / 100.0
    r = 1.0 if t <= 66 else max(0.0, min(1.0, 1.292936186 * (t - 60) ** -0.1332047592))
    g = (0.3900815788 * math.log(t) - 0.6318414438) if t <= 66 else 1.129890861 * (t - 60) ** -0.0755148492
    b = 1.0 if t >= 66 else (0.0 if t <= 19 else 0.5432067891 * math.log(t - 10) - 1.1962540891)
    srgb = [max(0.0, min(1.0, c)) for c in (r, g, b)]
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb)


LIGHT_FILE = None
# The half cross-section the light is kept for, from the middle of the road round to the middle of
# the ceiling, and how far along it each corner is.
SECTION = [(0.0, 0.0), (ROAD_HALF, 0.0), (ROAD_HALF, CURB_TOP), (WALL_X, CURB_TOP), (WALL_X, WALL_TOP), (CEIL_X, CEIL_Z), (0.0, CEIL_Z)]
ARC = [0.0]
for _a, _b in zip(SECTION, SECTION[1:]):
    ARC.append(ARC[-1] + math.dist(_a, _b))


def light_image():
    img = bpy.data.images.get("lamps' light")
    if not img:
        px = np.load(LIGHT_FILE)
        img = bpy.data.images.new("lamps' light", px.shape[1], px.shape[0], alpha=False, float_buffer=True)
        img.colorspace_settings.name = "Linear Rec.709"
        img.pixels.foreach_set(px.ravel())
        img.update()
        img.pack()
    return img


def lamp_light(n, u, arc, albedo, p, shade=None, only=0.0):
    """Makes the surface glow with the light the lamps throw on it (from bake_light). The principled
    shader p still answers to headlights, and reflects. With `only` it is left out, which makes the
    surface free of noise, and almost free: good for rough ones (walls, ceiling, kerb). Its value is
    how much brighter the light has to be to make up for that."""
    vec = n.new("ShaderNodeCombineXYZ")
    n.link(n.math("DIVIDE", u, LIGHT_STEP), vec.inputs[0])
    n.link(n.math("DIVIDE", arc, ARC[-1]), vec.inputs[1])
    tex = n.new("ShaderNodeTexImage", interpolation="Cubic", extension="REPEAT")
    tex.image = light_image()
    n.link(vec.outputs[0], tex.inputs[0])
    mul = n.new("ShaderNodeVectorMath", operation="MULTIPLY")
    n.link(tex.outputs["Color"], mul.inputs[0])
    if isinstance(albedo, tuple):
        mul.inputs[1].default_value = albedo
    else:
        n.link(albedo, mul.inputs[1])
    out = mul.outputs[0]
    if shade is not None:
        s = n.new("ShaderNodeVectorMath", operation="SCALE")
        n.link(out, s.inputs[0])
        n.link(shade, s.inputs["Scale"])
        out = s.outputs[0]
    n.mat.cycles.emission_sampling = "NONE"
    if only:
        e = n.new("ShaderNodeEmission")
        n.link(out, e.inputs[0])
        e.inputs[1].default_value = only
        n.link(e.outputs[0], n.out.inputs["Surface"])
        return
    n.link(out, p.inputs["Emission Color"])
    p.inputs["Emission Strength"].default_value = 1.0


def curb_material():
    n = Nodes("curb")
    u, v = n.uv()
    grime = n.noise(n.loop_vector(u, v), 1.2, 5.0, 0.6)
    col = n.mix(grime, (0.24, 0.225, 0.2), (0.10, 0.095, 0.085))
    p = n.principled(col, 0.7)
    lamp_light(n, u, n.math("ADD", v, ARC[1]), col, p, only=1.2)
    return n.mat


def wall_material():
    n = Nodes("wall")
    u, v = n.uv()
    vec = n.loop_vector(u, v)
    grime = n.noise(vec, 0.35, 6.0, 0.6)
    stains = n.noise(vec, 2.2, 3.0, 0.5, w=1.7)
    # Panels: fine horizontal ribs, with joints every PANEL_STEP metres, no two panels quite alike.
    rib = n.math("SINE", n.math("MULTIPLY", v, TAU / 0.16))
    rib = n.math("POWER", n.math("ABSOLUTE", rib), 0.35)
    number = n.math("DIVIDE", u, PANEL_STEP)
    jt = n.math("FRACT", number)
    joint = n.math("LESS_THAN", n.math("ABSOLUTE", n.math("SUBTRACT", jt, 0.5)), 0.4955)   # 0 at the joint
    seam = n.math("GREATER_THAN", n.math("ABSOLUTE", n.math("SUBTRACT", v, 2.05)), 0.014)
    joint = n.math("MULTIPLY", joint, seam)
    height = n.math("MULTIPLY", rib, joint)
    white = n.new("ShaderNodeTexWhiteNoise", noise_dimensions="1D")
    n.link(n.math("FLOOR", n.math("MODULO", n.math("ADD", number, 10 * DIST / PANEL_STEP), DIST / PANEL_STEP)), white.inputs["W"])
    tint = n.math("ADD", 0.86, n.math("MULTIPLY", white.outputs["Value"], 0.22))
    # Runs of dirt down the wall: noise stretched along the height.
    runs = n.noise(n.loop_vector(u, n.math("MULTIPLY", v, 0.12)), 2.6, 4.0, 0.6, w=5.1)
    runs = n.math("MULTIPLY", n.math("SUBTRACT", runs, 0.5, clamp=True), 1.6)
    # Dirtier near the road (spray) and towards the top (soot).
    low = n.math("SUBTRACT", 1.0, n.math("DIVIDE", v, 1.4, clamp=True))
    dirt = n.math("ADD", n.math("MULTIPLY", low, 0.55), n.math("MULTIPLY", grime, 0.5))
    dirt = n.math("ADD", dirt, n.math("MULTIPLY", stains, 0.25))
    dirt = n.math("ADD", dirt, runs, clamp=True)
    col = n.mix(dirt, (0.56, 0.50, 0.40), (0.16, 0.14, 0.11))
    col = n.mix(n.math("SUBTRACT", 1.0, joint), col, (0.05, 0.045, 0.04))
    p = n.principled(col, 0.62)
    n.link(n.bump(height, 0.35, 0.01), p.inputs["Normal"])
    rough = n.math("ADD", 0.5, n.math("MULTIPLY", grime, 0.3))
    n.link(rough, p.inputs["Roughness"])
    shade = n.math("MULTIPLY", tint, n.math("ADD", 0.62, n.math("MULTIPLY", rib, 0.42)))
    lamp_light(n, u, n.math("ADD", v, ARC[3]), col, p, shade, only=0.85)
    return n.mat


def upper_material(ceiling=False):
    """Bare concrete: cast slabs (SLAB_STEP), their joints and bolt holes, the grain of the boards they
    were cast in, water stains, and the soot of the traffic. (The walls are ribbed panels.)"""
    n = Nodes("ceiling" if ceiling else "upper")
    u, v = n.uv()
    vec = n.loop_vector(u, v)
    cloud = n.noise(vec, 0.45, 6.0, 0.62)
    blotch = n.noise(vec, 1.9, 5.0, 0.65, w=2.3)
    pores = n.noise(vec, 24.0, 3.0, 0.7)
    boards = n.noise(n.loop_vector(u, n.math("MULTIPLY", v, 110.0)), 0.06, 2.0, 0.5, w=3.1)
    across = n.math("SUBTRACT", v, CEIL_X) if ceiling else n.math("ADD", v, 0.0)
    # Slabs: no two quite the same grey.
    long, wide = SLAB_STEP, 2.9
    nu, nv = n.math("DIVIDE", u, long), n.math("DIVIDE", n.math("ADD", across, 10 * wide), wide)
    white = n.new("ShaderNodeTexWhiteNoise", noise_dimensions="2D")
    cell = n.new("ShaderNodeCombineXYZ")
    n.link(n.math("FLOOR", n.math("MODULO", n.math("ADD", nu, 10 * DIST / long), DIST / long)), cell.inputs[0])
    n.link(n.math("FLOOR", nv), cell.inputs[1])
    n.link(cell.outputs[0], white.inputs["Vector"])

    def edge(x, size):          # metres to the nearest joint
        f = n.math("FRACT", x)
        return n.math("MULTIPLY", n.math("MINIMUM", f, n.math("SUBTRACT", 1.0, f)), size)
    eu, ev = edge(nu, long), edge(nv, wide)
    near = n.math("MINIMUM", eu, ev) if ceiling else eu
    joint = n.math("SUBTRACT", 1.0, n.math("DIVIDE", near, 0.022, clamp=True))
    damp = n.math("MULTIPLY", n.math("SUBTRACT", 1.0, n.math("DIVIDE", near, 0.30, clamp=True)), blotch)    # it seeps in there
    du, dv = n.math("SUBTRACT", eu, 0.28), n.math("SUBTRACT", ev, 0.34)
    bolt = n.math("LESS_THAN", n.math("ADD", n.math("MULTIPLY", du, du), n.math("MULTIPLY", dv, dv)), 0.0011)

    dark = n.math("ADD", n.math("MULTIPLY", n.math("SUBTRACT", cloud, 0.36, clamp=True), 1.5),
                  n.math("ADD", n.math("MULTIPLY", n.math("SUBTRACT", blotch, 0.45, clamp=True), 1.3), n.math("MULTIPLY", damp, 0.9)), clamp=True)
    # (Bluish, to look plain grey under the orange lamps.)
    col = n.mix(dark, (0.20, 0.27, 0.37), (0.06, 0.078, 0.10))
    tone = n.math("ADD", n.math("MULTIPLY", white.outputs["Value"], 0.26), 0.72)
    tone = n.math("MULTIPLY", tone, n.math("ADD", 0.92, n.math("MULTIPLY", boards, 0.16)))
    tone = n.math("MULTIPLY", tone, n.math("ADD", 0.86, n.math("MULTIPLY", pores, 0.28)))
    tone = n.math("MULTIPLY", tone, n.math("SUBTRACT", 1.0, n.math("MULTIPLY", joint, 0.80)))
    if ceiling:
        tone = n.math("MULTIPLY", tone, n.math("SUBTRACT", 1.0, n.math("MULTIPLY", bolt, 0.6)))
    if ceiling:
        # (Not quite to the end of the kept light: past it the picture starts again, as a thin bright line.)
        arc = n.math("SUBTRACT", ARC[-1], n.math("MAXIMUM", n.math("ABSOLUTE", across), 0.12))
    else:
        arc = n.math("ADD", v, ARC[3] + UPPER_FROM - CURB_TOP)
    lamp_light(n, u, arc, col, None, tone, only=CEILING_GAIN if ceiling else 1.2)
    return n.mat


def under_cars(n):
    """Darker where something stands close over the road. (The kept light knows no cars.)"""
    ao = n.new("ShaderNodeAmbientOcclusion", samples=1)
    ao.inputs["Distance"].default_value = 2.4
    return n.math("POWER", ao.outputs["AO"], 1.6)


def road_material():
    n = Nodes("asphalt")
    u, v = n.uv()
    vec = n.loop_vector(u, v)
    big = n.noise(vec, 0.25, 5.0, 0.6)
    fine = n.noise(vec, 60.0, 4.0, 0.7)
    patches = n.noise(vec, 0.9, 2.0, 0.4, w=4.2)
    # v runs across the road from the left kerb (0) to the right one (12). Wheel tracks: smoother, darker.
    x = n.math("SUBTRACT", v, ROAD_HALF)
    lane = n.math("SUBTRACT", n.math("FRACT", n.math("DIVIDE", n.math("ADD", x, 1.75), 3.5)), 0.5)
    track = n.math("ABSOLUTE", n.math("SUBTRACT", n.math("ABSOLUTE", lane), 0.23))
    track = n.math("SUBTRACT", 1.0, n.math("DIVIDE", track, 0.09, clamp=True))
    col = n.mix(big, (0.055, 0.053, 0.05), (0.03, 0.029, 0.028))
    col = n.mix(n.math("MULTIPLY", patches, 0.6), col, (0.02, 0.02, 0.02))
    col = n.mix(n.math("MULTIPLY", track, 0.5), col, (0.018, 0.017, 0.016))
    rough = n.math("SUBTRACT", n.math("ADD", 0.62, n.math("MULTIPLY", fine, 0.25)), n.math("MULTIPLY", track, 0.32))
    p = n.principled(col, 0.6)
    n.link(rough, p.inputs["Roughness"])
    n.link(n.bump(fine, 0.25, 0.01), p.inputs["Normal"])
    lamp_light(n, u, n.math("ABSOLUTE", x), col, p, under_cars(n))
    return n.mat


def paint_material():
    n = Nodes("road paint")
    u, v = n.uv()
    vec = n.loop_vector(u, n.math("MULTIPLY", v, 3.0))
    wear = n.noise(vec, 3.0, 5.0, 0.6)
    col = n.mix(n.math("MULTIPLY", wear, 0.7), (0.72, 0.72, 0.68), (0.08, 0.08, 0.075))
    p = n.principled(col, 0.45)
    lamp_light(n, u, n.math("ABSOLUTE", v), col, p, under_cars(n))      # v is x on these
    return n.mat


# ---- the tunnel ---------------------------------------------------------------------------------

def build_tunnel():
    road = road_material()
    wall = wall_material()
    upper = upper_material()
    ceiling = upper_material(True)
    curb = curb_material()
    out = [sweep("road", [(-ROAD_HALF, 0.0), (ROAD_HALF, 0.0)], road, step=2.0)]
    for side in (-1, 1):
        tag = "R" if side > 0 else "L"
        out += [
            sweep("curb" + tag, [(side * ROAD_HALF, 0.0), (side * ROAD_HALF, CURB_TOP), (side * WALL_X, CURB_TOP)], curb),
            sweep("wall" + tag, [(side * WALL_X, CURB_TOP), (side * WALL_X, UPPER_FROM)], wall),
            sweep("upper" + tag, [(side * WALL_X, UPPER_FROM), (side * WALL_X, WALL_TOP), (side * CEIL_X, CEIL_Z)], upper)]
    out.append(sweep("ceiling", [(-CEIL_X, CEIL_Z), (CEIL_X, CEIL_Z)], ceiling))
    return out


def flip(ob):
    me = ob.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.reverse_faces(bm, faces=bm.faces[:], flip_multires=False)
    bm.to_mesh(me)
    bm.free()


def every(step, offset=0.0, margin=0.0):
    k0 = math.ceil((S_MIN - margin - offset) / step)
    k1 = math.floor((S_MAX + margin - offset) / step)
    return [offset + k * step for k in range(k0, k1 + 1)]


def build_markings():
    b = Builder()
    w = 0.15
    for s in every(DASH_STEP, 1.0):
        for x in (-1.75, 1.75):
            b.quad([bend(s, x - w / 2, 0.004), bend(s, x + w / 2, 0.004),
                    bend(s + DASH_LEN, x + w / 2, 0.004), bend(s + DASH_LEN, x - w / 2, 0.004)],
                   uv=((s, x - w / 2), (s, x + w / 2), (s + DASH_LEN, x + w / 2), (s + DASH_LEN, x - w / 2)))
    step = 4.0
    for s in every(step):
        for x in (-5.75, 5.75):
            b.quad([bend(s, x - w / 2, 0.004), bend(s, x + w / 2, 0.004),
                    bend(s + step, x + w / 2, 0.004), bend(s + step, x - w / 2, 0.004)],
                   uv=((s, x - w / 2), (s, x + w / 2), (s + step, x + w / 2), (s + step, x - w / 2)))
    return b.build("markings", paint_material())


def build_lights(baking=False):
    """Returns the beams: those for the cars and the cabin, and those for the tunnel's reflections."""
    lamps = {"all": [], "cars": [], "cabin": [], "gloss": []}
    lens, housing = Builder(), Builder()
    warm = blackbody(3400)
    # On the slope between wall and ceiling, facing down and in.
    for side in (-1, 1):
        x_mid = side * (WALL_X + CEIL_X) / 2
        z_mid = (WALL_TOP + CEIL_Z) / 2
        ang = math.atan2(CEIL_Z - WALL_TOP, (CEIL_X - WALL_X) * side)  # slope direction
        nx, nz = -math.sin(ang), math.cos(ang)  # normal of the slope
        if nz > 0:
            nx, nz = -nx, -nz                   # point down into the tunnel
        tx, tz = math.cos(ang), math.sin(ang)
        for s in every(LIGHT_STEP, LIGHT_FIRST):
            def frame(ss, a, b, x_mid=x_mid, z_mid=z_mid, tx=tx, tz=tz, nx=nx, nz=nz):
                # a: across the slope, b: off the slope (into the tunnel)
                return bend(ss, x_mid + a * tx + b * nx, z_mid + a * tz + b * nz)
            housing.box(s, s + 1.5, -0.24, 0.24, 0.0, 0.13, frame)
            lens.box(s + 0.08, s + 1.42, -0.17, 0.17, 0.13, 0.15, frame)
            # The lens alone glows evenly all round. A soft-edged spot gives the lamp a beam:
            # pools on the walls and the road that sweep over the car, so the cabin and the
            # windscreen brighten a little as each lamp goes by.
            at = frame(s + 0.75, 0.0, 0.5)
            aim = (bend(s + 0.75, side * LAMP_AIM, 0.0) - at).to_track_quat("-Z", "Y").to_euler()
            for what in (("all",) if baking else ("cars", "cabin", "gloss")):
                ld = bpy.data.lights.new("lamp beam", "SPOT")
                ld.energy = LAMP_WATTS * LAMP_ON.get(what, 1.0)
                ld.color = warm
                ld.spot_size = math.radians(LAMP_CONE)
                ld.spot_blend = LAMP_EDGE
                ld.shadow_soft_size = 0.8      # a long fixture: soft shadows in the cabin
                lo = bpy.data.objects.new("lamp beam " + what, ld)
                lo.location = at
                lo.rotation_euler = aim
                lo.visible_camera = False
                if what == "gloss":
                    lo.visible_diffuse = False      # the tunnel's share of it is in the kept light
                bpy.context.scene.collection.objects.link(lo)
                lamps[what].append(lo)
                if baking:
                    continue
                # Only the lamps near us burn, coming up softly far ahead: the others hardly show,
                # and cost half the render.
                far, soft, back = (24.0, 12.0, 12.0) if what == "cabin" else (LAMPS_AHEAD, LAMPS_FADE, LAMPS_BEHIND)
                f0, f1, f2 = (math.floor((s - d) / SPEED * FPS) for d in (far + soft, far, -back))
                for f, e in ((f0, 0.0), (f1, ld.energy), (f2 - 3, ld.energy), (f2, 0.0)):
                    ld.energy = e
                    ld.keyframe_insert("energy", frame=f)
                linear(ld, on=False)
                for f, hide in ((f0 - 1, True), (f0, False), (f2, False), (f2 + 1, True)):
                    lo.hide_render = hide
                    lo.keyframe_insert("hide_render", frame=f)
    housing.build("light housings", plain("housing", (0.05, 0.05, 0.05), 0.45, 0.6))
    lens_mat = Nodes("light lens")
    p = lens_mat.principled(warm, 0.3, **{"Emission Color": warm, "Emission Strength": LAMP_GLOW})
    lo = lens.build("light lenses", lens_mat.mat)
    if not baking:
        lo.visible_diffuse = False
    return lamps


def build_fixtures():
    """Jet fans, kerb reflectors, emergency signs, red-and-white markers, a cable tray."""
    dark_metal = plain("fan metal", (0.012, 0.012, 0.013), 0.5, 0.0)
    fans = Builder()
    for s in every(FAN_STEP, 60.0, 10):
        for x in (-4.55, 4.55):     # beside the signs the page draws, never in front of them
            for k in range(14):   # a rough cylinder: 14 slats
                a0, a1 = TAU * k / 14, TAU * (k + 1) / 14
                r = 0.56
                cz = CEIL_Z - 0.85
                p = [bend(s, x + r * math.cos(a0), cz + r * math.sin(a0)),
                     bend(s, x + r * math.cos(a1), cz + r * math.sin(a1)),
                     bend(s + 3.6, x + r * math.cos(a1), cz + r * math.sin(a1)),
                     bend(s + 3.6, x + r * math.cos(a0), cz + r * math.sin(a0))]
                fans.quad(p[::-1])
            for se in (s, s + 3.6):
                ring_pts = [bend(se, x + 0.56 * math.cos(TAU * k / 14), CEIL_Z - 0.85 + 0.56 * math.sin(TAU * k / 14)) for k in range(14)]
                for k in range(14):
                    fans.verts += [ring_pts[k], ring_pts[(k + 1) % 14], bend(se, x, CEIL_Z - 0.85), bend(se, x, CEIL_Z - 0.85)]
                    fans.uvs += [(0, 0)] * 4
                    i0 = len(fans.verts) - 4
                    fans.faces.append((i0, i0 + 1, i0 + 2, i0 + 3))
            fans.box(s + 0.6, s + 0.8, x - 0.05, x + 0.05, CEIL_Z - 0.3, CEIL_Z, None)
            fans.box(s + 2.8, s + 3.0, x - 0.05, x + 0.05, CEIL_Z - 0.3, CEIL_Z, None)
    fans.build("jet fans", dark_metal)

    amber = emissive("reflector", (1.0, 0.45, 0.05), 6.0)
    refl = Builder()
    for s in every(REFLECTOR_STEP, 3.0):
        for side in (-1, 1):
            x = side * (WALL_X - 0.02)
            refl.box(s, s + 0.12, x - 0.02, x + 0.02, 0.9, 0.98)
    refl.build("reflectors", amber)

    green = emissive("exit sign", (0.05, 0.9, 0.35), 6.0, base=(0.02, 0.4, 0.15))
    ex = Builder()
    frame_b = Builder()
    for s in every(EXIT_SIGN_STEP, 30.0):
        for side in (-1, 1):
            x = side * (WALL_X - 0.08)
            ex.box(s, s + 0.9, x - 0.06, x + 0.06, 2.6, 3.05)
            frame_b.box(s - 0.05, s + 0.95, x - 0.05 * side - 0.05, x + 0.05, 2.55, 3.1)
    ex.build("exit signs", green)
    frame_b.build("exit frames", plain("sign frame", (0.6, 0.6, 0.6), 0.5))

    # Red and white striped markers on the right wall (a stripe texture by UV).
    n = Nodes("marker")
    u, v = n.uv()
    stripe = n.math("GREATER_THAN", n.math("FRACT", n.math("MULTIPLY", n.math("ADD", u, v), 2.5)), 0.5)
    col = n.mix(stripe, (0.55, 0.02, 0.02), (0.8, 0.8, 0.78))
    p = n.principled(col, 0.4, **{"Emission Strength": 0.6})
    n.link(col, p.inputs["Emission Color"])
    mk = Builder()
    for s in every(MARKER_STEP, 20.0):
        x = WALL_X - 0.03
        mk.quad([bend(s, x, 0.5), bend(s + 0.45, x, 0.5), bend(s + 0.45, x, 2.0), bend(s, x, 2.0)],
                uv=((0, 0), (0.45, 0), (0.45, 1.5), (0, 1.5)))
    mk.build("markers", n.mat)

    # Cable trays along both walls, just under the lights.
    tray = Builder()
    for s in every(6.0):
        for side in (-1, 1):
            x = side * (WALL_X - 0.12)
            tray.box(s, s + 6.0, x - 0.1, x + 0.1, 4.55, 4.7)
    tray.build("cable trays", plain("tray", (0.07, 0.07, 0.07), 0.5, 0.7))


# ---- cars ---------------------------------------------------------------------------------------

def make_car(name, kind, color, models, collection, abs_speed, lights=True):
    """One of the cars of cars.py ("lorry": the trailer and what pulls it). The body's colour is its
    paint; the colour's alpha its tail lights (RUNNING or BRAKING), and its pass index the indicators."""
    root = bpy.data.objects.new(name, None)
    collection.objects.link(root)
    front = 0.0
    for model, at in ((("trailer", 0.0), ("tractor", 6.8 + 1.55)) if kind == "lorry" else ((kind, 0.0),)):
        for src in models[model]:
            ob = bpy.data.objects.new(f"{name} {src.name}", src.data)
            collection.objects.link(ob)
            ob.parent = root
            ob.location = src.location + Vector((0.0, at, 0.0))
            ob.color = (*color, RUNNING * LENSES.get(kind, 1.0))
            if "radius" in src:
                ob.rotation_euler = (0.0, 0.0, 0.0)
                ob.keyframe_insert("rotation_euler", index=0, frame=0)
                ob.rotation_euler = (-abs_speed / src["radius"] * LOOP, 0.0, 0.0)
                ob.keyframe_insert("rotation_euler", index=0, frame=FRAMES)
                linear(ob)
            if "size" in src:
                width, length = src["size"][0], src["size"][1]
                front = max(front, at + length / 2)
    if lights:
        for sx in (-1, 1):
            ld = bpy.data.lights.new(name + " beam", "SPOT")
            ld.energy = HEADLIGHT_WATTS
            ld.color = (1.0, 0.92, 0.8)
            ld.spot_size = math.radians(55)
            ld.spot_blend = 0.6
            ld.shadow_soft_size = 0.12
            lo = bpy.data.objects.new(name + " beam", ld)
            lo.location = (sx * 0.65, front + 0.05, 0.68)
            lo.rotation_euler = (math.radians(84), 0, 0)   # forward, a little down
            collection.objects.link(lo)
            lo.parent = root
    # The tail lights are too small to light anything by themselves without noise: two red lamps do it for them.
    body = next(o for o in models["trailer" if kind == "lorry" else kind] if "size" in o)
    for sx in (-1, 1):
        ld = bpy.data.lights.new(name + " tail", "SPOT")
        ld.energy = TAIL_WATTS * RUNNING
        ld.color = (1.0, 0.022, 0.008)
        ld.spot_size = math.radians(150)
        ld.spot_blend = 1.0
        ld.shadow_soft_size = 0.10
        lo = bpy.data.objects.new(name + " tail", ld)
        lo.location = (sx * body["spot"][0], -body["size"][1] / 2 - 0.10, body["spot"][1])
        lo.rotation_euler = (math.radians(-55), 0, 0)  # backward, and down on the road
        lo.visible_camera = False
        collection.objects.link(lo)
        lo.parent = root
    return root


def linear(ob, channel=None, how="LINEAR", on=True):
    """Joins the keys by straight lines (or steps: how="CONSTANT"), and goes `on` like that after the last."""
    ad = ob.animation_data
    if not ad or not ad.action:
        return
    fcurves = getattr(ad.action, "fcurves", None)
    if fcurves is None:   # 4.4+ layered actions
        fcurves = [fc for layer in ad.action.layers for strip in layer.strips
                   for bag in strip.channelbags for fc in bag.fcurves]
    for fc in fcurves:
        if channel and fc.data_path != channel:
            continue
        for kp in fc.keyframe_points:
            kp.interpolation = how
        fc.extrapolation = "LINEAR" if on else "CONSTANT"


PALETTE = [(0.014, 0.045, 0.075), (0.008, 0.008, 0.009), (0.040, 0.043, 0.050), (0.17, 0.007, 0.007),
           (0.010, 0.030, 0.11), (0.030, 0.030, 0.034), (0.10, 0.10, 0.095), (0.012, 0.035, 0.028), (0.20, 0.055, 0.006), (0.012, 0.035, 0.12)]


# The drive. We do 121 km/h; the lanes left of, under and right of the middle do 98, 87 and 78, so we
# keep catching cars up and weave round them. OUR_LANE: when we start to change lane, and to which.
# OVERTAKES: when we draw level with a car, its lane, what it is, and its colour; then when it changes
# lane, if it does, and to which. Keep them apart: we must have left a lane before its next car (about
# 15 m away when we are half across), and not come back too soon. check_traffic() looks.
LANE_SLOWER = (6.5, 9.5, 12.0)      # m/s
CHANGE_TIME = 2.4
OUR_LANE = [(5.2, 0), (13.2, 1), (20.2, 2), (28.2, 1), (34.7, 0), (45.2, 1), (51.7, 2), (58.2, 1)]
OVERTAKES = [
    (8.6, 1, "eclass", 0), (11.6, 1, "fit", 4), (23.4, 1, "volvo", 3), (37.9, 1, "wagon", 1), (41.5, 1, "model3", 0, 38.2, 2),
    (54.9, 1, "sprinter", 6, 52.4, 0),
    (16.8, 0, "model3", 5), (25.5, 0, "eclass", 1), (48.6, 0, "wagon", 2), (51.2, 0, "fit", 8), (61.6, 0, "volvo", 7),
    (2.5, 2, "sprinter", 0), (7.4, 2, "damas", 6), (15.0, 2, "lorry", 9), (31.0, 2, "fit", 3), (36.1, 2, "volvo", 2),
    (39.5, 2, "damas", 4), (47.2, 2, "lorry", 3), (61.0, 2, "eclass", 5),
]
SEEN_AHEAD, SEEN_BEHIND = 470.0, 25.0
RUNNING, BRAKING = 0.75, 1.3         # how bright the tail lights are: always on, for the night of it
LENSES = {"model3": 4.0}            # some have thin, dark ones: they shine this much harder to look the same
TAIL_WATTS = 60.0                   # what each of them throws on the road, times that


def lane_x(t):
    """Our place across the road at time t (an array), and its first two derivatives."""
    t = np.asarray(t, float) % LOOP
    x = np.full_like(t, LANES[1])
    v, a = np.zeros_like(t), np.zeros_like(t)
    at = LANES[OUR_LANE[-1][1]]
    x[:] = at
    for start, lane in OUR_LANE:
        u = np.clip((t - start) / CHANGE_TIME, 0.0, 1.0)
        d = LANES[lane] - at
        x += d * (10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5)
        v += d * (30 * u ** 2 - 60 * u ** 3 + 30 * u ** 4) / CHANGE_TIME
        a += d * (60 * u - 180 * u ** 2 + 120 * u ** 3) / CHANGE_TIME ** 2
        at = LANES[lane]
    return x, v, a


def car_x(car, t, m=0, k=0):
    """Where across the road car number k is at time t, m loops on."""
    when, lane, kind, color, *move = car
    rnd = random.Random(k)
    x = LANES[lane] + rnd.uniform(-0.15, 0.15)
    for n, size in ((3, 0.10), (7, 0.06), (13, 0.03)):
        x = x + size * np.sin(n * TAU * t / LOOP + rnd.uniform(0, TAU))
    if move:
        u = np.clip((t - move[0] - m * LOOP) / 3.2, 0.0, 1.0)
        x = x + (LANES[move[1]] - LANES[lane]) * (10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5)
    return x


def check_traffic():
    """Nobody may touch: the least gap between any two cars that are side by side or nose to tail."""
    t = np.arange(0, LOOP, 1 / 15)
    half = {"lorry": (6.9, 10.7, 1.3), "sprinter": (3.2, 3.2, 1.05)}
    seen = [("us", SPEED * t * 0, lane_x(t)[0], 2.3, 2.3, 0.95)]
    for k, car in enumerate(OVERTAKES):
        for m in (-1, 0, 1):
            slower = LANE_SLOWER[car[1]]
            rel = slower * (car[0] + m * LOOP - t)
            back, front, side = half.get(car[2], (2.45, 2.45, 0.95))
            seen.append((f"{car[2]} at {car[0]}", rel, car_x(car, t, m, k), back, front, side))
    worst = []
    for i, a in enumerate(seen):
        for b in seen[i + 1:]:
            along = np.where(a[1] > b[1], (a[1] - a[3]) - (b[1] + b[4]), (b[1] - b[3]) - (a[1] + a[4]))
            across = abs(a[2] - b[2]) - a[5] - b[5]
            near = (np.minimum(a[1], b[1]) > -12) & (np.maximum(a[1], b[1]) < SEEN_AHEAD)
            gap = np.where(near, np.maximum(along, across * 8), 99)      # a hand's width sideways is worth a metre ahead
            worst.append((gap.min(), across[gap.argmin()], along[gap.argmin()], t[gap.argmin()], a[0], b[0]))
    worst.sort(key=lambda w: w[0])
    for w in worst[:5]:
        print("closest: %.1f (across %.1f m, along %.1f m) at %.1f s: %s, %s" % w)
    assert worst[0][0] > 4, "cars too close"


def build_traffic():
    col = bpy.data.collections.new("traffic")
    bpy.context.scene.collection.children.link(col)
    check_traffic()
    models = cars.garage(os.path.abspath(arg("--cars", os.path.join(HERE, "..", "..", "tests", "out", "tunnel", "cars", "garage"))), AMBIENT * CAR_AMBIENT)
    n = 0
    for k, car in enumerate(OVERTAKES):
        when, lane, kind, ci, *move = car
        slower = LANE_SLOWER[lane]
        for m in (-1, 0, 1, 2):                     # its copies one loop earlier and later
            level = when + m * LOOP
            f0 = max(-4, math.floor((level - SEEN_AHEAD / slower) * FPS))
            f1 = min(FRAMES + 4, math.ceil((level + SEEN_BEHIND / slower) * FPS))
            if f1 - f0 < 2:
                continue
            tt = np.arange(f0, f1 + 1) / FPS
            s = SPEED * level + (SPEED - slower) * (tt - level)
            x = car_x(car, tt, m, k)
            dx = np.gradient(x, 1 / FPS) if len(x) > 2 else 0 * x
            ob = make_car(f"car {n}", kind, PALETTE[ci], models, col, SPEED - slower)
            # It rides its springs: a little bob and roll of its own.
            rnd = random.Random(100 + k)
            w = TAU / LOOP
            bob = 0.006 * np.sin(round(1.3 * LOOP) * w * tt + rnd.uniform(0, TAU)) + 0.004 * np.sin(round(2.9 * LOOP) * w * tt + rnd.uniform(0, TAU))
            pitch = math.radians(0.22) * np.sin(round(1.1 * LOOP) * w * tt + rnd.uniform(0, TAU))
            roll = math.radians(0.35) * np.sin(round(0.7 * LOOP) * w * tt + rnd.uniform(0, TAU))
            loc, rot = on_road(s, x, bob + 0.006, pitch, roll, -np.arctan(dx / (SPEED - slower)))
            set_keys(ob, "location", loc, f0)
            set_keys(ob, "rotation_euler", rot, f0)
            # Its brake lights come on now and then, mostly as we close in; it indicates before it moves.
            brakes = [(level - a, b) for a, b in ((rnd.uniform(3.0, 6.0), rnd.uniform(0.7, 1.5)), (rnd.uniform(9, 16), rnd.uniform(0.5, 1.2)))
                      if rnd.random() < 0.65]
            for part in ob.children:
                for f, hide in ((f0 - 1, True), (f0, False), (f1, False), (f1 + 1, True)):
                    if -5 < f < FRAMES + 5:
                        part.hide_render = hide
                        part.keyframe_insert("hide_render", frame=f)
                if part.type == "LIGHT" and part.name.startswith(ob.name + " tail") and brakes:
                    for at, long in brakes:
                        for f, v in ((at * FPS - 1, RUNNING), (at * FPS + 1, BRAKING), ((at + long) * FPS, BRAKING), ((at + long) * FPS + 3, RUNNING)):
                            part.data.energy = TAIL_WATTS * v
                            part.data.keyframe_insert("energy", frame=round(f))
                    linear(part.data, on=False)
                if part.type != "MESH" or ":body" not in part.name:
                    continue
                part.keyframe_insert("color", index=3, frame=f0)
                for at, long in brakes:
                    for f, v in ((at * FPS - 1, RUNNING), (at * FPS + 1, BRAKING), ((at + long) * FPS, BRAKING), ((at + long) * FPS + 3, RUNNING)):
                        part.color[3] = v * LENSES.get(kind, 1.0)
                        part.keyframe_insert("color", index=3, frame=round(f))
                linear(part, "color", on=False)
                if move:
                    side = 2 if LANES[move[1]] > LANES[lane] else 1
                    part.pass_index = 0
                    part.keyframe_insert("pass_index", frame=f0)
                    for b in range(7):                  # 1.5 times a second
                        for f, v in (((move[0] + m * LOOP - 1.4) * FPS + 20 * b, side), ((move[0] + m * LOOP - 1.4) * FPS + 20 * b + 10, 0)):
                            part.pass_index = v
                            part.keyframe_insert("pass_index", frame=round(f))
                    linear(part, "pass_index", "CONSTANT", on=False)
            n += 1
    print(f"traffic: {n} cars, {len(OVERTAKES)} overtakes")
    return col


# ---- the camera and the cabin ---------------------------------------------------------------------
# Everything that shakes is made once per frame for the whole loop, and repeats with it.

def rough(seed, low, high, slope=0.0):
    """Noise for every frame of the loop, between `low` and `high` Hz, of size 1 (its deviation)."""
    rnd = np.random.default_rng(seed)
    hz = np.fft.rfftfreq(FRAMES, 1 / FPS)
    # Soft edges, so nothing rings.
    band = 1 / (1 + (low / np.maximum(hz, 1e-6)) ** 6) / (1 + (hz / high) ** 6) * np.maximum(hz, low) ** slope
    out = np.fft.irfft(band * np.exp(1j * rnd.uniform(0, TAU, len(hz))), FRAMES)
    return out / out.std()


def follow(push, hz, damping):
    """What a mass on a spring does when pushed like this (one value per frame, for ever round the loop)."""
    w, w0 = TAU * np.fft.rfftfreq(FRAMES, 1 / FPS), TAU * hz
    return np.fft.irfft(np.fft.rfft(push) * w0 ** 2 / (w0 ** 2 - w ** 2 + 2j * damping * w0 * w), FRAMES)


def bumps():
    """Joints and patches in the road: a knock at each axle, for the springs to swallow."""
    rnd = random.Random(12)
    out, t = np.zeros(FRAMES), 0.9
    while t < LOOP - 0.8:
        size = rnd.choice((0.35, 0.5, 0.7, 1.0))
        for late, k in ((0.0, 1.0), (2.45 / SPEED, 0.8)):
            f = (t + late) * FPS
            i = int(f)
            out[i % FRAMES] += size * k * (1 - f + i)
            out[(i + 1) % FRAMES] += size * k * (f - i)
        t += rnd.uniform(0.7, 2.9)
    return out


def drive():
    """The car and the driver's head, for every frame of the loop."""
    if DRIVE:
        return DRIVE
    t = np.arange(FRAMES) / FPS
    s = SPEED * t
    x, v, a = lane_x(t)
    wander = 0.10 * rough(1, 0.05, 0.22)                    # nobody holds a line
    dwander = np.real(np.fft.irfft(np.fft.rfft(wander) * 2j * math.pi * np.fft.rfftfreq(FRAMES, 1 / FPS), FRAMES))
    pull = a + SPEED ** 2 * curvature(s)                    # sideways, m/s2: positive to the right
    knock = bumps()
    deg = math.radians(1.0)
    car = dict(
        x=x + wander,
        z=SHAKE * (0.0035 * rough(2, 0.8, 2.2) + 0.0012 * rough(3, 5, 12) + 0.030 * follow(knock, 1.9, 0.30)),
        pitch=SHAKE * deg * (0.14 * rough(4, 0.6, 1.8) + 0.035 * rough(5, 4, 11) - 1.5 * follow(knock, 2.4, 0.28)),
        # It leans out of the bends and the lane changes, and rocks back.
        roll=SHAKE * deg * (0.16 * rough(6, 0.4, 1.4) + 0.03 * rough(7, 4, 10)) - SWAY * 0.0065 * follow(pull, 1.3, 0.35),
        yaw=SHAKE * deg * (0.10 * rough(8, 0.2, 0.9) + 0.02 * rough(9, 4, 9)) - np.arctan((v + dwander) / SPEED),
        # The steering wheel (positive: to the left) goes a moment ahead of the car: over into the lane
        # change, back the other way to straighten up, a little in the bends, and small corrections all
        # the time. About twice what it really takes at this speed, or nobody would see it.
        wheel=deg * (-STEER * follow(np.roll(pull, -int(0.13 * FPS)), 1.9, 0.75) + 0.7 * rough(22, 0.12, 0.7) + 0.22 * rough(23, 1.0, 3.0)))
    # The head hangs on the neck: thrown the other way, then pulled back; it nods over the bumps, and
    # it looks where the car is about to go.
    ahead = int(0.55 * FPS)
    look = -np.arctan(np.roll(v, -ahead) / SPEED) + np.arctan(v / SPEED)
    look = 1.1 * look - 22.0 * curvature(s + 25.0)
    head = dict(
        x=-HEAD_SWAY * 0.0085 * follow(pull, 1.05, 0.42) + HEAD_SHAKE * (0.007 * rough(11, 0.10, 0.6) + 0.0011 * rough(12, 3, 9)),
        y=HEAD_SHAKE * (0.006 * rough(13, 0.10, 0.5) + 0.010 * follow(knock, 1.6, 0.35)),
        z=HEAD_SHAKE * (0.004 * rough(14, 0.12, 0.7) + 0.0016 * rough(15, 3.5, 11) - 0.034 * follow(knock, 2.3, 0.26)),
        pitch=HEAD_SHAKE * deg * (0.30 * rough(16, 0.08, 0.5) + 0.085 * rough(17, 3.5, 11) + 2.6 * follow(knock, 2.9, 0.26)),
        roll=HEAD_SHAKE * deg * (0.28 * rough(18, 0.10, 0.6) + 0.05 * rough(19, 3, 9)) + HEAD_SWAY * 0.0080 * follow(pull, 1.05, 0.42),
        yaw=HEAD_SHAKE * deg * (0.45 * rough(20, 0.07, 0.4) + 0.055 * rough(21, 3, 9)) + HEAD_SWAY * follow(look, 0.9, 0.75))
    DRIVE.update(car=car, head=head)
    return DRIVE


DRIVE = {}


def our_car(frames):
    """Where our car is and how it is turned at each of these frames: (n, 3) arrays."""
    f = np.asarray(frames, int)
    c = {k: v[f % FRAMES] for k, v in drive()["car"].items()}
    return on_road(SPEED * f / FPS, c["x"], c["z"], c["pitch"], c["roll"], c["yaw"])


def our_head(frames):
    """Where the camera is in the car (x right, y forward, z up), and how it is turned."""
    f = np.asarray(frames, int)
    h = {k: v[f % FRAMES] for k, v in drive()["head"].items()}
    return (np.stack([CAM_SIDE + h["x"], h["y"], CAM_Z + h["z"]], axis=1),
            np.stack([math.pi / 2 + CAM_PITCH + h["pitch"], h["roll"], h["yaw"]], axis=1))


def build_camera():
    cam_data = bpy.data.cameras.new("dashcam")
    cam_data.lens = FOCAL
    cam_data.sensor_fit = "HORIZONTAL"
    cam_data.sensor_width = 36.0
    cam_data.clip_start = 0.05
    cam_data.clip_end = 3000.0
    cam_data.dof.use_dof = True
    cam_data.dof.focus_distance = 25.0
    cam_data.dof.aperture_fstop = 16.0      # the road is far past focus either way; this keeps the dials readable
    cam_data.dof.aperture_blades = 7
    cam = bpy.data.objects.new("dashcam", cam_data)
    bpy.context.scene.collection.objects.link(cam)
    bpy.context.scene.camera = cam
    # The car's body, and in it the driver's head.
    body = bpy.data.objects.new("car body", None)
    bpy.context.scene.collection.objects.link(body)
    cam.parent = body
    frames = np.arange(-4, FRAMES + 5)
    for ob, (loc, rot) in ((body, our_car(frames)), (cam, our_head(frames))):
        set_keys(ob, "location", loc, -4)
        set_keys(ob, "rotation_euler", rot, -4)
    return cam, body


# The car around the camera: "2018 Porsche 911 Carrera 4 GTS (detail interior)" by Siddharth K,
# CC-BY-4.0 (see car/license.txt). SEAT is where our camera sits in it (x right, y forward, z up).
CAR_FILE = os.path.join(HERE, "car", "scene.gltf")
SEAT = Vector((-0.06, -0.30, 1.14))
STEERING_WHEEL = "Object_123"       # its name in the file
STEER = 5.4                         # how far it turns, in degrees for each m/s2 sideways


def round_off(bm, sharp):
    """Gets a low-polygon mesh ready for subdivision, so its corners become curves: welds the split
    vertices, pairs triangles into quads, and keeps the edges that are meant to be sharp."""
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)
    bmesh.ops.join_triangles(bm, faces=[f for f in bm.faces if len(f.verts) == 3], cmp_uvs=True,
                             angle_face_threshold=math.radians(25), angle_shape_threshold=math.radians(50))
    crease = bm.edges.layers.float.get("crease_edge") or bm.edges.layers.float.new("crease_edge")
    for e in bm.edges:
        e.smooth = True
        if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > sharp:
            e[crease] = 0.7


def turn_wheel(ob, body, col):
    """Hangs the steering wheel on its column, and turns it as we drive."""
    co = np.empty(len(ob.data.vertices) * 3)
    ob.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    # The outside of the rim is flat and round: the furthest point in each direction.
    hub, axis = (co.min(0) + co.max(0)) / 2, np.array([0.0, -0.9, 0.4])
    for _ in range(8):
        axis /= np.linalg.norm(axis)
        up = np.cross(axis, (1.0, 0.0, 0.0))
        right = np.cross(up, axis)
        a, b = (co - hub) @ right, (co - hub) @ up
        part = np.floor((np.arctan2(b, a) / TAU + 0.5) * 16).astype(int) % 16
        rim = co[[np.flatnonzero(part == k)[np.argmax(np.hypot(a, b)[part == k])] for k in range(16) if (part == k).any()]]
        middle = rim.mean(0)
        axis = np.linalg.svd(rim - middle)[2][2]
        axis *= -np.sign(axis[1])                       # towards the driver
        flat = (rim - middle) @ np.stack([right, up], axis=1)
        (u, w, _), *_ = np.linalg.lstsq(np.c_[2 * flat, np.ones(len(flat))], (flat ** 2).sum(1), rcond=None)
        hub = middle + u * right + w * up
    off = np.abs(np.linalg.norm(rim - hub, axis=1) - np.linalg.norm(rim - hub, axis=1).mean()).max()
    print(f"steering wheel: hub {hub.round(3)}, axis {axis.round(3)}, rim within {off * 1000:.0f} mm")
    assert off < 0.012, "that is not a wheel"
    z = Vector(axis).normalized()
    x = Vector((0, 1, 0)).cross(z).normalized() if abs(z.z) > 0.99 else Vector((0, 0, 1)).cross(z).normalized()
    place = Matrix.Translation(Vector(hub)) @ Matrix((x, z.cross(x), z)).transposed().to_4x4()
    column = bpy.data.objects.new("steering column", None)
    col.objects.link(column)
    column.parent = body
    column.matrix_local = place
    ob.data.transform(place.inverted())
    ob.parent = column
    frames = np.arange(-4, FRAMES + 5)
    turn = drive()["car"]["wheel"][frames % FRAMES]
    set_keys(ob, "rotation_euler", np.stack([0 * turn, 0 * turn, turn], axis=1), -4)


def smoothed(ob):
    """Its corners become curves. Done here, once: as a modifier it would be worked out again for
    every frame, and Cycles would take 2 GB more memory."""
    m = ob.modifiers.new("smooth", "SUBSURF")
    m.levels = m.render_levels = 2
    m.uv_smooth = "PRESERVE_BOUNDARIES"
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    ob.modifiers.clear()
    old, ob.data = ob.data, me
    bpy.data.meshes.remove(old)


MIRROR = (-0.03, 0.48, 1.20), (0.25, 0.69, 1.34)     # the rear-view mirror is inside this box
ROOF = 1.265                     # everything higher is taken off; the pillars pass this height out of view


def islands(bm):
    """The faces of each connected piece."""
    seen, out = set(), []
    for f in bm.faces:
        if f in seen:
            continue
        seen.add(f)
        todo, part = [f], []
        while todo:
            g = todo.pop()
            part.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h not in seen:
                        seen.add(h)
                        todo.append(h)
        out.append(part)
    return out


def within(faces, low, high):
    return all(a <= x <= b for f in faces for v in f.verts for a, x, b in zip(low, v.co, high))


def load_car(body, col):
    """Brings the car in around the camera, dressed for the night. Returns its windscreen mesh."""
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=CAR_FILE)
    added = [o for o in bpy.data.objects if o not in before]
    # The file is 1:100 and faces backwards.
    fit = (Matrix.Translation(Vector((CAM_SIDE, 0.0, CAM_Z)) - SEAT)
           @ Matrix.Rotation(math.pi, 4, "Z") @ Matrix.Scale(100.0, 4))

    paint = plain("our paint", (0.012, 0.013, 0.016), 0.3, 0.4, **{"Coat Weight": 1.0, "Coat Roughness": 0.06})
    skip = ("tyre", "calipers", "phong8", "phong6")          # wheels: never in view
    windscreen = None
    for o in added:
        if o.type != "MESH":
            continue
        mats = o.data.materials
        kind = mats[0].name.split(".")[0] if mats and mats[0] else ""
        if kind in skip:
            continue
        me = o.data.copy()
        me.transform(fit @ o.matrix_world)
        bm = bmesh.new()
        bm.from_mesh(me)
        # The mirror and what it hangs from would sit over the signs. They are pieces of their own.
        bmesh.ops.delete(bm, geom=[f for part in islands(bm) if within(part, *MIRROR) for f in part], context="FACES")
        if kind != "glass":
            round_off(bm, math.radians(75 if max(v.co.y for v in bm.verts) < 0.7 and len(bm.faces) < 500 else 40))
        uv = bm.loops.layers.uv.active

        if kind == "glass":
            # Only the windscreen stays; the rest of the glass is out of view.
            keep = set()
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)
            for part in islands(bm):
                vs = [v.co for f in part for v in f.verts]
                if min(v.y for v in vs) > 0.2 and min(v.x for v in vs) < -0.5 and max(v.x for v in vs) > 0.5:
                    keep.update(part)
            bmesh.ops.delete(bm, geom=[f for f in bm.faces if f not in keep], context="FACES")
        else:
            # No roof: its edge would hang over the signs, and the lamps have to reach the dashboard.
            # The badge on the steering wheel goes too.
            bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, ROOF), plane_no=(0, 0, 1), clear_outer=True)
            gone = []
            for f in bm.faces:
                c = f.calc_center_median()
                if uv and -0.29 < c.x < -0.17 and 0.45 < c.y < 0.55 and kind.startswith("car_porsche"):
                    u = sum((l[uv].uv for l in f.loops), Vector((0.0, 0.0))) / len(f.loops)
                    if u.x > 0.92 and 0.26 < u.y < 0.36:
                        gone.append(f)
            bmesh.ops.delete(bm, geom=gone, context="FACES")
        dials = set()
        if uv and kind.startswith("car_porsche"):
            bm.faces.index_update()
            bm.normal_update()
            for f in bm.faces:
                u = sum((l[uv].uv for l in f.loops), Vector((0.0, 0.0))) / len(f.loops)
                if f.normal.y < -0.5 and 0.688 < u.x < 0.772 and 0.643 < u.y < 0.757:
                    dials.add(f.index)
        uv_name = uv is not None
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new("our car " + o.name, me)
        ob.parent = body
        if kind == "glass":
            bpy.context.scene.collection.objects.link(ob)
            windscreen = ob
            continue
        col.objects.link(ob)
        if "custom_normal" in me.attributes:
            me.attributes.remove(me.attributes["custom_normal"])
        for p in me.polygons:
            p.use_smooth = True
        if kind == "carpaint":
            me.materials[0] = paint
        elif uv_name and kind.startswith("car_porsche"):
            me.materials[0] = cabin_material(mats[0])
        if dials:
            me.materials.append(dial_material(mats[0]))
            for p in me.polygons:
                if p.index in dials:
                    p.material_index = len(me.materials) - 1
        if not me.polygons:
            continue
        # Out of sight, it only has to block the light.
        if me.vertices and max(v.co.y for v in me.vertices) > 0.0:
            smoothed(ob)
        if o.name == STEERING_WHEEL:
            turn_wheel(ob, body, col)
    for o in added:
        bpy.data.objects.remove(o, do_unlink=True)
    return windscreen


def image_node(n, source, what):
    tex = n.new("ShaderNodeTexImage")
    tex.image = next(x.image for x in source.node_tree.nodes if x.type == "TEX_IMAGE" and what in x.image.name)
    return tex


def cabin_material(source):
    """The car's own texture, lifted so the dark plastics show under the tunnel lamps, with a fine grain."""
    if "cabin" in bpy.data.materials:
        return bpy.data.materials["cabin"]
    n = Nodes("cabin")
    tex = image_node(n, source, "baseColor")
    # A crest is painted on the steering wheel, under the badge that load_car takes off: there the
    # plain black beside it is used.
    u, v = n.uv()
    du, dv = n.math("SUBTRACT", u, 0.6645), n.math("SUBTRACT", v, 0.669)
    r = n.math("SQRT", n.math("ADD", n.math("MULTIPLY", du, du), n.math("MULTIPLY", dv, dv)))
    at = n.new("ShaderNodeCombineXYZ")
    n.link(n.math("ADD", u, n.math("MULTIPLY", n.math("LESS_THAN", r, 0.0155), n.math("SUBTRACT", 0.681, u))), at.inputs[0])
    n.link(n.math("ADD", v, n.math("MULTIPLY", n.math("LESS_THAN", r, 0.0155), n.math("SUBTRACT", 0.669, v))), at.inputs[1])
    n.link(at.outputs[0], tex.inputs["Vector"])
    lift = n.new("ShaderNodeVectorMath", operation="SCALE")
    lift.inputs["Scale"].default_value = CABIN_LIFT
    n.link(tex.outputs["Color"], lift.inputs[0])
    soft = n.new("ShaderNodeVectorMath", operation="MINIMUM")
    soft.inputs[1].default_value = (0.15, 0.15, 0.155)
    n.link(lift.outputs[0], soft.inputs[0])
    sep = n.new("ShaderNodeSeparateColor")
    n.link(image_node(n, source, "metallicRoughness").outputs["Color"], sep.inputs[0])
    rough = n.math("MAXIMUM", sep.outputs[1], 0.42)
    p = n.principled((0.1, 0.1, 0.1), 0.5)
    n.link(rough, p.inputs["Roughness"])
    n.link(sep.outputs[2], p.inputs["Metallic"])
    co = n.new("ShaderNodeTexCoord")
    # Leather: cells about 3 mm wide, a little darker between them, and some wear.
    cells = n.new("ShaderNodeTexVoronoi", feature="DISTANCE_TO_EDGE")
    cells.inputs["Scale"].default_value = 330.0
    n.link(co.outputs["Object"], cells.inputs["Vector"])
    skin = n.math("MULTIPLY", n.math("DIVIDE", cells.outputs["Distance"], 0.16, clamp=True), 0.16)
    wear = n.math("MULTIPLY", n.noise(co.outputs["Object"], 9.0, 4.0, 0.6), 0.5)
    grain = n.new("ShaderNodeVectorMath", operation="SCALE")
    n.link(soft.outputs[0], grain.inputs[0])
    n.link(n.math("ADD", n.math("ADD", skin, wear), 0.62), grain.inputs["Scale"])
    n.link(grain.outputs[0], p.inputs["Base Color"])
    n.link(n.bump(n.noise(co.outputs["Object"], 700.0, 3.0, 0.6), 0.12, 0.001), p.inputs["Normal"])
    return n.mat


def dial_material(source):
    """The clock on the dashboard glows from its texture. The other dials' faces are plain black:
    build_instruments puts working ones on them."""
    n = Nodes("dials")
    tex = image_node(n, source, "baseColor")
    sep = n.new("ShaderNodeSeparateColor")
    n.link(tex.outputs["Color"], sep.inputs[0])
    lum = n.math("MAXIMUM", sep.outputs[0], n.math("MAXIMUM", sep.outputs[1], sep.outputs[2]))
    u, v = n.uv()
    du, dv = n.math("SUBTRACT", u, 0.7256), n.math("SUBTRACT", v, 0.738)
    r = n.math("SQRT", n.math("ADD", n.math("MULTIPLY", du, du), n.math("MULTIPLY", dv, dv)))
    clock = n.math("LESS_THAN", r, 0.0125)          # inside its chrome ring
    lit = n.math("MULTIPLY", n.math("SUBTRACT", lum, 0.10, clamp=True), DIAL_GLOW)
    lit = n.math("MULTIPLY", n.math("MULTIPLY", lit, n.math("LESS_THAN", lum, 0.5)), clock)
    p = n.principled((0.01, 0.01, 0.01), 0.4)
    n.link(n.mix(n.math("GREATER_THAN", v, 0.722), (0.004, 0.004, 0.005), tex.outputs["Color"]), p.inputs["Base Color"])
    n.link(n.mix(0.65, tex.outputs["Color"], (1.0, 0.36, 0.07)), p.inputs["Emission Color"])
    n.link(lit, p.inputs["Emission Strength"])
    return n.mat


# ---- working instruments

def shown_speed(t):
    """What the speedometer says (km/h): our real speed, breathing a little with the traffic."""
    w = TAU / LOOP
    return SPEED * 3.6 + 2.6 * math.sin(2 * w * t + 0.6) + 1.3 * math.sin(7 * w * t + 2.0)


def shown_revs(t):
    w = TAU / LOOP
    return shown_speed(t) / 36.0 + 0.10 * math.sin(19 * w * t) + 0.03 * math.sin(91 * w * t)


def build_instruments(body, col):
    """Dials with numbers and moving needles, on the car's blank dial faces. Everything repeats
    with the loop."""
    ink = emissive("dial ink", (1.0, 0.80, 0.58), 5.0)
    dim = emissive("dial dim", (1.0, 0.70, 0.45), 2.2)
    red = emissive("dial red", (1.0, 0.06, 0.02), 6.0)
    hand = emissive("dial needle", (1.0, 0.16, 0.02), 11.0)
    digits = emissive("dial digits", (1.0, 0.93, 0.85), 7.0)
    to_body = Vector((CAM_SIDE, 0.0, CAM_Z)) - SEAT

    def face(name, at, normal):
        """An empty on a dial's face: x right, y up, z towards the driver."""
        z = Vector(normal).normalized()
        x = Vector((0, 0, 1)).cross(z).normalized()
        m = Matrix((x, z.cross(x), z)).transposed().to_4x4()
        e = bpy.data.objects.new(name, None)
        col.objects.link(e)
        e.parent = body
        e.matrix_local = Matrix.Translation(Vector(at) + to_body + z * 0.0012) @ m
        return e

    def on(e, ob, x=0.0, y=0.0, z=0.0):
        col.objects.link(ob)
        ob.parent = e
        ob.location = (x, y, z)
        return ob

    def text(e, s, size, x, y, mat):
        cu = bpy.data.curves.new("dial text", "FONT")
        cu.body = s
        cu.size = size
        cu.align_x = "CENTER"
        cu.align_y = "CENTER"
        cu.offset = size * 0.012
        cu.materials.append(mat)
        return on(e, bpy.data.objects.new("dial text", cu), x, y)

    def ticks(e, marks, mat):
        """marks: (angle in degrees, inner radius, outer radius, width)"""
        vs, fs = [], []
        for deg, r0, r1, w in marks:
            a = math.radians(deg)
            c, s = math.cos(a), math.sin(a)
            i = len(vs)
            vs += [(r * c - k * s * w / 2, r * s + k * c * w / 2, 0.0) for r, k in ((r0, -1), (r1, -1), (r1, 1), (r0, 1))]
            fs.append((i, i + 1, i + 2, i + 3))
        me = bpy.data.meshes.new("dial ticks")
        me.from_pydata(vs, [], fs)
        me.materials.append(mat)
        on(e, bpy.data.objects.new("dial ticks", me))

    def needle(e, r0, r1, w, angle):
        """angle(t) in degrees, or a fixed angle."""
        me = bpy.data.meshes.new("needle")
        me.from_pydata([(r0, -w / 2, 0), (r1, -w / 5, 0), (r1, w / 5, 0), (r0, w / 2, 0)], [], [(0, 1, 2, 3)])
        me.materials.append(hand)
        o = on(e, bpy.data.objects.new("needle", me), z=0.0012)
        if not callable(angle):
            o.rotation_euler = (0, 0, math.radians(angle))
            return
        for f in range(-4, FRAMES + 5, 2):
            o.rotation_euler = (0, 0, math.radians(angle(f / FPS)))
            o.keyframe_insert("rotation_euler", index=2, frame=f)
        linear(o)

    def sweep_angle(v, top):
        return 225.0 - 270.0 * v / top

    # The big one in the middle: speed, with the figure inside.
    e = face("speedometer", (-0.335, 0.449, 0.900), (0.0, -0.99, -0.14))
    top, R = 260, 0.054
    ticks(e, [(sweep_angle(v, top), R - (0.0075 if v % 20 == 0 else 0.004), R, 0.0013 if v % 20 == 0 else 0.0007)
              for v in range(0, top + 1, 10)], ink)
    for v in range(0, top + 1, 40):
        a = math.radians(sweep_angle(v, top))
        text(e, str(v), 0.0125, (R - 0.0155) * math.cos(a), (R - 0.0145) * math.sin(a), ink)
    needle(e, 0.024, R - 0.002, 0.0026, lambda t: sweep_angle(shown_speed(t), top))
    text(e, "km/h", 0.0080, 0.0, -0.0145, dim)
    every_n = 8                                     # the figure changes about four times a second at most
    figure = [round(shown_speed(f / FPS)) for f in range(0, FRAMES, every_n)]
    for v in sorted(set(figure)):
        o = text(e, str(v), 0.0240, 0.0, 0.001, digits)
        last = None
        for k in range(-1, len(figure) + 1):
            hide = figure[k % len(figure)] != v
            if hide != last:
                o.hide_render = hide
                o.keyframe_insert("hide_render", frame=k * every_n)
                last = hide

    # Left of it: engine speed (x1000).
    e = face("rev counter", (-0.428, 0.4489, 0.873), (0.27, -0.96, -0.07))
    top, R = 8, 0.044
    ticks(e, [(sweep_angle(v / 2, top), R - (0.007 if v % 2 == 0 else 0.004), R, 0.0012 if v % 2 == 0 else 0.0007)
              for v in range(0, 14)], ink)
    ticks(e, [(sweep_angle(v / 4, top), R - 0.006, R, 0.0014) for v in range(28, 33)], red)
    for v in range(0, top + 1):
        a = math.radians(sweep_angle(v, top))
        text(e, str(v), 0.0110, (R - 0.0130) * math.cos(a), (R - 0.0130) * math.sin(a), red if v >= 7 else ink)
    needle(e, 0.006, R - 0.002, 0.0024, lambda t: sweep_angle(shown_revs(t), top))

    # Right: the gear. The small outer ones: oil temperature and fuel, which do not move in a minute.
    e = face("gear", (-0.242, 0.4489, 0.873), (-0.27, -0.96, -0.07))
    ticks(e, [(225.0 - 9.0 * k, 0.0405, 0.044, 0.0007) for k in range(31)], dim)
    text(e, "6", 0.0200, -0.018, 0.0, digits)        # off to the left: the wheel's rim hides the middle
    for name, at, normal, lo, hi, deg in (("temperature", (-0.487, 0.4345, 0.857), (0.44, -0.90, 0.06), "C", "H", 92.0),
                                          ("fuel", (-0.181, 0.4350, 0.857), (-0.44, -0.90, 0.06), "E", "F", 60.0)):
        e = face(name, at, normal)
        R = 0.032
        ticks(e, [(180.0 - 22.5 * k, R - (0.006 if k % 4 == 0 else 0.0035), R, 0.0010) for k in range(9)], ink)
        text(e, lo, 0.0105, -R + 0.004, -0.008, ink)
        text(e, hi, 0.0105, R - 0.004, -0.008, ink)
        needle(e, 0.004, R - 0.002, 0.0022, deg)


# ---- the phone, on a stand on the right of the dashboard

PHONE_AT = Vector((0.325, 0.625, 1.097))        # its middle, in the car body's frame
PHONE_FACING = Vector((-0.22, -0.62, 0.08))     # towards the camera, not quite square to it
PHONE_W, PHONE_H, PHONE_D = 0.165, 0.078, 0.008
PHONE_BEZEL = 0.003
STAND_AT = Vector((0.392, 0.775, 0.977))         # the foot, on top of the dashboard


def phone_axes():
    z = PHONE_FACING.normalized()
    x = Vector((0, 0, 1)).cross(z).normalized()
    return x, z.cross(x), z


def phone_screen():
    """The screen's corners in the body's frame: top left, top right, bottom right, bottom left."""
    x, y, z = phone_axes()
    w, h = PHONE_W / 2 - PHONE_BEZEL, PHONE_H / 2 - PHONE_BEZEL
    return [PHONE_AT + x * sx * w + y * sy * h + z * (PHONE_D / 2) for sx, sy in ((-1, 1), (1, 1), (1, -1), (-1, -1))]


def build_phone(body, col):
    """A phone in a suction stand. Its screen is baked dark; the page draws the song on it."""
    x, y, z = phone_axes()
    pose = Matrix.Translation(PHONE_AT) @ Matrix((x, y, z)).transposed().to_4x4()
    plastic = plain("stand", (0.03, 0.03, 0.032), 0.42)
    metal = plain("phone frame", (0.09, 0.09, 0.10), 0.28, 0.9)
    screen = plain("phone screen", (0.0, 0.0, 0.0), 0.24, 0.0,
                   **{"Specular IOR Level": 0.3})

    def rounded(w, h, r, seg=10):
        pts = []
        for cx, cy, a0 in ((w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180), (w / 2 - r, -h / 2 + r, 270)):
            for k in range(seg + 1):
                a = math.radians(a0 + 90 * k / seg)
                pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        return pts

    def slab(name, w, h, d, r, at, mat, bevel=0.0):
        """A rounded plate in the phone's frame, centred on `at`."""
        pts = rounded(w, h, r)
        n = len(pts)
        vs = [(px + at[0], py + at[1], at[2] - d / 2) for px, py in pts] + [(px + at[0], py + at[1], at[2] + d / 2) for px, py in pts]
        fs = [tuple(range(n))[::-1], tuple(range(n, 2 * n))] + [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
        o = mesh_object(name, vs, fs, None, mat, False, col)
        o.parent = body
        o.matrix_local = pose
        if bevel:
            m = o.modifiers.new("bevel", "BEVEL")
            m.width, m.segments, m.limit_method = bevel, 4, "ANGLE"
            for p in o.data.polygons:
                p.use_smooth = len(p.vertices) == 4
        return o

    def rod(name, a, b, r0, r1, mat):
        """A round bar between two points of the body's frame."""
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=40, radius1=r0, radius2=r1, depth=(b - a).length)
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        me.materials.append(mat)
        for p in me.polygons:
            p.use_smooth = len(p.vertices) == 4
        o = bpy.data.objects.new(name, me)
        col.objects.link(o)
        o.parent = body
        o.matrix_local = Matrix.Translation((a + b) / 2) @ (b - a).to_track_quat("Z", "Y").to_matrix().to_4x4()
        m = o.modifiers.new("bevel", "BEVEL")
        m.width, m.segments, m.limit_method = min(r0, r1) * 0.15, 3, "ANGLE"
        return o

    slab("phone", PHONE_W, PHONE_H, PHONE_D, 0.011, (0, 0, 0), metal, 0.0016)
    slab("phone screen", PHONE_W - 2 * PHONE_BEZEL, PHONE_H - 2 * PHONE_BEZEL, 0.0004, 0.0085, (0, 0, PHONE_D / 2 + 0.0001), screen)
    # The clamp: a plate behind, and a jaw over the top and bottom edges.
    back = -PHONE_D / 2
    slab("clamp", 0.052, PHONE_H * 0.8, 0.008, 0.008, (0, 0, back - 0.005), plastic, 0.0015)
    for side in (-1, 1):
        e = side * (PHONE_H / 2 + 0.0028)
        slab("jaw", 0.040, 0.0050, PHONE_D + 0.012, 0.0022, (0, e, -0.002), plastic, 0.0010)
        slab("jaw lip", 0.040, 0.0062, 0.0022, 0.0022, (0, e - side * 0.0012, PHONE_D / 2 + 0.0026), plastic, 0.0007)
    # Ball joint, arm, foot.
    joint = PHONE_AT + z * (back - 0.020)
    up = Vector((0, 0, 1))
    rod("socket", PHONE_AT + z * (back - 0.008), joint, 0.016, 0.011, plastic)
    neck = STAND_AT + up * 0.030
    rod("arm", joint, neck, 0.0068, 0.0082, plastic)
    for at, r in ((joint, 0.0125), (neck, 0.0125)):
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=20, radius=r)
        me = bpy.data.meshes.new("ball")
        bm.to_mesh(me)
        bm.free()
        me.materials.append(plastic)
        for p in me.polygons:
            p.use_smooth = True
        o = bpy.data.objects.new("ball", me)
        col.objects.link(o)
        o.parent = body
        o.location = at
    rod("foot neck", STAND_AT + up * 0.008, neck, 0.020, 0.011, plastic)
    rod("foot", STAND_AT - up * 0.006, STAND_AT + up * 0.011, 0.036, 0.031, plastic)


def build_cabin(body):
    """The car around the camera, in the body's frame (eye at (CAM_SIDE, 0, CAM_Z))."""
    col = bpy.data.collections.new("cabin")
    bpy.context.scene.collection.children.link(col)
    ws = load_car(body, col)
    build_instruments(body, col)
    build_phone(body, col)

    # Windscreen: thin glass from the dashboard's far edge up to the roof. It reflects the inside of
    # the car (the dashboard and binnacle as the tunnel lamps sweep over them) with Fresnel weight,
    # and lets the rest through unbent. Not part of the cabin collection, so the sign matte
    # ignores it.
    glass = Nodes("windscreen")
    lw = glass.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.5
    schlick = glass.math("ADD", glass.math("MULTIPLY", glass.math("POWER", lw.outputs["Facing"], 5.0), 0.85), 0.085)
    clear = glass.new("ShaderNodeBsdfTransparent")
    clear.inputs["Color"].default_value = (0.93, 0.96, 0.94, 1.0)
    try:
        shine = glass.new("ShaderNodeBsdfGlossy")
    except RuntimeError:                            # Blender 4.x calls the Glossy BSDF this
        shine = glass.new("ShaderNodeBsdfAnisotropic")
    shine.inputs["Roughness"].default_value = 0.03
    mixs = glass.new("ShaderNodeMixShader")
    glass.link(schlick, mixs.inputs[0])
    glass.link(clear.outputs[0], mixs.inputs[1])
    glass.link(shine.outputs[0], mixs.inputs[2])
    # A trace of dust in the glass catches each lamp's beam, so the whole window lifts and falls a
    # little as the lamps go by.
    dust = glass.new("ShaderNodeBsdfTranslucent")
    dust.inputs["Color"].default_value = (0.9, 0.85, 0.78, 1.0)
    mixd = glass.new("ShaderNodeMixShader")
    mixd.inputs[0].default_value = WINDSCREEN_DUST
    glass.link(mixs.outputs[0], mixd.inputs[1])
    glass.link(dust.outputs[0], mixd.inputs[2])
    # It ends in nothing: there is no roof to meet (the signs leave the picture there).
    top = max(v.co.z for v in ws.data.vertices)
    at = glass.new("ShaderNodeSeparateXYZ")
    glass.link(glass.new("ShaderNodeTexCoord").outputs["Object"], at.inputs[0])
    fade = glass.math("DIVIDE", glass.math("SUBTRACT", top - 0.01, at.outputs[2]), 0.24, clamp=True)
    fade = glass.math("MULTIPLY", glass.math("MULTIPLY", fade, fade), glass.math("SUBTRACT", 3.0, glass.math("MULTIPLY", fade, 2.0)))
    end = glass.new("ShaderNodeMixShader")
    glass.link(fade, end.inputs[0])
    glass.link(glass.new("ShaderNodeBsdfTransparent").outputs[0], end.inputs[1])
    glass.link(mixd.outputs[0], end.inputs[2])
    glass.link(end.outputs[0], glass.out.inputs["Surface"])
    ws.data.materials.clear()
    ws.data.materials.append(glass.mat)
    ws.name = "windscreen"
    ws.visible_shadow = False

    # (No rear-view mirror or hanging ornament: from this seat they would sit over the signs.)

    # The glow of the tunnel itself, through the windscreen (worked out from bake_light), and light
    # that has bounced around the cabin: just enough to make out the wheel and the vents.
    for name, energy, size, at, turn in (
            ("windscreen glow", CABIN_GLOW * math.pi * 1.5 * 0.7 * AMBIENT, (1.5, 0.7), (0.05, 1.05, 1.62), 25),
            ("cabin fill", 2.4, (0.9, 0.9), (CAM_SIDE, -0.5, 1.55), 60)):
        ld = bpy.data.lights.new(name, "AREA")
        ld.energy = energy
        ld.color = (1.0, 0.62, 0.34)
        ld.shape = "RECTANGLE"
        ld.size, ld.size_y = size
        lo = bpy.data.objects.new(name, ld)
        lo.location = at
        lo.rotation_euler = (math.radians(turn) * (1 if at[1] < 0 else -1), 0, 0)
        lo.visible_camera = lo.visible_glossy = lo.visible_transmission = False
        bpy.context.scene.collection.objects.link(lo)
        lo.parent = body

    # Our own low beams.
    for sx in (-0.65, 0.65):
        ld = bpy.data.lights.new("low beam", "SPOT")
        ld.energy = OUR_BEAM_WATTS
        ld.color = (1.0, 0.93, 0.82)
        ld.spot_size = math.radians(60)
        ld.spot_blend = 0.7
        ld.shadow_soft_size = 0.12
        lo = bpy.data.objects.new("low beam", ld)
        lo.location = (sx, 2.6, 0.68)
        lo.rotation_euler = (math.radians(85), 0, 0)
        bpy.context.scene.collection.objects.link(lo)
        lo.parent = body
    return col


# ---- the lamps' light, worked out once ------------------------------------------------------------

AMBIENT = 0.05


def light_links(tunnel, cabin, lamps):
    """Which lamps light what: the tunnel keeps their light already (bake_light), and only reflects them."""
    surfaces = bpy.data.collections.new("lamps: reflections")
    cars = bpy.data.collections.new("lamps: cars and fittings")
    ours = bpy.data.collections.new("lamps: our car")
    inside = set(cabin.all_objects) | {bpy.data.objects["windscreen"]}
    for ob in bpy.context.scene.objects:
        if ob.type in ("MESH", "CURVE", "FONT"):
            (surfaces if ob in tunnel else ours if ob in inside else cars).objects.link(ob)
    for what, receivers in (("cars", cars), ("cabin", ours), ("gloss", surfaces)):
        for lo in lamps[what]:
            lo.light_linking.receiver_collection = receivers
    for lo in bpy.context.scene.objects:
        if lo.name.startswith(("windscreen glow", "cabin fill")):
            lo.light_linking.receiver_collection = ours
    for ob in tunnel:
        ob.visible_diffuse = False      # its bounced light is in the kept light too


def bake_light(file):
    """The light the lamps throw on the road, kerb, walls and ceiling, direct and bounced: the same
    every LIGHT_STEP metres, so one piece of it (on a straight road) does for all."""
    global STRAIGHT, S_MIN, S_MAX
    keep = S_MIN, S_MAX
    STRAIGHT, S_MIN, S_MAX = True, -10 * LIGHT_STEP, 11 * LIGHT_STEP
    make_path()
    reset()
    setup_render(100, 64)
    sc = bpy.context.scene
    mats = [plain("road", (0.042, 0.041, 0.039), 0.7), plain("kerb", (0.17, 0.16, 0.14), 0.7), plain("kerb top", (0.17, 0.16, 0.14), 0.7),
            plain("wall", (0.36, 0.32, 0.25), 0.62), plain("slope", (0.05, 0.05, 0.05), 0.8), plain("ceiling", (0.05, 0.05, 0.05), 0.8)]
    target = None
    for side in (-1, 1):
        for s0, s1 in ((S_MIN, 0.0), (0.0, LIGHT_STEP), (LIGHT_STEP, S_MAX)):
            ob = sweep("piece", [(side * x, z) for x, z in SECTION], None, 1.0, s0, s1)
            for m in mats:
                ob.data.materials.append(m)
            for k, p in enumerate(ob.data.polygons):
                p.material_index = k % (len(SECTION) - 1)
            if (side, s0) == (1, 0.0):
                target = ob
    uv = target.data.uv_layers[0].data
    for l in uv:
        l.uv = (l.uv[0] / LIGHT_STEP, l.uv[1] / ARC[-1])
    c = sum((Vector(p.center) for p in target.data.polygons), Vector()) / len(target.data.polygons)
    if sum((Vector((0.0, p.center.y, 3.5)) - p.center).dot(p.normal) > 0 for p in target.data.polygons) < len(target.data.polygons) / 2:
        flip(target)
    build_lights(baking=True)
    w, h = 384, 1024
    img = bpy.data.images.new("light", w, h, alpha=False, float_buffer=True)
    for m in mats:
        # The target has its own copies, holding the picture the light is written to.
        node = m.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = img
        m.node_tree.nodes.active = node
    sc.cycles.samples = 3000
    sc.cycles.use_adaptive_sampling = False
    sc.cycles.use_denoising = False
    sc.cycles.max_bounces = sc.cycles.diffuse_bounces = 8
    sc.cycles.sample_clamp_indirect = 0.0
    bpy.ops.object.select_all(action="DESELECT")
    target.select_set(True)
    bpy.context.view_layer.objects.active = target
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"}, margin=2, use_clear=True)
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    px = px.reshape(h, w, 4)
    # It is smooth and the same on both sides of a lamp: average the last grain out.
    mid = (LIGHT_FIRST + 0.75) / LIGHT_STEP * w
    mirror = np.round(2 * mid - 1 - np.arange(w)).astype(int) % w
    px = (px + px[:, mirror]) / 2
    px = sum(np.roll(px, k, axis=1) * math.exp(-k * k / 18.0) for k in range(-9, 10)) / sum(math.exp(-k * k / 18.0) for k in range(-9, 10))
    px[..., 3] = 1.0
    np.save(file, px.astype(np.float32))        # (an image file would pass through colour management)
    print("light kept in", file, "mean", px[..., :3].mean(axis=(0, 1)), "max", px.max())
    STRAIGHT, (S_MIN, S_MAX) = False, keep


def use_light(file):
    """Points the materials at the kept light, and works out the tunnel's own glow from it."""
    global LIGHT_FILE, AMBIENT
    if not os.path.exists(file):
        bake_light(file)
    LIGHT_FILE = file
    px = np.load(file)
    h = px.shape[0]
    rows = px[..., :3].mean(axis=(1, 2))
    arc = (np.arange(h) + 0.5) / h * ARC[-1]
    albedo = np.select([arc < ARC[1], arc < ARC[3], arc < ARC[3] + UPPER_FROM - CURB_TOP], [0.04, 0.17, 0.30], 0.17)
    AMBIENT = float((rows * albedo).mean())
    print("tunnel glow", round(AMBIENT, 4))


# ---- scene settings -------------------------------------------------------------------------------

def setup_render(scale, samples):
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.render.fps = FPS
    sc.frame_start = 0
    sc.frame_end = FRAMES - 1
    w, h = (int(v) for v in arg("--res", "1920x1080").split("x"))
    sc.render.resolution_x = w
    sc.render.resolution_y = h
    sc.render.resolution_percentage = scale
    sc.render.use_motion_blur = True
    sc.render.motion_blur_shutter = SHUTTER
    sc.render.film_transparent = False
    cy = sc.cycles
    cy.samples = samples
    # Walls and lamps are clean at once; the cars, the road and the dashboard get the rest. (At this
    # setting it is as clean as 96 samples everywhere, in less than half the time.)
    cy.use_adaptive_sampling = True
    cy.adaptive_threshold = 0.03
    cy.adaptive_min_samples = 12
    cy.use_denoising = True
    try:
        cy.denoiser = "OPENIMAGEDENOISE"
        cy.denoising_prefilter = "ACCURATE"
        cy.denoising_use_gpu = True
    except Exception:
        pass
    cy.max_bounces = 4
    cy.diffuse_bounces = 2
    cy.glossy_bounces = 2
    cy.transmission_bounces = 4
    cy.sample_clamp_indirect = 6.0
    cy.blur_glossy = 1.0
    cy.use_light_tree = True
    cy.seed = 7
    cy.use_animated_seed = True
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for kind in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = kind
                prefs.get_devices()
                devs = [d for d in prefs.devices if d.type == kind]
                if devs:
                    for d in prefs.devices:
                        d.use = d.type == kind
                    cy.device = "GPU"
                    print("render device:", kind, [d.name for d in devs])
                    break
            except Exception:
                continue
    except Exception as e:
        print("no GPU:", e)
    if cy.device != "GPU" and arg("--gpu-only", kind=bool):
        raise RuntimeError("no graphics card for Cycles to render on")
    sc.view_settings.view_transform = "AgX"
    try:
        sc.view_settings.look = LOOK
    except Exception:
        pass
    sc.view_settings.exposure = EXPOSURE
    sc.render.use_persistent_data = True
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_depth = "16"
    sc.render.image_settings.compression = 15
    sc.world = bpy.data.worlds.new("dark")
    sc.world.use_nodes = True
    sc.world.node_tree.nodes["Background"].inputs[0].default_value = (0, 0, 0, 1)
    setup_compositor()


def setup_compositor():
    """Glare: a little around everything bright, and a wide, strong one around the red lights alone."""
    sc = bpy.context.scene
    sc.use_nodes = True
    sc.render.compositor_device = "GPU"
    nt = sc.node_tree
    nt.nodes.clear()

    def node(kind, **props):
        n = nt.nodes.new(kind)
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def glow(image, threshold, strength, size):
        g = node("CompositorNodeGlare", glare_type="BLOOM", quality="HIGH")
        for k, v in (("Threshold", threshold), ("Strength", strength), ("Size", size)):
            g.inputs[k].default_value = v
        nt.links.new(image, g.inputs["Image"])
        return g

    rl = node("CompositorNodeRLayers")
    comp = node("CompositorNodeComposite")
    all_ = glow(rl.outputs["Image"], 1.2, GLARE, 0.5)
    # How much redder than anything else: the lamps and the lit walls are orange, and stay out of it.
    sep = node("CompositorNodeSeparateColor")
    nt.links.new(rl.outputs["Image"], sep.inputs[0])
    most = node("CompositorNodeMath", operation="MULTIPLY")
    nt.links.new(sep.outputs[1], most.inputs[0])
    most.inputs[1].default_value = 6.0
    red = node("CompositorNodeMath", operation="SUBTRACT")
    nt.links.new(sep.outputs[0], red.inputs[0])
    nt.links.new(most.outputs[0], red.inputs[1])
    top = node("CompositorNodeMath", operation="MAXIMUM")
    nt.links.new(red.outputs[0], top.inputs[0])
    top.inputs[1].default_value = 0.0
    only = node("CompositorNodeCombineColor")
    nt.links.new(top.outputs[0], only.inputs[0])
    only.inputs[1].default_value = only.inputs[2].default_value = 0.0
    wide = glow(only.outputs[0], 0.5, 1.0, 0.75)
    add = node("CompositorNodeMixRGB", blend_type="ADD")
    add.inputs[0].default_value = RED_GLARE
    nt.links.new(all_.outputs["Image"], add.inputs[1])
    nt.links.new(wide.outputs["Glare"], add.inputs[2])
    nt.links.new(add.outputs[0], comp.inputs["Image"])


# ---- exports ---------------------------------------------------------------------------------------

def export_track(file, cam, body):
    sc = bpy.context.scene
    rx = sc.render.resolution_x
    ry = sc.render.resolution_y
    tan_x = (cam.data.sensor_width / 2) / cam.data.lens
    tan_y = tan_x * ry / rx
    def poses(where, parent=None):
        out = []
        for k, (loc, rot) in enumerate(zip(*where)):
            m = Matrix.LocRotScale(Vector(loc), Euler(rot), None)
            if parent:
                m = parent[k] @ m
            out.append(m)
        return out

    def rows(ms):
        out = []
        for m in ms:
            q = m.to_quaternion()
            if out and sum(a * b for a, b in zip(out[-1][3:], (q.x, q.y, q.z, q.w))) < 0:
                q.negate()
            out.append([round(v, 5) for v in (*m.to_translation(), q.x, q.y, q.z, q.w)])
        return out

    frames = np.arange(-2, FRAMES + 3)
    still = [Matrix.Identity(4)] * len(frames)
    samples = rows(poses(our_head(frames), poses(our_car(frames))))
    head = rows(poses(our_head(frames), still))
    for f in (0, FRAMES // 3):                      # the keys say the same
        sc.frame_set(f)
        off = cam.matrix_world.to_translation() - Vector(samples[f + 2][:3])
        turn = cam.matrix_world.to_quaternion().rotation_difference(Quaternion((samples[f + 2][6], *samples[f + 2][3:6]))).angle
        assert off.length < 1e-3 and min(turn, TAU - turn) < 1e-4, (off, turn)
    step = 2.0
    road = np.arange(S_MIN, S_MAX + step / 2, step)
    data = {
        "version": 2,
        # In the car (x right, y forward, z up): the phone's screen from its top left corner round, the
        # camera ("head") for every frame like "cam", and where it was for matte.png. The matte's
        # points are where the windscreen meets the dashboard: they say how it has moved since.
        "phone": {"points": [[round(v, 5) for v in c] for c in phone_screen()], "aspect": round((PHONE_W - 2 * PHONE_BEZEL) / (PHONE_H - 2 * PHONE_BEZEL), 4)},
        "fps": FPS, "frames": FRAMES, "duration": LOOP, "speed": SPEED, "distance": DIST,
        "width": rx, "height": ry,
        "tanHalfX": tan_x, "tanHalfY": tan_y,
        "shutter": sc.render.motion_blur_shutter,
        "camStart": int(frames[0]), "camStep": 1,
        "cam": samples, "head": head,
        "matte": {"head": rows([rest_head()])[0], "points": [[x, 0.95, CAM_Z + z] for x, z in ((-0.6, 0.35), (0.7, 0.35), (0.7, -0.25), (-0.6, -0.25))]},
        # The road: its centre line (x, y, heading), and the tunnel's section, so the page can place
        # the signs and hide the far ones behind the bends.
        "path": {"start": S_MIN, "step": step, "points": [[round(float(v), 4) for v in p[:2]] + [round(float(p[2]), 6)] for p in path(road).T]},
        "section": {"wallX": WALL_X, "wallTop": WALL_TOP, "ceilX": CEIL_X, "ceilZ": CEIL_Z},
        "lamps": {"step": LIGHT_STEP, "offset": LIGHT_FIRST + 0.75},
        "board": {"width": BOARD_W, "height": BOARD_H, "z": BOARD_Z, "border": BOARD_BORDER_W,
                  "borderInset": BOARD_BORDER_INSET, "textInset": TEXT_INSET},
    }
    with open(file, "w") as fh:
        json.dump(data, fh, separators=(",", ":"))
    print("wrote", file, len(samples), "camera samples")


def rest_head():
    return Matrix.LocRotScale(Vector((CAM_SIDE, 0.0, CAM_Z)), Euler((math.pi / 2 + CAM_PITCH, 0.0, 0.0)), None)


def render_matte(path, cabin, scale):
    """Alpha of the cabin alone (with the same depth of field): where it hides the road."""
    sc = bpy.context.scene
    keep = set(cabin.all_objects)
    for ob in sc.objects:
        if ob.type in ("MESH",) and ob not in keep:
            ob.animation_data_clear()               # (some cars are keyed to come and go)
            ob.hide_render = True
        if ob.type == "LIGHT":
            ob.animation_data_clear()
            ob.hide_render = True
    sc.render.film_transparent = True
    sc.render.use_motion_blur = False
    sc.cycles.samples = 64
    sc.cycles.use_denoising = False
    sc.use_nodes = False
    sc.render.resolution_percentage = scale
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    sc.render.image_settings.color_depth = "8"
    sc.frame_set(0)
    sc.camera.animation_data_clear()
    sc.camera.matrix_basis = rest_head()
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)


# ---- main ------------------------------------------------------------------------------------------

def main():
    random.seed(4)
    out = arg("--out", "/tmp/tunnel")
    os.makedirs(out, exist_ok=True)
    scale = arg("--scale", 100, int)
    samples = arg("--samples", 52, int)
    light = arg("--light", os.path.join(out, "light.npy"))
    use_light(os.path.abspath(light))
    make_path()
    reset()
    setup_render(scale, samples)
    tunnel = build_tunnel()
    tunnel.append(build_markings())
    lamps = build_lights()
    build_fixtures()
    build_traffic()
    cam, body = build_camera()
    cabin = build_cabin(body)
    light_links(tunnel, cabin, lamps)
    save = arg("--save")
    if save:
        bpy.ops.wm.save_as_mainfile(filepath=save)
    if arg("--export", kind=bool):
        export_track(os.path.join(out, "track.json"), cam, body)
    if arg("--render", kind=bool):
        sc = bpy.context.scene
        sc.frame_start = arg("--start", 0, int)
        sc.frame_end = arg("--end", FRAMES - 1, int)
        step = arg("--step", 1, int)
        sc.frame_step = step
        sc.render.filepath = os.path.join(out, "frames", "")
        sc.render.use_overwrite = False
        sc.render.use_placeholder = True
        bpy.ops.render.render(animation=True)
    if arg("--matte", kind=bool):
        render_matte(os.path.join(out, "matte.png"), cabin, arg("--matte-scale", 50, int))


main()
