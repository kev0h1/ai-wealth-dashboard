"""Export C41's theme-independent header-band App Store artboards locally."""
import argparse
import hashlib
import io
import json
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse

from PIL import Image, ImageChops, PngImagePlugin
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "frontend/public/design-media/c41-app-store"
BASE_SOURCES = (
    "frontend/app/layout.tsx", "frontend/app/globals.css", "frontend/app/design/app-store-creative/CreativeCanvas.tsx",
    "frontend/app/design/app-store-creative/CreativeReview.tsx", "frontend/app/design/app-store-creative/catalog.ts",
    "frontend/app/design/app-store-creative/creative.module.css", "frontend/app/design/app-store-creative/page.tsx",
    "frontend/public/brand/sorted-logo-tile.svg", "marketing/c41-app-store/specs.json",
    "marketing/c41-app-store/export_assets.py", "marketing/c41-app-store/validate_assets.py",
    "marketing/c41-app-store/verify_gallery.py", "marketing/c41-app-store/verify_production.py",
)
SHELL = {"/api/cashflow/at-risk-count": {"count": 0}, "/api/categories": [], "/api/preferences": {"hide_net_worth": False, "preferencesReady": True}}
SLOTS = {"header": (3840, 1646), "search": (3840, 2560)}
SAFE = {"header": {"x": 1097, "y": 493, "width": 1646, "height": 661}, "search": {"x": 836, "y": 765, "width": 2168, "height": 1030}}
THEMES, VARIANTS = ("light", "dark"), ("a", "b", "c")
BACKGROUNDS = {"a": "#1e293b", "b": "#334155", "c": "#3c4664"}
BARS = {
    "top": {"key": "top-bar", "x": "80", "y": "70", "width": "960", "height": "135", "rx": "32", "transform": "rotate(6.86 560 137.5)", "fill": "#cbd5e1"},
    "middle": {"key": "middle-bar", "x": "460", "y": "250", "width": "1100", "height": "135", "rx": "32", "transform": "rotate(-6.84 1010 317.5)", "fill": "#94a3b8"},
    "accent": {"key": "accent-bar", "x": "220", "y": "506", "width": "1190", "height": "135", "rx": "33", "fill": "#7c3aed"},
}
OFFICIAL_TILE = ROOT / "frontend/public/brand/sorted-logo-tile.svg"


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def brand_reference():
    assert OFFICIAL_TILE.is_file(), "Missing official Sorted tile reference"
    return {"official": OFFICIAL_TILE.relative_to(ROOT).as_posix(), "officialSha256": digest(OFFICIAL_TILE), "purpose": "inspiration and context icon only; C41 artwork is hand-authored vector geometry"}


def source_paths():
    paths = [ROOT / item for item in BASE_SOURCES]; assert all(path.is_file() for path in paths), "Missing C41 capture source"
    return sorted({path.relative_to(ROOT).as_posix() for path in paths})


def png_record(raw, path, metadata):
    info = PngImagePlugin.PngInfo(); info.add_text("Source", json.dumps(metadata, sort_keys=True, separators=(",", ":")))
    info.add_text("impeccable:prompt", "Origin: local Chrome capture of native C41 theme-independent hand-authored vector header-band artwork. No generated imagery, raster UI intermediate, customer data, financial fixture, proof route, or live data.")
    image = Image.open(io.BytesIO(raw)).convert("RGB"); image.save(path, pnginfo=info, optimize=True)
    return {"file": path.name, "width": image.width, "height": image.height, "bytes": path.stat().st_size, "sha256": digest(path), **metadata}


def shape_metrics(node, artboard):
    background = artboard.evaluate("element => getComputedStyle(element).backgroundColor")
    return node.evaluate("""(element, background) => {
      const rgb = value => value.match(/\\d+(?:\\.\\d+)?/g).slice(0, 3).map(Number);
      const lum = value => rgb(value).map(channel => channel / 255).map(channel => channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4).reduce((total, channel, index) => total + channel * [.2126, .7152, .0722][index], 0);
      const fill = getComputedStyle(element).fill, a = lum(fill), b = lum(background);
      return {fill, background, contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05)};
    }""", background)


