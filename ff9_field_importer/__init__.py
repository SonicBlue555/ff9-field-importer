bl_info = {
    "name": "Final Fantasy IX Field Importer",
    "author": "SonicBlue",
    "version": (0, 1, 0),
    "blender": (4, 0, 0),
    "location": "File > Import > Final Fantasy IX Field",
    "description": "Import FF9 (PSX) field cameras, walkmesh and layered backgrounds from the discs",
    "doc_url": "",
    "category": "Import-Export",
}

import math
import os

import bpy
from bpy.props import StringProperty, EnumProperty, BoolProperty, PointerProperty
from mathutils import Matrix

from . import ff9lib


class FF9Preferences(bpy.types.AddonPreferences):
    bl_idname = __name__

    disc_dir: StringProperty(
        name="Disc folder",
        description="Folder holding the Final Fantasy IX PSX disc images (.bin/.cue, all 4 discs)",
        subtype="DIR_PATH",
        default="",
    )

    def draw(self, context):
        self.layout.prop(self, "disc_dir")


def _get_disc_dir(context):
    addon = context.preferences.addons.get(__name__)
    prefs = getattr(addon, "preferences", None) if addon is not None else None
    return getattr(prefs, "disc_dir", "") if prefs is not None else ""


# Field ids come from FF9.IMG dir 4 on each disc + the event script's debug
# name; the scan reads every field header once, so it is cached per folder.
_CACHE = {"dir": None, "items": None, "discs": None}


def _scan_fields(folder):
    """Return ([(identifier, label, disc_index)], discs) for every field."""
    if _CACHE["dir"] == folder and _CACHE["items"] is not None:
        return _CACHE["items"], _CACHE["discs"]
    items, discs = [], []
    try:
        discs = ff9lib.find_discs(folder)
        for di, fid, name in ff9lib.list_fields(discs):
            ident = "0x%x" % fid
            label = "%s — %s" % (ident, name) if name else ident
            items.append((ident, label, di))
    except Exception:
        pass
    if not items:
        items = [("none", "No fields found — set the disc folder in add-on preferences", 0)]
    _CACHE["dir"], _CACHE["items"], _CACHE["discs"] = folder, items, discs
    return items, discs


def _field_items(self, context):
    items, _ = _scan_fields(_get_disc_dir(context))
    q = self.search.lower()
    if q:
        items = [i for i in items if q in i[0] or q in i[1].lower()]
    if not items:
        return [("none", "No fields match — clear the search", "")]
    return [(i[0], i[1], "Disc %d" % (i[2] + 1)) for i in items]


class FF9_OT_import_field(bpy.types.Operator):
    """Import a Final Fantasy IX field (cameras, walkmesh, backgrounds)"""
    bl_idname = "import_scene.ff9_field"
    bl_label = "Import FF9 Field"
    bl_options = {"REGISTER", "UNDO"}

    search: StringProperty(
        name="Search",
        description="Filter the field list by id or name",
        default="",
    )

    field_name: EnumProperty(
        name="Field",
        description="Field to import",
        items=_field_items,
    )

    def invoke(self, context, event):
        if not _get_disc_dir(context):
            self.report({"ERROR"}, "Set the Disc folder in Preferences > Add-ons first")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "search")
        layout.prop(self, "field_name")

    def execute(self, context):
        if self.field_name == "none":
            self.report({"ERROR"}, "Pick a field")
            return {"CANCELLED"}
        return import_field(context, _get_disc_dir(context), self.field_name, self)


# ---------------------------------------------------------------------------
# Import logic
# ---------------------------------------------------------------------------

# GTE world units are fixed point 4096 = 1.0; treating one unit as 10 m gives
# typical FF9 rooms ~9 m across.
# shortcut: guessed scale (character size not verifiable from field data)
SCENE_SCALE = 10.0
CARD_DIST = 300.0


def _get_collection(name, parent):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
    if not any(c.name == name for c in parent.children):
        parent.children.link(col)
    return col


def _to_blender(v):
    """FF9 field coordinates are Y-down: (x right, y down = height, z forward).
    Blender is Z-up: (X, Y, Z) = (x, z, -y)."""
    return (v[0], v[2], -v[1])


