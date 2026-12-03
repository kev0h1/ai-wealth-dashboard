"""Check production renderer parity and theme restoration on the isolated local server."""
import io
import json
import sys
from pathlib import Path
from urllib.parse import urlparse
from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright
root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / 'marketing/c41-app-store'))
from export_assets import OUT, SHELL, assert_artboard
base = 'http://127.0.0.1:3151'
manifest = json.loads((OUT/'manifest.json').read_text())
assert manifest['item'] == 'C41' and manifest['revision'] == 'icon-led-header' and manifest['specChecked'] == '2026-12-03'
errors, records, themes = [], [], []
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
    def guard(route):
        request = route.request
        parsed = urlparse(request.url)
        if parsed.netloc != '127.0.0.1:3151':
            errors.append('Unexpected external request: '+request.url); route.abort()
        elif parsed.path in SHELL and request.method == 'GET':
            route.fulfill(status=200, content_type='application/json', body=json.dumps(SHELL[parsed.path]))
        elif parsed.path.startswith('/api/'):
            errors.append('Unexpected API: '+request.method+' '+parsed.path); route.abort()
        else: route.continue_()
    context = browser.new_context(device_scale_factor=1, reduced_motion='reduce')
    context.route('**/*', guard)
    page = context.new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda message: errors.append(message.text) if message.type == 'error' else None)
    for asset in manifest['assets']:
        if 'derivativeOf' in asset: continue
        page.set_viewport_size({'width': asset['width'], 'height': asset['height']})
        response = page.goto(base+f"/design/app-store-creative?export=1&slot={asset['slot']}&variant={asset['variant']}&mode={asset['theme']}")
        assert response.status == 200
        page.locator('[data-c41-artboard][data-c41-ready="true"]').wait_for()
        page.evaluate('document.fonts.ready')
        page.evaluate('Promise.all([...document.images].map(image => image.decode()))')
        page.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        target = page.locator('[data-c41-artboard]')
        assert_artboard(page, target, asset['slot'])
        rendered = Image.open(io.BytesIO(target.screenshot(scale='css'))).convert('RGB')
        with Image.open(OUT/asset['file']) as stored:
            assert ImageChops.difference(rendered, stored.convert('RGB')).getbbox() is None, asset['file']+' differs between dev export and production renderer'
        records.append({'file': asset['file'], 'http': 200, 'productionPixelsMatchExport': True})
    context.close()
    for saved in ('0','1'):
        context = browser.new_context(viewport={'width':390,'height':844}, reduced_motion='reduce')
        context.add_init_script("localStorage.setItem('wd_dark', '"+saved+"')")
        context.route('**/*',guard)
        page = context.new_page()
        page.on('pageerror',lambda e: errors.append(str(e)))
        page.goto(base+'/design/app-store-creative?mode=light&view=full')
        page.locator('[data-c41-gallery][data-c41-ready="true"]').wait_for()
        assert not page.evaluate("document.documentElement.classList.contains('dark')")
        page.get_by_role('navigation',name='Artwork theme').get_by_role('link',name='Dark',exact=True).click()
        page.wait_for_function("() => document.documentElement.classList.contains('dark')")
        page.get_by_role('navigation',name='Artwork theme').get_by_role('link',name='Light',exact=True).click()
        page.wait_for_function("() => !document.documentElement.classList.contains('dark')")
        assert page.evaluate("localStorage.getItem('wd_dark')") == saved
        page.get_by_role('link',name='Back to design previews',exact=True).click()
        page.wait_for_url(base+'/design')
        page.wait_for_function("expected => document.documentElement.classList.contains('dark') === expected", arg=saved=='1')
        assert page.evaluate("localStorage.getItem('wd_dark')") == saved
        themes.append({'savedTheme':'dark' if saved=='1' else 'light','overrideAndRestoration':'passed','preferenceUnchanged':True})
        context.close()
    browser.close()
assert not errors, errors
assert len(records) == 12 and len(themes) == 2
result={'item':'C41','revision':'icon-led-header','productionArtboards':records,'themeRestoration':themes,'errors':errors,'engine':'headless Chrome, emulated viewports','storePreview':'not run; Kevin checks in App Store Connect before upload'}
(root/'marketing/c41-app-store/production-review.json').write_text(json.dumps(result,indent=2)+'\n')
print('C41 production smoke: twelve native pixel matches; both saved-theme overrides/restorations passed; no browser errors.')