def assert_artboard(page, artboard, slot, variant=None):
    art = artboard.bounding_box(); assert art, "missing artboard box"
    variant = variant or artboard.get_attribute("data-variant"); assert slot in SLOTS and variant in VARIANTS, (slot, variant)
    assert artboard.evaluate("element => element.tagName === 'ARTICLE'")
    assert artboard.get_attribute("data-slot") == slot and artboard.get_attribute("data-variant") == variant and artboard.get_attribute("data-c41-background") == BACKGROUNDS[variant]
    colour = BACKGROUNDS[variant]
    expected_rgb = f"rgb({int(colour[1:3], 16)}, {int(colour[3:5], 16)}, {int(colour[5:7], 16)})"
    assert artboard.evaluate("element => getComputedStyle(element).backgroundColor") == expected_rgb, "Rendered background differs from the candidate colour"
    assert (artboard.get_attribute("aria-label") or "").strip() and (artboard.get_attribute("data-c41-alt") or "").strip(), "C41 artboard requires meaningful alternative text"
    assert artboard.locator("img, text, foreignObject").count() == 0 and " ".join(artboard.inner_text().split()) == "", "Native artboard must be wordless and raster-free"
    composition = artboard.locator("svg[data-c41-composition]"); assert composition.count() == 1, "C41 requires one composition SVG"
    assert artboard.locator("svg").count() == 1 and artboard.locator("rect").count() == 3, "Unexpected additional artwork"
    assert composition.get_attribute("viewBox") == "0 0 1646 661" and composition.get_attribute("preserveAspectRatio") == "xMidYMid meet"
    assert composition.locator("rect").count() == 3 and composition.locator("path, circle, ellipse, line, polygon, polyline, image, text, use").count() == 0, "C41 composition contains unexpected graphics"
    safe = SAFE[slot]; svg = composition.bounding_box(); assert svg
    svg_relative = {"x": svg["x"] - art["x"], "y": svg["y"] - art["y"], "width": svg["width"], "height": svg["height"]}
    assert svg_relative["x"] >= safe["x"] and svg_relative["y"] >= safe["y"] and svg_relative["x"] + svg_relative["width"] <= safe["x"] + safe["width"] and svg_relative["y"] + svg_relative["height"] <= safe["y"] + safe["height"], (slot, svg_relative, safe)
    boxes, metrics = [], {}
    for name, expected in BARS.items():
        node = composition.locator(f'rect[data-c41-key="{expected["key"]}"][data-c41-bar="{name}"]'); assert node.count() == 1, f"Missing {name} bar"
        for attribute, value in expected.items():
            if attribute != "key": assert node.get_attribute(attribute) == value, (name, attribute, node.get_attribute(attribute))
        box = node.bounding_box(); assert box
        relative = {"name": expected["key"], "x": box["x"] - art["x"], "y": box["y"] - art["y"], "width": box["width"], "height": box["height"]}
        assert relative["x"] >= safe["x"] and relative["y"] >= safe["y"] and relative["x"] + relative["width"] <= safe["x"] + safe["width"] and relative["y"] + relative["height"] <= safe["y"] + safe["height"], (slot, name, relative, safe)
        boxes.append(relative); metrics[name] = shape_metrics(node, artboard)
    assert len({metric["fill"] for metric in metrics.values()}) == 3 and metrics["accent"]["fill"] == "rgb(124, 58, 237)", metrics
    return boxes, {"bars": metrics, "safeAreaOccupiedByKeyBoxes": sum(item["width"] * item["height"] for item in boxes) / (safe["width"] * safe["height"])}