def _camera_world_matrix(cam):
    """Blender matrix_world from the GTE view matrix: view = (rot/4096) p + t,
    rows = camera right / down / forward axes (GTE view space is Y-down).
    Blender camera: local X right, Y up, -Z forward."""
    A, L, eye_raw = ff9lib.camera_frame(cam)
    s = SCENE_SCALE / 4096.0
    ax = _to_blender(A[0])
    ay = _to_blender((-A[1][0], -A[1][1], -A[1][2]))  # Blender up = -down
    az = _to_blender(A[2])
    eye = _to_blender([c * s for c in eye_raw])
    return [
        [ax[0], ay[0], -az[0], eye[0]],
        [ax[1], ay[1], -az[1], eye[1]],
        [ax[2], ay[2], -az[2], eye[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _camera_fov(cam, frame_height):
    """Vertical FOV over a canvas `frame_height` px tall. The GTE focal length
    is projDist * L1 pixels (L1 = vertical row norm, 224/240); horizontal focal
    is projDist * L0, handled through the scene pixel aspect (see import_field)."""
    _, L, _ = ff9lib.camera_frame(cam)
    return 2.0 * math.atan((frame_height / 2.0) / (cam["proj_dist"] * L[1]))


def _camera_shift(bg, cam, ci, mnx, mny, w, h, pixel_aspect_y=1.0):
    """Blender lens shift (shift_x, shift_y) + canvas offset (dx, dy px).
    The GTE view axis hits the canvas at (width/2 + centerX - posX - mnx,
    height/2 + centerY - posY - mny) in canvas pixels (ff9-decomp
    fldbg_followPlayer/fldbg_updateScroll: the scroll-relative GTE offset
    cancels the scroll, so this is independent of the scroll position)."""
    pos_x, pos_y = bg["hdr"][4], bg["hdr"][5]
    pcx = cam["width"] / 2.0 + cam["center_x"] - pos_x - mnx
    pcy = cam["height"] / 2.0 + cam["center_y"] - pos_y - mny
    dx, dy = pcx - w / 2.0, pcy - h / 2.0
    # Blender: axis lands at frame pixel W/2 - shift_x*H*aspect_y (x), H/2 + shift_y*H (y)
    return -dx / (h * pixel_aspect_y), dy / h, dx, dy


def _import_cameras(name, cams, collection, heights, shifts):
    objs = []
    for i, cam in enumerate(cams):
        data = bpy.data.cameras.new(f"{name}_cam{i}")
        data.sensor_fit = "VERTICAL"
        h = heights[i] or 224
        data.angle = _camera_fov(cam, h)
        data.shift_x, data.shift_y = shifts[i]
        data.clip_start = 0.01
        data.clip_end = 1000.0
        obj = bpy.data.objects.new(f"{name}_cam{i}", data)
        obj.matrix_world = Matrix(_camera_world_matrix(cam))
        collection.objects.link(obj)
        objs.append(obj)
    return objs


def _background_image(name, w, h, pixels):
    img = bpy.data.images.new(name, width=w, height=h, alpha=True)
    flipped = bytearray()
    for y in range(h - 1, -1, -1):
        flipped += pixels[y * w * 4:(y + 1) * w * 4]
    img.pixels = [c / 255.0 for c in flipped]
    try:
        img.pack()
    except Exception:
        pass
    return img


def _add_card(cam_obj, img, bw, bh, collection, pixel_aspect_x=1.0, shift_px=(0.0, 0.0)):
    dist = CARD_DIST
    # the card fills the camera frustum, whose aspect is (bw * px_ax) / (bh * px_ay)
    h = 2.0 * dist * math.tan(cam_obj.data.angle_y * 0.5)
    w = h * bw * pixel_aspect_x / bh
    dx, dy = shift_px  # principal point offset from the canvas centre (pixels)
    # the canvas pixel at the camera axis is (W/2 + dx, H/2 + dy); move the
    # card so that pixel sits on the axis (frame), keeping the rest 1:1
    off_x, off_y = -dx * w / bw, dy * h / bh
    name = f"{cam_obj.name}_bg"
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-w * 0.5, -h * 0.5, 0.0), (w * 0.5, -h * 0.5, 0.0),
                      (w * 0.5, h * 0.5, 0.0), (-w * 0.5, h * 0.5, 0.0)],
                     [], [(0, 1, 2, 3)])
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for loop_i, uv in zip(mesh.polygons[0].loop_indices,
                          ((0, 0), (1, 0), (1, 1), (0, 1))):
        uv_layer.data[loop_i].uv = uv
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.interpolation = "Closest"  # native-resolution pixel art: nearest neighbour
    emit = mat.node_tree.nodes.new("ShaderNodeEmission")
    out = mat.node_tree.nodes.get("Material Output")
    if out is None:
        out = mat.node_tree.nodes.new("ShaderNodeOutputMaterial")
    mat.node_tree.links.new(tex.outputs["Color"], emit.inputs["Color"])
    mat.node_tree.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    obj.parent = cam_obj
    obj.location = (off_x, off_y, -dist)
    obj["ff9_bg_card"] = True
    collection.objects.link(obj)
    return obj


