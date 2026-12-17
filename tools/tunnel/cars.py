# The other cars: models from Sketchfab (all CC BY 4.0, see CREDITS.md), fetched from the Objaverse
# dataset, turned into something that can drive: one size and direction, paint in any colour, spinning
# wheels, tail lights that brake and blink, somebody at the wheel. build_scene.py uses garage().
#
# The result is kept (GARAGE.blend next to the downloads), so this runs once.

import hashlib
import math
import os
import urllib.request

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

BASE = "https://huggingface.co/datasets/allenai/objaverse/resolve/main/glbs/"

# front: (axis, sign) of the direction it faces in the file. length: in metres, bumper to bumper.
# The rest says what its materials are:
#   paint   gets the car's colour            glass   tinted windows
#   red     tail lights, in one plain red    signal  amber indicators
#   lit     textured: glows where the texture is red, at the back
#   blue    textured: blue is the paint      side    small amber lamps that are always on
#   back    reflects our headlights          drop    not wanted
#   tyre    where the wheels cannot be found by their shape
#   as_is   {material: (colour, roughness, metallic)} where the file has no sensible ones
# driver: where the head is (x, y, z).
CARS = {
    "eclass": dict(file="000-132/119c5e10733142b197aa53b86f6aeb04", sha="8ed00a65ea18726c512ab2b24c9149fb497bc8ff176f418a341c1d7f1b2fad0e",
                   front=(1, 1), length=4.88, paint=["mat_body"], glass=["mat_glass"],
                   lit=["mat_lights", "mat_lights_glass", "mat_lights_glass2"], driver=(-0.37, -0.10, 1.16)),
    "model3": dict(file="000-119/5ef9b845aaf44203b6d04e2c677e444f", sha="d6d78c9bd1bd9c7ca87a07509a2e7b6585995fcbdec054f297167ba7c15cd878",
                   front=(1, 1), length=4.69, paint=["primary"], glass=["glass.0", "glass.1"],
                   lit=["right_rear_light", "left_rear_light", "breaklight_l", "breaklight_r", "tembus_red.0"], driver=(-0.37, 0.02, 1.14),
                   as_is={"wheels.6": ((0.13, 0.13, 0.14), 0.4, 0.8)}),     # (its rims were white: they shone in others' headlights)
    "fit": dict(file="000-084/240e909a9180493ebdc1def6cbdde88f", sha="83e02fda903d0bc522d613b6ad73be0bb189fc762b0b9183f997a85a57c933f9",
                front=(1, 1), length=3.90, blue=["material"], lit=["material"], driver=(-0.35, 0.15, 1.22)),
    "volvo": dict(file="000-075/2d44c05d36424ceb96e6da7451df782d", sha="bd3a22839fd883f16abc58ce2780e1bc9988ab29730333272844648e6a5fa1af",
                  front=(1, 1), length=4.79, paint=["Color_M00", "volvo740__env_15_spec", "Matte__FFFFFFFF__prim_env_5_spec"], glass=["Translucent_Glass_Gray"],
                  red=["Color_B07"], signal=["Color_C05"], driver=(-0.36, 0.0, 1.14)),
    "wagon": dict(file="000-093/da7dc289aeee4c8590762a1218b1bc6d", sha="48c6e7c846d926204c17518f63d88f067f4e6485a2be3f4c4610b80a5a986955",
                  front=(1, -1), length=4.93, paint=["CAR_PAINT"], glass=["CAR_Window", "KACA_LAMPU"], red=["REAR_TAIL_LIGHT", "glass_lamp"], tyre=["tire"],
                  as_is={"CARBON__PLASTIC": ((0.012, 0.012, 0.013), 0.35, 0.0), "Black_Roof": ((0.01, 0.01, 0.01), 0.1, 0.0)}),
    "damas": dict(file="000-028/70f8556e4b3840e7b975f0e000b54757", sha="b4dc0937360c28b409d36b8c303067e722b3c2d2ff247f1ecca72adc8675a32b",
                  front=(0, -1), length=3.23, paint=["material_3"], glass=["material_5"], red=["material_2", "material_12"],
                  signal=["material_9"], driver=(-0.32, 0.45, 1.28)),
    "sprinter": dict(file="000-107/ae025c380da7453a8912bec06d3557bb", sha="d3305b4552c4044a881d1aa99b18a7823fb5f45d6e04a32b6ea9d629ff2f7c29",
                     front=(1, 1), length=6.40, paint=["Meshpart10Mtl", "Meshpart9Mtl"], red=["Meshpart1Mtl", "Meshpart21Mtl"],
                     as_is={"Fl1Mtl": ((0.012, 0.012, 0.012), 0.45, 0.0), "Meshpart5Mtl": ((0.006, 0.006, 0.008), 0.04, 0.0),
                            "Seat1Mtl": ((0.03, 0.03, 0.03), 0.8, 0.0)}),
    "trailer": dict(file="000-009/f507a422e9344e76934c5fbf06eb81d7", sha="d5d3e69a40d042c6af549de7e4ce285183c120ed908e21c8ddbae20347c22f91",
                    front=(1, 1), length=13.6, red=["Red_glass_trailer.001"], signal=["turn_signal.001"], side=["orange_glass.001"],
                    back=["RedRefl", "YellowRefl", "red_reflector"]),
    "tractor": dict(file="000-014/f1bf3bdecafa401db606548a8be2b83e", sha="a7fec2a38f3a903cda94dec3434c86410ac1b8cae596d8e491f0a365468829a9",
                    front=(0, -1), length=5.95, drop=["Material_40"], paint=["TGX_Paint", "TGX_Paint.001"], glass=["Glass"],
                    as_is={"Plastic": ((0.02, 0.02, 0.02), 0.5, 0.0), "Plastic.001": ((0.02, 0.02, 0.02), 0.5, 0.0),
                           "Aluminum": ((0.55, 0.55, 0.56), 0.3, 1.0), "Aluminum.001": ((0.55, 0.55, 0.56), 0.3, 1.0),
                           "Black": ((0.012, 0.012, 0.012), 0.5, 0.0), "Metal": ((0.12, 0.12, 0.12), 0.45, 0.7),
                           "Interior_Base": ((0.06, 0.06, 0.06), 0.7, 0.0), "Interior_White": ((0.2, 0.2, 0.19), 0.7, 0.0),
                           "Seats": ((0.03, 0.03, 0.035), 0.8, 0.0), "Tire": ((0.015, 0.015, 0.015), 0.8, 0.0),
                           "Mirror": ((0.6, 0.6, 0.6), 0.05, 1.0), "Mirror.001": ((0.6, 0.6, 0.6), 0.05, 1.0)}),
}
GLOW = 90.0                     # of a tail light, times how hard it shines (build_scene.py)
ROAD_DIRT = (0.045, 0.040, 0.034)