def add_member(archive, name, payload):
    entry = zipfile.ZipInfo(name, date_time=(2026, 12, 3, 0, 0, 0)); entry.compress_type = zipfile.ZIP_DEFLATED; archive.writestr(entry, payload)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--base", default="http://127.0.0.1:3151"); args = parser.parse_args(); parsed = urlparse(args.base)
    assert parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}, "Local preview only"
    OUT.mkdir(parents=True, exist_ok=True); source_hashes = {path: digest(ROOT / path) for path in source_paths()}; reference = brand_reference(); errors, assets = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox"]); context = browser.new_context(device_scale_factor=1, reduced_motion="reduce")
        def guard(route):
            request, url = route.request, urlparse(route.request.url)
            if url.netloc != parsed.netloc: errors.append(f"External request: {request.method} {request.url}"); route.abort()
            elif url.path in SHELL and request.method == "GET": route.fulfill(status=200, content_type="application/json", body=json.dumps(SHELL[url.path]))
            elif url.path.startswith("/api/"): errors.append(f"Unexpected API request: {request.method} {url.path}"); route.abort()
            else: route.continue_()
        context.route("**/*", guard); page = context.new_page(); page.set_default_navigation_timeout(180000)
        page.on("pageerror", lambda error: errors.append(f"Page error: {error}")); page.on("response", lambda response: errors.append(f"HTTP {response.status}: {response.url}") if response.status >= 400 else None)
        for slot, size in SLOTS.items():
            for variant in VARIANTS:
                captures = {}
                for theme in THEMES:
                    page.set_viewport_size({"width": size[0], "height": size[1]}); query = {"export": "1", "slot": slot, "variant": variant, "mode": theme}
                    response = page.goto(f"{args.base}/design/app-store-creative?{urlencode(query)}", wait_until="domcontentloaded"); assert response and response.status == 200
                    page.evaluate("document.fonts.ready"); page.locator('[data-c41-ready="true"]').wait_for(); page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"); page.add_style_tag(content="nextjs-portal{display:none!important}")
                    artboard = page.locator("[data-c41-artboard]"); box = artboard.bounding_box(); assert box and (round(box["width"]), round(box["height"])) == size, (slot, box)
                    key_boxes, metrics = assert_artboard(page, artboard, slot, variant)
                    captures[theme] = {"raw": artboard.screenshot(scale="css"), "keyBoxes": key_boxes, "metrics": metrics, "alt": artboard.get_attribute("data-c41-alt")}
                light = Image.open(io.BytesIO(captures["light"]["raw"])).convert("RGB"); dark = Image.open(io.BytesIO(captures["dark"]["raw"])).convert("RGB")
                assert ImageChops.difference(light, dark).getbbox() is None, f"Native pixels differ by review mode: {slot}/{variant}"
                data = captures["light"]
                metadata = {"slot": slot, "variant": variant, "background": BACKGROUNDS[variant], "size": list(size), "alt": data["alt"], "safe": SAFE[slot], "keyBoxes": data["keyBoxes"], "shapeMetrics": data["metrics"], "origin": "local Chrome native universal header-band artboard capture", "status": "creative-review-only", "source": "frontend/app/design/app-store-creative/CreativeCanvas.tsx", "sourceHashes": source_hashes, "brandReference": reference, "modeIndependent": True, "provenance": {"origin": "native DOM hand-authored SVG bars", "sources": source_hashes}}
                assets.append(png_record(data["raw"], OUT / f"sorted-{slot}-{variant}-{size[0]}x{size[1]}.png", metadata))
        browser.close()
    assert not errors, "\n".join(errors); derivatives = []
    for asset in assets:
        if asset["slot"] != "search": continue
        filename = f"sorted-search-{asset['variant']}-1920x1280.png"; image = Image.open(OUT / asset["file"]).convert("RGB").resize((1920, 1280), Image.Resampling.LANCZOS); raw = io.BytesIO(); image.save(raw, format="PNG")
        metadata = {key: value for key, value in asset.items() if key not in {"file", "width", "height", "bytes", "sha256", "size"}}
        metadata.update({
            "size": [1920, 1280], "derivativeOf": asset["file"],
            "safe": {key: value / 2 for key, value in asset["safe"].items()},
            "keyBoxes": [{key: value if key == "name" else value / 2 for key, value in box.items()} for box in asset["keyBoxes"]],
        })
        derivatives.append(png_record(raw.getvalue(), OUT / filename, metadata))
    assets.extend(derivatives); assets.sort(key=lambda record: record["file"]); pack = OUT / "sorted-app-store-creative-options.zip"
    with zipfile.ZipFile(pack, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for item in assets: add_member(archive, item["file"], (OUT / item["file"]).read_bytes())
        add_member(archive, "alt-text-and-slots.json", (json.dumps([{key: item[key] for key in ("file", "slot", "variant", "alt")} for item in assets], indent=2) + "\n").encode())
    manifest = {"item": "C41", "revision": "single-background-band", "specChecked": "2026-12-03", "captured": datetime.now().astimezone().date().isoformat(), "origin": "local universal header-band Chrome export", "assets": assets, "packs": [{"file": pack.name, "sha256": digest(pack), "bytes": pack.stat().st_size, "members": [item["file"] for item in assets]}], "specs": {"masters": SLOTS, "searchDerivative": [1920, 1280], "safe": SAFE, "backgrounds": BACKGROUNDS, "bars": BARS, "sourceHashes": source_hashes, "brandReference": reference}}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n"); print(f"C41: exported {len(assets)} opaque RGB universal header-band PNGs.")


if __name__ == "__main__": main()
