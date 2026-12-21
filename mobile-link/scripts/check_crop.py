"""Local photo cropping over an isolated link. Only synthetic images are uploaded."""
from pathlib import Path
import base64
import io
import os
from PIL import Image
from playwright.sync_api import sync_playwright, expect
from lab import admin, cfg, host, out, track

assert str(Path(os.environ["MATHBANK_LINK_FIXTURE"]).resolve()).startswith("/private/tmp/mbl.")
assert cfg["web"].startswith("127.0.0.1:") and admin()["library"]
fixture = """
() => {
 const c=document.createElement('canvas'); c.width=2400;c.height=1800;
 const g=c.getContext('2d');g.fillStyle='#bf1009';g.fillRect(0,0,c.width,c.height);
 g.fillStyle='#fff';g.fillRect(400,240,1600,1320);
 g.fillStyle='#0e5ac6';g.fillRect(400,240,800,660);
 g.fillStyle='#177755';g.fillRect(1200,240,800,660);
 g.fillStyle='#f6bf30';g.fillRect(1200,900,800,660);
 return c.toDataURL().split(',')[1];
}
"""
paper = """
() => {
 const c=document.createElement('canvas'); c.width=1440;c.height=1440;
 const g=c.getContext('2d');g.fillStyle='#eef1f6';g.fillRect(0,0,1440,1440);
 g.translate(720,720);g.rotate(-Math.PI/2);g.translate(-720,-720);
 g.fillStyle='#fff';g.fillRect(280,100,880,1240);
 g.fillStyle='#183656';g.font='bold 36px sans-serif';g.fillText('函数与方程     课堂练习',350,212);
 g.fillStyle='#b9c9df';g.fillRect(350,251,730,2);
 g.fillStyle='#183656';g.font='30px sans-serif';
 g.fillText('1. 解方程  x² − 5x + 6 = 0。',350,357);
 g.fillText('2. 已知函数  f(x) = x² − 2x − 3。',350,565);
 g.fillText('写出图像的对称轴，并求函数的最小值。',392,620);
 g.strokeStyle='#36516d';g.lineWidth=3;g.beginPath();
 g.moveTo(500,820);g.lineTo(940,820);g.moveTo(640,680);g.lineTo(640,1000);g.stroke();
 g.strokeStyle='#2365b1';g.lineWidth=5;g.beginPath();
 for(let i=-135;i<=135;i++)g.lineTo(707+i,943-i*i/76);g.stroke();
 g.font='italic 25px serif';g.fillText('x',953,830);g.fillText('y',630,665);
 g.font='30px sans-serif';g.fillText('3. 写出图像与横轴的两个交点坐标。',350,1160);
 return c.toDataURL().split(',')[1];
}
"""
def exercise(pw,engine):
    admin("open")
    proxy={"server":"http://"+cfg["web"]}
    if engine=="webkit":
        browser=pw.webkit.launch(proxy=proxy)
    else:
        browser=pw.chromium.launch(channel="chrome",proxy=proxy)
    p=browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True,
                       device_scale_factor=2, ignore_https_errors=True)
    track("crop-"+engine)
    p.set_default_timeout(8500)
    errors=[]
    p.on("pageerror",lambda exc:errors.append(str(exc)))
    p.add_init_script("""
    window.sent=[];
    const network=window.fetch.bind(window);
    window.fetch=(path,options)=>{
     if(path==='/v1/library'){
      const body=JSON.parse(options.body);
      if(['upload','ocr','write'].includes(body.action)){
        sent.push({action:body.action,image:body.data.image});
        if(body.action==='ocr')return Promise.resolve(new Response(JSON.stringify({content:'模拟识别',images:[]})));
        if(body.action==='write')throw Error('unexpected write');
      }
     }
     return network(path,options);
    };
    """)
    def tap(text):
        p.get_by_role('button',name=text,exact=True).first.click()
    def send_count():
        return p.evaluate("sent.length")
    def drag(x,y,tx,ty):
        p.mouse.move(x,y);p.mouse.down()
        p.mouse.move(tx,ty,steps=10);p.mouse.up()
    def box():
        r=p.locator('.crop-surface').bounding_box()
        return r['x'],r['y'],r['width'],r['height']
    def choose(raw):
        p.locator('.bk-body input[type=file]').set_input_files(
            {'name':'sample.png','mimeType':'image/png','buffer':base64.b64decode(raw)})
        expect(p.locator('.bk-capture .bk-picture')).to_be_visible()
    def preview():
        return p.locator('.bk-capture .bk-picture').get_attribute('src').split(',')[1]
    def crop():
        tap('裁切')
        expect(p.locator('.crop-size')).to_have_text("2400 × 1800")
        x,y,w,h=box()
        # Free draw a new selection from inside the full image.
        drag(x+.25*w,y+.25*h,x+.75*w,y+.75*h)
    device=None
    try:
        p.goto('https://'+host+'/')
        p.locator('#request').click()
        expect(p.locator('#number')).to_be_visible()
        code=p.locator('#number').inner_text().replace(' ','')
        device=next(d for d in admin()['pending'] if d['client']=='Web' and d['code']==code)
        admin('allow',device['id'])
        admin('grant',device['id'],'ocr')
        expect(p.locator('[data-tab=edit]')).to_be_visible()
        p.locator('[data-tab=edit]').click()
        if engine=='webkit':
            (out/'camera-paper.png').write_bytes(base64.b64decode(p.evaluate(paper)))
        raw=p.evaluate(fixture)
        choose(raw)
        original=preview()
        crop()
        first=p.locator('.crop-size').inner_text()
        assert first!='2400 × 1800',first
        left,top,w,h=box()
        drag(left+.5*w,top+.5*h,left+.53*w,top+.52*h)
        # Drag right edge to a new width.
        right=p.locator('.crop-handle[data-dir=r]').bounding_box()
        drag(right['x']+20,right['y']+20,left+.71*w,top+.50*h)
        assert first!=p.locator('.crop-size').inner_text()
        tap('重置')
        expect(p.locator('.crop-size')).to_have_text("2400 × 1800")
        tap('取消')
        assert preview()==original and send_count()==0
        crop()
        tap('顺时针旋转 90 度')
        for width,height in [(320,690),(844,390),(390,844)]:
            p.set_viewport_size({'width':width,'height':height})
            p.wait_for_timeout(130)
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
            bounds=p.locator('.crop-selection').bounding_box()
            assert 0<=bounds['x'] and bounds['x']+bounds['width']<=width+1
            assert 0<=bounds['y'] and bounds['y']+bounds['height']<=height+1
        p.screenshot(path=out/('crop-'+engine+'.png'))
        tap('完成')
        expect(p.locator('.crop-dialog')).to_have_count(0)
        encoded=preview()
        assert encoded!=original and send_count()==0
        im=Image.open(io.BytesIO(base64.b64decode(encoded))).convert("RGB")
        assert 875<=im.width<=925 and 1170<=im.height<=1230,im.size
        def color(a,b):
            return im.getpixel((round(a*im.width),round(b*im.height)))
        assert min(color(.12,.13))>235
        assert color(.86,.14)[2]>160 and color(.86,.14)[0]<60
        assert color(.86,.85)[1]>90 and color(.86,.85)[0]<60
        assert color(.14,.87)[0]>200 and color(.14,.87)[2]<90
        tap('重新裁切')
        tap('重置')
        p.evaluate("window.mbBack('system')")
        expect(p.locator('.crop-dialog')).to_have_count(0)
        assert preview()==encoded and send_count()==0
        p.once("dialog",lambda d:d.dismiss())
        tap("识别为文字")
        assert send_count()==0
        tap("插入题干")
        expect(p.locator('textarea').first).to_have_value(__import__('re').compile("图1"))
        assert p.evaluate('sent[0].action')=='upload' and p.evaluate('sent[0].image')==encoded
        assert send_count()==1
        choose(raw)
        crop()
        tap('完成')
        expect(p.locator('.crop-dialog')).to_have_count(0)
        tap('恢复原图')
        assert preview()==original
        crop()
        tap('完成')
        expect(p.locator('.crop-dialog')).to_have_count(0)
        final=preview()
        p.once('dialog',lambda d:d.accept())
        tap('识别为文字')
        expect(p.locator('textarea').first).to_have_value(__import__('re').compile("模拟识别"))
        assert send_count()==2 and p.evaluate('sent[1].image')==final and final!=original
        choose(raw)
        crop()
        admin('grant',device['id'],'read')
        p.evaluate("document.querySelector('#ping').click()")
        expect(p.locator('.bk-role')).to_have_text('只读')
        expect(p.locator('.crop-dialog,.bk-capture')).to_have_count(0)
        assert not p.evaluate("document.body.classList.contains('viewing')")
        assert not errors,errors
        print('PASS',engine,'crop, move, resize, rotate, cancel, reset, exact upload bytes, mocked OCR, grant change',im.size,flush=True)
    except Exception:
        print('ERRORS',errors,'screen',p.locator("body").inner_text()[:360],flush=True)
        p.screenshot(path=out/('crop-failed-'+engine+'.png'))
        raise
    finally:
        browser.close()
        if device: admin("revoke",device["id"])

with sync_playwright() as pw:
    for engine in ['webkit','chromium']:
        exercise(pw,engine)
