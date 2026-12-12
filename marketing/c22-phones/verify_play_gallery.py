"""Exercise either Play format with gallery controls and real downloads."""
from __future__ import annotations

import argparse
import hashlib
import json
from urllib.parse import urlparse, parse_qs

from playwright.sync_api import sync_playwright

from export_assets import ROOT, OUT, PLAY_FORMAT, PLAY_HEADLINE_FORMAT, PLAY_MANIFESTS, SHELL_GETS, catalog
from layout_checks import check_layout

PLAY_REVISION = 'pixel-frame-2026-11-30'

MEASURE = r"""() => {
  const p=document.querySelector('[data-c22-product]');
  const a=document.querySelector('[data-c22-artboard]');
  const scale=p.getBoundingClientRect().width/p.clientWidth;
  const closed=[...p.querySelectorAll('summary')].filter(el=>!el.parentElement.open)
    .concat([...p.querySelectorAll('[data-schedule-disclosure]>button[aria-expanded="false"]')])
    .filter(el=>el.getBoundingClientRect().height>0);
  const disclosures=closed.map(el=>{
    const r=el.getBoundingClientRect(),range=document.createRange();range.selectNodeContents(el);
    const c=range.getBoundingClientRect();
    return {label:el.innerText,top:(c.top-r.top)/scale,bottom:(r.bottom-c.bottom)/scale};
  });
  const identityRows=[];
  for(const el of p.querySelectorAll('[data-bill-key]>div.pointer-events-none,[data-balanced-row]')){
    const r=el.getBoundingClientRect();
    const children=[...el.children].map(n=>n.getBoundingClientRect()).filter(b=>b.width&&b.height);
    if(r.height&&children.length)identityRows.push({label:el.innerText,
      top:(Math.min(...children.map(b=>b.top))-r.top)/scale,
      bottom:(r.bottom-Math.max(...children.map(b=>b.bottom)))/scale});
  }
  const controls=[...document.querySelectorAll('[aria-label="Artwork controls"] a,[aria-label="Artwork controls"] select')]
    .map(el=>({name:el.innerText||el.getAttribute('aria-label'),height:el.getBoundingClientRect().height}));
  const grid=document.querySelector('ol[class*="thumbGrid"]');
  const images=[...grid.querySelectorAll('img')];
  return {scrollWidth:document.documentElement.scrollWidth,viewport:innerWidth,
    format:a.getAttribute('data-c22-format'),variant:a.getAttribute('data-c22-variant'),theme:a.getAttribute('data-c22-theme'),
    story:p.getAttribute('data-c22-product'),disclosures,identityRows,controls,
    allProductControlsInert:[...p.querySelectorAll('button,a,summary,input,select')].every(el=>!!el.closest('[inert]')),
    extraCount:document.querySelectorAll('[data-c22-extra-downloads]').length,
    coreDownloadCount:grid.children.length,
    storyOptions:[...document.querySelector('select[aria-label="Story"]').options].map(el=>el.value),
    images:images.map(el=>({src:el.getAttribute('src'),width:el.width,height:el.height,
      naturalWidth:el.naturalWidth,naturalHeight:el.naturalHeight})),
    artboardHeight:a.getBoundingClientRect().height};
}"""


