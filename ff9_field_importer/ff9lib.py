"""Pure-Python reader for Final Fantasy IX (PSX) field data.

Formats reverse-engineered from ff9-decomp (maurizi/ff9-decomp, matching
decompilation of the PSX releases: docs/ff9img.md, docs/r29/field-world.md,
tools/field_maps.py, ovl_0a BgFile/BgOverlay/BgTile/BgCamera, fldbg_* code)
and Hades Workshop (Tirlititi/Hades-Workshop, GPL-3.0: FF9.IMG / field
background / TIM -> VRAM loading, Fields.cpp + TIMImages.cpp).

Data path: a PSX disc (.bin/.cue) carries FF9.IMG; its directory 4 lists the
fields (file id = area << 16 | field). A field file is a DB container whose
item 0x1B0000 is the outer pack (TIM images = VRAM snapshot, ...) and
0x1B0001 the field pack (first item of kind 0x0A = background, first of kind
0x0B = walkmesh with magic 0xACDCDEAD, 0x05xxxx = event script with the
field's debug name in Shift-JIS at +4).

No Blender dependency; unit-testable with plain Python.
"""
import glob
import os
import struct

RAW_SECTOR = 2352
RAW_DATA_OFF = 24
SECTOR = 2048

# The FF9 field view is 320x224, centred at (160, 112) in the framebuffer (the
# GTE geom offset at field start); scroll limits live in the same 320x224
# window space (ff9-decomp: FLD_SCREEN_CX/CY).
SCREEN_W = 320
SCREEN_H = 224
SCREEN_CX = 160
SCREEN_CY = 112

# Hades Workshop's 5-bit -> 8-bit colour table (TIMImages.cpp color[32]).
COLOR5 = [0, 8, 16, 24, 32, 40, 48, 56, 65, 73, 81, 89, 100, 108, 118, 125,
          135, 143, 152, 162, 170, 178, 186, 194, 202, 210, 217, 225, 232, 240, 246, 255]

DIR_FIELDS = 4
KIND_BG, KIND_WALKMESH, KIND_SCRIPT, KIND_TIM, KIND_PACK = 0x0A, 0x0B, 0x05, 0x04, 0x1B
BGI_MAGIC = 0xACDCDEAD


