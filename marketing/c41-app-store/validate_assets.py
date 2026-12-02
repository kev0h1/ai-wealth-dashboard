"""Validate C41 native App Store artwork, metadata and legibility evidence."""
import hashlib
import json
import zipfile
from pathlib import Path

from PIL import Image

from export_assets import OUT, ROOT, SAFE, SLOTS


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def contained(box, safe):
    return box["x"] >= safe["x"] and box["y"] >= safe["y"] and box["x"] + box["width"] <= safe["x"] + safe["width"] and box["y"] + box["height"] <= safe["y"] + safe["height"]


def main() -> None:
    manifest = json.loads((OUT / "manifest.json").read_text())
    assert manifest["item"] == "C41" and manifest["specChecked"] == "2026-12-02"
    assert manifest["origin"] == "local fixture-only Chrome export" and "proofs" not in manifest
    assets = manifest["assets"]; assert len(assets) == 12, len(assets)
    source_hashes = manifest["specs"]["sourceHashes"]
    assert source_hashes == {path: digest(ROOT / path) for path in source_hashes}, "stale source dependency"
    expected = {f"sorted-{slot}-{variant}-{theme}-{width}x{height}.png" for slot, (width, height) in SLOTS.items() for variant in ("a", "b") for theme in ("light", "dark")}
    expected |= {f"sorted-search-{variant}-{theme}-1920x1280.png" for variant in ("a", "b") for theme in ("light", "dark")}
    assert {item["file"] for item in assets} == expected
    for item in assets:
        path = OUT / item["file"]; assert path.is_file() and item["sha256"] == digest(path) and item["bytes"] == path.stat().st_size
        with Image.open(path) as image:
            image.load(); assert image.mode == "RGB" and "transparency" not in image.info
            assert (image.width, image.height) == (item["width"], item["height"])
            assert json.loads(image.info["Source"]) == {key: value for key, value in item.items() if key not in {"file", "width", "height", "bytes", "sha256"}}
        assert item["sourceHashes"] == source_hashes and item["data"] == "fictional C22 fixture"
        if "derivativeOf" in item:
            assert (item["width"], item["height"]) == (1920, 1280)
            assert all(contained(box, item["safe"]) for box in item["keyBoxes"])
            parent = next(candidate for candidate in assets if candidate["file"] == item["derivativeOf"])
            assert parent["slot"] == "search" and item["safe"] == {key: value / 2 for key, value in parent["safe"].items()}
        else:
            assert (item["width"], item["height"]) == SLOTS[item["slot"]]
            boxes, safe = item["keyBoxes"], SAFE[item["slot"]]
            assert [box["name"] for box in boxes] == ["wordmark", "headline", "amount", "estimate-label"]
            assert all(contained(box, safe) for box in boxes), f"unsafe key: {item['file']}"
            for index, left in enumerate(boxes):
                for right in boxes[index + 1:]:
                    assert min(left["x"] + left["width"], right["x"] + right["width"]) <= max(left["x"], right["x"]) or min(left["y"] + left["height"], right["y"] + right["height"]) <= max(left["y"], right["y"]), f"overlap: {item['file']}"
            legibility = item["legibility"]; assert 0 < legibility["safeAreaOccupiedByKeyBoxes"] <= 1
            for name, metric in legibility["keys"].items():
                assert metric["fontSize"] > 0 and metric["ink"]["width"] > 0 and metric["ink"]["height"] > 0 and metric["contrast"] >= 4.5, (item["file"], name)
            assert "312" in "".join(char for char in legibility["keys"]["amount"]["text"] if char.isdigit())
            assert "mono" in legibility["keys"]["amount"]["fontFamily"].lower() or "jetbrains" in legibility["keys"]["amount"]["fontFamily"].lower()
            if item["slot"] == "header":
                assert legibility["keys"]["amount"]["fontSize"] >= 300 and legibility["keys"]["headline"]["fontSize"] >= 160 and legibility["keys"]["estimate-label"]["fontSize"] >= 88
    assert len(manifest["packs"]) == 1
    for fixture in manifest["moneyFixtures"]: assert fixture["total"] == sum(fixture["parts"])
    pack = manifest["packs"][0]; pack_path = OUT / pack["file"]
    assert pack_path.is_file() and pack["sha256"] == digest(pack_path) and pack["bytes"] == pack_path.stat().st_size
    with zipfile.ZipFile(pack_path) as archive:
        assert set(archive.namelist()) == set(pack["members"]) | {"alt-text-and-slots.json"} and archive.testzip() is None
        for member in pack["members"]: assert archive.read(member) == (OUT / member).read_bytes()
    print("C41: 8 native artboards, 4 Search derivatives, provenance, safe bounds and measured legibility verified.")


if __name__ == "__main__": main()
