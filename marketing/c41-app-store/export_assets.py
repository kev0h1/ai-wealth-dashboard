"""Export C41 with only the Header icon removed and prove all preserved pixels."""
import argparse, hashlib, io, json, subprocess, zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse
from PIL import Image, ImageChops, PngImagePlugin
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]; OUT = ROOT / "frontend/public/design-media/c41-app-store"; REVIEW = ROOT / ".impeccable/review/c41"
BASE_SOURCES = ("frontend/app/layout.tsx", "frontend/app/globals.css", "frontend/app/design/app-store-creative/CreativeCanvas.tsx", "frontend/app/design/app-store-creative/CreativeReview.tsx", "frontend/app/design/app-store-creative/catalog.ts", "frontend/app/design/app-store-creative/creative.module.css", "frontend/app/design/app-store-creative/page.tsx", "frontend/public/brand/sorted-logo-tile.svg", "frontend/public/design-media/c41-app-store/brand-icon.svg", "marketing/c41-app-store/layout-reference.json", "marketing/c41-app-store/specs.json", "marketing/c41-app-store/export_assets.py", "marketing/c41-app-store/validate_assets.py", "marketing/c41-app-store/verify_gallery.py", "marketing/c41-app-store/verify_production.py")
SHELL = {"/api/cashflow/at-risk-count": {"count": 0}, "/api/categories": [], "/api/preferences": {"hide_net_worth": False, "preferencesReady": True}}
SLOTS = {"header": (3840, 1646), "search": (3840, 2560)}; SAFE = {"header": {"x": 1097, "y": 493, "width": 1646, "height": 661}, "search": {"x": 836, "y": 765, "width": 2168, "height": 1030}}
THEMES, VARIANTS = ("light", "dark"), ("a", "b", "c")
BACKGROUNDS = {"a": "#1e293b", "b": "#334155", "c": "#3c4664"}; PALETTES = {"a": {"field": "#28374c", "deep": "#374a60", "line": "#425366"}, "b": {"field": "#3d4f66", "deep": "#4c627a", "line": "#576b80"}, "c": {"field": "#465475", "deep": "#556789", "line": "#60708f"}}
REFERENCE = json.loads((ROOT / "marketing/c41-app-store/layout-reference.json").read_text())

def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def source_paths():
    paths = [ROOT / item for item in BASE_SOURCES]; assert all(p.is_file() for p in paths), "Missing C41 capture source"
    return sorted(p.relative_to(ROOT).as_posix() for p in paths)
def official_provenance():
    icon = REFERENCE["icon"]; official, copied = ROOT / icon["official"], ROOT / icon["copy"]
    assert official.read_bytes() == copied.read_bytes() and digest(official) == icon["sha256"], "Original icon bytes changed"
    return {"reference": "marketing/c41-app-store/layout-reference.json", "official": icon["official"], "copy": icon["copy"], "sha256": icon["sha256"], "purpose": "frozen original icon and layout provenance"}
def png_record(raw, path, metadata):
    info = PngImagePlugin.PngInfo(); info.add_text("Source", json.dumps(metadata, sort_keys=True, separators=(",", ":"))); info.add_text("impeccable:prompt", "Origin: local Chrome capture of C41. Only the Header icon is removed from the accepted composition; surrounding geometry and all palette values are preserved. Search Results pixels are unchanged.")
    image = Image.open(io.BytesIO(raw)).convert("RGB"); image.save(path, pnginfo=info, optimize=True)
    return {"file": path.name, "width": image.width, "height": image.height, "bytes": path.stat().st_size, "sha256": digest(path), **metadata}
def contained(box, safe): return box["x"] >= safe["x"] and box["y"] >= safe["y"] and box["x"] + box["width"] <= safe["x"] + safe["width"] and box["y"] + box["height"] <= safe["y"] + safe["height"]