def fetch(name, folder):
    file = os.path.join(folder, name + ".glb")
    if not os.path.exists(file):
        print("fetching", name)
        with urllib.request.urlopen(BASE + CARS[name]["file"] + ".glb", timeout=120) as r, open(file + ".part", "wb") as fh:
            fh.write(r.read())
        os.replace(file + ".part", file)
    with open(file, "rb") as fh:
        got = hashlib.sha256(fh.read()).hexdigest()
    if got != CARS[name]["sha"]:
        raise SystemExit(f"{file} is not the file this was made for; delete it and try again")
    return file


# ---- materials ----------------------------------------------------------------------------------

class Tree:
    def __init__(self, mat):
        self.mat = mat
        mat.use_nodes = True
        self.nt = mat.node_tree
        self.p = next((x for x in self.nt.nodes if x.type == "BSDF_PRINCIPLED"), None)

    def fresh(self):
        self.nt.nodes.clear()
        self.out = self.new("ShaderNodeOutputMaterial")
        self.p = self.new("ShaderNodeBsdfPrincipled")
        self.link(self.p.outputs[0], self.out.inputs[0])
        return self

    def new(self, kind, **kw):
        n = self.nt.nodes.new(kind)
        for k, v in kw.items():
            setattr(n, k, v)
        return n

    def link(self, a, b):
        self.nt.links.new(a, b)

    def put(self, v, sock):
        if hasattr(v, "is_linked"):
            self.link(v, sock)
        elif hasattr(sock.default_value, "__len__") and not hasattr(v, "__len__"):
            sock.default_value = [v] * len(sock.default_value)
        elif hasattr(v, "__len__") and len(sock.default_value) == 4:
            sock.default_value = (*v[:3], 1.0)
        else:
            sock.default_value = v

    def math(self, op, a, b=None, clamp=False):
        n = self.new("ShaderNodeMath", operation=op, use_clamp=clamp)
        self.put(a, n.inputs[0])
        if b is not None:
            self.put(b, n.inputs[1])
        return n.outputs[0]

    def times(self, a, b):
        n = self.new("ShaderNodeVectorMath", operation="MULTIPLY")
        self.put(a, n.inputs[0])
        self.put(b, n.inputs[1])
        return n.outputs[0]

    def plus(self, a, b):
        n = self.new("ShaderNodeVectorMath", operation="ADD")
        self.put(a, n.inputs[0])
        self.put(b, n.inputs[1])
        return n.outputs[0]

    def mix(self, f, a, b):
        n = self.new("ShaderNodeMix", data_type="RGBA")
        for v, s in ((f, n.inputs[0]), (a, n.inputs[6]), (b, n.inputs[7])):
            self.put(v, s)
        return n.outputs[2]

    def xyz(self, v):
        n = self.new("ShaderNodeSeparateXYZ")
        self.link(v, n.inputs[0])
        return n.outputs

    def rgb(self, v):
        n = self.new("ShaderNodeSeparateColor")
        self.put(v, n.inputs[0])
        return n.outputs

    def here(self):
        """The place on the car, in metres: x right, y forward from its middle, z up from the road."""
        return self.new("ShaderNodeTexCoord").outputs["Object"]

    def ambient(self):
        """The tunnel's own glow: build_scene sets it (the tunnel's surfaces do not light the cars)."""
        n = self.nt.nodes.get("ambient") or self.new("ShaderNodeValue", name="ambient")
        return n.outputs[0]

    def base(self):
        sock = self.p.inputs["Base Color"]
        return sock.links[0].from_socket if sock.is_linked else tuple(sock.default_value[:3])

    def glow(self, color):
        self.put(color, self.p.inputs["Emission Color"])
        self.p.inputs["Emission Strength"].default_value = 1.0
        self.mat.cycles.emission_sampling = "NONE"


