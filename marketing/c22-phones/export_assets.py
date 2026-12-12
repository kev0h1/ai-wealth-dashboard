"""Export the fixture-only C22 phone round directly from production components.

This captures the final coded composition at 3x. It never enlarges a previously
captured screenshot, talks to a bank, or publishes artwork to either store.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
from urllib.parse import urlencode, urlparse
import zipfile

from PIL import Image, PngImagePlugin
from playwright.sync_api import sync_playwright
from layout_checks import check_layout

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "frontend/public/design-media/c22/phones"
SOURCE = ROOT / "frontend/app/design/marketing-phones"
PLAY_FORMAT = "android-play"
PLAY_HEADLINE_FORMAT = "android-play-headline"
PLAY_MANIFESTS = {PLAY_FORMAT: "play-manifest.json", PLAY_HEADLINE_FORMAT: "play-headline-manifest.json"}
LEGACY_FORMATS = ("iphone-63", "iphone-69", "iphone-65", "android")
SHELL_GETS = {
    "/api/cashflow/at-risk-count": {"count": 0},
    "/api/categories": [],
    "/api/preferences": {"hide_net_worth": False, "dark_mode": False},
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def catalog() -> dict:
    code = (
        'import { FORMATS, FORMAT_IDS, STORY_IDS, PACK_STORY_IDS, EXTRA_STORY_IDS, STORIES, SCENARIO } from '
        '"./frontend/app/design/marketing-phones/catalog.ts";'
        'process.stdout.write(JSON.stringify({formats:FORMATS,formatIds:FORMAT_IDS,stories:STORIES,storyIds:STORY_IDS,packStoryIds:PACK_STORY_IDS,extraStoryIds:EXTRA_STORY_IDS,scenario:SCENARIO}));'
    )
    return json.loads(subprocess.check_output(
        ["node", "--no-warnings", "--experimental-strip-types", "--input-type=module", "-e", code],
        cwd=ROOT, text=True,
    ))


def source_hashes() -> dict[str, str]:
    """Record the direct production renderers and their checked-in UI dependencies.

    Taking a complete components/lib snapshot also covers indirect imports and
    shared financial formatters without pretending a partial hand-written list
    is a transitive dependency graph.
    """
    paths = list(SOURCE.glob("*.tsx")) + list(SOURCE.glob("*.ts")) + list(SOURCE.glob("*.css"))
    for directory in (ROOT / "frontend/components", ROOT / "frontend/lib", ROOT / "shared"):
        paths.extend(p for p in directory.rglob("*") if p.is_file() and p.suffix in {".ts", ".tsx", ".css", ".json"} and "node_modules" not in p.parts)
    paths.extend([ROOT / "frontend/app/globals.css", ROOT / "frontend/package-lock.json", ROOT / "frontend/app/components/SpendPage.tsx"])
    paths.append(ROOT / "frontend/app/spend/shape/MoneyShapeHero.tsx")
    # Imported frozen pure-engine goal data is a fixture input, not an image.
    fixture_directory = ROOT / "frontend/app/design/marketing-kit/capabilities"
    paths.extend(p for p in fixture_directory.iterdir() if p.suffix in {".ts", ".json"})
    paths.extend([Path(__file__).resolve(), ROOT / "marketing/c22-phones/validate_assets.py", ROOT / "marketing/c22-phones/layout_checks.py", ROOT / "marketing/c22-phones/verify_fixture.mjs", ROOT / "marketing/c22-phones/fixture-loader.mjs", ROOT / "marketing/c22-phones/retained-asset-hashes.json"])
    return {str(p.relative_to(ROOT)): digest(p) for p in sorted(set(paths))}


def save_rgb(raw: bytes, destination: Path, provenance: dict) -> dict:
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Source", json.dumps(provenance, sort_keys=True))
    with Image.open(io.BytesIO(raw)) as image:
        assert list(image.size) == provenance["size"], (image.size, provenance["size"])
        image.convert("RGB").save(destination, pnginfo=metadata, optimize=True)
    return {**provenance, "file": destination.name, "bytes": destination.stat().st_size, "sha256": digest(destination)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3158")
    parser.add_argument("--variants", nargs="+", choices=("a", "b"), default=["a", "b"])
    play_formats = parser.add_mutually_exclusive_group()
    play_formats.add_argument("--play", dest="play_format", action="store_const", const=PLAY_FORMAT,
                              help="Export the full-height 9:16 Play set")
    play_formats.add_argument("--play-headline", dest="play_format", action="store_const", const=PLAY_HEADLINE_FORMAT,
                              help="Export the 9:16 Play set with headlines")
    args = parser.parse_args()
    assert urlparse(args.base).hostname in {"127.0.0.1", "localhost"}, "Use a local preview only"
    data = catalog()
    play_format = args.play_format
    with_headline = play_format == PLAY_HEADLINE_FORMAT
    format_ids = [play_format] if play_format else list(LEGACY_FORMATS)
    story_ids = data["packStoryIds"] if play_format else data["storyIds"]
    item_id = "C58" if with_headline else "C22"
    retained = None
    if play_format:
        retained_path = OUT / (PLAY_MANIFESTS[PLAY_FORMAT] if with_headline else "manifest.json")
        previous = json.loads(retained_path.read_text())
        retained_commit = subprocess.check_output(
            ["git", "log", "-1", "--format=%H", "--", str(retained_path.relative_to(ROOT))], cwd=ROOT, text=True,
        ).strip()
        assert retained_commit, "Retained artwork must already be committed"
        retained = {
            "file": retained_path.name, "sha256": digest(retained_path),
            "sourceFingerprint": previous["sourceFingerprint"],
            "assetCommit": retained_commit,
            "provenance": "historical; retained images have not been re-rendered from the current source",
            "assetCount": len(previous["assets"]), "packCount": len(previous["packs"]),
        }
    dependencies = source_hashes()
    source_fingerprint = hashlib.sha256(json.dumps(dependencies, sort_keys=True).encode()).hexdigest()
    OUT.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    metrics: list[dict] = []
    errors: list[str] = []
    shell_requests: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path="/usr/bin/google-chrome", headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--virtual-time-budget=4000"],
        )
        for theme in ("light", "dark"):
            context = browser.new_context(device_scale_factor=3, reduced_motion="reduce", color_scheme=theme)
            context.add_init_script("""(() => {
              const NativeDate = Date;
              const frozen = NativeDate.parse(C22_CAPTURE_DATE);
              window.Date = class extends NativeDate {
                constructor(...args) { super(...(args.length ? args : [frozen])); }
                static now() { return frozen; }
              };
            })();""".replace("C22_CAPTURE_DATE", json.dumps(data["scenario"]["asOf"] + "T09:41:00Z")))
            context.add_init_script(f"localStorage.setItem('wd_dark', '{1 if theme == 'dark' else 0}');")

            def guard(route):
                parsed = urlparse(route.request.url)
                path = parsed.path
                if path in SHELL_GETS and route.request.method == "GET":
                    shell_requests.append(path)
                    body = dict(SHELL_GETS[path]) if isinstance(SHELL_GETS[path], dict) else SHELL_GETS[path]
                    if path.endswith("preferences"):
                        body["dark_mode"] = theme == "dark"
                    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
                elif "/api/" in path:
                    errors.append(f"Unexpected API request: {route.request.method} {path}")
                    route.abort()
                elif parsed.hostname not in {"localhost", "127.0.0.1"} and parsed.scheme in {"http", "https"}:
                    errors.append(f"Unexpected external asset: {parsed.hostname}{path}")
                    route.abort()
                else:
                    route.continue_()

            context.route("**/*", guard)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            for variant in args.variants:
                for format_id in format_ids:
                    size = data["formats"][format_id]
                    page.set_viewport_size({"width": size["cssWidth"], "height": size["cssHeight"]})
                    for order, story in enumerate(story_ids, 1):
                        query = urlencode({"export": "1", "variant": variant, "format": format_id, "mode": theme, "story": story})
                        url = f"{args.base}/design/marketing-phones?{query}"
                        response = page.goto(url, wait_until="networkidle")
                        assert response and response.status == 200, url
                        page.evaluate("document.fonts.ready")
                        page.wait_for_selector("[data-c22-product]")
                        page.wait_for_selector('[data-c22-viewport-ready="true"]')
                        page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                        page.evaluate("Promise.all([...document.images].map(image => image.decode()))")
                        page.add_style_tag(content="nextjs-portal{display:none!important}")
                        target = page.locator("[data-c22-artboard]")
                        bounds = target.bounding_box()
                        assert bounds and abs(bounds["width"] - size["cssWidth"]) < .01 and abs(bounds["height"] - size["cssHeight"]) < .01, bounds
                        geometry = target.evaluate("""node => {
                          const a = node.getBoundingClientRect();
                          const frameless = !node.querySelector('[data-c22-phone]');
                          const phoneElement = node.querySelector('[data-c22-phone]') ?? node.querySelector('[data-c22-play-frame]');
                          const screen = (node.querySelector('[data-c22-screen]') ?? phoneElement).getBoundingClientRect();
                          const phone = phoneElement.getBoundingClientRect();
                          const stage = phoneElement.parentElement.getBoundingClientRect();
                          const copy = node.querySelector('[data-c22-copy]')?.getBoundingClientRect();
                          const headline = node.querySelector('[data-c22-copy] h1');
                          const headingRect = headline?.getBoundingClientRect();
                          const product = node.querySelector('[data-c22-product]');
                          const scale = product.getBoundingClientRect().width / product.clientWidth;
                          const visibleHeight = Math.max(0, Math.min(screen.bottom,a.bottom,stage.bottom)-Math.max(screen.top,a.top,stage.top));
                          const proofImages = [...node.querySelectorAll('img')].map(n=>n.getAttribute('src')).filter(s=>s && /proof-|design-media\\/c22/.test(s));
                          const rows = [...node.querySelectorAll('[data-balanced-row]')].map(row=> {
                            const content = row.querySelector('[data-row-content]');
                            if (!content) return null;
                            const r=row.getBoundingClientRect(), c=content.getBoundingClientRect();
                            return {name:row.getAttribute('data-balanced-row'),top:(c.top-r.top)/scale,bottom:(r.bottom-c.bottom)/scale};
                          }).filter(Boolean);
                          const closed = [...node.querySelectorAll('summary')].filter(el=>!el.parentElement.open)
                            .concat([...node.querySelectorAll('[data-schedule-disclosure] > button[aria-expanded="false"]')])
                            .filter(el=>el.getBoundingClientRect().height>0);
                          const disclosures = closed.map(el=>{
                            const r=el.getBoundingClientRect(), range=document.createRange();
                            range.selectNodeContents(el); const c=range.getBoundingClientRect();
                            return {label:el.innerText,top:(c.top-r.top)/scale,bottom:(r.bottom-c.bottom)/scale,height:r.height/scale};
                          });
                          return {visibleScreenRatio:visibleHeight/a.height, screenWidth:screen.width,
                            frameless,productWidth:product.clientWidth,productHeight:product.clientHeight, copyGap:copy ? phone.top-copy.bottom : null,
                            headline:headline?.textContent ?? null,
                            headlineHeightRatio:headingRect ? headingRect.height/a.height : null,
                            fullPhoneContained:phone.top>=Math.max(a.top,stage.top) && phone.bottom<=Math.min(a.bottom,stage.bottom) && phone.left>=a.left && phone.right<=a.right,
                            productScrollHeight:product.scrollHeight, productClientHeight:product.clientHeight,
                            proofImages, balancedRows:rows, disclosures, text:node.innerText};
                        }""")
                        assert not geometry["proofImages"], geometry["proofImages"]
                        if with_headline:
                            assert .80 <= geometry["visibleScreenRatio"] < .95, (variant, story, geometry)
                            assert geometry["headline"] == data["stories"][story]["headline"]
                            assert geometry["headlineHeightRatio"] <= .20 and geometry["copyGap"] >= 9.5, (variant, story, geometry)
                            assert geometry["fullPhoneContained"], (variant, story, geometry)
                        elif play_format:
                            assert not geometry["frameless"] and .95 <= geometry["visibleScreenRatio"] <= .98, (variant, format_id, story, geometry)
                            assert geometry["fullPhoneContained"], (variant, format_id, story, geometry)
                        else:
                            assert .75 <= geometry["visibleScreenRatio"] <= .905, (variant, format_id, story, geometry["visibleScreenRatio"])
                        assert geometry["productWidth"] >= 320, (format_id, geometry["productWidth"])
                        if not play_format:
                            assert geometry["copyGap"] >= 11.5, (variant, format_id, story, geometry["copyGap"])
                        if variant == "a":
                            assert geometry["fullPhoneContained"], (format_id, story, geometry)
                        assert all(abs(row["top"]-row["bottom"]) <= 1.01 for row in geometry["disclosures"]), (variant, format_id, story, geometry["disclosures"])
                        assert all(abs(row["top"]-row["bottom"]) <= 1.01 for row in geometry["balancedRows"]), (variant, format_id, story, geometry["balancedRows"])
                        assert "until 30 October" not in geometry["text"] and "Chart my spending" not in geometry["text"]
                        assert not errors, errors
                        geometry["fidelity"] = check_layout(target, format_id, story)
                        filename = f"{variant}-{format_id}-{theme}-{order:02}-{story}.png"
                        provenance = {
                            "item": item_id, "status": "design-review-only", "data": "fictional",
                            "variant": variant, "format": format_id, "theme": theme, "story": story,
                            "order": order, "size": [size["width"], size["height"]],
                            "model": size["modelLabel"], "deviceFrame": "coded illustration, not a native simulator capture",
                            "render": "direct production components at deviceScaleFactor 3, no screenshot intermediate",
                            "sourceFingerprint": source_fingerprint,
                            "persona": data["scenario"]["person"], "asOf": data["scenario"]["asOf"],
                            "period": [data["scenario"]["completedPeriodStart"], data["scenario"]["completedPeriodEnd"]] if story == "split" else [data["scenario"]["periodStart"], data["scenario"]["periodEnd"]],
                            "pack": "additional" if story in data["extraStoryIds"] else "core",
                            "alt": f"{data['stories'][story]['title']}. {data['stories'][story]['caption']}",
                        }
                        if play_format:
                            assert geometry["productWidth"] == size["viewportWidths"][variant]
                            provenance["logicalViewport"] = {"width": geometry["productWidth"], "height": geometry["productHeight"]}
                        if with_headline:
                            provenance["headline"] = data["stories"][story]["headline"]
                        records.append(save_rgb(target.screenshot(scale="device", animations="disabled"), OUT / filename, provenance))
                        metrics.append({"file": filename, **geometry})
                        print(f"Captured {filename}", flush=True)
            context.close()
        browser.close()
    assert not errors, errors
    assert dependencies == source_hashes(), "Source changed during export; capture only a settled implementation"
    packs = []
    for variant in args.variants:
        for format_id in format_ids:
            for theme in ("light", "dark"):
                selected = [r for r in records if r["variant"] == variant and r["format"] == format_id and r["theme"] == theme and r["story"] in data["packStoryIds"]]
                assert [r["story"] for r in selected] == data["packStoryIds"]
                path = OUT / f"sorted-{variant}-{format_id}-{theme}.zip"
                with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for record in selected:
                        archive.write(OUT / record["file"], record["file"])
                    archive.writestr("order-and-provenance.json", json.dumps(selected, indent=2) + "\n")
                packs.append({"file": path.name, "variant": variant, "format": format_id, "theme": theme, "members": [r["file"] for r in selected], "bytes": path.stat().st_size, "sha256": digest(path)})
    manifest = {
        "item": item_id, "status": "design-review-only", "renderScale": 3,
        "sourceFingerprint": source_fingerprint, "dependencies": dependencies,
        "formats": {key: data["formats"][key] for key in format_ids}, "scenario": data["scenario"], "order": story_ids, "packOrder": data["packStoryIds"], "extraOrder": [] if play_format else data["extraStoryIds"], "assets": records, "packs": packs,
        "shellGetStubs": sorted(set(shell_requests)), "unexpectedRequests": [],
    }
    if retained:
        manifest["retained"] = retained
        manifest["upload"] = {
            "target": "Google Play phone screenshots", "size": [1080, 1920],
            "colour": "24-bit RGB PNG, no alpha", "maxBytesExclusive": 8_000_000,
            "checkedOn": "2026-12-12" if with_headline else "2026-11-30",
            "source": "https://support.google.com/googleplay/android-developer/answer/9866151?hl=en-GB",
        }
        assert digest(retained_path) == retained["sha256"], "Retained manifest changed during export"
    (OUT / PLAY_MANIFESTS.get(play_format, "manifest.json")).write_text(json.dumps(manifest, indent=2) + "\n")
    if with_headline:
        evidence = ROOT / "frontend/.screens/c58/play-headline-export-review.json"
        evidence.parent.mkdir(parents=True, exist_ok=True)
    else:
        evidence = ROOT / "marketing/c22-phones" / ("play-export-review.json" if play_format else "export-review.json")
    evidence.write_text(json.dumps({"item": item_id, "errors": errors, "assets": metrics}, indent=2) + "\n")
    print(f"Exported {len(records)} RGB PNGs and {len(packs)} ordered ZIPs.")


if __name__ == "__main__":
    main()