def assert_artboard(page, artboard, slot, variant=None, reference=False):
    art = artboard.bounding_box(); assert art; variant = variant or artboard.get_attribute("data-variant")
    expected_background = REFERENCE["originalPalette"]["background"] if reference else BACKGROUNDS[variant]
    assert artboard.evaluate("e => e.tagName === 'ARTICLE'") and artboard.get_attribute("data-slot") == slot and artboard.get_attribute("data-variant") == variant and artboard.get_attribute("data-c41-background") == expected_background
    assert (artboard.get_attribute("data-c41-reference") == "true") == reference, "Reference marker disagrees with export mode"
    assert bool(artboard.get_attribute("aria-label")) and bool(artboard.get_attribute("data-c41-alt")) and " ".join(artboard.inner_text().split()) == ""
    icon_count = 1 if slot == "search" else 0
    assert artboard.locator("img").count() == icon_count and artboard.locator("img[data-c41-brand-image]").count() == icon_count and artboard.locator("text,foreignObject").count() == 0
    svg = artboard.locator("svg[data-c41-composition]"); assert svg.count() == 1 and artboard.locator("svg").count() == 1
    field = REFERENCE["field"]; assert svg.get_attribute("viewBox") == field["viewBox"] and svg.get_attribute("preserveAspectRatio") == field["preserveAspectRatio"]
    svg_box = svg.bounding_box(); assert svg_box and round(svg_box["width"]) == round(art["width"]) and round(svg_box["height"]) == round(art["height"]), "Composition must cover the original full canvas"
    groups = svg.locator(":scope > g"); assert groups.count() == len(field["groups"]) and svg.locator("rect").count() == 10
    palette = REFERENCE["originalPalette"] if reference else {"background": BACKGROUNDS[variant], **PALETTES[variant]}
    for index, frozen in enumerate(field["groups"]):
        group = groups.nth(index); actual = group.evaluate("e => Object.fromEntries([...e.attributes].map(a => [a.name, a.value]))")
        assert {k: v for k, v in actual.items() if not k.startswith("data-")} == frozen["attributes"]
        computed = group.evaluate("e => ({fill:getComputedStyle(e).fill, stroke:getComputedStyle(e).stroke})")
        colour_name = ("field", "deep", "line")[index]
        expected_colour = palette[colour_name]
        expected_rgb = f"rgb({int(expected_colour[1:3], 16)}, {int(expected_colour[3:5], 16)}, {int(expected_colour[5:7], 16)})"
        assert (computed["stroke"] if index == 2 else computed["fill"]) == expected_rgb, (index, computed, expected_rgb)
        rects = group.locator(":scope > rect"); assert rects.count() == len(frozen["rectangles"])
        for rect_index, attrs in enumerate(frozen["rectangles"]):
            actual = rects.nth(rect_index).evaluate("e => Object.fromEntries([...e.attributes].filter(a => !a.name.startsWith('data-')).map(a => [a.name, a.value]))")
            assert actual == attrs, (index, rect_index, actual)
    keys, icon, occupied = [], None, 0
    assert artboard.locator('[data-c41-key="brand-mark"]').count() == icon_count
    if slot == "search":
        brand = artboard.locator('[data-c41-key="brand-mark"] [data-c41-brand-image]')
        icon = brand.evaluate("i => { const r = i.getBoundingClientRect(); return {src:i.currentSrc,naturalWidth:i.naturalWidth,naturalHeight:i.naturalHeight,box:{x:r.x,y:r.y,width:r.width,height:r.height}}; }")
        assert urlparse(icon["src"]).path == "/design-media/c41-app-store/brand-icon.svg" and [icon["naturalWidth"], icon["naturalHeight"]] == REFERENCE["icon"]["naturalSize"]
        expected = REFERENCE["icon"]["boxes"][slot]; relative = {k: round(icon["box"][k] - art[k], 2) if k in {"x", "y"} else round(icon["box"][k], 2) for k in ("x", "y", "width", "height")}
        assert relative == expected and contained(relative, SAFE[slot]), (relative, expected)
        keys = [{"name": "brand-mark", **relative}]
        occupied = relative["width"] * relative["height"] / (SAFE[slot]["width"] * SAFE[slot]["height"])
    background = artboard.evaluate("e => getComputedStyle(e).backgroundColor")
    channels = [int(expected_background[index:index + 2], 16) for index in (1, 3, 5)]
    assert background == f"rgb({channels[0]}, {channels[1]}, {channels[2]})", "Rendered background differs from the selected palette"
    return keys, {"icon": icon, "computedBackground": background, "safeAreaOccupiedByKeyBoxes": occupied}

def frozen_bytes(path, commit=None): return subprocess.run(["git", "show", f"{commit or REFERENCE['commit']}:{path}"], cwd=ROOT, check=True, stdout=subprocess.PIPE).stdout

