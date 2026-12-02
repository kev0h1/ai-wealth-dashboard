"""Export C41 brand-headline App Store artboards from the local preview only."""
import argparse
import hashlib
import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse

from PIL import Image, PngImagePlugin
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "frontend/public/design-media/c41-app-store"
BASE_SOURCES = (
    "frontend/app/layout.tsx", "frontend/app/globals.css",
    "frontend/app/design/app-store-creative/CreativeCanvas.tsx", "frontend/app/design/app-store-creative/CreativeReview.tsx",
    "frontend/app/design/app-store-creative/catalog.ts", "frontend/app/design/app-store-creative/creative.module.css", "frontend/app/design/app-store-creative/page.tsx",
    "frontend/public/design/sorted-website/assets/sorted-logo-light.svg", "frontend/public/design/sorted-website/assets/sorted-logo-dark.svg",
    "frontend/public/design-media/c41-app-store/brand-mark-light.svg", "frontend/public/design-media/c41-app-store/brand-mark-dark.svg",
    "marketing/c41-app-store/specs.json", "marketing/c41-app-store/export_assets.py", "marketing/c41-app-store/validate_assets.py", "marketing/c41-app-store/verify_gallery.py", "marketing/c41-app-store/verify_production.py",
)
SHELL = {"/api/cashflow/at-risk-count": {"count": 0}, "/api/categories": [], "/api/preferences": {"hide_net_worth": False, "preferencesReady": True}}
SLOTS = {"header": (3840, 1646), "search": (3840, 2560)}
SAFE = {"header": {"x": 1097, "y": 493, "width": 1646, "height": 661}, "search": {"x": 836, "y": 765, "width": 2168, "height": 1030}}
THEMES, VARIANTS = ("light", "dark"), ("a", "b", "c")
REQUIRED_KEYS = ("headline", "brand-name", "supporting", "brand-mark")
COPY = {
    "a": {"headline": "Your money.", "brand-name": "Sorted.", "supporting": "Spending. Bills. Plans."},
    "b": {"headline": "Money makes more sense.", "brand-name": "Sorted", "supporting": "Spending. Bills. Plans."},
    "c": {"headline": "Your money. Made clearer.", "brand-name": "Sorted", "supporting": "Spending. Bills. Plans."},
}
BRAND_SVGS = {theme: {"official": ROOT / f"frontend/public/design/sorted-website/assets/sorted-logo-{theme}.svg", "cropped": ROOT / f"frontend/public/design-media/c41-app-store/brand-mark-{theme}.svg"} for theme in THEMES}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalised_brand_svg(path: Path) -> str:
    """Ignore only the permitted crop attributes when comparing source artwork."""
    return re.sub(r'\s(?:viewBox|width|height)=(?:"[^"]*"|\'[^\']*\')', "", path.read_text(), count=3)


def brand_provenance() -> dict:
    records = {}
    for theme, paths in BRAND_SVGS.items():
        official, cropped = paths["official"], paths["cropped"]
        assert official.is_file() and cropped.is_file(), f"Missing {theme} brand SVG"
        crop = cropped.read_text()
        assert re.search(r'viewBox=(?:"|\')220 220 580 560(?:"|\')', crop)
        assert re.search(r'width=(?:"|\')580(?:"|\')', crop) and re.search(r'height=(?:"|\')560(?:"|\')', crop)
        assert normalised_brand_svg(official) == normalised_brand_svg(cropped), "Brand SVG geometry or colour changed"
        records[theme] = {"official": official.relative_to(ROOT).as_posix(), "officialSha256": digest(official), "cropped": cropped.relative_to(ROOT).as_posix(), "croppedSha256": digest(cropped), "viewBox": "220 220 580 560", "dimensions": [580, 560]}
    return records


def source_paths() -> list[str]:
    paths = [ROOT / item for item in BASE_SOURCES]
    assert all(path.is_file() for path in paths), "Missing C41 capture source"
    return sorted({path.relative_to(ROOT).as_posix() for path in paths})


def png_record(raw: bytes, path: Path, metadata: dict) -> dict:
    info = PngImagePlugin.PngInfo(); info.add_text("Source", json.dumps(metadata, sort_keys=True, separators=(",", ":")))
    info.add_text("impeccable:prompt", "Origin: local Chrome capture of native C41 brand-headline artwork. No generated imagery, raster UI intermediate, customer data, financial fixture, proof route, or live data.")
    image = Image.open(io.BytesIO(raw)).convert("RGB"); image.save(path, pnginfo=info, optimize=True)
    return {"file": path.name, "width": image.width, "height": image.height, "bytes": path.stat().st_size, "sha256": digest(path), **metadata}


def text_value(node) -> str:
    return " ".join(node.inner_text().split())


