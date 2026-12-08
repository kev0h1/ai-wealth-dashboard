"""Validate preserved C22 downloads and the additive, current-source Play pack.

The original manifest is historical evidence. Its bytes and downloads stay
fixed; only the new Play manifest claims to match the present source.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import zipfile

from PIL import Image

from export_assets import ROOT, OUT, PLAY_FORMAT, LEGACY_FORMATS, catalog, digest, source_hashes

LEGACY_MANIFEST_SHA256 = "946bc4adf9255b17b8ef55fc3a8bc09b808e9e0ee3525725c19efde8a7eaa8cf"
LEGACY_SOURCE_FINGERPRINT = "4c6099a89b9238c86463290adf2ccdb7447e1319b00d3d81c4940b2b00dce99f"
BASELINE_SHA256 = "7cd717faf11dbfb98ffda6d77a3e37c52ad5e58d26aa55b545bc43177e8dc772"


def check_listing_copy() -> None:
    source = json.loads((ROOT / "frontend/app/design/marketing-kit/content.json").read_text())
    download = json.loads((ROOT / "frontend/public/design-media/c22/listing-copy.json").read_text())
    assert download == source["store"], "Regenerate the listing download from marketing-kit/content.json"
    limits = {"name": 30, "subtitle": 30, "promotionalText": 170, "description": 4000, "shortDescription": 80, "keywords": 100}
    for field, limit in limits.items():
        value = download[field]
        length = len(value.encode()) if field == "keywords" else len(value)
        assert value and length <= limit, f"Listing {field}: {length} > {limit} or empty"
    assert "\u2014" not in json.dumps(source, ensure_ascii=False), "Use British copy without em dashes"
    assert "connector" not in json.dumps(source["store"]).lower(), "Keep connector messaging out of published store copy pending Finexer approval"


def check_manifest(manifest: dict, data: dict, formats: list[str], stories: list[str], *, play: bool, verify_source: bool = False) -> list[dict]:
    assert manifest["item"] == "C22" and manifest["status"] == "design-review-only"
    assert manifest["renderScale"] == 3
    assert manifest["packOrder"] == data["packStoryIds"] and len(data["packStoryIds"]) == 8
    assert manifest["order"] == stories
    assert manifest["extraOrder"] == ([] if play else data["extraStoryIds"])
    fingerprint = hashlib.sha256(json.dumps(manifest["dependencies"], sort_keys=True).encode()).hexdigest()
    assert fingerprint == manifest["sourceFingerprint"], "Manifest dependency fingerprint is inconsistent"
    if play and verify_source:
        assert manifest["dependencies"] == source_hashes(), "Play export source has changed"
    expected = {
        f"{variant}-{format_id}-{theme}-{index:02}-{story}.png"
        for variant in ("a", "b") for format_id in formats
        for theme in ("light", "dark") for index, story in enumerate(stories, 1)
    }
    assert len(manifest["assets"]) == len(expected)
    assert {record["file"] for record in manifest["assets"]} == expected
    findings = []
    for record in manifest["assets"]:
        path = OUT / record["file"]
        size = data["formats"][record["format"]]
        assert record["sha256"] == digest(path) and record["bytes"] == path.stat().st_size
        assert record["sourceFingerprint"] == manifest["sourceFingerprint"]
        assert record["data"] == "fictional" and record["asOf"] == "2026-11-17"
        period = [data["scenario"]["completedPeriodStart"], data["scenario"]["completedPeriodEnd"]] if record["story"] == "split" else [data["scenario"]["periodStart"], data["scenario"]["periodEnd"]]
        assert record["period"] == period
        assert record["pack"] == ("additional" if record["story"] in data["extraStoryIds"] else "core")
        assert record["size"] == [size["width"], size["height"]]
        with Image.open(path) as image:
            image.load()
            assert image.mode == "RGB" and list(image.size) == record["size"]
            assert "transparency" not in image.info and "A" not in image.getbands()
            embedded = json.loads(image.info["Source"])
            assert all(embedded[key] == value for key, value in record.items() if key not in {"file", "bytes", "sha256"})
        header = path.read_bytes()[:29]
        assert header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR"
        assert header[24:26] == bytes([8, 2]), "PNG must use 8-bit RGB, without alpha"
        if play:
            assert record["format"] == PLAY_FORMAT and record["size"] == [1080, 1920]
            assert record["bytes"] < 8_000_000, (record["file"], "8 MB upload limit")
            assert record["story"] in data["packStoryIds"] and record["pack"] == "core"
        findings.append({"file": record["file"], "size": record["size"], "mode": "RGB", "bitDepth": 8,
                         "colourType": 2, "alpha": False, "bytes": record["bytes"], "sha256": record["sha256"]})
    assert len(manifest["packs"]) == 4 * len(formats)
    expected_packs = {f"sorted-{variant}-{format_id}-{theme}.zip" for variant in ("a", "b") for format_id in formats for theme in ("light", "dark")}
    assert {pack["file"] for pack in manifest["packs"]} == expected_packs
    for pack in manifest["packs"]:
        path = OUT / pack["file"]
        assert pack["sha256"] == digest(path) and pack["bytes"] == path.stat().st_size
        assert len(pack["members"]) == len(data["packStoryIds"])
        with zipfile.ZipFile(path) as archive:
            assert archive.testzip() is None
            assert archive.namelist() == pack["members"] + ["order-and-provenance.json"]
            order = json.loads(archive.read("order-and-provenance.json"))
            assert [item["story"] for item in order] == data["packStoryIds"]
            assert [item["file"] for item in order] == pack["members"]
            assert all(item["theme"] == pack["theme"] and item["format"] == pack["format"] and item["variant"] == pack["variant"] for item in order)
            for item in order:
                assert archive.read(item["file"]) == (OUT / item["file"]).read_bytes()
                assert item == next(record for record in manifest["assets"] if record["file"] == item["file"])
    assert manifest["unexpectedRequests"] == []
    return findings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--current-source", action="store_true", help="Also require current capture dependencies; use for C22 export/release verification")
    args = parser.parse_args()
    check_listing_copy()
    data = catalog()
    baseline_path = ROOT / "marketing/c22-phones/retained-asset-hashes.json"
    assert digest(baseline_path) == BASELINE_SHA256, "Pinned marketing preservation baseline changed"
    baseline = json.loads(baseline_path.read_text())
    assert len(baseline["assets"]) == 707
    assert baseline["authorisedChanges"] == []
    preserved = {path: sha for path, sha in baseline["assets"].items() if path not in baseline["authorisedChanges"]}
    assert all((ROOT / path).is_file() and digest(ROOT / path) == sha for path, sha in preserved.items()), "Existing marketing artwork changed"
    legacy_path = OUT / "manifest.json"
    legacy = json.loads(legacy_path.read_text())
    play = json.loads((OUT / "play-manifest.json").read_text())
    retained = play["retained"]
    assert retained["file"] == "manifest.json"
    assert retained["sha256"] == digest(legacy_path) == LEGACY_MANIFEST_SHA256
    assert retained["sourceFingerprint"] == legacy["sourceFingerprint"] == LEGACY_SOURCE_FINGERPRINT
    assert retained["sourceFingerprint"] != play["sourceFingerprint"]
    assert retained["assetCount"] == 144 and retained["packCount"] == 16
    assert retained["provenance"].startswith("historical;")
    original_manifest = subprocess.check_output(
        ["git", "show", f"{retained['assetCommit']}:frontend/public/design-media/c22/phones/manifest.json"], cwd=ROOT,
    )
    assert hashlib.sha256(original_manifest).hexdigest() == retained["sha256"], "Retained manifest differs from its recorded Git version"
    old_findings = check_manifest(legacy, data, list(LEGACY_FORMATS), data["storyIds"], play=False)
    new_findings = check_manifest(play, data, [PLAY_FORMAT], data["packStoryIds"], play=True, verify_source=args.current_source)
    assert len(old_findings) == 144 and len(new_findings) == 32
    assert play["upload"]["size"] == [1080, 1920]
    assert play["upload"]["maxBytesExclusive"] == 8_000_000
    assert set(path.name for path in OUT.glob("*.png")) == {row["file"] for row in old_findings + new_findings}
    assert set(path.name for path in OUT.glob("*.zip")) == {row["file"] for row in legacy["packs"] + play["packs"]}
    subprocess.run(["node", "--no-warnings", "--experimental-loader", "../marketing/c22-phones/fixture-loader.mjs", "../marketing/c22-phones/verify_fixture.mjs"], cwd=ROOT / "frontend", check=True)
    evidence = {"item": "C22", "status": "passed", "currentSourceVerified": args.current_source, "retained": retained,
                "originalAssetsPreserved": len(preserved), "authorisedChangedFiles": baseline["authorisedChanges"],
                "retainedPhoneAssetsVerified": len(old_findings), "retainedPhonePacksVerified": len(legacy["packs"]),
                "playSourceFingerprint": play["sourceFingerprint"], "playAssets": new_findings,
                "playPackCount": len(play["packs"]), "uploadOrder": play["packOrder"], "unexpectedRequests": []}
    if args.current_source:
        (ROOT / "marketing/c22-phones/play-validation.json").write_text(json.dumps(evidence, indent=2) + "\n")
    profile = "current-source" if args.current_source else "manifest-provenance"
    print(f"C22 phones: 707 existing marketing files unchanged; 32 {profile} Play PNGs/4 ordered ZIPs, exact 1080x1920, 24-bit/no alpha, each under 8 MB.")


if __name__ == "__main__":
    main()
