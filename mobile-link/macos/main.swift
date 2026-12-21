import AppKit
import WebKit
import SystemConfiguration

// One child, one local page. The owner credential is never sent to Safari or written to disk.
final class LinkApp: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, NSWindowDelegate {
    private let assistant = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let errors = Pipe()
    private var ownerURL: URL?
    private var window: NSWindow!
    private var view: WKWebView!
    private var closing = false
    private var ended = false
    private var buffer = Data()

    func applicationDidFinishLaunching(_ note: Notification) {
        let top = NSMenu()
        let main = top.addItem(withTitle:"", action:nil, keyEquivalent:"")
        main.submenu = NSMenu(title:"MathBank Link")
        main.submenu?.addItem(withTitle:"打开管理页", action:#selector(reopen), keyEquivalent:"0").target = self
        main.submenu?.addItem(withTitle:"退出 MathBank Link", action:#selector(NSApplication.terminate(_:)), keyEquivalent:"q")
        let edit = top.addItem(withTitle:"编辑",action:nil,keyEquivalent:"")
        edit.submenu = NSMenu(title:"编辑")
        edit.submenu?.addItem(withTitle:"复制", action:#selector(NSText.copy(_:)), keyEquivalent:"c")
        edit.submenu?.addItem(withTitle:"全选", action:#selector(NSText.selectAll(_:)), keyEquivalent:"a")
        let windows = top.addItem(withTitle:"窗口",action:nil,keyEquivalent:"")
        windows.submenu = NSMenu(title:"窗口")
        windows.submenu?.addItem(withTitle:"最小化",action:#selector(NSWindow.performMiniaturize(_:)),keyEquivalent:"m")
        windows.submenu?.addItem(withTitle:"关闭窗口",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        NSApp.mainMenu = top

        let cfg=WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()
        view=WKWebView(frame:.zero, configuration:cfg)
        view.navigationDelegate=self
        view.uiDelegate=self
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:1090,height:780),
            styleMask:[.titled,.closable,.resizable,.miniaturizable],backing:.buffered,defer:false)
        window.isReleasedWhenClosed=false
        window.delegate=self
        window.title="MathBank Link"
        window.minSize=NSSize(width:540,height:440)
        window.contentView=view
        window.center()
        #if !LINK_SMOKE
        reopen()
        #endif
        guard let binary=Bundle.main.url(forAuxiliaryExecutable:"MathBankPrivateNode") else {
            failed("缺少通信组件，请重新构建应用。")
            return
        }
        assistant.executableURL=binary
        assistant.arguments=["--app"]
        var environment=ProcessInfo.processInfo.environment
        for nic in SCNetworkInterfaceCopyAll() as! [SCNetworkInterface] {
            if SCNetworkInterfaceGetInterfaceType(nic) as String? == kSCNetworkInterfaceTypeIEEE80211 as String,
               let port=SCNetworkInterfaceGetBSDName(nic) {
                environment["MB_LINK_WIFI"]=port as String
                break
            }
        }
        assistant.environment=environment
        assistant.standardInput=input
        assistant.standardOutput=output
        assistant.standardError=errors
        assistant.terminationHandler={ process in
            let status = process.terminationStatus
            // AppKit runs a nested modal loop during terminateLater. A main-queue
            // block can be starved when Quit originated inside another such block.
            RunLoop.main.perform(inModes:[.default, .modalPanel, .eventTracking]) {
                (NSApp.delegate as? LinkApp)?.finished(status)
            }
        }
        output.fileHandleForReading.readabilityHandler={ [weak self] handle in
            let data=handle.availableData
            if data.isEmpty {handle.readabilityHandler=nil;return}
            DispatchQueue.main.async{self?.read(data)}
        }
        #if LINK_SMOKE
        var env=environment
        guard let isolated=env["MB_SMOKE_HOME"] else {exit(12)}
        env["HOME"]=isolated
        assistant.environment=env
        window.orderBack(nil)
        DispatchQueue.main.asyncAfter(deadline:.now()+45) { if !self.ended && !self.closing {print("SMOKE TIMEOUT");NSApp.terminate(nil)} }
        #endif
        do {try assistant.run()} catch {failed("启动组件失败。请检查应用是否完整。")}
    }
    private func read(_ data: Data) {
        guard ownerURL==nil else{return}
        buffer.append(data)
        guard buffer.count<1024 else {failed("启动回执无效。");return}
        guard let i=buffer.firstIndex(of:10) else{return}
        guard let u=URL(string:String(decoding:buffer[..<i],as:UTF8.self)),u.scheme=="http",u.host=="127.0.0.1",u.port != nil,u.fragment?.count==64 else{
            failed("无法打开本机管理页。")
            return
        }
        ownerURL=u
        buffer.removeAll()
        view.load(URLRequest(url:u))
    }
    @objc private func reopen(){
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool{
        reopen()
        return true
    }
    func webView(_ view:WKWebView,decidePolicyFor action: WKNavigationAction,decisionHandler: @escaping (WKNavigationActionPolicy)->Void){
        if let u=action.request.url {
            if u.scheme=="http",u.host=="127.0.0.1",u.port==ownerURL?.port,action.targetFrame?.isMainFrame==true {
                decisionHandler(.allow)
                return
            }
            if action.navigationType == .linkActivated, u.scheme=="https",
               ["login.tailscale.com","controlplane.tailscale.com"].contains(u.host ?? "") {
                #if LINK_SMOKE
                decisionHandler(.cancel)
                print("PASS: native WKWebView routed the login click to an approved Tailscale host. Login not performed.")
                fflush(stdout)
                if ProcessInfo.processInfo.environment["MB_SMOKE_STOP"] == "page" {
                    self.view.evaluateJavaScript("document.getElementById('stop').click();document.getElementById('yes').click()")
                } else {
                    DispatchQueue.main.async { NSApp.terminate(nil) }
                }
                return
                #else
                NSWorkspace.shared.open(u)
                #endif
            }
        }
        decisionHandler(.cancel)
    }
    func webViewWebContentProcessDidTerminate(_ view:WKWebView){
        if let u=ownerURL,!closing{view.load(URLRequest(url:u))}
    }
    private func finished(_ code:Int32){
        ended=true
        output.fileHandleForReading.readabilityHandler=nil
        if closing{ NSApp.reply(toApplicationShouldTerminate:true);return }
        if code != 0 {
            let message=String(decoding:errors.fileHandleForReading.readDataToEndOfFile(),as:UTF8.self)
            failed(message.contains("运行锁") || message.contains("已在运行") ? "通信助手已在运行，请打开原窗口。" : "通信组件无法启动。请检查目录权限或重试。")
        }else{NSApp.terminate(nil)}
    }
    private func failed(_ text:String){
        #if LINK_SMOKE
        print("SMOKE FAILED "+text)
        #else
        let alert=NSAlert()
        alert.messageText="MathBank Link"
        alert.informativeText=text
        alert.runModal()
        #endif
        NSApp.terminate(nil)
    }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply{
        if ended || !assistant.isRunning{return .terminateNow}
        if !closing{
            closing=true
            try? input.fileHandleForWriting.close()
        }
        return .terminateLater
    }
    #if LINK_SMOKE
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { verify() }
    private func verify(){
        if closing || ended{return}
        view.evaluateJavaScript("if(!document.getElementById('modes').hidden && document.getElementById('state').textContent==='未连接') document.getElementById('useTail').click();document.getElementById('login').href.startsWith('https://') && !document.getElementById('login').hidden && location.hash === ''") { value,_ in
            if value as? Bool == true {
                self.view.evaluateJavaScript("document.getElementById('login').click()")
            }else{DispatchQueue.main.asyncAfter(deadline:.now()+0.4){self.verify()}}
        }
    }
    #endif
}

let app=NSApplication.shared
let delegate=LinkApp()
app.delegate=delegate
#if LINK_SMOKE
app.setActivationPolicy(.accessory)
#else
app.setActivationPolicy(.regular)
#endif
app.run()