def assert_artboard(page, artboard, slot: str, variant: str | None = None, theme: str | None = None) -> tuple[list[dict], dict]:
    art = artboard.bounding_box(); assert art, "missing artboard box"
    variant = variant or artboard.get_attribute("data-variant"); theme = theme or artboard.get_attribute("data-theme")
    assert variant in COPY and theme in THEMES, (variant, theme)
    safe = SAFE[slot]; nodes = artboard.locator("[data-c41-key]"); names = [nodes.nth(index).get_attribute("data-c41-key") for index in range(nodes.count())]
    assert sorted(names) == sorted(REQUIRED_KEYS), f"C41 key contract: {names}"
    assert artboard.locator("img:not([data-c41-brand-image])").count() == 0, "C41 artwork must not use raster UI"
    assert not re.search(r"[£$€]|\b\d+\b|\b(adviser|advisor)\b|\b20\d{2}\b", text_value(artboard).lower()), "C41 art must contain no financial fixture, date or adviser wording"
    boxes, metrics = [], {}
    for name in REQUIRED_KEYS:
        node = artboard.locator(f'[data-c41-key="{name}"]'); box = node.bounding_box(); assert box, f"key {name} is hidden"
        relative = {"name": name, "x": box["x"] - art["x"], "y": box["y"] - art["y"], "width": box["width"], "height": box["height"]}
        assert relative["x"] >= safe["x"] and relative["y"] >= safe["y"] and relative["x"] + relative["width"] <= safe["x"] + safe["width"] and relative["y"] + relative["height"] <= safe["y"] + safe["height"], (slot, relative, safe)
        if name != "brand-mark":
            assert text_value(node) == COPY[variant][name], (variant, name, text_value(node))
            metric = node.evaluate("""element => { const style = getComputedStyle(element); const range = document.createRange(); range.selectNodeContents(element); const ink = range.getBoundingClientRect(); const rgb = value => value.match(/\\d+(?:\\.\\d+)?/g).slice(0, 3).map(Number); const lum = value => rgb(value).map(channel => channel / 255).map(channel => channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4).reduce((total, channel, index) => total + channel * [.2126, .7152, .0722][index], 0); const color = style.color, background = getComputedStyle(element.closest('[data-c41-artboard]')).backgroundColor; const a = lum(color), b = lum(background); return {text: element.innerText, fontSize: Number.parseFloat(style.fontSize), fontFamily: style.fontFamily, color, background, contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05), ink: {x: ink.x, y: ink.y, width: ink.width, height: ink.height}}; }""")
            metric["ink"] = {k: round(v - art[k] if k in {"x", "y"} else v, 2) for k, v in metric["ink"].items()}
            assert metric["ink"]["width"] > 0 and metric["ink"]["height"] > 0 and metric["fontSize"] > 0 and metric["contrast"] >= 4.5, f"not legible: {name}"
            ink = metric["ink"]; assert ink["x"] >= safe["x"] and ink["y"] >= safe["y"] and ink["x"] + ink["width"] <= safe["x"] + safe["width"] and ink["y"] + ink["height"] <= safe["y"] + safe["height"], (slot, name, ink)
            assert node.evaluate("element => element.scrollWidth <= element.clientWidth"), (slot, name, "text overflow"); metrics[name] = metric
        boxes.append(relative)
    brand = artboard.locator('[data-c41-key="brand-mark"] [data-c41-brand-image]'); assert brand.count() == 1, "brand mark must contain exactly one marked SVG image"
    native_brand = brand.evaluate("""image => ({src: image.currentSrc, naturalWidth: image.naturalWidth, naturalHeight: image.naturalHeight, width: image.getBoundingClientRect().width, height: image.getBoundingClientRect().height})""")
    assert urlparse(native_brand["src"]).path == f"/design-media/c41-app-store/brand-mark-{theme}.svg" and native_brand["naturalWidth"] == 580 and native_brand["naturalHeight"] == 560, native_brand
    metrics["brand-mark"] = {"nativeBrand": native_brand}
    assert metrics["headline"]["fontSize"] >= 152 and metrics["supporting"]["fontSize"] >= 88 and metrics["brand-name"]["fontSize"] >= 104, metrics
    if variant == "a": assert metrics["brand-name"]["fontSize"] >= 240, metrics["brand-name"]
    for index, left in enumerate(boxes):
        for right in boxes[index + 1:]: assert min(left["x"] + left["width"], right["x"] + right["width"]) <= max(left["x"], right["x"]) or min(left["y"] + left["height"], right["y"] + right["height"]) <= max(left["y"], right["y"]), f"overlap: {left['name']} / {right['name']}"
    return boxes, {"keys": metrics, "safeAreaOccupiedByKeyBoxes": sum(item["width"] * item["height"] for item in boxes) / (safe["width"] * safe["height"])}


