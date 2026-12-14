"""Capture this UI offline with synthetic examples; no live actions."""
from pathlib import Path
from copy import deepcopy
from urllib.parse import urlsplit
import io
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from PIL import Image, ImageDraw, ImageFont
ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.environ.get('SCREENSHOT_OUTPUT',str(ROOT/'docs/screenshots')))
OUT.mkdir(parents=True,exist_ok=True)

def save(page,name,clip=None):
    page.evaluate('document.fonts.ready')
    page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
    png=page.screenshot(animations='disabled',**({'clip':clip} if clip else {}))
    im=Image.open(io.BytesIO(png)).convert('RGB')
    width=max(im.width,680)
    result=Image.new('RGB',(width,im.height+44),'#1a1a1c')
    result.paste(im,((width-im.width)//2,0))
    draw=ImageDraw.Draw(result)
    try: font=ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf',14)
    except OSError: font=ImageFont.load_default()
    draw.text((16,im.height+12),'Example data | Offline UI preview | Captured '+date.today().isoformat(),fill='#c6c6cc',font=font)
    result.save(OUT/name,optimize=True)
    print(name,result.size,flush=True)

def mock_art(page):
    # Original geometric illustration, solely for screenshot fixture thumbnails.
    svg='''<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128"><rect width="128" height="128" rx="24" fill="#182338"/><path d="M22 40L43 57L64 30L85 57L106 40L94 91H34Z" fill="#9abdfa"/><path d="M34 91H94V100H34Z" fill="#e8c871"/><circle cx="64" cy="67" r="8" fill="#e8c871"/></svg>'''
    page.route('**/static/item-badges/rare.png',lambda r:r.fulfill(body=svg,content_type='image/svg+xml'))


def trade_bot():
    from tests.test_prepare_ui import PrepareUiTests
    from tests.test_queue_cards import SAMPLES
    case=PrepareUiTests();case.setUpClass()
    try:
        case.setUp();p=case.page
        p.emulate_media(reduced_motion='reduce');p.set_viewport_size({'width':1280,'height':900})
        mock_art(p)
        p.evaluate("window.pywebview={api:{}};window.dispatchEvent(new Event('pywebviewready'))")
        def people(route):
            trade={'type':'Upgrade Crown','offer':[{'id':'101','name':'Example Azure Crown','qty':2,'value':1200,'image':'/static/item-badges/rare.png'}],
                   'required':[{'id':'202','name':'Example Rare Crown','qty':1,'value':2600,'image':'/static/item-badges/rare.png'}],'offering_robux':100}
            route.fulfill(json={'preview':[{'user_id':222+i,'username':'ExampleCollector'+str(i+1),'rank':i+1,'oldest_days':round(2.1+i*2.3,1),'avatar':'/static/item-badges/rare.png','trades':[deepcopy(trade)]} for i in range(4)]})
        p.route('**/api/users/preview',people)
        p.get_by_role('button',name='Prepare',exact=True).click()
        p.wait_for_function('sendPreparing&&!sendStarting')
        case.phase='prepared';p.evaluate('pollSend()');p.wait_for_function('sendPrepared')
        p.mouse.move(1,850)
        save(p,'prepared-matches.png')
        p.evaluate("""()=>{const names=['Example Azure Crown','Example Rare Crown','Example Silver Bundle','Example Winter Hat'];state.gate=Array.from({length:20},(_,i)=>({...state.inv[i%state.inv.length],ccid:'example-copy-'+i,serial_number:i+1,name:names[i%4],acronym:'EX',is_on_hold:false,hard_excluded:i<2,image_url:'/static/item-badges/rare.png'}));renderGrid('sendStrip');setSendView('inventory',false);}""")
        p.locator('#inventoryPane').wait_for(state='visible')
        save(p,'owned-copies.png')
        rows=[]
        for i in range(12):
            row=deepcopy(SAMPLES[(0,3,4,5)[i%4]])
            row['contributionId']='example-review-'+str(i)
            row['group_name']=['Crown upgrade','Custom proposal','Four for one','USD upgrade'][i%4]+' '+str(i+1)
            rows.append(row)
        p.evaluate("rows=>{state.pricing.queueContributions=[];state.queue=[];state.pricing.resultContributions=rows;state.results=PricingState.visible(rows);show(3)}",rows)
        save(p,'review.png')
    finally:
        case.tearDown();case.tearDownClass()


if '--worker' in sys.argv:
    sys.path.insert(0,str(Path.cwd()))
    trade_bot()
else:
    with tempfile.TemporaryDirectory(prefix='offline-ui-') as tmp:
        target=Path(tmp)/ROOT.name
        shutil.copytree(ROOT,target,ignore=shutil.ignore_patterns('.git','data','build','dist','.venv','__pycache__'))
        env=os.environ.copy()
        env.pop('GH_TOKEN',None);env.pop('GITHUB_TOKEN',None)
        env['SCREENSHOT_OUTPUT']=str(OUT)
        subprocess.run([sys.executable,str(target/'tools/capture_screenshots.py'),'--worker'],cwd=target,env=env,check=True)
