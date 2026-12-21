"""Check the owner's real loopback page in an isolated Chromium."""
from playwright.sync_api import sync_playwright
from lab import cfg,admin,track,out,report,sys
with sync_playwright() as pw:
 b=pw.chromium.launch(channel='chrome')
 try:
    page=b.new_page(viewport={'width':1200,'height':850})
    page.set_default_timeout(6500)
    track('management')
    errors=[]
    page.on('pageerror',lambda exc:errors.append(str(exc)))
    page.goto(cfg['admin'])
    page.locator('#ready').wait_for()
    if len(sys.argv)>1:
        assert sys.argv[1] in ['approve','revoke','close']
        if sys.argv[1]=='approve':
            assert page.locator('.code').inner_text().replace(' ','')==sys.argv[2]
            page.wait_for_timeout(360)
            page.screenshot(path=out/'approve.png',full_page=True)
            page.get_by_role('button',name='允许',exact=True).click()
            page.locator('#pending').wait_for(state='hidden')
        if sys.argv[1]=='revoke':
            page.locator('.entry').filter(has_text='Android').get_by_role('button',name='撤销').click()
            page.locator('#yes').click()
            page.locator('.entry').filter(has_text='Android').wait_for(state='hidden')
        if sys.argv[1]=='close':
            page.locator('#window').click()
            page.locator('#closed').wait_for()
    for w,h in [(1200,850),(1440,900),(1024,768),(820,1180),(768,1024),(390,844),(320,620)]:
        page.set_viewport_size({'width':w,'height':h})
        page.wait_for_timeout(120)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),w
        if w in [1200,768,390]: page.screenshot(path=out/f'admin-{w}.png',full_page=True)
    assert not errors,errors
    report()
 finally:
    b.close()
