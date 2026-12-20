"""Alignment check: Blender camera projection vs the FF9 GTE reference.

Reference (ff9-decomp fldbg_draw/fldbg_followPlayer + BgCamera):
  view = diag(L) * A * (p - eye)   (A = camera right/down/forward rows: GTE
                                    view space and the field world are Y-down)
  canvas_px = (width/2 + centerX - posX - canvas_min_x) + projDist * view.x / view.z
  canvas_py = (height/2 + centerY - posY - canvas_min_y) + projDist * view.y / view.z
(the GTE offset follows the scroll, so the principal point in overlay/canvas
coordinates is the camera centre offset by centerX/centerY, independent of scroll).

    blender.exe --background --python test_alignment.py [-- DiscDir]
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for _k in list(sys.modules):
    if _k.startswith("ff9_field_importer"):
        del sys.modules[_k]

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

import ff9_field_importer as ff9
import ff9_field_importer.ff9lib as lib
import testdata

_argv = testdata.after_dashdash()
FOLDER = testdata.disc_dir(_argv[0] if _argv else None)
FIELDS = ["0x20032", "0x20034", "0x20043", "0x20036", "0x210072"]


def sgn16(x):
    return x - 65536 if x >= 32768 else x


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ff9.register()
    ff9._get_disc_dir = lambda context: FOLDER
    items, discs = ff9._scan_fields(FOLDER)
    scene = bpy.context.scene
    scene.render.resolution_percentage = 100
    worst_all = 0.0
    checked = 0
    for ident in FIELDS:
        fid = int(ident, 16)
        di = next(i[2] for i in items if i[0] == ident)
        field = lib.load_field(discs[di].img, fid)
        bg, vram, wk = field["bg"], field["vram"], field["walkmesh"]
        if not bg or not wk:
            print("skip", ident)
            continue
        result = ff9.import_field(bpy.context, FOLDER, ident)
        assert result == {"FINISHED"}, result
        short = ident[2:]
        cam_objs = [bpy.data.objects[f"FF9_{short}_cam{i}"] for i in range(len(bg["cameras"]))]
        pos_x, pos_y = bg["hdr"][4], bg["hdr"][5]
        for ci, (cam, obj) in enumerate(zip(bg["cameras"], cam_objs)):
            mnx, mny, W, H, px = lib.composite_camera(bg, vram, ci)
            if W <= 0 or H <= 0:
                continue
            scene.render.resolution_x, scene.render.resolution_y = W, H
            scene.camera = obj
            pcx = cam["width"] / 2.0 + cam["center_x"] - pos_x - mnx
            pcy = cam["height"] / 2.0 + cam["center_y"] - pos_y - mny
            A, L, eye = lib.camera_frame(cam)
            P = cam["proj_dist"]
            scale = ff9.SCENE_SCALE / 4096.0
            worst = 0.0
            nfront = 0
            for tri in wk["triangles"]:
                for pt in tri["world"]:
                    d = [pt[i] - eye[i] for i in range(3)]
                    vx = L[0] * sum(A[0][i] * d[i] for i in range(3))
                    vy = L[1] * sum(A[1][i] * d[i] for i in range(3))
                    vz = L[2] * sum(A[2][i] * d[i] for i in range(3))
                    if vz <= 100:
                        continue
                    nfront += 1
                    rx = pcx + P * vx / vz
                    ry = pcy + P * vy / vz
                    # far off-canvas vertices amplify float32 rounding (~1e-4 relative)
                    if not (-64 <= rx <= W + 64 and -64 <= ry <= H + 64):
                        continue
                    bw = ff9._to_blender([c * scale for c in pt])
                    co = world_to_camera_view(scene, obj, Vector(bw))
                    bx, by = co.x * W, (1.0 - co.y) * H
                    worst = max(worst, abs(bx - rx), abs(by - ry))
            assert nfront > 0, f"{ident} cam{ci}: no vertices in front"
            print(f"  {ident} cam{ci}: canvas {W}x{H} (canvas min {mnx},{mny}) "
                  f"{nfront} verts in front, max error {worst:.4f} px")
            worst_all = max(worst_all, worst)
            checked += 1
    ff9.unregister()
    print(f"ALIGNMENT TEST: {checked} cameras, max error {worst_all:.4f} px")
    assert worst_all < 0.2, f"pixel error {worst_all:.3f}"
    print("ALIGNMENT TEST PASSED")


if __name__ == "__main__":
    main()