def dirty(t, color, rough):
    """Road dirt: thicker towards the bottom and round the back."""
    at = t.here()
    z, y = t.xyz(at)[2], t.xyz(at)[1]
    n = t.new("ShaderNodeTexNoise")
    t.link(at, n.inputs["Vector"])
    n.inputs["Scale"].default_value = 2.3
    n.inputs["Detail"].default_value = 5.0
    low = t.math("SUBTRACT", 1.0, t.math("DIVIDE", z, 0.95), clamp=True)
    back = t.math("MULTIPLY", t.math("SUBTRACT", -1.2, y, clamp=True), 0.35)
    amount = t.math("MULTIPLY", t.math("ADD", low, back), t.math("MULTIPLY", n.outputs["Fac"], 1.1), clamp=True)
    amount = t.math("MULTIPLY", amount, 0.75)
    t.put(t.mix(amount, color, ROAD_DIRT), t.p.inputs["Base Color"])
    t.put(t.math("ADD", rough, t.math("MULTIPLY", amount, 0.5)), t.p.inputs["Roughness"])
    return amount


def paint_material():
    t = Tree(bpy.data.materials.new("car paint")).fresh()
    info = t.new("ShaderNodeObjectInfo")
    amount = dirty(t, info.outputs["Color"], 0.32)
    t.p.inputs["Metallic"].default_value = 0.35
    t.put(t.math("SUBTRACT", 1.0, t.math("MULTIPLY", amount, 1.2), clamp=True), t.p.inputs["Coat Weight"])
    t.p.inputs["Coat Roughness"].default_value = 0.05
    t.glow(t.times(t.base(), t.ambient()))
    return t.mat


