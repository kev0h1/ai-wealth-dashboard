"""Validate C41 universal header-band artwork and provenance evidence."""
import hashlib
import json
import zipfile

from PIL import Image
from export_assets import BACKGROUNDS, BARS, OUT, ROOT, SAFE, SLOTS, VARIANTS, brand_reference


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def contained(box, safe): return box["x"] >= safe["x"] and box["y"] >= safe["y"] and box["x"] + box["width"] <= safe["x"] + safe["width"] and box["y"] + box["height"] <= safe["y"] + safe["height"]


def main():
    manifest = json.loads((OUT / "manifest.json").read_text())
    assert manifest["item"] == "C41" and manifest["revision"] == "single-background-band" and manifest["specChecked"] == "2026-12-03"
    assert manifest["origin"] == "local universal header-band Chrome export" and not ({"moneyFixtures", "proofs", "officialBrandTile"} & manifest.keys())
    assets = manifest["assets"]; assert len(assets) == 9, len(assets)
    specs = manifest["specs"]; source_hashes = specs["sourceHashes"]
    assert source_hashes == {path: digest(ROOT / path) for path in source_hashes}, "stale source dependency"
    assert specs["backgrounds"] == BACKGROUNDS and specs["bars"] == BARS and specs["brandReference"] == brand_reference()
    expected = {f"sorted-{slot}-{variant}-{width}x{height}.png" for slot, (width, height) in SLOTS.items() for variant in VARIANTS}
    expected |= {f"sorted-search-{variant}-1920x1280.png" for variant in VARIANTS}; assert {item["file"] for item in assets} == expected
    assert {path.name for path in OUT.glob('*.png')} == expected, "Obsolete PNGs remain in the current export directory"
    for item in assets:
        path = OUT / item["file"]; assert path.is_file() and item["sha256"] == digest(path) and item["bytes"] == path.stat().st_size
        with Image.open(path) as image:
            image.load(); assert image.mode == "RGB" and "transparency" not in image.info and (image.width, image.height) == (item["width"], item["height"])
            assert json.loads(image.info["Source"]) == {key: value for key, value in item.items() if key not in {"file", "width", "height", "bytes", "sha256"}}
            colour = item["background"]
            expected_pixel = tuple(int(colour[index:index + 2], 16) for index in (1, 3, 5))
            assert all(image.getpixel(point) == expected_pixel for point in ((0, 0), (image.width - 1, image.height - 1))), "PNG background differs from the chosen colour"
        assert item["sourceHashes"] == source_hashes and item["brandReference"] == brand_reference() and item["background"] == BACKGROUNDS[item["variant"]] and item["modeIndependent"] is True
        if "derivativeOf" in item:
            parent = next(candidate for candidate in assets if candidate["file"] == item["derivativeOf"])
            assert parent["slot"] == "search" and (item["width"], item["height"]) == (1920, 1280) and item["safe"] == {key: value / 2 for key, value in parent["safe"].items()}
            for child, original in zip(item["keyBoxes"], parent["keyBoxes"]): assert child["name"] == original["name"] and all(child[key] == original[key] / 2 for key in ("x", "y", "width", "height"))
            assert all(contained(box, item["safe"]) for box in item["keyBoxes"]); continue
        assert (item["width"], item["height"]) == SLOTS[item["slot"]]
        boxes, safe = item["keyBoxes"], SAFE[item["slot"]]; assert [box["name"] for box in boxes] == [bar["key"] for bar in BARS.values()] and all(contained(box, safe) for box in boxes)
        metrics = item["shapeMetrics"]["bars"]; assert set(metrics) == set(BARS) and len({metric["fill"] for metric in metrics.values()}) == 3 and metrics["accent"]["fill"] == "rgb(124, 58, 237)"
        assert 0 < item["shapeMetrics"]["safeAreaOccupiedByKeyBoxes"] <= 1
        assert all(metric["contrast"] > 0 for metric in metrics.values()), "Record actual graphic contrast without imposing text AA"
    assert len(manifest["packs"]) == 1
    pack = manifest["packs"][0]; pack_path = OUT / pack["file"]; assert pack_path.is_file() and pack["sha256"] == digest(pack_path) and pack["bytes"] == pack_path.stat().st_size
    with zipfile.ZipFile(pack_path) as archive:
        assert set(archive.namelist()) == set(pack["members"]) | {"alt-text-and-slots.json"} and archive.testzip() is None
        for member in pack["members"]: assert archive.read(member) == (OUT / member).read_bytes()
    print("C41: 6 native artboards, 3 Search derivatives, safe vector geometry and universal background evidence verified.")


if __name__ == "__main__": main()
