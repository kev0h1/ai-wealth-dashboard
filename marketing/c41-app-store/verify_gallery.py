"""Check C41's local gallery controls and record responsive visual evidence."""
import argparse
import json
import re
from urllib.parse import urlencode, urlparse

from playwright.sync_api import expect, sync_playwright

from export_assets import OUT, ROOT, SHELL

REVIEW = ROOT / ".impeccable/review/c41"


def symmetric_bands(page):
    """Measure any real, explicitly marked symmetric content band, not a detector."""
    return page.locator("[data-c41-symmetric-band]").evaluate_all("""bands => bands.map(band => {
      const style = getComputedStyle(band), content = document.createRange(); content.selectNodeContents(band);
      const box = band.getBoundingClientRect(), ink = content.getBoundingClientRect();
      const top = ink.top - box.top - parseFloat(style.borderTopWidth), bottom = box.bottom - ink.bottom - parseFloat(style.borderBottomWidth);
      return {key: band.getAttribute('data-c41-symmetric-band'), top, bottom, difference: Math.abs(top-bottom),
        paddingTop: style.paddingTop, paddingBottom: style.paddingBottom, marginTop: style.marginTop,
        marginBottom: style.marginBottom, lineHeight: style.lineHeight,
        children: [...band.children].map(child => { const s = getComputedStyle(child); return {tag: child.tagName, marginTop: s.marginTop, marginBottom: s.marginBottom, lineHeight: s.lineHeight}; }),
        followingGap: band.nextElementSibling ? band.nextElementSibling.getBoundingClientRect().top - box.bottom : null};
    })""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:3151")
    parser.add_argument("--reuse-captures", action="store_true")
    args = parser.parse_args(); base = urlparse(args.base)
    assert base.scheme == "http" and base.hostname in {"localhost", "127.0.0.1"}
    REVIEW.mkdir(parents=True, exist_ok=True); manifest = json.loads((OUT / "manifest.json").read_text())
    assert manifest["item"] == "C41" and manifest["revision"] == "restore-colours-only" and manifest["specChecked"] == "2026-12-03"
    errors, records, downloads, dividers = [], [], set(), []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"]); context = browser.new_context(reduced_motion="reduce")
        def guard(route):
            request, parsed = route.request, urlparse(route.request.url)
            if parsed.netloc != base.netloc: errors.append(f"External request: {request.url}"); route.abort()
            elif parsed.path in SHELL and request.method == "GET": route.fulfill(status=200, content_type="application/json", body=json.dumps(SHELL[parsed.path]))
            elif parsed.path.startswith("/api/"): errors.append(f"Unexpected API: {request.method} {parsed.path}"); route.abort()
            else: route.continue_()
        context.route("**/*", guard); page = context.new_page(); page.set_default_navigation_timeout(180000); page.on("pageerror", lambda error: errors.append(str(error))); page.on("response", lambda response: errors.append(f"HTTP {response.status}: {response.url}") if response.status >= 400 else None)
        def visit(query):
            response = page.goto(f"{args.base}/design/app-store-creative?{urlencode(query)}", wait_until="domcontentloaded"); assert response and response.status == 200
            page.get_by_role("heading", name="Original design, new colours", exact=True).wait_for(); page.locator('[data-c41-gallery][data-c41-ready="true"]').wait_for(); page.evaluate("document.fonts.ready"); page.evaluate("Promise.all([...document.querySelectorAll('main img')].map(image => { image.loading = 'eager'; return image.decode() }))"); page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"); page.add_style_tag(content="nextjs-portal{display:none!important}"); assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), query
        # Default state is deliberately dark/full. Preserve full/safe/small URL controls.
        page.set_viewport_size({"width": 390, "height": 844}); visit({})
        expect(page.get_by_role("navigation", name="Review page").get_by_role("link", name="Dark", exact=True)).to_have_attribute("aria-current", "true")
        expect(page.get_by_role("link", name="Full artwork", exact=True)).to_have_attribute("aria-current", "true")
        for theme in ("light", "dark"):
            for width in (320, 390, 1440):
                page.set_viewport_size({"width": width, "height": 1000 if width == 1440 else 844})
                for slot in ("header", "search"):
                    for view in ("full", "safe"):
                        visit({"slot": slot, "mode": theme, "view": view})
                        scheme = page.evaluate("getComputedStyle(document.documentElement).colorScheme"); assert ("dark" in scheme) == (theme == "dark")
                        articles = page.locator('main article[data-c41-option]'); expect(articles).to_have_count(3)
                        images, context_icons = page.locator('main img[data-c41-artwork-image]'), page.locator('main img[data-c41-context-icon]')
                        expect(images).to_have_count(6); expect(context_icons).to_have_count(6)
                        for article in articles.all():
                            contexts = article.locator('figure[data-c41-context]'); expect(contexts).to_have_count(2)
                            assert {contexts.nth(index).get_attribute('data-c41-context') for index in range(2)} == {'light', 'dark'}
                            sources = []
                            for context in contexts.all():
                                expect(context.locator('img[data-c41-artwork-image]')).to_have_count(1); expect(context.locator('img[data-c41-context-icon]')).to_have_count(1); expect(context.locator('[data-c41-artwork-frame]')).to_have_count(1)
                                frame = context.locator('[data-c41-artwork-frame]')
                                assert frame.locator('img[data-c41-context-icon]').count() == 0, 'Context icon must be below the artwork'
                                background = frame.evaluate('element => getComputedStyle(element.parentElement).backgroundColor')
                                expected = 'rgb(255, 255, 255)' if context.get_attribute('data-c41-context') == 'light' else 'rgb(0, 0, 0)'
                                assert background == expected, (background, expected)
                                sources.append(context.locator('img[data-c41-artwork-image]').get_attribute('src'))
                            assert sources[0] == sources[1], sources
                        widths = [round(images.nth(index).bounding_box()["width"], 2) for index in range(images.count())]
                        if width <= 390 and view == "full": assert all(image_width <= width - 20 for image_width in widths), widths
                        for link in page.locator("main nav a").all(): assert link.bounding_box()["height"] >= 44
                        downloads.update(link.get_attribute("href") for link in page.locator("main a[download]").all())
                        filename = f"{slot}-{theme}-{width}-{view}.png"
                        if args.reuse_captures: assert (REVIEW / filename).is_file(), filename
                        else: page.screenshot(path=str(REVIEW / filename), full_page=True)
                        records.append({"file": filename, "theme": theme, "width": width, "slot": slot, "view": view, "imageWidths": widths, "pageGutterAllowance": 20, "overflow": False, "url": page.url})
                        bands = symmetric_bands(page)
                        for band in bands:
                            assert band["top"] >= 19 and band["bottom"] >= 19 and band["difference"] <= 1, band
                        dividers.extend({"theme": theme, "width": width, "slot": slot, "view": view, **band} for band in bands)
        page.set_viewport_size({"width": 390, "height": 844}); visit({"slot": "header", "mode": "dark", "view": "safe"})
        page.get_by_role("navigation", name="Placement").get_by_role("link", name="Search Results").click(); expect(page).to_have_url(re.compile(r"[?&]slot=search(?:&|$)"))
        page.get_by_role("navigation", name="Artwork view").get_by_role("link", name="Full artwork", exact=True).click(); expect(page).to_have_url(re.compile(r"[?&]view=full(?:&|$)"))
        page.reload(); expect(page.get_by_role("link", name="Full artwork", exact=True)).to_have_attribute("aria-current", "true")
        page.get_by_role("navigation", name="Artwork view").get_by_role("link", name="At 390 px", exact=True).click(); expect(page).to_have_url(re.compile(r"[?&]view=small(?:&|$)")); assert page.locator("main img[data-c41-artwork-image]").first.bounding_box()["width"] <= 390
        page.go_back(); expect(page).to_have_url(re.compile(r"[?&]view=full(?:&|$)")); page.keyboard.press("Tab"); assert page.locator(":focus").evaluate("element => getComputedStyle(element).outlineStyle !== 'none'")
        assert len(downloads) == 11, downloads
        for path in sorted(downloads):
            response = page.request.get(args.base + path); assert response.status == 200 and response.body() == (ROOT / "frontend/public" / path.lstrip("/")).read_bytes(), path
        browser.close()
    assert not errors, errors
    assert len(records) == 24 and len(manifest["assets"]) == 9 and len(dividers) == 168
    evidence = {"item": "C41", "revision": "restore-colours-only", "galleryCaptures": records, "downloads": sorted(downloads), "dividerClearance": dividers, "controls": ["placement", "review page theme", "all three options", "safe-area/full/390px view", "default dark/full", "refresh", "history", "keyboard focus", "44px targets"], "api": "shell fixtures only; unexpected API and external requests refused", "exportAssets": len(manifest["assets"])}
    (REVIEW / "browser.json").write_text(json.dumps(evidence, indent=2) + "\n"); print(f"C41 gallery: {len(records)} full/safe responsive captures and {len(downloads)} exact downloads verified.")


if __name__ == "__main__": main()
