"""Self-checks for ff9lib against the FF9 PSX (JP) discs.

Run with any Python 3:
    python test_ff9lib.py [folder-with-discs]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "ff9_field_importer"))
import ff9lib
import testdata


def main():
    folder = testdata.disc_dir(sys.argv[1] if len(sys.argv) > 1 else None)
    discs = ff9lib.find_discs(folder)
    print("discs:", len(discs))
    for d in discs:
        print("  %s: FF9.IMG lba %d, %d bytes" % (os.path.basename(d.path), d.img_lba, d.img_size))
    assert len(discs) == 4, "expected the 4 JP discs"

    fields = ff9lib.list_fields(discs)
    print("fields across discs:", len(fields))
    assert len(fields) > 800
    names = {fid: name for _, fid, name in fields}
    assert names[0x20032] == "劇場艇プリマビスタ / 貨物室", names.get(0x20032)

    # field 0x20032: the Prima Vista cargo room (first field on disc 1)
    f = ff9lib.load_field(discs[0].img, 0x20032)
    bg = f["bg"]
    assert bg["tiles_amount"] == 28 and bg["camera_amount"] == 2, (bg["tiles_amount"], bg["camera_amount"])
    cam0, cam1 = bg["cameras"]
    assert cam0["proj_dist"] == 529 and cam0["width"] == 480 and cam0["height"] == 320, cam0
    assert cam0["rot"][0] == 4096 and cam0["scroll_min_x"] == 160 and cam0["scroll_max_x"] == 320
    assert ff9lib.camera_canvas(bg, 0) == (0, 0, 480, 320), ff9lib.camera_canvas(bg, 0)
    assert ff9lib.camera_canvas(bg, 1) == (0, 0, 320, 240), ff9lib.camera_canvas(bg, 1)
    # visible overlays only: 0x22/0x12 flag bytes (bit 1 = FLDBG_OVL_VISIBLE)
    vis = [ts for ts in bg["tilesets"] if ts["camera_id"] == 0 and ts["flags"] & ff9lib.OVL_VISIBLE]
    assert vis, "no visible overlay for camera 0"

    wk = f["walkmesh"]
    assert len(wk["triangles"]) == 203, len(wk["triangles"])
    xs = [p[0] for t in wk["triangles"] for p in t["world"]]
    assert min(xs) == -1660 and max(xs) == 1828, (min(xs), max(xs))

    mnx, mny, W, H, px = ff9lib.composite_camera(bg, f["vram"], 0)
    assert (mnx, mny, W, H) == (0, 0, 480, 320)
    nb = sum(1 for i in range(0, len(px), 4) if px[i] or px[i + 1] or px[i + 2])
    frac = nb / (W * H)
    print("field 0x20032 cam0: %dx%d, %.0f%% non-black, %d world tris" % (W, H, 100 * frac, len(wk["triangles"])))
    assert frac > 0.5, "composite looks empty"

    # all 4 discs: every field on disc 1 parses (bg + walkmesh)
    ok = 0
    for di, fid, _ in fields:
        if di != 0:
            continue
        ff9lib.load_field(discs[0].img, fid)
        ok += 1
    print("disc 1: %d/%d fields parsed (bg + walkmesh)" % (ok, sum(1 for d, _, _ in fields if d == 0)))
    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    main()