def glass_material():
    t = Tree(bpy.data.materials.new("car window")).fresh()
    t.nt.nodes.remove(t.p)
    through = t.new("ShaderNodeBsdfTransparent")
    through.inputs[0].default_value = (0.26, 0.28, 0.28, 1.0)
    shine = t.new("ShaderNodeBsdfGlossy")
    shine.inputs["Roughness"].default_value = 0.03
    f = t.new("ShaderNodeFresnel")
    f.inputs["IOR"].default_value = 1.52
    m = t.new("ShaderNodeMixShader")
    t.link(t.math("MULTIPLY", f.outputs[0], 1.6, clamp=True), m.inputs[0])
    t.link(through.outputs[0], m.inputs[1])
    t.link(shine.outputs[0], m.inputs[2])
    t.link(m.outputs[0], t.out.inputs[0])
    return t.mat


def bulbs(t, spot, red=1.0):
    """What a tail light gives off: the object colour's alpha is how bright. `spot` is
    (x, z) of the bulb, the same on both sides; the lens round it glows less, in fine ribs."""
    at = t.xyz(t.here())
    dx = t.math("SUBTRACT", t.math("ABSOLUTE", at[0]), spot[0])
    dz = t.math("SUBTRACT", at[2], spot[1])
    d2 = t.math("ADD", t.math("MULTIPLY", dx, dx), t.math("MULTIPLY", t.math("MULTIPLY", dz, dz), 2.0))
    core = t.math("EXPONENT", t.math("MULTIPLY", d2, -260.0))
    rib = t.math("ABSOLUTE", t.math("SINE", t.math("MULTIPLY", at[0], 420.0)))
    near = t.math("MULTIPLY", t.math("EXPONENT", t.math("MULTIPLY", d2, -22.0)), 0.30)
    shape = t.math("MULTIPLY", t.math("ADD", near, core), t.math("ADD", 0.55, t.math("MULTIPLY", rib, 0.45)))
    info = t.new("ShaderNodeObjectInfo")
    rear = t.math("LESS_THAN", at[1], -1.2)
    return t.math("MULTIPLY", t.math("MULTIPLY", t.math("MULTIPLY", shape, info.outputs["Alpha"]), rear), t.math("MULTIPLY", red, GLOW))


def blink(t):
    """1 where the indicator of this side is on: the object's pass index is 1 for left, 2 for right."""
    info = t.new("ShaderNodeObjectInfo")
    x = t.xyz(t.here())[0]
    side = t.math("ADD", 1.0, t.math("GREATER_THAN", x, 0.0))
    return t.math("COMPARE", info.outputs["Object Index"], side)


def red_material(name, spot, signal_from=None):
    """A plain red lens. With signal_from (metres from the middle) its outer end is the indicator too."""
    t = Tree(bpy.data.materials.new(name + " tail light")).fresh()
    t.put((0.30, 0.006, 0.004), t.p.inputs["Base Color"])
    t.p.inputs["Roughness"].default_value = 0.12
    glow = t.times((1.0, 0.012, 0.005), bulbs(t, spot))
    if signal_from is not None:
        x = t.math("ABSOLUTE", t.xyz(t.here())[0])
        on = t.math("MULTIPLY", blink(t), t.math("GREATER_THAN", x, signal_from))
        glow = t.plus(glow, t.times((1.0, 0.30, 0.02), t.math("MULTIPLY", on, 60.0)))
    t.glow(glow)
    return t.mat


def signal_material():
    t = Tree(bpy.data.materials.new("indicator")).fresh()
    t.put((0.45, 0.13, 0.01), t.p.inputs["Base Color"])
    t.p.inputs["Roughness"].default_value = 0.15
    t.glow(t.times((1.0, 0.32, 0.02), t.math("ADD", t.math("MULTIPLY", blink(t), 80.0), t.ambient())))
    return t.mat