def compare_pixels(original, current, slot, background):
    original, current = original.convert("RGB"), current.convert("RGB")
    assert original.size == current.size
    difference = ImageChops.difference(original, current); changed = difference.getbbox()
    result = {"originalRgbSha256": hashlib.sha256(original.tobytes()).hexdigest(), "restoredRgbSha256": hashlib.sha256(current.tobytes()).hexdigest(), "differenceBounds": list(changed) if changed else None}
    if slot == "header":
        allowed = tuple(REFERENCE["headerRemoval"]["allowedBounds"])
        assert changed and changed[0] >= allowed[0] and changed[1] >= allowed[1] and changed[2] <= allowed[2] and changed[3] <= allowed[3], f"Header changed outside its removed icon: {changed}"
        outside = difference.copy(); outside.paste((0, 0, 0), allowed)
        assert outside.getbbox() is None, "Surrounding Header pixels changed"
        rgb = tuple(int(background[index:index + 2], 16) for index in (1, 3, 5))
        assert current.crop(allowed).getextrema() == tuple((value, value) for value in rgb), "Removed icon must expose the unchanged background"
        result.update({"allowedBounds": list(allowed), "outsideDifferencePixels": 0, "removedAreaIsBackground": True})
    else:
        assert changed is None, "Search Results pixels changed"
        result["differencePixels"] = 0
    return result

def accepted_proof(asset, image):
    baseline = REFERENCE["acceptedBaseline"]
    frozen = next(item for item in baseline["assets"] if item["file"] == asset["file"])
    payload = frozen_bytes("frontend/public/design-media/c41-app-store/" + asset["file"], baseline["commit"])
    assert hashlib.sha256(payload).hexdigest() == frozen["sha256"]
    original = Image.open(io.BytesIO(payload)).convert("RGB")
    assert hashlib.sha256(original.tobytes()).hexdigest() == frozen["rgbSha256"]
    return {"baselineSha256": frozen["sha256"], **compare_pixels(original, image, asset["slot"], asset["background"])}
def add_member(archive, name, payload):
    entry = zipfile.ZipInfo(name, date_time=(2026, 12, 3, 0, 0, 0)); entry.compress_type = zipfile.ZIP_DEFLATED; archive.writestr(entry, payload)

