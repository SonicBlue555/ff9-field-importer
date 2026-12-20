# FF9 Field Importer for Blender

Import Final Fantasy IX (PSX) field data into Blender from the game discs:

- **Cameras** — one Blender camera per field camera, with the game's position,
  orientation and GTE projection: the stored view matrix rows are right / down /
  forward, the vertical focal length is `projDist * L1` (the GTE row norm is
  `224/240`), and the horizontal focal length is `projDist * L0`. The anamorphic
  Y scale is modelled with the scene's pixel aspect (`pixel_aspect_y = 240/224`);
  the principal point offset (`centerX`/`centerY`) is applied as camera lens
  shift, so the Blender camera reproduces the in-game projection over the whole
  background canvas.
- **Walkmesh** — the field's collision mesh (`BGI` triangles) in field
  coordinates, scaled by `SCENE_SCALE / 4096` (10 m per GTE unit; a guessed
  scale so typical rooms are ~9 m across). Shown as **Wire** by default; the
  N-panel switches it between Wire and Textured.
- **Backgrounds** — one full-canvas background image **per camera**, at the
  native resolution of that camera's tile canvas (the bounding box of the
  camera's visible overlays/tiles, e.g. 480x320, 352x416, 432x224). The
  composite draws the overlays visible in the file's initial state, sorted far
  to near by `overlay depth + tile depth`, with the PSX semi-transparency
  (texels whose CLUT word has the STP bit blend by the tile's ABR mode:
  `(B+F)/2`, `B+F`, `B−F`, `B+F/4`); palette index 0 is transparent. Textures
  use nearest-neighbour (`Closest`) interpolation so the pixel art stays crisp.
  Each camera gets a **backdrop card** (a plane parented to the camera that
  fills the camera frame 1:1 with the canvas) and the same composite as its
  Blender **camera Background Image** (viewport-only). The **N-panel → FF9**
  tab switches between the two modes ("Switch to camera images" / "Switch to
  cards"); keep cards on to see the background in F12 renders.
- **Timeline markers** — one marker per camera (frame 1 = camera 0, frame 2 =
  camera 1, ...), so scrubbing the timeline flips through the field's cameras
  and their backgrounds.
- **Collections** — each import puts its cameras, walkmesh and backdrop cards
  in their own collections (`FF9_<id> Cameras`, `FF9_<id> Walkmesh`,
  `FF9_<id> Backgrounds`).

Supported source: **PSX** disc images — `.bin` (2352-byte raw sectors) or
`.cue` (resolved to its `.bin`). The importer reads the FF9 disc's `FF9.IMG`
container directly; no extraction step is needed. The JP release is the
supported disc set (the field table and debug names were reverse-engineered
from it).

No game data is included: you need your own copy of Final Fantasy IX (PSX, JP
release) to use the importer.

## Install

Copy the `ff9_field_importer` folder into your Blender addons directory
(e.g. `%APPDATA%\Blender Foundation\Blender\<version>\scripts\addons\`),
then enable **Import-Export: Final Fantasy IX Field Importer** in
Edit > Preferences > Add-ons.

Or download the zip from the [Releases](../../releases) page (or zip the folder
yourself) and use Preferences > Add-ons > Install... from the zip.

## Use

1. **Edit > Preferences > Add-ons > Final Fantasy IX Field Importer**: set
   **Disc folder** to the folder holding the FF9 disc images (`.bin`/`.cue`,
   all 4 discs; the add-on ships with no default). The folder is scanned once:
   the field list is read from `FF9.IMG` dir 4 on each disc plus each field's
   event-script debug name, then cached in memory for that folder.
2. `File > Import > Final Fantasy IX Field (PSX discs)`: a small dialog opens
   with **Search** and a **Field** dropdown. Pick a field and press OK. The
   dropdown lists fields from all 4 discs with their id and in-game debug name
   (e.g. `0x20032 — 劇場艇プリマビスタ / 貨物室`); the tooltip shows the disc.
   Type in **Search** to filter by id or name (e.g. `20032`, `プリマ`).
3. The import sets the scene's output resolution to the first camera's canvas
   size. Use the timeline markers to switch between cameras, and the N-panel
   to toggle backdrop cards vs camera Background Images and walkmesh
   Wire/Textured.

Notes:

- For colours that match the game set the scene's **View Transform** (Output
  Properties > Color Management) to **Standard** — Blender's default **AgX**
  washes the backgrounds out. The add-on leaves your color management
  untouched.
- Backdrop cards are real geometry (emission material), so they appear in F12
  renders; in the viewport they need Material Preview or Rendered shading
  (Solid shading hides the texture). Camera Background Images are lighter but
  visible only through the camera and never in F12 renders.
- If no disc folder is set the import reports an error and asks you to set the
  preference first.

## Tests

All tests need the folder holding the 4 FF9 (JP) disc images. Pass it as an
argument or set the `FF9_DISC_DIR` environment variable — there is no built-in
default. For the Blender tests pass the folder after `--`, e.g.
`blender.exe --background --python test_operator.py -- "<path-to-disc-folder>"`.

```
python test_ff9lib.py [disc-folder]                  # pure-Python parser/composite checks (no Blender)
blender.exe --background --python test_operator.py -- [disc-folder]   # add-on register + field scan + import + toggles
blender.exe --background --python test_alignment.py -- [disc-folder]  # Blender camera projection vs the GTE reference
blender.exe --background --python test_render.py -- [disc-folder]     # F12 render vs full-canvas composite per camera
```

## Format summary (PSX)

Each disc's `FF9.IMG` holds a directory of files. Fields live in dir 4
(`0x4000 | area << 16 | field`); a field file is a small database of typed
sections (TIM textures, background, walkmesh, event script, ...):

- **Background** (`parse_bg`): header (camera count, tileset count, map
  position, ...), cameras (view axes int16 ÷ 4096, position, projection
  distance, canvas `width`/`height`, `centerX`/`centerY`, scroll bounds,
  rotation), overlay headers (camera id, flags, depth, position, size) and
  per-overlay tile tables (tile x/y, texture page/u/v, CLUT, depth, flags,
  semi-transparency + ABR mode). Only overlays with the file-visible flag
  (`0x02` in the flag byte) are drawn.
- **Walkmesh** (`parse_walkmesh`): `BGI` section (magic `0xACDCDEAD`), header
  with floor/world origin and per-floor triangles (`int16` vertices); world
  position = header origin + floor origin + vertex.
- **Composite** (`composite_camera`): the canvas is the bounding box of the
  camera's visible tiles (`overlay.x + tile.x`, `overlay.y + tile.y`). Tiles are
  drawn in PSX ordering-table order: `overlay depth + tile depth` descending
  (larger = farther), file order on ties. Palette index 0 is transparent;
  4-bit and 8-bit textures are read from a 1024x512 PSX VRAM built from the
  field's TIM sections.
- **Camera math** (`camera_frame`, `test_alignment.py`): view = `diag(L) * A *
  (p - eye)` with `A` = right / down / forward rows; canvas pixel =
  `(width/2 + centerX - posX - canvas_min_x) + projDist * view.x / view.z`,
  same for y with `L1`; `L0 ≈ 1`, `L1 ≈ 224/240`.
- **Field names**: the field's event script section holds a Shift-JIS debug
  name (read without loading the whole field via `_db_items_ro` /
  `field_name_ro`); `^` is displayed as `" / "`.

## Known limits

- Only the initial visible state of the background is composited: animated
  tiles/flipbooks are drawn at their first frame and script-driven background
  state changes (visibility toggles, palette/scroll changes) are not emulated.
- A few cameras have no opaque tiles in the initial state (e.g. FMV/ending
  placeholder fields) and composite to an empty transparent canvas.
- `SCENE_SCALE` (10 m per GTE unit) is a guess to give sensible Blender
  dimensions; the game data has no real-world unit.
- Only PSX discs are supported (no Steam/Remastered resources).

## License

GPL-3.0 — see [LICENSE](LICENSE).

Formats were reverse-engineered from
[ff9-decomp](https://github.com/maurizi/ff9-decomp) (maurizi/ff9-decomp) and
[Hades Workshop](https://github.com/Tirlititi/Hades-Workshop) (GPL-3.0,
Tirlititi).

Final Fantasy IX is a trademark of Square Enix. This project is not affiliated
with or endorsed by Square Enix and ships no game data.