def own_material(mat, name, spec, spot):
    """Keeps a material of the model, with the tunnel's glow on it, and lamps and paint if it has them."""
    t = Tree(mat)
    if not t.p:
        return
    if mat.name in spec.get("as_is", {}):
        color, rough, metal = spec["as_is"][mat.name]
        for what, v in (("Base Color", color), ("Roughness", rough), ("Metallic", metal)):
            for l in list(t.p.inputs[what].links):
                t.nt.links.remove(l)
            t.put(v, t.p.inputs[what])
    for l in list(t.p.inputs["Emission Color"].links) + list(t.p.inputs["Emission Strength"].links):
        t.nt.links.remove(l)
    raw = color = t.base()
    if name == "trailer":                                   # (its white sides would outshine the whole night)
        color = t.times(raw, (0.40, 0.42, 0.46))
        t.put(color, t.p.inputs["Base Color"])
    if t.p.inputs["IOR"].default_value > 3.0 and mat.name in spec.get("blue", ()):
        t.p.inputs["IOR"].default_value = 1.5       # how some files say "mirror"
    tint = t.p.inputs["Specular Tint"]
    for l in list(tint.links):
        t.nt.links.remove(l)
    tint.default_value = (1.0, 1.0, 1.0, 1.0)
    if mat.name in spec.get("blue", ()):
        r, g, b = t.rgb(raw)[:3]
        is_paint = t.math("MULTIPLY", t.math("SUBTRACT", b, t.math("MAXIMUM", r, g)), 4.0, clamp=True)
        mine = t.times(t.new("ShaderNodeObjectInfo").outputs["Color"], t.math("ADD", 0.55, t.math("MULTIPLY", b, 0.6)))
        color = t.mix(is_paint, raw, mine)
        t.put(color, t.p.inputs["Base Color"])
        # The same lacquer as the other cars'.
        own = t.p.inputs["Roughness"]
        own = own.links[0].from_socket if own.is_linked else own.default_value
        t.put(t.math("ADD", t.math("MULTIPLY", is_paint, 0.32), t.math("MULTIPLY", t.math("SUBTRACT", 1.0, is_paint), t.math("MAXIMUM", own, 0.12))), t.p.inputs["Roughness"])
        t.put(t.math("MULTIPLY", is_paint, 0.35), t.p.inputs["Metallic"])
        t.put(t.math("MULTIPLY", is_paint, 0.8), t.p.inputs["Coat Weight"])
        t.p.inputs["Coat Roughness"].default_value = 0.05
    glow = t.times(color, t.ambient())
    if mat.name in spec.get("lit", ()):
        r, g, b = t.rgb(raw)[:3]
        # How red it is, however dark.
        most = t.math("MAXIMUM", g, b)
        red = t.math("DIVIDE", t.math("SUBTRACT", r, t.math("MULTIPLY", most, 1.8)), t.math("ADD", r, 0.03), clamp=True)
        glow = t.plus(glow, t.times((1.0, 0.014, 0.006), bulbs(t, spot, red)))
        x = t.math("ABSOLUTE", t.xyz(t.here())[0])
        y = t.xyz(t.here())[1]
        on = t.math("MULTIPLY", t.math("MULTIPLY", blink(t), red), t.math("MULTIPLY", t.math("LESS_THAN", y, 0.0), t.math("GREATER_THAN", x, spot[0] + 0.04)))
        glow = t.plus(glow, t.times((1.0, 0.30, 0.02), t.math("MULTIPLY", on, 60.0)))
    if mat.name in spec.get("side", ()):
        glow = t.plus(glow, t.times(color, 5.0))
    if mat.name in spec.get("back", ()):
        glow = t.plus(glow, t.times(color, 1.1))
    t.glow(glow)
    for im in {n.image for n in t.nt.nodes if n.type == "TEX_IMAGE" and n.image}:
        most = 2048 if name in ("fit", "trailer") else 1024
        if max(im.size) > most:
            k = most / max(im.size)
            im.scale(max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k)))


# ---- the cars -----------------------------------------------------------------------------------