def _set_camera_backgrounds(cam_objs, cam_imgs):
    """Attach each camera's composite as its Blender Background Image — the
    viewport-only alternative display the N-panel toggle switches to."""
    for obj, entry in zip(cam_objs, cam_imgs):
        if entry is None:
            continue
        bg = obj.data.background_images.new()
        bg.source = "IMAGE"
        bg.image = entry[0]
        bg.alpha = 1.0               # default 0.5 washes the image out
        bg.frame_method = "STRETCH"  # fill the frame exactly like the card
        obj.data.show_background_images = True  # master viewport gate (default off)


def _mesh_from_walkmesh(name, tris, collection):
    index = {}
    verts = []
    faces = []
    scale = SCENE_SCALE / 4096.0
    for tri in tris:
        face = []
        for p in tri["world"]:
            key = tuple(p)
            vi = index.get(key)
            if vi is None:
                vi = len(verts)
                index[key] = vi
                verts.append(tuple(c * scale for c in _to_blender(p)))
            face.append(vi)
        if len(set(face)) == 3:
            faces.append(tuple(face))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.validate()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def _add_camera_markers(scene, name, cam_objs):
    if len(cam_objs) < 2:
        return
    for i, obj in enumerate(cam_objs):
        marker = scene.timeline_markers.new(f"{name}_cam{i}", frame=i + 1)
        marker.camera = obj
    scene.frame_start = 1
    scene.frame_end = len(cam_objs)
    scene.frame_set(1)


def import_field(context, folder, ident, operator=None):
    items, discs = _scan_fields(folder)
    if not discs:
        _report(operator, "ERROR", f"No FF9 discs found in {folder}")
        return {"CANCELLED"}
    entry = next((i for i in items if i[0] == ident), None)
    if entry is None:
        _report(operator, "ERROR", f"Field '{ident}' not found")
        return {"CANCELLED"}
    fid = int(ident, 16)
    di = entry[2]
    try:
        field = ff9lib.load_field(discs[di].img, fid)
    except Exception as e:
        _report(operator, "ERROR", f"Cannot read field '{ident}': {e}")
        return {"CANCELLED"}

    scene = context.scene
    collection = context.collection or scene.collection
    short = ident[2:]
    cams_col = _get_collection(f"FF9_{short} Cameras", collection)
    walk_col = _get_collection(f"FF9_{short} Walkmesh", collection)
    bg_col = _get_collection(f"FF9_{short} Backgrounds", collection)

    bg = field["bg"]
    cams = bg["cameras"] if bg else []
    # Background: one image per camera (FF9 backgrounds are per-camera layer scenes)
    pixel_aspect_x = 1.0
    if cams:
        _, L, _ = ff9lib.camera_frame(cams[0])
        pixel_aspect_x = L[1] / L[0]
    pixel_aspect_y = 1.0 / pixel_aspect_x
    cam_imgs = []
    heights = []
    shifts = []
    for i, cam in enumerate(cams):
        mnx, mny, w, h, px = ff9lib.composite_camera(bg, field["vram"], i) if bg else (0, 0, 0, 0, b"")
        if w > 0 and h > 0:
            img = _background_image(f"FF9_{short}_cam{i}_bg", w, h, px)
            cam_imgs.append((img, w, h))
            heights.append(h)
            shifts.append(_camera_shift(bg, cam, i, mnx, mny, w, h, pixel_aspect_y))
        else:
            cam_imgs.append(None)
            heights.append(0)
            shifts.append((0.0, 0.0, 0.0, 0.0))
    for img, w, h in (c for c in cam_imgs if c is not None):
        scene.render.resolution_x, scene.render.resolution_y = w, h
        break
    # GTE cameras are anamorphic: the vertical axis row is ~224/240 shorter
    # than the horizontal one. Blender models that with the scene pixel aspect
    # (pixel_aspect_x cannot go below 1, so put the ratio on y).
    scene.render.pixel_aspect_x = 1.0
    scene.render.pixel_aspect_y = pixel_aspect_y

    cam_objs = _import_cameras(f"FF9_{short}", cams, cams_col, heights,
                               [(s[0], s[1]) for s in shifts])
    if cam_objs:
        scene.camera = cam_objs[0]
        _add_camera_markers(scene, f"FF9_{short}", cam_objs)
    for obj, entry_img, sh in zip(cam_objs, cam_imgs, shifts):
        if entry_img is not None:
            img, w, h = entry_img
            _add_card(obj, img, w, h, bg_col, pixel_aspect_x, (sh[2], sh[3]))
    _set_camera_backgrounds(cam_objs, cam_imgs)

    walk_obj = None
    if field["walkmesh"] and field["walkmesh"]["triangles"]:
        walk_obj = _mesh_from_walkmesh(f"FF9_{short}_walkmesh", field["walkmesh"]["triangles"], walk_col)
        walk_obj["ff9_walkmesh"] = True
        walk_obj.display_type = "TEXTURED" if scene.ff9.walkmesh_textured else "WIRE"

    _report(operator, "INFO", f"Imported field {ident} '{field['name']}': {len(cam_objs)} camera(s), "
            f"walkmesh {'yes' if walk_obj else 'no'}, background {sum(1 for c in cam_imgs if c)} image(s)")
    return {"FINISHED"}


