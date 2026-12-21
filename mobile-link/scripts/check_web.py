"""Safari-style WebKit test through the isolated browser tsnet peer. Test CA only."""
from playwright.sync_api import sync_playwright, expect
from lab import host,cfg,admin,track,out,root,report,sys
assert cfg['web'].startswith('127.0.0.1:')
if __name__=="__main__":
 admin('open')
 with sync_playwright() as pw:
    b=pw.webkit.launch(proxy={'server':'http://'+cfg['web']})
    try:
        browser=b.new_context(is_mobile=True,has_touch=True,device_scale_factor=2,viewport={'width':390,'height':844},ignore_https_errors=True)
        p=browser.new_page()
        p.set_default_timeout(10500)
        track('webkit-phone')
        errors=[]
        p.on('pageerror',lambda e:errors.append(str(e)))
        p.goto('https://'+host+'/')
        expect(p.locator('#request')).to_be_visible()
        with p.expect_response(lambda response: response.url.endswith('/licenses.json')) as result:
            p.locator('#aboutOpen').tap()
        assert result.value.status==200 and 'cookie' not in result.value.request.all_headers()
        expect(p.locator('.about-groups .about-row')).to_have_count(3)
        p.locator('.about-groups .about-row').filter(has_text='STIX Two Math').tap()
        expect(p.locator('.about-doc pre').first).to_contain_text('The STIX Fonts Project Authors')
        p.locator('#aboutBack').tap()
        p.locator('#aboutBack').tap()
        assert not admin()['pending']
        p.locator('#request').tap()
        expect(p.locator('#number')).to_be_visible()
        d=next(x for x in admin()['pending'] if x['client']=='Web' and x['code']==p.locator('#number').text_content().replace(' ',''))
        p.screenshot(path=out/'ios-code.png')
        admin('allow',d['id'])
        expect(p.locator('#download')).to_contain_text('已校验')
        for w,h in [(320,620),(390,844),(430,880),(768,1024)]:
            p.set_viewport_size({'width':w,'height':h})
            p.wait_for_timeout(200)
            assert p.evaluate('document.documentElement.scrollWidth<=window.innerWidth'),w
        p.set_viewport_size({'width':390,'height':844})
        p.locator('summary').tap()
        expect(p.locator('#solution')).to_be_visible()
        p.locator('#send').tap()
        expect(p.locator('#verdict')).to_contain_text('图片一致')
        p.screenshot(path=out/'ios.png',full_page=True)
        rec=next(x for x in admin()['devices'] if x['id']==d['id'])['last']
        assert rec['bytes']==18902,rec
        p.reload()
        expect(p.locator('#download')).to_contain_text('已校验')
        with p.expect_response(lambda res:'/v1/receipt/' in res.url):
            p.locator('#query').tap()
        expect(p.locator('#other')).to_be_enabled()
        expect(p.locator('#verdict')).to_contain_text('图片一致')
        assert (rec['id'][:8] in p.locator('#ref').inner_text())
        with p.expect_file_chooser() as pick:
            p.locator('#other').tap()
        pick.value.set_files(root/'web/phone/logo.png')
        expect(p.locator('#meta')).to_contain_text('256 × 256')
        assert rec['id']!=next(x for x in admin()['devices'] if x['id']==d['id'])['last']['id']
        p.screenshot(path=out/'ios-custom.png',full_page=True)
        # Drop only the response, after the server has already committed a receipt.
        # The only follow-up request permitted for this operation is a GET.
        p.evaluate("""() => {
          const real=window.fetch.bind(window);
          window.uploadCount=0;
          window.fetch=async (url,opts)=>{
            if (!String(url).includes('/v1/upload/')) return real(url,opts);
            window.uploadCount++;
            const result=await real(url,opts);
            if(window.uploadCount===1 && result.ok){
              await result.arrayBuffer();
              throw new TypeError('Simulated dropped response');
            }
            return result;
          };
        }""")
        p.locator('#send').tap()
        expect(p.locator('#verdict')).to_contain_text('待确认')
        expect(p.locator('#verdict')).to_contain_text('图片一致',timeout=12000)
        assert p.evaluate('window.uploadCount')==1
        assert next(x for x in admin()['devices'] if x['id']==d['id'])['last']['id'][:8] in p.locator('#ref').inner_text()
        assert not errors,errors
        report()
        admin('revoke',d['id'])
        p.locator('#ping').tap()
        expect(p.locator('#request')).to_be_visible()
        assert not p.locator('#stem').inner_text()
        assert not p.locator('#diagram').get_attribute('src')
        assert not p.evaluate('document.cookie')
        p.locator('#request').tap()
        expect(p.locator('#number')).to_be_visible()
        fresh=next(x for x in admin()['pending'] if x['client']=='Web')
        admin('allow',fresh['id'])
        expect(p.locator('#download')).to_contain_text('已校验')
        expect(p.locator('#receipt')).to_be_hidden()
        admin('revoke',fresh['id'])
        print("PASS: WebKit pairing, correct return, reload, image selection, lost ACK, revocation, fresh approval")
    finally:
        b.close()