class DiscImage:
    """A PSX FF9 disc image (.bin/.cue/.iso) exposing FF9.IMG by offset."""

    def __init__(self, path):
        self.path = self._resolve_cue(path)
        self._f = open(self.path, "rb")
        if self._detect(2352, 24):
            self._ss, self._off = 2352, 24
        elif self._detect(2048, 0):
            self._ss, self._off = 2048, 0
        else:
            raise ValueError("not an ISO9660 disc image: %s" % path)
        self.img_lba, self.img_size = self._find_ff9img()
        self.img = None  # FF9Image (lazy)

    def close(self):
        self._f.close()

    @staticmethod
    def _resolve_cue(path):
        if not path.lower().endswith(".cue"):
            return path
        with open(path, "r", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line.upper().startswith("FILE "):
                    continue
                rest = line[5:].lstrip()
                name = rest.split('"')[1] if rest.startswith('"') else rest.split()[0]
                cand = os.path.join(os.path.dirname(path), name)
                if os.path.isfile(cand):
                    return cand
        raise ValueError("no disc image referenced by %s" % os.path.basename(path))

    def _detect(self, ss, off):
        self._f.seek(16 * ss + off + 1)
        return self._f.read(5) == b"CD001"

    def _sector(self, lba):
        self._f.seek(lba * self._ss + self._off)
        return self._f.read(2048)

    def _read(self, lba, size):
        out = bytearray()
        for i in range((size + 2047) // 2048):
            out += self._sector(lba + i)
        return bytes(out[:size])

    def _find_ff9img(self):
        pvd = self._sector(16)
        root = pvd[156:156 + 34]
        lba, size = struct.unpack_from("<I", root, 2)[0], struct.unpack_from("<I", root, 10)[0]
        data = self._read(lba, size)
        pos = 0
        while pos + 33 <= len(data):
            rl = data[pos]
            if rl == 0:
                pos = (pos // 2048 + 1) * 2048
                continue
            rec = data[pos:pos + rl]
            nl = rec[32]
            name = rec[33:33 + nl].split(b";")[0].decode("ascii", "replace").upper()
            if name == "FF9.IMG":
                return struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]
            pos += rl
        raise ValueError("no FF9.IMG on disc %s" % os.path.basename(self.path))

    def read_img(self, off, size):
        """Read bytes at offset `off` of FF9.IMG (cooked 2048-byte sectors)."""
        out = bytearray()
        while size > 0:
            lba = self.img_lba + off // 2048
            within = off % 2048
            take = min(2048 - within, size)
            self._f.seek(lba * self._ss + self._off + within)
            out += self._f.read(take)
            off += take
            size -= take
        return bytes(out)


class FF9Image:
    """FF9.IMG directory tables (docs/ff9img.md)."""

    def __init__(self, disc=None, path=None):
        self.disc = disc
        self._f = None if disc is not None else open(path, "rb")
        hdr = self._read(0, 2048)
        if hdr[:4] != b"FF9 ":
            raise ValueError("not an FF9.IMG")
        n = struct.unpack_from("<I", hdr, 8)[0]
        self.dirs = [struct.unpack_from("<4I", hdr, 16 + i * 16) for i in range(n)]
        self._files_cache = {}

    def _read(self, off, n):
        if self.disc is not None:
            return self.disc.read_img(off, n)
        self._f.seek(off)
        return self._f.read(n)

    def files(self, index):
        """[(file id, sector, sectors)] of a type-2 directory."""
        if index in self._files_cache:
            return self._files_cache[index]
        kind, count, table, _ = self.dirs[index]
        out = []
        if kind == 2:
            raw = self._read(table * SECTOR, (count + 1) * 8)
            ents = [struct.unpack_from("<2I", raw, i * 8) for i in range(count + 1)]
            out = [(ents[i][0], ents[i][1], ents[i + 1][1] - ents[i][1]) for i in range(count)]
        self._files_cache[index] = out
        return out

    def file(self, index, fid):
        for f, sec, n in self.files(index):
            if f == fid:
                return self._read(sec * SECTOR, n * SECTOR)
        return None


def db_items(data, base=0):
    """Items of a DB container: [(key, offset)], key = kind << 16 | id."""
    if data[base:base + 1] != b"\xdb":
        return []
    out = []
    for i in range(data[base + 1]):
        ent = base + 4 + i * 4
        v = struct.unpack_from("<I", data, ent)[0]
        blk = ent + (v & 0xFFFFFF)
        cnt = data[blk + 1]
        ids = struct.unpack_from("<%dH" % cnt, data, blk + 4)
        ofs = (blk + 4 + cnt * 2 + 3) & ~3
        for j, id_ in enumerate(ids):
            o = ofs + 4 * j
            out.append(((v >> 24 & 0x7F) << 16 | id_, o + (struct.unpack_from("<I", data, o)[0] & 0xFFFFFF)))
    return out


def s16(v):
    return v - 0x10000 if v >= 0x8000 else v


class TIM:
    """PSX TIM image (Hades TIMImageDataStruct::Read)."""

    def __init__(self, data):
        self.magic, self.flags = struct.unpack_from("<II", data, 0)
        pos = 8
        self.pal = None
        if self.flags & 8:
            self.pal_size, = struct.unpack_from("<I", data, pos)
            self.pal_x, self.pal_y, self.pal_w, self.pal_h = struct.unpack_from("<4H", data, pos + 4)
            self.pal = data[pos + 12:pos + self.pal_size]
            pos += self.pal_size
        self.img_size, = struct.unpack_from("<I", data, pos)
        self.pos_x, self.pos_y, self.width, self.height = struct.unpack_from("<4H", data, pos + 4)
        self.pixels = data[pos + 12:pos + self.img_size]

    def load_vram(self, vram):
        if self.pal is not None:
            for x in range(self.pal_w):
                for y in range(self.pal_h):
                    o = (x + y * self.pal_w) * 2
                    vram[self.pal_x + x][self.pal_y + y] = self.pal[o] | (self.pal[o + 1] << 8)
        for x in range(self.width):
            for y in range(self.height):
                o = (x + y * self.width) * 2
                if o + 1 < len(self.pixels):
                    vram[self.pos_x + x][self.pos_y + y] = self.pixels[o] | (self.pixels[o + 1] << 8)


def new_vram():
    return [[0] * 512 for _ in range(1040)]


def vram_pixel(vram, x, y, clut_x, clut_y, short4):
    """Decode one palette pixel through the VRAM snapshot (Hades GetVRamPixel)."""
    if short4:
        word = vram[x >> 2][y]
        pal = (word >> (4 * (x & 3))) & 0xF
    else:
        word = vram[x >> 1][y]
        pal = (word >> (8 * (x & 1))) & 0xFF
    pix = vram[clut_x + pal][clut_y]
    if pix == 0:
        return None
    return (COLOR5[pix & 31], COLOR5[(pix >> 5) & 31], COLOR5[(pix >> 10) & 31])


def parse_bg(data, base):
    """Parse the background item (BgFile from ff9-decomp; Hades FieldTilesDataStruct)."""
    (tiles_size, depth_shift, anim_amount, tiles_amount, light_amount, camera_amount) = \
        struct.unpack_from("<6H", data, base)
    anim_off, tiles_off, light_off, camera_off = struct.unpack_from("<4I", data, base + 12)
    hdr = struct.unpack_from("<12h", data, base + 28)
    bg = dict(tiles_size=tiles_size, depth_shift=depth_shift, anim_amount=anim_amount,
              tiles_amount=tiles_amount, light_amount=light_amount, camera_amount=camera_amount,
              anim_offset=anim_off, tiles_offset=tiles_off, light_offset=light_off,
              camera_offset=camera_off, hdr=hdr, tilesets=[], cameras=[], anims=[])
    for i in range(anim_amount):
        o = base + anim_off + i * 0x10
        flag, = struct.unpack_from("<B", data, o)
        step_count, = struct.unpack_from("<I", data, o + 1)
        step_count &= 0xFFFFFF
        cam = data[o + 4]
        pos, = struct.unpack_from("<I", data, o + 5)
        pos &= 0xFFFFFF
        speed, counter, step_off = struct.unpack_from("<hHI", data, o + 8)
        bg["anims"].append(dict(flags=flag, steps=step_count, camera_id=cam, pos=pos, speed=speed,
                                counter=counter, step_offset=step_off))
    stride = (light_off - tiles_off) // tiles_amount if tiles_amount else 0
    for i in range(tiles_amount):
        o = base + tiles_off + i * stride
        data1, = struct.unpack_from("<I", data, o)
        (width, height, def_x, def_y, pos_x, pos_y, pminx, pmaxx, pminy, pmaxy,
         scr_x, scr_y, pdx, pdy, pfx, pfy) = struct.unpack_from("<16h", data, o + 4)
        camera_id, data2, tile_amount = struct.unpack_from("<BBH", data, o + 36)
        tile_pos_off, tile_data_off, tile_packet, tile_tpage = struct.unpack_from("<4I", data, o + 40)
        ts = dict(flags=data1 & 0xFF, depth=(data1 >> 8) & 0xFFF, base_depth=(data1 >> 20) & 0xFFF,
                  width=width, height=height, base_x=def_x, base_y=def_y, x=pos_x, y=pos_y,
                  scroll_min_x=pminx, scroll_max_x=pmaxx, scroll_min_y=pminy, scroll_max_y=pmaxy,
                  screen_x=scr_x, screen_y=scr_y, scroll_x=pdx, scroll_y=pdy,
                  camera_id=camera_id, skew_vertical=data2 & 1, viewport=data2 >> 1,
                  tile_count=tile_amount, tiles=[])
        for j in range(tile_amount):
            d1, d2 = struct.unpack_from("<2I", data, base + tile_data_off + j * 8)
            d3, = struct.unpack_from("<I", data, base + tile_pos_off + j * 4)
            ts["tiles"].append(dict(
                clut_y=d1 & 0x1FF, clut_x=(d1 >> 9) & 0x3F, page_y=(d1 >> 15) & 1,
                page_x=(d1 >> 16) & 0xF, res=(d1 >> 20) & 3, alpha=(d1 >> 22) & 3,
                v=(d1 >> 24) & 0xFF, u=d2 & 0xFF, h=(d2 >> 8) & 0x3FF, w=(d2 >> 18) & 0x3FF,
                trans=(d2 >> 28) & 1, depth=d3 & 0xFFF, y=(d3 >> 12) & 0x3FF, x=(d3 >> 22) & 0x3FF))
        bg["tilesets"].append(ts)
    for i in range(camera_amount):
        o = base + camera_off + i * 0x34
        (proj_dist,) = struct.unpack_from("<H", data, o)
        rot = struct.unpack_from("<9h", data, o + 2)
        tx, ty, tz = struct.unpack_from("<3i", data, o + 20)
        cx, cy, w, h, mnx, mxx, mny, mxy = struct.unpack_from("<8h", data, o + 32)
        (ot_bias,) = struct.unpack_from("<H", data, o + 48)
        bg["cameras"].append(dict(proj_dist=proj_dist, rot=rot, trans=(tx, ty, tz),
                                  center_x=cx, center_y=cy, width=w, height=h,
                                  scroll_min_x=mnx, scroll_max_x=mxx,
                                  scroll_min_y=mny, scroll_max_y=mxy, ot_bias=ot_bias))
    return bg


# BgOverlay.flags (ff9-decomp ovl_0a.h)
OVL_SCREEN, OVL_VISIBLE, OVL_LOOP, OVL_PARALLAX = 0x01, 0x02, 0x04, 0x08
OVL_ANIM_GROUP, OVL_ANIMATED, OVL_SKEW_LOOP = 0x20, 0x40, 0x80


def camera_frame(cam):
    """Decompose the GTE view matrix (BgCamera.rot, 4096 fixed point):
    view = (rot/4096) * p + trans = diag(L) * A * p + t with A orthonormal rows
    (row 1 carries a ~224/240 vertical scale, 0.9333, on every field camera).
    Returns (A, L, eye_raw): A rows = camera right / DOWN / forward axes
    (GTE view space is Y-down; the field world too: height = -y),
    eye_raw = world eye in field coordinates: -A^T (t / L).
    Projection: sx = 160 + projDist*view.x/view.z, sy = 112 + projDist*view.y/view.z."""
    r = cam["rot"]
    rows = [[r[k * 3 + j] / 4096.0 for j in range(3)] for k in range(3)]
    L = [sum(v * v for v in row) ** 0.5 for row in rows]
    A = [[v / L[k] for v in rows[k]] for k in range(3)]
    t = cam["trans"]
    eye = [-(A[0][i] * t[0] / L[0] + A[1][i] * t[1] / L[1] + A[2][i] * t[2] / L[2])
           for i in range(3)]
    return A, L, eye


def camera_canvas(bg, cam_id):
    """Tile bounding box of a camera's overlays (Hades FieldTilesCameraDataStruct::UpdateSize):
    (min_x, min_y, width, height) in overlay coordinates."""
    mnx = mny = 0xFFFF
    mxx = mxy = -1
    for ts in bg["tilesets"]:
        if ts["camera_id"] != cam_id:
            continue
        for t in ts["tiles"]:
            mnx = min(mnx, ts["x"] + t["x"])
            mny = min(mny, ts["y"] + t["y"])
            mxx = max(mxx, ts["x"] + t["x"] + 16)
            mxy = max(mxy, ts["y"] + t["y"] + 16)
    if mnx == 0xFFFF:
        return 0, 0, 0, 0
    return mnx, mny, mxx - mnx, mxy - mny


def composite_camera(bg, vram, cam_id):
    """Composite the initial background of one camera: visible overlays
    (initial state = file-visible flag, which includes step 0 of every
    flipbook), tiles drawn in PSX ordering-table order (z = overlay depth +
    tile depth, larger = farther, drawn first) and semi-transparency: in a
    tile with trans=1, texels whose CLUT word has the STP bit (0x8000) blend
    with the backdrop by the tile's ABR mode (0: (B+F)/2, 1: B+F, 2: B-F,
    3: B+F/4). Returns (min_x, min_y, width, height, RGBA bytes top-first).

    Canvas coordinates = overlay coordinates (BgOverlay.x + tile.x/y, the
    space the Hades preview composites in) shifted by the tile bounding box
    min (min_x, min_y). The game screen is a 320x224 window inside it."""
    mnx, mny, W, H = camera_canvas(bg, cam_id)
    if W <= 0 or H <= 0:
        return 0, 0, 0, 0, b""
    tiles = []
    for oi, ts in enumerate(bg["tilesets"]):
        if ts["camera_id"] != cam_id or not (ts["flags"] & OVL_VISIBLE):
            continue
        for t in ts["tiles"]:
            tiles.append((ts["depth"] + t["depth"], oi, ts, t))
    tiles.sort(key=lambda e: (-e[0], e[1]))
    rgb = bytearray(W * H * 3)
    c5 = COLOR5
    for z, oi, ts, t in tiles:
        px0 = ts["x"] + t["x"] - mnx
        py0 = ts["y"] + t["y"] - mny
        tty = t["page_y"] * 256 + t["v"]
        ttx = (t["page_x"] * 128 + t["u"]) if t["res"] > 0 else (t["page_x"] * 256 + t["u"])
        short4 = t["res"] == 0
        semi, abr = t["trans"] == 1, t["alpha"]
        cx, cy = t["clut_x"], t["clut_y"]
        for y in range(max(0, -py0), min(16, H - py0)):
            Y = py0 + y
            ty = tty + y
            for x in range(max(0, -px0), min(16, W - px0)):
                X = px0 + x
                tx = ttx + x
                if short4:
                    pal = (vram[tx >> 2][ty] >> (4 * (tx & 3))) & 0xF
                else:
                    pal = (vram[tx >> 1][ty] >> (8 * (tx & 1))) & 0xFF
                pix = vram[cx + pal][cy]
                if pix == 0:
                    continue
                fr, fg, fb = c5[pix & 31], c5[(pix >> 5) & 31], c5[(pix >> 10) & 31]
                o = (Y * W + X) * 3
                if semi and (pix & 0x8000):
                    br, bg_, bb = rgb[o], rgb[o + 1], rgb[o + 2]
                    if abr == 0:
                        fr, fg, fb = (br + fr) >> 1, (bg_ + fg) >> 1, (bb + fb) >> 1
                    elif abr == 1:
                        fr, fg, fb = min(255, br + fr), min(255, bg_ + fg), min(255, bb + fb)
                    elif abr == 2:
                        fr, fg, fb = max(0, br - fr), max(0, bg_ - fg), max(0, bb - fb)
                    else:
                        fr, fg, fb = min(255, br + (fr >> 2)), min(255, bg_ + (fg >> 2)), min(255, bb + (fb >> 2))
                rgb[o], rgb[o + 1], rgb[o + 2] = fr, fg, fb
    out = bytearray(b"\xff" * (W * H * 4))
    out[0::4] = rgb[0::3]
    out[1::4] = rgb[1::3]
    out[2::4] = rgb[2::3]
    return mnx, mny, W, H, bytes(out)


def parse_walkmesh(data, item, end, use_floors=None):
    """Parse the BGI walkmesh item (magic 0xACDCDEAD + BgiHeader, see ff9-decomp
    tools/field_maps.py parse_bgi). Returns dict with 'triangles' in field
    coordinates (world = header.cur + floor.cur + vertex)."""
    if struct.unpack_from("<I", data, item)[0] != BGI_MAGIC:
        raise ValueError("walkmesh magic is not 0xACDCDEAD")
    h = item + 4
    v = struct.unpack_from("<H15h2h12H", data, h)
    (size, ox, oy, oz, cx, cy, cz, nx, ny, nz, mx, my, mz, chx, chy, chz, afl, atr,
     tcnt, toff, ecnt, eoff, acnt, aoff, fcnt, foff, ncnt, noff, vcnt, voff) = v
    if h + size > end or voff + vcnt * 6 > size or toff + tcnt * 0x28 > size \
            or foff + fcnt * 0x20 > size:
        raise ValueError("bad walkmesh tables")
    verts = [struct.unpack_from("<3h", data, h + voff + 6 * i) for i in range(vcnt)]
    floors = []
    for i in range(fcnt):
        f = struct.unpack_from("<2H3h3H3h3h2H", data, h + foff + 0x20 * i)
        floors.append(dict(flags=f[0], cur=[s16(f[5]), s16(f[6]), s16(f[7])]))
    tris = []
    for i in range(tcnt):
        t = struct.unpack_from("<2H2hH13hi", data, h + toff + 0x28 * i)
        flags, fl = t[0], t[2]
        if use_floors is not None and fl not in use_floors:
            continue
        fc = floors[fl]["cur"]
        cur = (cx, cy, cz)
        tris.append(dict(flags=flags, floor=fl,
                         world=[[cur[a] + fc[a] + verts[x][a] for a in range(3)] for x in t[6:9]]))
    return dict(header=dict(cur=(cx, cy, cz), active_floor=afl, active_triangle=atr,
                            triangle_count=tcnt, floor_count=fcnt, vertex_count=vcnt),
                floors=floors, triangles=tris)


def _decode_name(raw):
    """Shift-JIS debug name at script item + 4 ('^' separates map and room):
    two NUL-terminated parts, e.g. 'Alexandria^Main Street' -> 'Alexandria / Main Street'."""
    txt = raw.decode("shift_jis", "replace")
    if "\x00\x00" in txt:
        txt = txt.split("\x00\x00")[0]
    return txt.replace("\x00", "").replace("^", " / ").strip()


def field_name(data, pack, field_id):
    """Debug name of the field from a field file already in memory."""
    for k, o in pack:
        if k >> 16 == KIND_SCRIPT:
            return _decode_name(data[o + 4:o + 4 + 64])
    return ""


def _db_items_ro(rd, base=0):
    """db_items() over a reader rd(off, size): reads only the DB tables, so a
    name scan does not need the whole field file."""
    head = rd(base, 2)
    if head[:1] != b"\xdb":
        return []
    count = head[1]
    ents = rd(base + 4, 4 * count)
    out = []
    for i in range(count):
        v = struct.unpack_from("<I", ents, 4 * i)[0]
        blk = base + 4 + 4 * i + (v & 0xFFFFFF)
        cnt = rd(blk + 1, 1)[0]
        ids = struct.unpack_from("<%dH" % cnt, rd(blk + 4, 2 * cnt))
        ofs = (blk + 4 + cnt * 2 + 3) & ~3
        tab = rd(ofs, 4 * cnt)
        for j, id_ in enumerate(ids):
            o = ofs + 4 * j
            out.append(((v >> 24 & 0x7F) << 16 | id_,
                        o + (struct.unpack_from("<I", tab, 4 * j)[0] & 0xFFFFFF)))
    return out


def field_name_ro(rd):
    """Field debug name using rd(off, size) on one field file: reads the DB
    tables and the 64-byte script name only (~a few hundred bytes)."""
    top = _db_items_ro(rd)
    pack_off = next((o for k, o in top if k == KIND_PACK << 16 | 1), None)
    if pack_off is None:
        return ""
    for k, o in _db_items_ro(rd, pack_off):
        if k >> 16 == KIND_SCRIPT:
            return _decode_name(rd(o + 4, 64))
    return ""


def load_field(img, fid):
    """Load one field from an FF9Image (fid = area << 16 | field)."""
    data = img.file(DIR_FIELDS, fid)
    if not data:
        raise ValueError("field %#x not on this disc" % fid)
    top = db_items(data)
    pack_off = next((o for k, o in top if k == KIND_PACK << 16 | 1), None)
    outer_off = next((o for k, o in top if k == KIND_PACK << 16), None)
    pack = db_items(data, pack_off) if pack_off is not None else []
    outer = db_items(data, outer_off) if outer_off is not None else []
    offs = sorted(o for k, o in pack)
    ends = {o: (offs[i + 1] if i + 1 < len(offs) else len(data)) for i, o in enumerate(offs)}
    o_all = sorted(o for k, o in outer)
    o_end = {o: (o_all[i + 1] if i + 1 < len(o_all) else len(data)) for i, o in enumerate(o_all)}
    vram = new_vram()
    for k, o in outer:
        if k >> 16 == KIND_TIM:
            TIM(data[o:o_end[o]]).load_vram(vram)
    bg_off = next((o for k, o in pack if k >> 16 == KIND_BG), None)
    wk = next(((k, o) for k, o in pack if k >> 16 == KIND_WALKMESH), None)
    return dict(fid=fid, field=fid & 0xFFFF, area=fid >> 16,
                name=field_name(data, pack, fid & 0xFFFF),
                bg=parse_bg(data, bg_off) if bg_off is not None else None,
                walkmesh=parse_walkmesh(data, wk[1], ends[wk[1]]) if wk else None,
                vram=vram)


def find_discs(folder):
    """Disc images (.cue preferred, else .bin) of a FF9 folder, sorted."""
    cues = [p for p in glob.glob(os.path.join(folder, "*.cue"))]
    bins = [p for p in glob.glob(os.path.join(folder, "*.bin"))
            if not any(os.path.splitext(c)[0] == os.path.splitext(p)[0] for c in cues)]
    out = []
    for p in sorted(cues + bins):
        try:
            d = DiscImage(p)
        except Exception:
            continue
        d.img = FF9Image(disc=d)
        out.append(d)
    return out


def list_fields(discs):
    """All fields across discs: [(disc_index, fid, name)] (first disc wins).
    Only the directory, the DB tables and the name string are read per field."""
    seen = {}
    for di, d in enumerate(discs):
        img = d.img
        for fid, sec, n in img.files(DIR_FIELDS):
            if n <= 0 or fid in seen:
                continue
            try:
                base, size = sec * SECTOR, n * SECTOR
                rd = lambda off, ln, base=base, size=size: img._read(base + off, max(0, min(ln, size - off)))
                seen[fid] = (di, fid, field_name_ro(rd))
            except Exception:
                continue
    return [seen[k] for k in sorted(seen, key=lambda f: (f & 0xFFFF, f >> 16))]