def add_member(archive, name: str, payload: bytes) -> None:
    entry = zipfile.ZipInfo(name, date_time=(2026, 12, 2, 0, 0, 0)); entry.compress_type = zipfile.ZIP_DEFLATED; archive.writestr(entry, payload)


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--base", default="http://127.0.0.1:3151"); args = parser.parse_args(); parsed = urlparse(args.base)
    assert parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}, "Local preview only"
    OUT.mkdir(parents=True, exist_ok=True); source_hashes = {path: digest(ROOT / path) for path in source_paths()}; brand = brand_provenance(); errors, assets = [], []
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
                for theme in THEMES:
                    page.set_viewport_size({"width": size[0], "height": size[1]}); query = {"export": "1", "slot": slot, "variant": variant, "mode": theme}
                    response = page.goto(f"{args.base}/design/app-store-creative?{urlencode(query)}", wait_until="domcontentloaded"); assert response and response.status == 200
                    page.evaluate("document.fonts.ready"); page.evaluate("Promise.all([...document.images].map(image => image.decode()))"); page.locator('[data-c41-ready="true"]').wait_for(); page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"); page.add_style_tag(content="nextjs-portal{display:none!important}")
                    artboard = page.locator("[data-c41-artboard]"); box = artboard.bounding_box(); assert box and (round(box["width"]), round(box["height"])) == size, (slot, box)
                    key_boxes, legibility = assert_artboard(page, artboard, slot, variant, theme)
                    metadata = {"slot": slot, "variant": variant, "theme": theme, "size": list(size), "alt": artboard.get_attribute("data-c41-alt"), "safe": SAFE[slot], "keyBoxes": key_boxes, "legibility": legibility, "origin": "local Chrome native brand-headline artboard capture", "status": "creative-review-only", "source": "frontend/app/design/app-store-creative/CreativeCanvas.tsx", "sourceHashes": source_hashes, "brandSVG": brand[theme], "provenance": {"origin": "native DOM text and approved SVG brand mark capture", "sources": source_hashes}}
                    assets.append(png_record(artboard.screenshot(scale="css"), OUT / f"sorted-{slot}-{variant}-{theme}-{size[0]}x{size[1]}.png", metadata))
        browser.close()
    assert not errors, "\n".join(errors); derivatives = []
    for asset in assets:
        if asset["slot"] != "search": continue
        filename = f"sorted-search-{asset['variant']}-{asset['theme']}-1920x1280.png"; image = Image.open(OUT / asset["file"]).convert("RGB").resize((1920, 1280), Image.Resampling.LANCZOS); raw = io.BytesIO(); image.save(raw, format="PNG")
        metadata = {key: value for key, value in asset.items() if key not in {"file", "width", "height", "bytes", "sha256", "size"}}; metadata.update({"size": [1920, 1280], "derivativeOf": asset["file"], "safe": {key: value / 2 for key, value in asset["safe"].items()}, "keyBoxes": [{key: value if key == "name" else value / 2 for key, value in box.items()} for box in asset["keyBoxes"]]})
        metadata["legibility"] = json.loads(json.dumps(asset["legibility"]))
        for name, metric in metadata["legibility"]["keys"].items():
            if name == "brand-mark": metric["nativeBrand"] = {key: value / 2 if key in {"width", "height"} else value for key, value in metric["nativeBrand"].items()}
            else: metric["fontSize"] /= 2; metric["ink"] = {key: value / 2 for key, value in metric["ink"].items()}
        derivatives.append(png_record(raw.getvalue(), OUT / filename, metadata))
    assets.extend(derivatives); assets.sort(key=lambda record: record["file"]); pack = OUT / "sorted-app-store-creative-options.zip"
    with zipfile.ZipFile(pack, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for item in assets: add_member(archive, item["file"], (OUT / item["file"]).read_bytes())
        add_member(archive, "alt-text-and-slots.json", (json.dumps([{key: item[key] for key in ("file", "slot", "variant", "theme", "alt")} for item in assets], indent=2) + "\n").encode())
    manifest = {"item": "C41", "revision": "brand-headline", "specChecked": "2026-12-02", "captured": datetime.now().astimezone().date().isoformat(), "origin": "local brand-headline Chrome export", "assets": assets, "packs": [{"file": pack.name, "sha256": digest(pack), "bytes": pack.stat().st_size, "members": [item["file"] for item in assets]}], "specs": {"masters": SLOTS, "searchDerivative": [1920, 1280], "safe": SAFE, "sourceHashes": source_hashes, "officialBrandSVGs": brand}}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n"); print(f"C41: exported {len(assets)} opaque RGB brand-headline PNGs.")


if __name__ == "__main__": main()
