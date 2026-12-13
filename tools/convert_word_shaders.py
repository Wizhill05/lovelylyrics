#!/usr/bin/env python3
"""Rewrites ilovelyrics' shaders/crt.frag and glow.frag (Vulkan GLSL for Qt) as GLSL ES 3.00 for
WebGL2, into web/js/themes/wordShaders.js. The maths is left alone; only the interface changes.

    python3 tools/convert_word_shaders.py <ilovelyrics checkout>
"""
import re
import sys
from pathlib import Path

HEAD = "#version 300 es\nprecision highp float;\nin vec2 uv;\nout vec4 fragColor;\n"


def convert(text, uniforms):
    s = text.replace("#version 440\n", "")
    s = s.replace("layout(location = 0) in vec2 qt_TexCoord0;\n", "")
    s = s.replace("layout(location = 0) out vec4 fragColor;\n", "")
    s = re.sub(r"layout\(std140, binding = 0\) uniform buf \{.*?\};\n",
               lambda m: "".join(f"uniform {u};\n" for u in uniforms), s, flags=re.S)
    s = re.sub(r"layout\(binding = \d\) uniform sampler2D (\w+);", r"uniform sampler2D \1;", s)
    s = s.replace(" * qt_Opacity", "")
    s = re.sub(r"// Rebuild crt\.frag\.qsb.*?\n// WordCinemaTheme\.qml to find what the mouse points at\.\n",
               "// aim() and warp() are repeated in word.js (toDesk) to find what the mouse points at.\n", s, flags=re.S)
    s = re.sub(r"// Rebuild glow\.frag\.qsb.*?\n", "", s)
    assert "layout" not in s and "qt_Matrix" not in s
    return HEAD + s


def main():
    shaders = Path(sys.argv[1]) / "package/contents/ui/shaders"
    crt = convert((shaders / "crt.frag").read_text(),
                  ["float bulge", "float time", "float power", "float blurred", "float margin",
                   "vec2 res", "vec2 grid", "vec4 shot"])
    # The full-screen pass runs top-down like Qt: y = 0 at the top of the window.
    crt = crt.replace("void main() {\n", "void main() {\n    vec2 qt_TexCoord0 = vec2(uv.x, 1.0 - uv.y);\n", 1)
    glow = convert((shaders / "glow.frag").read_text(), ["float margin", "vec2 stride"])
    # Texture space: the result stays the same way round as its source. The original's local
    # `uv` would shadow the input of the same name, so it is called `p` here.
    glow = glow.replace("    vec2 uv = (qt_TexCoord0 - 0.5) * margin + 0.5;",
                        "    vec2 qt_TexCoord0 = uv;\n    vec2 p = (qt_TexCoord0 - 0.5) * margin + 0.5;")
    glow = glow.replace("light(uv + stride", "light(p + stride")
    assert "vec2 p =" in glow and "light(p + stride" in glow
    js = lambda text: text.replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${")
    out = Path(__file__).resolve().parent.parent / "web/js/themes/wordShaders.js"
    out.write_text(
        "// The Word theme's shaders: ilovelyrics' shaders/crt.frag and shaders/glow.frag (GPL-3.0),\n"
        "// converted from Vulkan GLSL to GLSL ES 3.00 by tools/convert_word_shaders.py: the uniform block\n"
        "// became plain uniforms and qt_TexCoord0 a local. The maths is unchanged.\n\n"
        f"export const CRT_FS = `{js(crt)}`;\n\nexport const GLOW_FS = `{js(glow)}`;\n")


if __name__ == "__main__":
    main()