def _report(operator, level, msg):
    if operator is not None:
        operator.report({level}, msg)
    else:
        print(f"FF9 importer [{level}]: {msg}")


# ---------------------------------------------------------------------------
# N-panel toggles (cards vs camera images, walkmesh wire/textured)
# ---------------------------------------------------------------------------

def _update_card_visibility(self, context):
    scene = context.scene
    if scene is None:
        return
    for obj in scene.objects:
        if obj.get("ff9_bg_card"):
            obj.hide_viewport = not self.show_cards
            obj.hide_render = not self.show_cards


def _update_walkmesh_display(self, context):
    for obj in context.scene.objects:
        if obj.get("ff9_walkmesh"):
            obj.display_type = "TEXTURED" if self.walkmesh_textured else "WIRE"


class FF9SceneSettings(bpy.types.PropertyGroup):
    show_cards: BoolProperty(name="Background cards", default=True,
                             description="Show the background on backdrop cards",
                             update=_update_card_visibility)
    walkmesh_textured: BoolProperty(name="Walkmesh textured", default=False,
                                    description="Show the walkmesh textured instead of wire",
                                    update=_update_walkmesh_display)


class FF9_OT_toggle_bg(bpy.types.Operator):
    """Switch the field background between backdrop cards and camera Background Images"""
    bl_idname = "ff9.toggle_bg"
    bl_label = "Switch Background Mode"

    def execute(self, context):
        context.scene.ff9.show_cards = not context.scene.ff9.show_cards
        return {"FINISHED"}


class FF9_OT_toggle_walkmesh(bpy.types.Operator):
    """Switch the walkmesh viewport display between Wire and Textured"""
    bl_idname = "ff9.toggle_walkmesh"
    bl_label = "Switch Walkmesh Display"

    def execute(self, context):
        context.scene.ff9.walkmesh_textured = not context.scene.ff9.walkmesh_textured
        return {"FINISHED"}


class VIEW3D_PT_ff9_field(bpy.types.Panel):
    bl_label = "FF9 Field"
    bl_idname = "VIEW3D_PT_ff9_field"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "FF9"

    @classmethod
    def poll(cls, context):
        return any(o.get("ff9_bg_card") or o.get("ff9_walkmesh") for o in context.scene.objects)

    def draw(self, context):
        show = context.scene.ff9.show_cards
        self.layout.operator("ff9.toggle_bg",
                             text="Switch to camera images" if show else "Switch to cards")
        textured = context.scene.ff9.walkmesh_textured
        self.layout.operator("ff9.toggle_walkmesh",
                             text="Switch walkmesh to textured" if not textured else "Switch walkmesh to wire")


def menu_func(self, context):
    self.layout.operator(FF9_OT_import_field.bl_idname, text="Final Fantasy IX Field (PSX discs)")


classes = (FF9Preferences, FF9_OT_import_field, FF9SceneSettings,
           FF9_OT_toggle_bg, FF9_OT_toggle_walkmesh, VIEW3D_PT_ff9_field)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_func)
    bpy.types.Scene.ff9 = PointerProperty(type=FF9SceneSettings)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func)
    del bpy.types.Scene.ff9
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