def pieces(me):
    """Which connected piece every vertex belongs to."""
    e = np.empty(len(me.edges) * 2, np.int64)
    me.edges.foreach_get("vertices", e)
    a, b = e[0::2], e[1::2]
    label = np.arange(len(me.vertices))
    while True:
        low = np.minimum(label[a], label[b])
        new = label.copy()
        np.minimum.at(new, label[a], low)
        np.minimum.at(new, label[b], low)
        new = new[new]
        new = new[new]
        if (new == label).all():
            return np.unique(label, return_inverse=True)[1]
        label = new


def find_wheels(co, label, tyre=None):
    """Round things that stand on the road: [(x from, x to, y, radius, height of the axle)], and each piece's
    wheel or -1."""
    n = label.max() + 1
    lo, hi = np.full((n, 3), np.inf), np.full((n, 3), -np.inf)
    np.minimum.at(lo, label, co)
    np.maximum.at(hi, label, co)
    d = hi - lo
    ok = (lo[:, 2] < 0.05) & (d[:, 2] > 0.48) & (d[:, 2] < 1.15) & (abs(d[:, 1] - d[:, 2]) < 0.05 * d[:, 2]) & (d[:, 0] < 0.75)
    wheels = []
    for i in np.argsort(-d[:, 2] * ok):
        if not ok[i]:
            break
        y, r, x = (lo[i, 1] + hi[i, 1]) / 2, d[i, 2] / 2, (lo[i, 0] + hi[i, 0]) / 2
        for w in wheels:
            if abs(w[2] - y) < 0.15 and (w[0] + w[1]) * x > 0:
                w[0], w[1] = min(w[0], lo[i, 0]), max(w[1], hi[i, 0])
                break
        else:
            wheels.append([lo[i, 0], hi[i, 0], y, r, (lo[i, 2] + hi[i, 2]) / 2])
    of = np.full(n, -1)
    if tyre is not None:                # the tyres are known: one at each corner
        for sx in (-1, 1):
            for sy in (-1, 1):
                v = co[tyre & (co[:, 0] * sx > 0) & (co[:, 1] * sy > 0)]
                wheels.append([v[:, 0].min(), v[:, 0].max(), (v[:, 1].min() + v[:, 1].max()) / 2,
                               (v[:, 2].max() - v[:, 2].min()) / 2, (v[:, 2].max() + v[:, 2].min()) / 2])
    for k, (x0, x1, y, r, z) in enumerate(wheels):
        # The round piece may be only the tyre's side: its tread is further out, where it meets the road.
        # (Without it, the wheel turned around a point below its axle, and wobbled.)
        wheels[k][3] = r = max(r, z) if z < r * 1.2 else r
        far = np.zeros(n)
        np.maximum.at(far, label, np.hypot(co[:, 1] - y, co[:, 2] - z))
        out = 0.06
        of[(far < r * 1.02) & (lo[:, 0] > min(x0, x1) - out) & (hi[:, 0] < max(x0, x1) + out)] = k
    return wheels, of


def split_off(ob, faces):
    """Moves these faces (a mask) into an object of their own."""
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    me = ob.data
    me.vertices.foreach_set("select", np.zeros(len(me.vertices), bool))
    me.edges.foreach_set("select", np.zeros(len(me.edges), bool))
    me.polygons.foreach_set("select", faces)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.separate(type="SELECTED")
    bpy.ops.object.mode_set(mode="OBJECT")
    return next(o for o in bpy.context.selected_objects if o is not ob)


def driver_mesh():
    """Somebody at the wheel: a head, a neck and shoulders, as much as the rear window shows."""
    bm = bmesh.new()
    for at, size in (((0, 0, 0), (0.078, 0.098, 0.118)), ((0, -0.02, 0.025), (0.084, 0.100, 0.105)), ((0, -0.01, -0.14), (0.055, 0.06, 0.09)),
                     ((0, -0.03, -0.30), (0.225, 0.115, 0.13)), ((0, -0.03, -0.46), (0.19, 0.12, 0.24))):
        bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=12, radius=1.0, matrix=Matrix.Translation(at) @ Matrix.Diagonal((*size, 1.0)))
    me = bpy.data.meshes.new("driver")
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    t = Tree(bpy.data.materials.new("driver")).fresh()
    t.put((0.022, 0.019, 0.018), t.p.inputs["Base Color"])
    t.p.inputs["Roughness"].default_value = 0.8
    t.glow(t.times(t.base(), t.ambient()))
    me.materials.append(t.mat)
    return me