def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--base", default="http://127.0.0.1:3151"); args = parser.parse_args(); parsed = urlparse(args.base); assert parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
    assert hashlib.sha256(frozen_bytes(REFERENCE["source"])).hexdigest() == REFERENCE["sourceSha256"] and hashlib.sha256(frozen_bytes(REFERENCE["cssSource"])).hexdigest() == REFERENCE["cssSha256"], "Pinned original source changed"
    baseline = REFERENCE["acceptedBaseline"]
    assert hashlib.sha256(frozen_bytes(baseline["manifest"], baseline["commit"])).hexdigest() == baseline["manifestSha256"]
    OUT.mkdir(parents=True, exist_ok=True); REVIEW.mkdir(parents=True, exist_ok=True); hashes = {p: digest(ROOT / p) for p in source_paths()}; provenance = official_provenance(); errors, assets, proof = [], [], {"reference": REFERENCE["commit"], "acceptedBaseline": baseline["commit"], "slots": {}, "assets": {}}
    with sync_playwright() as pw:
      browser = pw.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox"]); context = browser.new_context(device_scale_factor=1, reduced_motion="reduce")
      def guard(route):
        request, url = route.request, urlparse(route.request.url)
        if url.netloc != parsed.netloc: errors.append(f"External request: {request.url}"); route.abort()
        elif url.path in SHELL and request.method == "GET": route.fulfill(status=200, content_type="application/json", body=json.dumps(SHELL[url.path]))
        elif url.path.startswith("/api/"): errors.append(f"Unexpected API: {request.url}"); route.abort()
        else: route.continue_()
      context.route("**/*", guard); page = context.new_page(); page.set_default_navigation_timeout(180000)
      page.on("pageerror", lambda error: errors.append(f"Page error: {error}")); page.on("response", lambda response: errors.append(f"HTTP {response.status}: {response.url}") if response.status >= 400 else None)
      def capture(slot, variant, mode, reference=False):
        size = SLOTS[slot]; page.set_viewport_size({"width":size[0],"height":size[1]}); query={"export":"1","slot":slot,"variant":variant,"mode":mode}; query.update({"reference":"1"} if reference else {})
        response=page.goto(f"{args.base}/design/app-store-creative?{urlencode(query)}", wait_until="domcontentloaded"); assert response and response.status == 200; page.locator('[data-c41-ready="true"]').wait_for(); page.evaluate("document.fonts.ready"); page.evaluate("Promise.all([...document.images].map(i => i.decode()))"); page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        board=page.locator("[data-c41-artboard]"); boxes, metrics=assert_artboard(page,board,slot,variant,reference); return board.screenshot(scale="css"), boxes, metrics, board.get_attribute("data-c41-alt")
      for slot in SLOTS:
        raw, _, _, _ = capture(slot,"a","dark",True); golden=frozen_bytes(REFERENCE["goldens"][slot]["path"]); assert hashlib.sha256(golden).hexdigest() == REFERENCE["goldens"][slot]["sha256"]
        frozen=Image.open(io.BytesIO(golden)).convert("RGB"); restored=Image.open(io.BytesIO(raw)).convert("RGB")
        (REVIEW/f"original-{slot}.png").write_bytes(golden); (REVIEW/f"restored-{slot}.png").write_bytes(raw); proof["slots"][slot]={"goldenSha256":digest(REVIEW/f"original-{slot}.png"),**compare_pixels(frozen,restored,slot,REFERENCE["originalPalette"]["background"])}
      for slot,size in SLOTS.items():
       for variant in VARIANTS:
        captures={}
        for mode in THEMES: captures[mode]=capture(slot,variant,mode)
        assert ImageChops.difference(Image.open(io.BytesIO(captures["light"][0])).convert("RGB"),Image.open(io.BytesIO(captures["dark"][0])).convert("RGB")).getbbox() is None
        raw,boxes,metrics,alt=captures["light"]; meta={"slot":slot,"variant":variant,"background":BACKGROUNDS[variant],"palette":PALETTES[variant],"size":list(size),"alt":alt,"safe":SAFE[slot],"keyBoxes":boxes,"layoutMetrics":metrics,"sourceHashes":hashes,"frozenLayout":REFERENCE,"iconProvenance":provenance,"modeIndependent":True,"origin":"local Chrome capture; Header icon removed, surrounding composition preserved"}; assets.append(png_record(raw,OUT/f"sorted-{slot}-{variant}-{size[0]}x{size[1]}.png",meta))
      browser.close()
    assert not errors, errors
    for asset in list(assets):
      if asset["slot"] == "search":
       im=Image.open(OUT/asset["file"]).convert("RGB").resize((1920,1280),Image.Resampling.LANCZOS); raw=io.BytesIO(); im.save(raw,format="PNG"); meta={k:v for k,v in asset.items() if k not in {"file","width","height","bytes","sha256","size"}}; icon=dict(meta["layoutMetrics"]["icon"]); icon["box"]={k:(v/2 if k in {"x","y","width","height"} else v) for k,v in icon["box"].items()}; meta["layoutMetrics"]={**meta["layoutMetrics"],"icon":icon}; meta.update({"size":[1920,1280],"derivativeOf":asset["file"],"safe":{k:v/2 for k,v in asset["safe"].items()},"keyBoxes":[{k:v if k=="name" else v/2 for k,v in b.items()} for b in asset["keyBoxes"]]}); assets.append(png_record(raw.getvalue(),OUT/f"sorted-search-{asset['variant']}-1920x1280.png",meta))
    for asset in assets:
      with Image.open(OUT/asset["file"]) as image: proof["assets"][asset["file"]] = accepted_proof(asset, image)
    proof.update({"item":"C41","revision":"header-without-icon","sourceHashes":hashes,"pinnedCommit":REFERENCE["commit"]}); (ROOT/"marketing/c41-app-store/layout-proof.json").write_text(json.dumps(proof,indent=2)+"\n")
    assets.sort(key=lambda x:x["file"]); pack=OUT/"sorted-app-store-creative-options.zip"
    with zipfile.ZipFile(pack,"w",compression=zipfile.ZIP_DEFLATED) as archive:
      for item in assets: add_member(archive,item["file"],(OUT/item["file"]).read_bytes())
      add_member(archive,"alt-text-and-slots.json",(json.dumps([{k:item[k] for k in ("file","slot","variant","alt")} for item in assets],indent=2)+"\n").encode())
    manifest={"item":"C41","revision":"header-without-icon","specChecked":"2026-12-03","captured":datetime.now().astimezone().date().isoformat(),"origin":"local Chrome export; Header icon removal only","assets":assets,"packs":[{"file":pack.name,"sha256":digest(pack),"bytes":pack.stat().st_size,"members":[x["file"] for x in assets]}],"specs":{"masters":SLOTS,"searchDerivative":[1920,1280],"safe":SAFE,"backgrounds":BACKGROUNDS,"palettes":PALETTES,"sourceHashes":hashes,"frozenLayout":REFERENCE,"iconProvenance":provenance}}
    (OUT/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
if __name__ == "__main__": main()
