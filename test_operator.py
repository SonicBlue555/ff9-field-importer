"""Headless check: register the FF9 add-on, scan fields, import one, unregister.

    blender.exe --background --python test_operator.py [-- DiscDir]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for _k in list(sys.modules):
    if _k.startswith("ff9_field_importer"):
        del sys.modules[_k]

import bpy
import ff9_field_importer as ff9
import testdata

_argv = testdata.after_dashdash()
FOLDER = testdata.disc_dir(_argv[0] if _argv else None)

bpy.ops.wm.read_factory_settings(use_empty=True)
ff9.register()
# No add-on preference change in a headless run: point the scan at the folder.
ff9._get_disc_dir = lambda context: FOLDER

items, discs = ff9._scan_fields(FOLDER)
assert len(discs) == 4, len(discs)
assert len(items) > 800, len(items)
labels = {i[0]: i[1] for i in items}
assert labels["0x20032"].startswith("0x20032 — 劇場艇プリマビスタ"), labels["0x20032"]
print("fields:", len(items), "sample:", labels["0x20032"])

NS = type("NS", (), {"search": "20032"})
found = ff9._field_items(NS, bpy.context)
assert any(i[0] == "0x20032" for i in found)
NS.search = "zzz-no-such-field"
assert ff9._field_items(NS, bpy.context)[0][0] == "none"
print("search filter OK")

result = bpy.ops.import_scene.ff9_field("EXEC_DEFAULT", field_name="0x20032")
print("operator result:", result)
assert result == {"FINISHED"}

scene = bpy.context.scene
names = sorted(o.name for o in scene.objects)
print("objects:", names)
cam0 = bpy.data.objects["FF9_20032_cam0"]
cam1 = bpy.data.objects["FF9_20032_cam1"]
card0 = bpy.data.objects["FF9_20032_cam0_bg"]
card1 = bpy.data.objects["FF9_20032_cam1_bg"]
walk = bpy.data.objects["FF9_20032_walkmesh"]
tex = next(n for n in card0.data.materials[0].node_tree.nodes if n.type == "TEX_IMAGE")
print("card0 image:", tex.image.name, tuple(tex.image.size), "| resolution:",
      scene.render.resolution_x, "x", scene.render.resolution_y)

assert card0.parent == cam0 and card1.parent == cam1
assert tuple(tex.image.size) == (480, 320), tuple(tex.image.size)
assert (scene.render.resolution_x, scene.render.resolution_y) == (480, 320)
assert len(walk.data.polygons) == 203, len(walk.data.polygons)
assert walk.display_type == "WIRE" and walk.get("ff9_walkmesh")
# Y-down field mapping: the room floor sits above the origin plane and the
# camera is above the floor looking down at it.
cam_z = cam0.matrix_world.translation.z
mesh_z = max(v.co.z for v in walk.data.vertices)
assert cam_z > mesh_z > 0, f"camera z {cam_z:.2f} should be above mesh z {mesh_z:.2f} > 0"
print("cam z %.2f above mesh max z %.2f" % (cam_z, mesh_z))
assert (cam0.data.sensor_fit, cam1.data.sensor_fit) == ("VERTICAL", "VERTICAL")
fld = ff9.ff9lib.load_field(discs[0].img, 0x20032)
assert abs(cam0.data.angle - ff9._camera_fov(fld["bg"]["cameras"][0], 320)) < 1e-6
# GTE anamorphic Y scale (224/240) modelled through the scene pixel aspect
assert abs(scene.render.pixel_aspect_y - 240.0 / 224.0) < 0.01, scene.render.pixel_aspect_y
assert len(scene.timeline_markers) == 2, len(scene.timeline_markers)

for cname, tag in (("FF9_20032 Cameras", "CAMERA"), ("FF9_20032 Walkmesh", "ff9_walkmesh"),
                   ("FF9_20032 Backgrounds", "ff9_bg_card")):
    col = bpy.data.collections.get(cname)
    assert col is not None, cname
    assert any((o.type == tag) if tag == "CAMERA" else o.get(tag) for o in col.objects), cname

# camera Background Images: attached per camera, the viewport-only display
# shown when the cards are hidden
for cam, img_name in ((cam0, "FF9_20032_cam0_bg"), (cam1, "FF9_20032_cam1_bg")):
    bgs = cam.data.background_images
    assert len(bgs) == 1, (cam.name, len(bgs))
    assert bgs[0].image is not None and bgs[0].image.name == img_name, (cam.name, bgs[0].image)
    assert bgs[0].source == "IMAGE" and abs(bgs[0].alpha - 1.0) < 1e-6
    assert bgs[0].frame_method == "STRETCH"
    assert cam.data.show_background_images
assert cam0.data.background_images[0].image == tex.image
print("camera background images OK")

cards = [o for o in scene.objects if o.get("ff9_bg_card")]
scene.ff9.show_cards = False
assert all(o.hide_viewport and o.hide_render for o in cards)
bpy.ops.ff9.toggle_bg("EXEC_DEFAULT")
assert scene.ff9.show_cards and not any(o.hide_viewport for o in cards)
bpy.ops.ff9.toggle_walkmesh("EXEC_DEFAULT")
assert walk.display_type == "TEXTURED"
bpy.ops.ff9.toggle_walkmesh("EXEC_DEFAULT")
assert walk.display_type == "WIRE"
print("markers, collections, toggles OK")

ff9.unregister()
print("OPERATOR TEST PASSED")
