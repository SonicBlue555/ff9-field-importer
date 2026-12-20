"""Headless render check: each camera's backdrop card must reproduce its
full-resolution composited background canvas in an F12 render (EEVEE, Standard
view transform).

    blender.exe --background --python test_render.py [-- DiscDir]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for _k in list(sys.modules):
    if _k.startswith("ff9_field_importer"):
        del sys.modules[_k]

import bpy
import numpy as np

import ff9_field_importer as ff9
import ff9_field_importer.ff9lib as lib
import testdata

_argv = testdata.after_dashdash()
FOLDER = testdata.disc_dir(_argv[0] if _argv else None)
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)))
FIELDS = ["0x20032", "0x210072", "0x20036"]


def render_field(ident, discs):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    result = ff9.import_field(bpy.context, FOLDER, ident)
    assert result == {"FINISHED"}, result
    scene = bpy.context.scene
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    for o in scene.objects:
        if o.get("ff9_walkmesh"):
            o.hide_render = True
    short = ident[2:]
    di = next(i[2] for i in ff9._scan_fields(FOLDER)[0] if i[0] == ident)
    field = lib.load_field(discs[di].img, int(ident, 16))
    bg, vram = field["bg"], field["vram"]
    cams = [o for o in scene.objects if o.name.startswith(f"FF9_{short}_cam") and o.type == "CAMERA"]
    cams.sort(key=lambda o: o.name)
    worst = 0.0
    for ci, obj in enumerate(cams):
        mnx, mny, cw, ch, cpx = lib.composite_camera(bg, vram, ci)
        if cw <= 0 or ch <= 0:
            continue
        # timeline markers bind cameras: frame ci+1 switches scene.camera to cam ci
        scene.frame_set(ci + 1)
        assert scene.camera == obj, (scene.camera, obj)
        scene.render.resolution_x, scene.render.resolution_y = cw, ch
        scene.render.resolution_percentage = 100
        out = os.path.join(OUT_DIR, f"render_ff9_{short}_cam{ci}.png")
        scene.render.filepath = out
        scene.render.image_settings.file_format = "PNG"
        rendered = False
        for engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "BLENDER_WORKBENCH"):
            try:
                scene.render.engine = engine
                bpy.ops.render.render(write_still=True)
                rendered = True
                break
            except Exception as e:
                print("engine", engine, "failed:", e)
        assert rendered, "no render engine worked"
        img = bpy.data.images.load(out)
        w, h = img.size
        assert (w, h) == (cw, ch), f"render {w}x{h} != canvas {cw}x{ch}"
        rp = np.array(img.pixels[:], dtype=np.float64).reshape(h, w, 4)[::-1]
        ref = np.frombuffer(cpx, dtype=np.uint8).reshape(ch, cw, 4).astype(np.float64) / 255.0
        mad = float(np.abs(rp[:, :, :3] - ref[:, :, :3]).mean() * 255.0)
        print(f"{ident} cam{ci}: render {w}x{h} vs canvas composite MAD = {mad:.2f} / 255")
        worst = max(worst, mad)
    return worst


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ff9.register()
    ff9._get_disc_dir = lambda context: FOLDER
    discs = lib.find_discs(FOLDER)
    mads = [render_field(f, discs) for f in FIELDS]
    assert max(mads) < 6.0, f"render differs from composite: {mads}"
    ff9.unregister()
    print("RENDER TEST PASSED: MADs", ["%.2f" % m for m in mads])


if __name__ == "__main__":
    main()
