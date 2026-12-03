"""Validate the Header-only icon removal and unchanged Search Results exports."""
import hashlib,json,zipfile
from PIL import Image
from export_assets import BACKGROUNDS, PALETTES, OUT, ROOT, SAFE, SLOTS, VARIANTS, REFERENCE, accepted_proof, compare_pixels, official_provenance
def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def contained(box,safe): return box['x']>=safe['x'] and box['y']>=safe['y'] and box['x']+box['width']<=safe['x']+safe['width'] and box['y']+box['height']<=safe['y']+safe['height']
def main():
 m=json.loads((OUT/'manifest.json').read_text()); assert m['item']=='C41' and m['revision']=='header-without-icon' and m['specChecked']=='2026-12-03'; assets=m['assets']; assert len(assets)==9
 specs=m['specs']; hashes=specs['sourceHashes']; assert hashes=={p:digest(ROOT/p) for p in hashes} and specs['backgrounds']==BACKGROUNDS and specs['palettes']==PALETTES and specs['frozenLayout']==REFERENCE and specs['iconProvenance']==official_provenance()
 expected={f'sorted-{slot}-{variant}-{w}x{h}.png' for slot,(w,h) in SLOTS.items() for variant in VARIANTS}|{f'sorted-search-{variant}-1920x1280.png' for variant in VARIANTS}; assert {x['file'] for x in assets}==expected and {p.name for p in OUT.glob('*.png')}==expected
 for item in assets:
  path=OUT/item['file']; assert path.is_file() and item['sha256']==digest(path) and item['bytes']==path.stat().st_size and item['sourceHashes']==hashes and item['frozenLayout']==REFERENCE and item['iconProvenance']==official_provenance()
  assert item['background']==BACKGROUNDS[item['variant']] and item['palette']==PALETTES[item['variant']] and item['modeIndependent'] is True
  with Image.open(path) as image:
   image.load(); assert image.mode=='RGB' and 'transparency' not in image.info and (image.width,image.height)==(item['width'],item['height']) and json.loads(image.info['Source'])=={k:v for k,v in item.items() if k not in {'file','width','height','bytes','sha256'}}
   if 'derivativeOf' not in item:
    probe=REFERENCE['goldens'][item['slot']]['backgroundProbe']; expected_rgb=tuple(int(item['background'][i:i+2],16) for i in (1,3,5)); assert image.getpixel(tuple(probe))==expected_rgb
  if 'derivativeOf' in item:
   parent=next(x for x in assets if x['file']==item['derivativeOf']); assert parent['slot']=='search' and (item['width'],item['height'])==(1920,1280) and item['safe']=={k:v/2 for k,v in parent['safe'].items()} and all(contained(b,item['safe']) for b in item['keyBoxes'])
   assert len(item['keyBoxes'])==len(parent['keyBoxes'])
   for child,original in zip(item['keyBoxes'],parent['keyBoxes']): assert child['name']==original['name'] and all(child[k]==original[k]/2 for k in ('x','y','width','height'))
   child_icon, parent_icon=item['layoutMetrics']['icon'],parent['layoutMetrics']['icon']; assert child_icon['naturalWidth']==parent_icon['naturalWidth']==1024 and child_icon['naturalHeight']==parent_icon['naturalHeight']==1024 and all(child_icon['box'][k]==parent_icon['box'][k]/2 for k in ('x','y','width','height')); continue
  assert (item['width'],item['height'])==SLOTS[item['slot']] and item['background']==BACKGROUNDS[item['variant']] and item['palette']==PALETTES[item['variant']] and item['modeIndependent'] is True
  if item['slot']=='header':
   assert item['keyBoxes']==[] and item['layoutMetrics']['icon'] is None and item['layoutMetrics']['safeAreaOccupiedByKeyBoxes']==0 and 'icon' not in item['alt'].lower()
  else:
   assert [b['name'] for b in item['keyBoxes']]==['brand-mark'] and all(contained(b,SAFE[item['slot']]) for b in item['keyBoxes']) and item['keyBoxes'][0]=={'name':'brand-mark',**REFERENCE['icon']['boxes'][item['slot']]}
 assert len(m['packs'])==1
 pack=m['packs'][0]; p=OUT/pack['file']; assert digest(p)==pack['sha256'] and p.stat().st_size==pack['bytes'] and set(pack['members'])==expected
 with zipfile.ZipFile(p) as z:
  assert set(z.namelist())==set(pack['members'])|{'alt-text-and-slots.json'} and z.testzip() is None
  for member in pack['members']: assert z.read(member)==(OUT/member).read_bytes()
 proof=json.loads((ROOT/'marketing/c41-app-store/layout-proof.json').read_text()); assert proof['item']=='C41' and proof['revision']==m['revision'] and proof['sourceHashes']==hashes and proof['pinnedCommit']==REFERENCE['commit'] and proof['acceptedBaseline']==REFERENCE['acceptedBaseline']['commit']
 assert set(proof['assets'])==expected
 for item in assets:
  with Image.open(OUT/item['file']) as image: assert proof['assets'][item['file']]==accepted_proof(item,image), item['file']
 for slot in SLOTS:
  record=proof['slots'][slot]; assert (ROOT/f'.impeccable/review/c41/original-{slot}.png').is_file() and (ROOT/f'.impeccable/review/c41/restored-{slot}.png').is_file()
  original_path=ROOT/f'.impeccable/review/c41/original-{slot}.png'
  restored_path=ROOT/f'.impeccable/review/c41/restored-{slot}.png'
  assert digest(original_path)==record['goldenSha256']==REFERENCE['goldens'][slot]['sha256']
  with Image.open(original_path) as original, Image.open(restored_path) as restored:
   assert record=={'goldenSha256':digest(original_path),**compare_pixels(original,restored,slot,REFERENCE['originalPalette']['background'])}
  for path,key in ((original_path,'originalRgbSha256'),(restored_path,'restoredRgbSha256')):
   with Image.open(path) as image:
    assert image.size==SLOTS[slot] and hashlib.sha256(image.convert('RGB').tobytes()).hexdigest()==record[key]
 print('C41: Header icon removed with zero surrounding pixel changes; all six Search exports unchanged; 9-asset pack verified.')
if __name__=='__main__': main()