def main() -> None:
    parser=argparse.ArgumentParser()
    parser.add_argument('--base',default='http://127.0.0.1:3158')
    parser.add_argument('--format',choices=PLAY_MANIFESTS,default=PLAY_FORMAT)
    args=parser.parse_args()
    assert urlparse(args.base).hostname in {'localhost','127.0.0.1'}
    data=catalog()
    format_id=args.format
    with_headline=format_id==PLAY_HEADLINE_FORMAT
    manifest_name=PLAY_MANIFESTS[format_id]
    revision='' if with_headline else f'?rev={PLAY_REVISION}'
    query_revision=parse_qs(revision.lstrip('?'))
    evidence=ROOT/('frontend/.screens/c58' if with_headline else 'frontend/.screens/c22-play')
    evidence.mkdir(parents=True,exist_ok=True)
    results=[]; errors=[]; captures=[]; requests=[]; downloads=[]; boundaries=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path='/usr/bin/google-chrome',headless=True,
            args=['--no-sandbox','--disable-dev-shm-usage','--virtual-time-budget=4000'])
        for theme in ('light','dark'):
            context=browser.new_context(reduced_motion='reduce',color_scheme=theme,accept_downloads=True)
            context.add_init_script(f"localStorage.setItem('wd_dark','{1 if theme=='dark' else 0}')")
            context.add_init_script("""(()=>{const D=Date,t=D.parse('2026-11-17T09:41:00Z');window.Date=class extends D{constructor(...a){super(...(a.length?a:[t]));}static now(){return t;}}})();""")
            def guard(route):
                parsed=urlparse(route.request.url);path=parsed.path
                if path in SHELL_GETS and route.request.method=='GET':
                    value=SHELL_GETS[path]
                    if path.endswith('preferences'): value={**value,'dark_mode':theme=='dark'}
                    route.fulfill(status=200,content_type='application/json',body=json.dumps(value));requests.append(path)
                elif '/api/' in path:
                    errors.append(f'Unexpected API {route.request.method} {path}');route.abort()
                elif parsed.scheme in {'http','https'} and parsed.hostname not in {'localhost','127.0.0.1'}:
                    errors.append(f'External request {parsed.hostname}{path}');route.abort()
                else:route.continue_()
            context.route('**/*',guard)
            page=context.new_page()
            page.on('pageerror',lambda error:errors.append(str(error)))
            def visit(query):
                response=page.goto(args.base+'/design/marketing-phones?'+query,wait_until='networkidle')
                assert response and response.status==200
                page.wait_for_selector('[data-c22-viewport-ready="true"]')
                page.wait_for_selector('[data-c22-preview-ready="true"]')
                page.evaluate('document.fonts.ready')
                page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
                page.add_style_tag(content='nextjs-portal{display:none!important}')
            for width in (320,390,1440):
                page.set_viewport_size({'width':width,'height':900})
                visit(f'format={format_id}&mode={theme}')
                page.locator('ol[class*="thumbGrid"] img').first.evaluate('(image)=>image.decode()')
                metrics=page.evaluate(MEASURE)
                assert metrics['scrollWidth']<=width+1 and metrics['allProductControlsInert']
                assert metrics['format']==format_id and metrics['story']=='amount'
                assert metrics['coreDownloadCount']==8 and metrics['extraCount']==0
                assert metrics['storyOptions']==data['packStoryIds']
                assert all(el['height']>=43.9 for el in metrics['controls'])
                assert all(abs(row['top']-row['bottom'])<=1.01 for row in metrics['disclosures']+metrics['identityRows'])
                assert len(metrics['images'])==8 and all(f'-{format_id}-' in el['src'] and parse_qs(urlparse(el['src']).query)==query_revision for el in metrics['images'])
                copy=page.locator('[data-c22-copy] h1')
                if with_headline:
                    assert copy.inner_text()==data['stories']['amount']['headline']
                else:
                    assert copy.count()==0
                first=metrics['images'][0]
                assert (first['naturalWidth'],first['naturalHeight'])==(1080,1920)
                assert abs(first['width']/first['height']-9/16)<.01
                metrics['fidelity']=check_layout(page.locator('[data-c22-artboard]'),format_id,'amount')
                results.append({'theme':theme,'width':width,**metrics})
                path=evidence/f'gallery-{theme}-{width}-top.png'
                page.evaluate('window.scrollTo(0,0)')
                page.screenshot(path=str(path));captures.append(str(path.relative_to(ROOT)))
                if width==390:
                    page.locator('[class*="previewShell"]').scroll_into_view_if_needed()
                    path=evidence/f'gallery-{theme}-390-preview.png'
                    page.screenshot(path=str(path));captures.append(str(path.relative_to(ROOT)))
            # Normal keyboard activation changes direction and preserves the selected format.
            page.set_viewport_size({'width':390,'height':900})
            visit(f'format={format_id}&mode={theme}&story=goal')
            link=page.get_by_role('link',name='B · Close view',exact=True)
            link.focus();page.keyboard.press('Enter')
            page.wait_for_selector('[data-c22-variant="b"]')
            page.wait_for_selector('[data-c22-product="goal"]')
            check_layout(page.locator('[data-c22-artboard]'),format_id,'goal')
            focused=[]
            page.locator('body').click(position={'x':5,'y':5})
            for _ in range(12):
                page.keyboard.press('Tab')
                focused.append(page.evaluate("()=>({tag:document.activeElement.tagName,inProduct:!!document.activeElement.closest('[data-c22-product]')})"))
            assert all(not entry['inProduct'] for entry in focused)
            with page.expect_download() as event:
                page.get_by_role('link',name='Download eight PNGs · ZIP',exact=True).click()
            download=event.value
            filename=f'sorted-b-{format_id}-{theme}.zip'
            assert download.suggested_filename==filename
            assert hashlib.sha256(download.path().read_bytes()).hexdigest()==hashlib.sha256((OUT/filename).read_bytes()).hexdigest()
            downloads.append({'file':filename,'keyboardInert':focused,'bytesMatch':True})
            manifest_link=page.get_by_role('link',name='Download upload order · JSON',exact=True)
            assert manifest_link.get_attribute('href')==f'/design-media/c22/phones/{manifest_name}{revision}'
            assert parse_qs(urlparse(page.get_by_role('link',name='Download eight PNGs · ZIP',exact=True).get_attribute('href')).query)==query_revision
            for query,expected in [
                (f'format={format_id}&mode={theme}&story=split',(format_id,'amount')),
                (f'format={format_id}&mode={theme}&state=goal',(format_id,'goal')),
                (f'format={format_id}&mode={theme}&story=unknown',(format_id,'amount')),
                (f'format=unknown&mode={theme}&story=amount',('iphone-63','amount')),
            ]:
                visit(query)
                actual=page.evaluate("()=>[document.querySelector('[data-c22-artboard]').getAttribute('data-c22-format'),document.querySelector('[data-c22-product]').getAttribute('data-c22-product')]")
                assert actual==list(expected),(query,actual)
                boundaries.append({'query':query,'result':actual})
            # Native select input moves between retained artwork and the new upload option.
            visit(f'format=android&mode={theme}&story=split')
            assert all(not urlparse(src).query for src in page.locator('ol[class*="thumbGrid"] img').evaluate_all('(images)=>images.map(image=>image.getAttribute("src"))'))
            page.get_by_label('Device export',exact=True).select_option(format_id)
            page.wait_for_url(f'**format={format_id}&**')
            page.wait_for_selector('[data-c22-product="amount"]')
            assert page.get_by_label('Story',exact=True).input_value()=='amount'
            if with_headline:
                page.get_by_label('Device export',exact=True).select_option(PLAY_FORMAT)
                page.wait_for_url(f'**format={PLAY_FORMAT}&**')
                page.wait_for_selector(f'[data-c22-format="{PLAY_FORMAT}"]')
                assert page.locator('[data-c22-copy]').count()==0
                assert page.get_by_role('link',name='Download upload order · JSON',exact=True).get_attribute('href')==f'/design-media/c22/phones/{PLAY_MANIFESTS[PLAY_FORMAT]}?rev={PLAY_REVISION}'
            context.close()
        context=browser.new_context()
        play=json.loads((OUT/manifest_name).read_text())
        assert set(play['formats'])=={format_id}
        http=[]
        for item in play['assets']+play['packs']:
            assert item['format']==format_id, item['file']
            url=args.base+'/design-media/c22/phones/'+item['file']+revision
            response=context.request.get(url)
            assert response.status==200
            assert hashlib.sha256(response.body()).hexdigest()==item['sha256']
            http.append(item['file'])
        response=context.request.get(args.base+f'/design-media/c22/phones/{manifest_name}{revision}')
        assert response.status==200 and response.json()==play
        context.close();browser.close()
    assert not errors,errors
    report={'item':play['item'],'status':'passed','cases':results,'captures':captures,
            'downloads':downloads,'boundaryCases':boundaries,'publicFilesVerified':http,
            'pageErrors':errors,'shellGetStubs':sorted(set(requests)),'input':'Chromium keyboard and select controls; emulated phone and desktop viewports'}
    report_path=evidence/'play-headline-gallery-review.json' if with_headline else ROOT/'marketing/c22-phones/play-gallery-review.json'
    report_path.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'status':'passed','galleryCases':len(results),'boundaryCases':len(boundaries),'downloadBytesVerified':len(http),'errors':errors}))


if __name__=='__main__':main()