def prepare(name, file, paint, glass):
    spec = CARS[name]
    before = set(bpy.data.objects)
    had = set(bpy.data.materials)
    bpy.ops.import_scene.gltf(filepath=file)
    bpy.context.view_layer.update()
    added = [o for o in bpy.data.objects if o not in before]
    parts = [o for o in added if o.type == "MESH" and o.data.polygons]
    # Names as in the file, whatever else is loaded.
    stem = {}
    for m in bpy.data.materials:
        if m not in had:
            real = next((k for k in wanted(spec) if m.name == k or (m.name.startswith(k + ".") and m.name[len(k) + 1:].isdigit()
                                                                    and m.name not in wanted(spec))), m.name)
            stem[m] = real
    axis, sign = spec["front"]
    turn = Matrix.Rotation({(1, 1): 0.0, (1, -1): math.pi, (0, 1): math.pi / 2, (0, -1): -math.pi / 2}[(axis, sign)], 4, "Z")
    for o in parts:
        if o.data.users > 1:
            o.data = o.data.copy()
        m = turn @ o.matrix_world
        o.parent = None
        o.matrix_world = Matrix.Identity(4)
        o.data.transform(m)
        if m.determinant() < 0:
            o.data.flip_normals()
    rest = [o.name for o in added if o not in parts]
    bpy.ops.object.select_all(action="DESELECT")
    for o in parts:
        o.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    if len(parts) > 1:
        bpy.ops.object.join()
    ob = bpy.context.view_layer.objects.active
    for n in rest:
        bpy.data.objects.remove(bpy.data.objects[n], do_unlink=True)
    me = ob.data

    def slots(kind):
        return [i for i, m in enumerate(me.materials) if m and stem.get(m, m.name) in spec.get(kind, ())]

    def mask(kind):
        mi = np.empty(len(me.polygons), np.int32)
        me.polygons.foreach_get("material_index", mi)
        return np.isin(mi, slots(kind))

    gone = mask("drop")
    if gone.any():
        bpy.data.objects.remove(split_off(ob, gone), do_unlink=True)
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    lo, hi = co.min(0), co.max(0)
    k = spec["length"] / (hi[1] - lo[1])
    me.transform(Matrix.Scale(k, 4) @ Matrix.Translation((-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2])))
    me.vertices.foreach_get("co", co.reshape(-1))
    flat = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", flat)
    co = flat.reshape(-1, 3)
    size = co.max(0) - co.min(0)

    # Where the tail lights are: the middle of the red there.
    c = np.empty(len(me.polygons) * 3)
    me.polygons.foreach_get("center", c)
    c = c.reshape(-1, 3)
    at_back = (mask("red") | mask("lit")) & (c[:, 1] < -size[1] * 0.40) & (abs(c[:, 0]) > size[0] * 0.22) & (c[:, 2] > 0.45)
    if name == "fit":                                       # (one material for all of it)
        at_back &= (abs(c[:, 0]) > 0.60) & (c[:, 2] > 0.80) & (c[:, 2] < 1.15)
    spot = (float(np.median(abs(c[at_back, 0]))), float(np.median(c[at_back, 2]))) if at_back.any() else (0.6, 0.8)

    is_tyre = mask("tyre")
    red = red_material(name, spot, None if spec.get("signal") else spot[0] + 0.06)
    signal = signal_material()
    for i, m in enumerate(me.materials):
        n = stem.get(m, m.name)
        for kind, mine in (("paint", paint), ("glass", glass), ("red", red), ("signal", signal)):
            if n in spec.get(kind, ()):
                me.materials[i] = mine
                break
        else:
            m.name = n
            if m.name != n:                                 # taken: the specs go by name
                spec = {**spec, **{k: [m.name if x == n else x for x in v] for k, v in spec.items() if isinstance(v, list)},
                        "as_is": {(m.name if x == n else x): v for x, v in spec.get("as_is", {}).items()}}
            own_material(m, name, spec, spot)
            m.name = name + ": " + n

    label = pieces(me)
    v0 = np.empty(len(me.loops), np.int64)
    me.loops.foreach_get("vertex_index", v0)
    tyre = None
    if spec.get("tyre"):
        tyre = np.zeros(len(co), bool)
        n = np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("loop_total", n)
        tyre[v0[np.repeat(is_tyre, n)]] = True
    wheels, of = find_wheels(co, label, tyre)
    start = np.empty(len(me.polygons), np.int64)
    me.polygons.foreach_get("loop_start", start)
    # Wheels come off one at a time, which renumbers what is left: keep the plan as a face layer.
    plan = me.attributes.new("wheel", "INT", "FACE")
    plan.data.foreach_set("value", of[label[v0[start]]].astype(np.int32))
    ob.name = name + ":body"
    out = [ob]
    for w, (x0, x1, y, r, z) in enumerate(wheels):
        val = np.empty(len(ob.data.polygons), np.int32)
        ob.data.attributes["wheel"].data.foreach_get("value", val)
        wob = split_off(ob, val == w)
        mid = Vector(((x0 + x1) / 2, y, z))
        wob.data.transform(Matrix.Translation(-mid))
        wob.location = mid
        wob.name = f"{name}:wheel{w}"
        wob["radius"] = r
        out.append(wob)
    for o in out:
        a = o.data.attributes.get("wheel")
        if a:
            o.data.attributes.remove(a)
        o.data.name = o.name
    ob["size"] = [float(v) for v in size]
    ob["spot"] = spot
    if spec.get("driver"):
        d = bpy.data.objects.new(name + ":driver", bpy.data.meshes.get("driver") or driver_mesh())
        d.location = spec["driver"]
        bpy.context.scene.collection.objects.link(d)
        out.append(d)
    print(f"{name}: {size.round(2)} m, {len(wheels)} wheels, radius {[round(w[3], 2) for w in wheels]}, tail lights at {tuple(round(v, 2) for v in spot)}, "
          f"{sum(len(o.data.polygons) for o in out)} faces")
    return out


