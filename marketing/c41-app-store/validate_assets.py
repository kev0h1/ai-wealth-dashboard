"""Validate C41 icon-led artwork, metadata and legibility evidence."""
import hashlib
import json
import zipfile

from PIL import Image

from export_assets import COPY, KEYS, OUT, ROOT, SAFE, SLOTS, THEMES, VARIANTS, brand_provenance


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def contained(box, safe):
    return box["x"] >= safe["x"] and box["y"] >= safe["y"] and box["x"] + box["width"] <= safe["x"] + safe["width"] and box["y"] + box["height"] <= safe["y"] + safe["height"]


def main() -> None:
    manifest = json.loads((OUT / "manifest.json").read_text())
    assert manifest["item"] == "C41" and manifest["revision"] == "icon-led-header" and manifest["specChecked"] == "2026-12-03"
    assert manifest["origin"] == "local icon-led Chrome export" and not ({"moneyFixtures", "proofs"} & manifest.keys())
    assets = manifest["assets"]; assert len(assets) == 18, len(assets)
    source_hashes = manifest["specs"]["sourceHashes"]
    assert source_hashes == {path: digest(ROOT / path) for path in source_hashes}, "stale source dependency"
    assert manifest["specs"]["officialBrandTile"] == brand_provenance()
    expected = {f"sorted-{slot}-{variant}-{theme}-{width}x{height}.png" for slot, (width, height) in SLOTS.items() for variant in VARIANTS for theme in THEMES}
    expected |= {f"sorted-search-{variant}-{theme}-1920x1280.png" for variant in VARIANTS for theme in THEMES}
    assert {item["file"] for item in assets} == expected
    for item in assets:
        path = OUT / item["file"]; assert path.is_file() and item["sha256"] == digest(path) and item["bytes"] == path.stat().st_size
        with Image.open(path) as image:
            image.load(); assert image.mode == "RGB" and "transparency" not in image.info and (image.width, image.height) == (item["width"], item["height"])
            assert json.loads(image.info["Source"]) == {key: value for key, value in item.items() if key not in {"file", "width", "height", "bytes", "sha256"}}
        assert item["sourceHashes"] == source_hashes and item["brandTile"] == brand_provenance()
        if "derivativeOf" in item:
            assert (item["width"], item["height"]) == (1920, 1280) and all(contained(box, item["safe"]) for box in item["keyBoxes"])
            parent = next(candidate for candidate in assets if candidate["file"] == item["derivativeOf"])
            assert parent["slot"] == "search" and item["safe"] == {key: value / 2 for key, value in parent["safe"].items()}
            for child, original in zip(item["keyBoxes"], parent["keyBoxes"]):
                assert child["name"] == original["name"] and all(child[key] == original[key] / 2 for key in ("x", "y", "width", "height"))
            for name, metric in item["legibility"]["keys"].items():
                original = parent["legibility"]["keys"][name]
                if name == "brand-mark":
                    assert all(metric["nativeBrand"][key] == original["nativeBrand"][key] for key in ("naturalWidth", "naturalHeight"))
                    assert all(metric["nativeBrand"][key] == original["nativeBrand"][key] / 2 for key in ("width", "height"))
                else:
                    assert metric["fontSize"] == original["fontSize"] / 2 and all(metric["ink"][key] == original["ink"][key] / 2 for key in ("x", "y", "width", "height"))
            continue
        assert (item["width"], item["height"]) == SLOTS[item["slot"]]
        boxes, safe = item["keyBoxes"], SAFE[item["slot"]]
        assert [box["name"] for box in boxes] == list(KEYS[item["variant"]])
        assert all(contained(box, safe) for box in boxes), f"unsafe key: {item['file']}"
        for index, left in enumerate(boxes):
            for right in boxes[index + 1:]: assert min(left["x"] + left["width"], right["x"] + right["width"]) <= max(left["x"], right["x"]) or min(left["y"] + left["height"], right["y"] + right["height"] ) <= max(left["y"], right["y"]), f"overlap: {item['file']}"
        metrics = item["legibility"]["keys"]; assert 0 < item["legibility"]["safeAreaOccupiedByKeyBoxes"] <= 1
        for name in KEYS[item["variant"]]:
            if name == "brand-mark":
                continue
            metric = metrics[name]; assert " ".join(metric["text"].split()) == COPY[item["variant"]][name]
            assert metric["fontSize"] > 0 and metric["ink"]["width"] > 0 and metric["ink"]["height"] > 0 and metric["contrast"] >= 4.5, (item["file"], name)
        if item["variant"] == "c": assert metrics["brand-name"]["fontSize"] >= 200
        native = metrics["brand-mark"]["nativeBrand"]
        assert native["naturalWidth"] == 1024 and native["naturalHeight"] == 1024 and native["src"].endswith("brand-icon.svg")
        expected_box = {"header": 580 if item["variant"] == "c" else 600, "search": 880 if item["variant"] == "c" else 900}[item["slot"]]
        assert native["width"] == expected_box and native["height"] == expected_box, (item["file"], native)
    assert len(manifest["packs"]) == 1
    pack = manifest["packs"][0]; pack_path = OUT / pack["file"]
    assert pack_path.is_file() and pack["sha256"] == digest(pack_path) and pack["bytes"] == pack_path.stat().st_size
    with zipfile.ZipFile(pack_path) as archive:
        assert set(archive.namelist()) == set(pack["members"]) | {"alt-text-and-slots.json"} and archive.testzip() is None
        for member in pack["members"]: assert archive.read(member) == (OUT / member).read_bytes()
    print("C41: 12 native artboards, 6 Search derivatives, byte-identical tile provenance, safe bounds and measured text legibility verified.")


if __name__ == "__main__": main()
