"""Capture this UI offline with synthetic examples; no live actions."""
from pathlib import Path
from copy import deepcopy
from urllib.parse import urlsplit
import hashlib
import json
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

hashes={}

def save(page,name,clip=None):
    page.evaluate('document.fonts.ready')
    page.evaluate('Promise.all([...document.images].filter(i=>i.offsetWidth).map(i=>i.decode()))')
    page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
    png=page.screenshot(animations='disabled',**({'clip':clip} if clip else {}))
    im=Image.open(io.BytesIO(png)).convert('RGB')
    width=max(im.width,680)
    result=Image.new('RGB',(width,im.height+44),'#1a1a1c')
    result.paste(im,((width-im.width)//2,0))
    draw=ImageDraw.Draw(result)
    try: font=ImageFont.truetype('segoeui.ttf',14)
    except OSError: font=ImageFont.load_default()
    draw.text((16,im.height+12),'Example data | Offline UI preview | Captured '+date.today().isoformat(),fill='#c6c6cc',font=font)
    result.save(OUT/name,optimize=True)
    hashes[name]=hashlib.sha256((OUT/name).read_bytes()).hexdigest()
    print(name,result.size,flush=True)

def mock_art(page):
    # Only the example item thumbnails use these original cut stones.
    def stone(route):
        hue = int(route.request.url.rsplit("/", 1)[-1].split(".")[0])
        svg = f"""<svg viewBox="0 0 160 160" xmlns="http://www.w3.org/2000/svg" width="320" height="320">
          <g transform="rotate(-12 80 80)">
            <path fill="hsl({hue},85%,41%)" d="M80 8 140 45 140 112 80 151 20 112 20 45Z"/>
            <path fill="hsl({hue},90%,69%)" d="M80 8 80 38 45 60 20 45Z"/>
            <path fill="hsl({hue},95%,84%)" d="M80 8 140 45 114 60 80 38Z"/>
            <path fill="hsl({hue},95%,56%)" d="M140 45 140 112 114 98 114 60Z"/>
            <path fill="hsl({hue},89%,30%)" d="M80 151 140 112 114 98 80 122Z"/>
            <path fill="hsl({hue},85%,50%)" d="M80 151 20 112 45 98 80 122Z"/>
            <path fill="hsl({hue},90%,81%)" d="M20 45 45 60 45 98 20 112Z"/>
            <path fill="hsl({hue},95%,64%)" d="M45 60 80 38 114 60 114 98 80 122 45 98Z"/>
            <path fill="#fff" opacity=".34" d="M45 60 80 38 114 60 45 98Z"/>
            <path fill="white" d="M44 37 48 53 64 57 48 61 44 78 40 61 24 57 40 53Z"/>
          </g></svg>"""
        route.fulfill(body=svg, content_type='image/svg+xml')

    page.route("**/sample/*.svg", stone)


def trade_bot():
    from tests.test_prepare_ui import PrepareUiTests
    from tests.test_queue_cards import SAMPLES
    case=PrepareUiTests();case.setUpClass()
    try:
        case.setUp();p=case.page
        p.emulate_media(reduced_motion='reduce');p.set_viewport_size({'width':1280,'height':900})
        mock_art(p)
        p.evaluate("window.pywebview={api:{}};window.dispatchEvent(new Event('pywebviewready'))")
        p.route('**/api/gate/exclusion', lambda r: r.fulfill(json={'ok': True}))
        p.evaluate('''()=>{
            const ids=[101,101,202,303,404,101], hues=[208,208,36,265,156,208];
            const names=['Azure crystal','Azure crystal','Amber crystal','Violet crystal','Jade crystal','Azure crystal'];
            state.itemBadgeMap={};
            state.gate=state.inv=ids.map((id,i)=>({...state.inv[i%5],asset_id:id,ccid:'example-copy-'+i,
                serial_number:[42,781,616,930,135,2105][i],name:names[i],acronym:'EX',badges:[],
                is_on_hold:false,hard_excluded:false,image_url:'/sample/'+hues[i]+'.svg'}));
            renderGrid('sendStrip');setSendView('inventory',false);
        }''')
        p.mouse.move(1,850)
        save(p,'all-copies.png')
        card = p.locator('#sendStrip .card').first
        card.click()
        p.locator('#sendStrip .excluded').wait_for()
        p.mouse.move(1,850)
        save(p,'owned-copies.png')
        def people(route):
            trade={'type':'Crystal upgrade','offer':[{'id':'101','name':'Azure crystal','qty':2,'value':1200,'image':'/sample/208.svg'}],
                   'required':[{'id':'202','name':'Amber crystal','qty':1,'value':2600,'image':'/sample/36.svg'}],'offering_robux':100}
            route.fulfill(json={'preview':[{'user_id':222+i,'username':'ExampleCollector'+str(i+1),'rank':i+1,'oldest_days':round(2.1+i*2.3,1),'avatar':'/sample/208.svg','trades':[deepcopy(trade)]} for i in range(4)]})
        p.route('**/api/users/preview',people)
        p.get_by_role('button',name='Prepare',exact=True).click()
        p.wait_for_function('sendPreparing&&!sendStarting')
        case.phase='prepared';p.evaluate('pollSend()');p.wait_for_function('sendPrepared')
        p.mouse.move(1,850)
        save(p,'prepared-matches.png')
        p.locator('.match-toolbar input').fill('ExampleCollector2')
        p.wait_for_function("document.querySelector('[data-user-count]').innerText.includes('1 / 4')")
        save(p,'filtered-matches.png')
        assert case.starts == 0
        rows=[]
        for i in range(3):
            row=deepcopy(SAMPLES[(0,2,5)[i]])
            row['contributionId']='example-review-'+str(i)
            row['group_name']=['Crystal upgrade','Split an amber crystal','USD upgrade'][i]
            rows.append(row)
        p.evaluate("rows=>{state.pricing.queueContributions=[];state.queue=[];state.pricing.resultContributions=rows;state.results=PricingState.visible(rows);show(3)}",rows)
        save(p,'review.png')
    finally:
        case.tearDown();case.tearDownClass()


if '--worker' in sys.argv:
    sys.path.insert(0,str(Path.cwd()))
    trade_bot()
    manifest = {'capture_date':date.today().isoformat(), 'mode':'offline synthetic data','sha256':hashes}
    (OUT/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf8')
else:
    with tempfile.TemporaryDirectory(prefix='offline-ui-') as tmp:
        target=Path(tmp)/ROOT.name
        shutil.copytree(ROOT,target,ignore=shutil.ignore_patterns('.git','data','build','dist','.venv','__pycache__'))
        env=os.environ.copy()
        env.pop('GH_TOKEN',None);env.pop('GITHUB_TOKEN',None)
        env['SCREENSHOT_OUTPUT']=str(OUT)
        subprocess.run([sys.executable,str(target/'tools/capture_screenshots.py'),'--worker'],cwd=target,env=env,check=True)