def wanted(spec):
    out = set(spec.get("as_is", {}))
    for v in spec.values():
        if isinstance(v, list):
            out.update(v)
    return out


def garage(folder, ambient):
    """{car: [its objects, not in any scene]}: "car:body", "car:wheel0"..., "car:driver"."""
    os.makedirs(folder, exist_ok=True)
    with open(os.path.abspath(__file__), "rb") as fh:
        version = hashlib.sha256(fh.read()).hexdigest()[:12]
    kept = os.path.join(folder, f"garage-{version}.blend")
    if not os.path.exists(kept):
        files = {name: fetch(name, folder) for name in CARS}
        main = bpy.context.window.scene
        work = bpy.data.scenes.new("garage")
        bpy.context.window.scene = work
        paint, glass = paint_material(), glass_material()
        obs = [o for name, file in files.items() for o in prepare(name, file, paint, glass)]
        for im in bpy.data.images:
            if im.users and im.has_data and not im.packed_file and im.source == "FILE":
                im.pack()
        bpy.data.libraries.write(kept, set(obs), fake_user=True, compress=True)
        for o in obs:
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.context.window.scene = main
        bpy.data.scenes.remove(work)
        bpy.ops.outliner.orphans_purge(do_recursive=True)
        print("kept", kept, os.path.getsize(kept) // 1000000, "MB")
    with bpy.data.libraries.load(kept) as (src, dst):
        dst.objects = list(src.objects)
    out = {}
    for o in dst.objects:
        out.setdefault(o.name.split(":")[0], []).append(o)
        for m in o.data.materials:
            node = m and m.node_tree.nodes.get("ambient")
            if node:
                node.outputs[0].default_value = ambient
    return out
