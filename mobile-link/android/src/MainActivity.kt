package local.mathbank.link

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Insets
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.view.WindowInsets
import android.webkit.*
import android.widget.FrameLayout
import mobile.Mobile
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.net.NetworkInterface
import java.util.concurrent.Executors

private const val ORIGIN = "https://appassets.androidplatform.net/"
private const val SCAN = 41
private const val PICK = 42
private const val SAVE = 43
private const val NOTIFY = 44
private val tasks = Executors.newSingleThreadExecutor()
private val networks = Executors.newSingleThreadExecutor()
// Browsing must not queue up behind a heartbeat, an image or speculative work.
// Control operations, file writes, mutations and their receipts stay ordered.
private val reads = Executors.newFixedThreadPool(2)
private val preloads = Executors.newSingleThreadExecutor()
private val parallelReads = setOf("search","detail","image","points","basket","papers","paper","config")
@Volatile private var connectionVersion = 0L

/** The WebView is an offline UI. Only the typed bridge below talks to the private network. */
class MainActivity : Activity() {
    private lateinit var page: WebView
    private lateinit var cm: ConnectivityManager
    private var removeBackListener: (() -> Unit)? = null
    private var handlingBack = false
    private var keyboardShown = false
    private var lastNetworkSnapshot: String? = null
    private var scanId: Int? = null
    private var takePhoto=false
    private var lanScan=false
    private var chooser: ValueCallback<Array<Uri>>? = null
    private var saveId:Int?=null
    private var foreground = false
    private val posture by lazy {
        FoldPosture(this) { tabletop ->
            if (foreground && !isDestroyed && !isFinishing)
                page.evaluateJavascript("if(window.mbTabletop)window.mbTabletop($tabletop)",null)
        }
    }
    private var verified = ""
    private var notifyRequest: Pair<Int,String>? = null
    private val last by lazy { getSharedPreferences("last-connection",Context.MODE_PRIVATE) }
    private val download by lazy { cacheDir.resolve("paper.part") }
    private val watch = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) = updateNetwork()
        override fun onLost(network: Network) = updateNetwork()
        override fun onLinkPropertiesChanged(network: Network, lp: LinkProperties) = updateNetwork()
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        cm = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        // Overlap the private node's cold start with WebView initialization.
        // Only a previously verified, auto-resuming embedded connection may
        // start early. No desktop call or grant is reused by this warm-up.
        tasks.execute {
            if (last.getBoolean("resume",false) && last.getString("mode","")=="embedded" &&
                !last.getString("host","").isNullOrEmpty()) {
                runCatching {
                    sendSnapshot()
                    Mobile.start(noBackupFilesDir.resolve("link").absolutePath,"embedded")
                    Mobile.warmLastPeer(last.getString("host",""))
                }
            }
        }
        page = WebView(this)
        val frame = FrameLayout(this)
        frame.addView(page, FrameLayout.LayoutParams(-1, -1))
        if (Build.VERSION.SDK_INT >= 30) {
            // API 35 is already edge-to-edge. Earlier releases still require explicit opt-in.
            @Suppress("DEPRECATION")
            if (Build.VERSION.SDK_INT < 35) window.setDecorFitsSystemWindows(false)
            frame.setOnApplyWindowInsetsListener { v, insets ->
                val handled = WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime()
                val p = insets.getInsets(handled)
                v.setPadding(p.left, p.top, p.right, p.bottom)
                val visible=insets.isVisible(WindowInsets.Type.ime())
                if(visible!=keyboardShown){
                    keyboardShown=visible
                    v.post{
                        if(!isDestroyed && !isFinishing) page.evaluateJavascript(
                            "window.mbKeyboard && window.mbKeyboard($keyboardShown)", null)
                    }
                }
                // The WebView already fits inside the padded frame. Dispatch
                // zeroes, including when the keyboard closes or the cutout
                // changes sides, so a prior inset cannot stick in the renderer.
                WindowInsets.Builder(insets).setInsets(handled, Insets.NONE).build()
            }
        }
        setContentView(frame)
        page.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            blockNetworkLoads = true
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            setSupportMultipleWindows(false)
            javaScriptCanOpenWindowsAutomatically = false
        }
        CookieManager.getInstance().setAcceptCookie(false)
        page.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) {
                if (url == ORIGIN+"index.html") posture.send(force=true)
            }
            override fun shouldOverrideUrlLoading(view: WebView, r: WebResourceRequest) = true
            override fun shouldInterceptRequest(view: WebView, r: WebResourceRequest): WebResourceResponse {
                val path = r.url.toString().removePrefix(ORIGIN)
                val mime = when(path){
                    "index.html" -> "text/html"
                    "app.js","about.js","bank.js","fold.js","crop.js","math/katex.min.js" -> "application/javascript"
                    "ui.css","about.css","bank.css","fold.css","crop.css","math/katex.min.css","math/stix/math.css" -> "text/css"
                    "math/stix/regular.woff2","math/stix/italic.woff2","math/stix/bold.woff2","math/stix/bold-italic.woff2" -> "font/woff2"
                    "logo.png" -> "image/png"
                    else -> if(Regex("math/fonts/KaTeX_[A-Za-z0-9_-]+\\.woff2").matches(path)) "font/woff2" else ""
                }
                if (mime.isEmpty() || !r.url.toString().startsWith(ORIGIN) || r.method != "GET")
                    return WebResourceResponse("text/plain","utf-8",403,"Blocked",emptyMap(),ByteArrayInputStream(ByteArray(0)))
                return WebResourceResponse(mime, if (mime == "image/png" || mime=="font/woff2") null else "utf-8",200,"OK",
                    mapOf("Cache-Control" to "no-store", "Content-Security-Policy" to
                     "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data: blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
                    assets.open(path))
            }
        }
        page.webChromeClient = object : WebChromeClient(){
            override fun onShowFileChooser(view: WebView, cb: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                chooser?.onReceiveValue(null)
                chooser = cb
                try {
                    startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply{
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = "image/*"
                        putExtra(Intent.EXTRA_MIME_TYPES,arrayOf("image/jpeg","image/png"))
                    }, PICK)
                } catch (_: Exception) { cb.onReceiveValue(null); chooser = null }
                return true
            }
        }
        page.addJavascriptInterface(Bridge(), "MathBankAndroid")
        if (Build.VERSION.SDK_INT >= 33) {
            removeBackListener = SystemBack.attach(this, ::navigateBack)
        }
        cm.registerDefaultNetworkCallback(watch)
        page.loadUrl(ORIGIN+"index.html")
    }

    // The workbench is a single document. WebView.goBack() cannot see its
    // nested question / paper / editor state. Leave IME handling to Android.
    private fun navigateBack(){
        if(handlingBack || isFinishing || isDestroyed) return
        handlingBack = true
        page.evaluateJavascript("typeof window.mbBack==='function' && window.mbBack('system')") { result ->
            handlingBack = false
            if(result=="false" && !isDestroyed && !isFinishing) moveTaskToBack(true)
        }
    }

    @Deprecated("Compatibility path for devices before Android 13")
    override fun onBackPressed() = navigateBack()

    private fun updateNetwork() {
        networks.execute { runCatching { sendSnapshot() } }
    }
    @Synchronized private fun sendSnapshot(){
        val rows=JSONArray()
        val network = cm.activeNetwork
        val lp=network?.let { cm.getLinkProperties(it) }
        val all=runCatching { NetworkInterface.getNetworkInterfaces()?.toList() }.getOrNull().orEmpty()
        for (nic in all.sortedBy { it.index }) {
            runCatching {
                val addresses = nic.interfaceAddresses.mapNotNull { a ->
                    a.address?.hostAddress?.substringBefore('%')?.let { ip -> "$ip/" + a.networkPrefixLength.toInt() }
                }
                rows.put(JSONObject().apply {
                    put("name",nic.name);put("index",nic.index);put("mtu",nic.mtu)
                    put("up",nic.isUp);put("loopback",nic.isLoopback);put("multicast",nic.supportsMulticast())
                    put("addresses",JSONArray(addresses.sorted()))
                })
            }
        }
        if (rows.length()==0 && lp?.interfaceName!=null) rows.put(JSONObject().apply{
            put("name",lp.interfaceName);put("index",1);put("mtu",1500);put("up",true)
            put("addresses",JSONArray(lp.linkAddresses.map { it.toString() }))
        })
        val gw=lp?.routes?.firstOrNull{it.isDefaultRoute}?.gateway?.hostAddress.orEmpty()
        // Returning from the background often repeats the very same callback.
        // Only invalidate pooled sockets for a real network or link change.
        val data = rows.toString()
        val fingerprint = "${network?.networkHandle}:${lp?.interfaceName}:$gw:$data"
        if(lastNetworkSnapshot == fingerprint)return
        Mobile.networkChanged(data,lp?.interfaceName.orEmpty(),gw)
        lastNetworkSnapshot=fingerprint
    }
    private fun reply(id:Int, raw:String) {
        val js = "window.mbResponse($id," + JSONObject.quote(raw) + ")"
        runOnUiThread {
            if(!isDestroyed && !isFinishing) page.evaluateJavascript(js,null)
        }
    }
    private fun error(id:Int,name:String)=reply(id,JSONObject().put("error",name).toString())
    private fun backgroundState(id: Int) {
        reply(id,JSONObject().put("enabled",ConnectionService.enabled(this,verified)).toString())
    }
    private fun background(id: Int, p: JSONObject) {
        if (!p.has("enabled")) { backgroundState(id); return }
        if (!p.getBoolean("enabled")) {
            ConnectionService.clear(this)
            backgroundState(id)
            return
        }
        if (!foreground || verified.isEmpty() || notifyRequest!=null) {
            error(id,"busy")
            return
        }
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED) {
            notifyRequest=id to verified
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS),NOTIFY)
            return
        }
        if (ConnectionService.hold(this,verified)) backgroundState(id) else error(id,"notification")
    }
    private fun releaseRetention() {
        verified=""
        ConnectionService.clear(this)
    }
    private inner class Bridge{
        @JavascriptInterface
        fun post(id:Int,op:String,body:String){
            if (id<1) return
            if (body.length > 4*1024*1024){error(id,"size");return}
            // Read one fixed APK asset on demand. No URL, desktop request
            // or filesystem argument may enter this offline branch.
            if (op=="licenses") {
                if (body!="{}") { error(id,"request");return }
                reads.execute {
                    try {
                        val content=assets.open("licenses.json").bufferedReader(Charsets.UTF_8).use { it.readText() }
                        reply(id,content)
                    } catch (_: Exception) { error(id,"storage") }
                }
                return
            }
            if (op=="background" || op=="release") {
                runOnUiThread {
                    if (isDestroyed || isFinishing) return@runOnUiThread
                    try {
                        if (op=="release") { releaseRetention(); reply(id,"{}") }
                        else background(id,JSONObject(body))
                    } catch (_: Exception) {
                        error(id,"notification")
                    }
                }
                return
            }
            if (op=="stop" || op=="forget") {
                // This bridge runs off the UI thread. Persist the stop before
                // acknowledging it even if WebView storage has not flushed.
                last.edit().putBoolean("resume",false).commit()
                runOnUiThread { releaseRetention() }
            }
            // Pick the worker before entering the serial queue. Otherwise even
            // a short read has to wait for a prior status call to finish.
            val envelope = if(op=="library" && body.length<=16384) {
                runCatching { JSONObject(body) }.getOrNull()
            } else null
            val parallel = envelope?.optJSONObject("body")?.optString("action") in parallelReads
            val version = connectionVersion
            val queue = when {
                !parallel -> tasks
                envelope?.optBoolean("preload")==true -> preloads
                else -> reads
            }
            queue.execute {
                try {
                    if(parallel && version!=connectionVersion) {
                        error(id,"cancel")
                        return@execute
                    }
                    val p=envelope ?: JSONObject(body)
                    when(op){
                        "start" -> {
                            connectionVersion++
                            sendSnapshot()
                            val mode=p.getString("mode")
                            val result=Mobile.start(noBackupFilesDir.resolve("link").absolutePath,mode)
                            if (JSONObject(result).has("error")) {
                                reply(id,result)
                            } else {
                                // The first launch after an upgrade has no native resume flag yet.
                                if (mode=="embedded" && last.getString("mode","")==mode &&
                                    last.getString("host","")==p.optString("host")) {
                                    Mobile.warmLastPeer(p.optString("host"))
                                }
                                val status=Mobile.state()
                                reply(id,if (JSONObject(status).has("error")) result else status)
                            }
                        }
                        "state" -> reply(id,Mobile.state())
                        "desks" -> reply(id,Mobile.desks())
                        "forget" -> {
                            connectionVersion++
                            val result=Mobile.forget(p.getString("host"))
                            if(result=="{}")last.edit().clear().putBoolean("resume",false).apply()
                            reply(id,result)
                        }
                        "remember" -> {
                            val mode=p.getString("mode")
                            val h=if(mode=="lan")p.getString("host").also{require(it.matches(Regex("mb-[a-f0-9]{16}\\.lan")))} else Mobile.canonicalHost(p.getString("host"))
                            val pairing=p.getString("pairing")
                            require(h.isNotEmpty() && mode in setOf("lan","embedded","system") &&
                                pairing.matches(Regex("[a-f0-9]{32}")))
                            runOnUiThread {
                                if(isDestroyed || isFinishing || version!=connectionVersion) return@runOnUiThread
                                verified="$mode/$h/$pairing"
                                last.edit().putString("host",h).putString("mode",mode).putBoolean("resume",true).apply()
                                if(ConnectionService.enabled(this@MainActivity,verified)) {
                                    if(foreground) ConnectionService.hold(this@MainActivity,verified)
                                } else ConnectionService.clear(this@MainActivity)
                                backgroundState(id)
                            }
                        }
                        "restore" -> reply(id,JSONObject().apply {
                            put("host",last.getString("host",""))
                            put("mode",last.getString("mode","embedded"))
                            if(last.contains("resume")) put("resume",last.getBoolean("resume",false))
                        }.toString())
                        "library" -> {
                            val payload=p.getJSONObject("body").toString().toByteArray(Charsets.UTF_8)
                            reply(id,Mobile.call(p.getString("host"),"library","",payload))
                        }
                        "chunk" -> {
                            require(saveId==null)
                            val chunk=Base64.decode(p.getString("data"),Base64.NO_WRAP)
                            val offset=p.getLong("offset")
                            if(offset==0L) download.delete()
                            require(offset==download.length() && offset+chunk.size <= 24*1024*1024)
                            download.appendBytes(chunk)
                            reply(id,"{}")
                        }
                        "save" -> {
                            val ext=p.getString("ext")
                            require(saveId==null && ext in listOf("docx","pdf") && download.length()==p.getLong("size"))
                            val mime=if(ext=="pdf")"application/pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                            runOnUiThread {
                                saveId=id
                                try{
                                    startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).apply{
                                        addCategory(Intent.CATEGORY_OPENABLE);type=mime
                                        putExtra(Intent.EXTRA_TITLE,p.getString("title").take(80)+"."+ext)
                                    },SAVE)
                                }catch(_:Exception){saveId=null;download.delete();error(id,"save")}
                            }
                        }
                        "stop" -> {connectionVersion++;Mobile.stop();reply(id,"{}")}
                        "login" -> {
                            val target=Mobile.loginURL()
                            if(target.isBlank()) error(id,"login")
                            else runOnUiThread {
                                try{
                                    startActivity(Intent(Intent.ACTION_VIEW,Uri.parse(target)).addCategory(Intent.CATEGORY_BROWSABLE))
                                    reply(id,"{}")
                                }catch(_:Exception){error(id,"browser")}
                            }
                        }
                        "host" -> {
                            val h=Mobile.canonicalHost(p.getString("host"))
                            if (h.isEmpty()) error(id,"host") else reply(id, JSONObject().put("host",h).toString())
                        }
                        "scan","photo" -> runOnUiThread {
                            if (scanId!=null) error(id,"busy") else {
                                scanId=id
                                takePhoto=op=="photo"
                                lanScan=p.optBoolean("lan",false)
                                if(checkSelfPermission(Manifest.permission.CAMERA)==PackageManager.PERMISSION_GRANTED) openScanner()
                                else requestPermissions(arrayOf(Manifest.permission.CAMERA),SCAN)
                            }
                        }
                        "api" -> {
                            val bytes=if (p.has("image")) Base64.decode(p.getString("image"),Base64.NO_WRAP) else ByteArray(0)
                            val operation = if(p.getString("op")=="status" && p.optBoolean("home")) "bootstrap" else p.getString("op")
                            reply(id,Mobile.call(p.getString("host"),operation,p.optString("id"),bytes))
                        }
                        else -> error(id,"request")
                    }
                }catch(_:Exception){error(id,"request")}
            }
        }
    }
    private fun openScanner(){
        try { startActivityForResult(Intent(this,ScanActivity::class.java).putExtra("photo",takePhoto),SCAN) }
        catch(_:Exception){scanId?.let{error(it,"camera")};scanId=null}
    }
    override fun onRequestPermissionsResult(code:Int,p:Array<out String>,g:IntArray){
        super.onRequestPermissionsResult(code,p,g)
        if(code==NOTIFY){
            val (id,key)=notifyRequest?:return
            notifyRequest=null
            if(key==verified && g.firstOrNull()==PackageManager.PERMISSION_GRANTED &&
                ConnectionService.hold(this,verified)) backgroundState(id)
            else error(id,"notification")
            return
        }
        if(code==SCAN){
            if (g.firstOrNull()==PackageManager.PERMISSION_GRANTED) openScanner()
            else {scanId?.let{error(it,"camera")};scanId=null}
        }
    }
    override fun onActivityResult(code:Int,status:Int,data:Intent?){
        super.onActivityResult(code,status,data)
        if(code==SCAN) {
            val raw=data?.getStringExtra("code")
            scanId?.let{
                if(status==RESULT_OK && takePhoto) {
                    val id=it
                    tasks.execute{
                        val file=cacheDir.resolve("capture.jpg")
                        try{
                            require(file.length() in 1..3_000_000)
                            reply(id,JSONObject().put("image",Base64.encodeToString(file.readBytes(),Base64.NO_WRAP)).toString())
                        }catch(_:Exception){error(id,"image")}
                        finally{file.delete()}
                    }
                }
                else if(status==RESULT_OK && raw!=null && lanScan){
                    val id=it
                    tasks.execute{connectionVersion++;reply(id,Mobile.scanLAN(raw))}
                }
                else if(status==RESULT_OK && raw!=null) reply(it,JSONObject().put("host",raw).toString())
                else error(it,if(data?.getBooleanExtra("camera",false)==true)"camera" else "cancel")
            }
            scanId=null
        }
        if(code==PICK){
            val uri=data?.data
            val ok=status==RESULT_OK && uri!=null && uri.scheme=="content" && (data.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION)!=0
            chooser?.onReceiveValue(if(ok) arrayOf(uri!!) else null)
            chooser=null
        }
        if(code==SAVE){
            val id=saveId?:return
            val uri=data?.data
            tasks.execute{
                try{
                    if(status!=RESULT_OK || uri==null || uri.scheme!="content"){
                        error(id,"cancel")
                    }else{
                        val stream=contentResolver.openOutputStream(uri,"wt")?:throw IllegalStateException()
                        stream.use{to-> download.inputStream().use{it.copyTo(to)}}
                        reply(id,"{}")
                    }
                }catch(_:Exception){error(id,"save")}
                finally{download.delete();saveId=null}
            }
        }
    }
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        page.requestApplyInsets()
        posture.changed()
    }
    override fun onResume() {
        super.onResume()
        foreground=true
        updateNetwork()
        page.onResume()
        posture.start()
        posture.changed()
        page.evaluateJavascript("if(window.mbResume)window.mbResume()",null)
    }
    override fun onPause(){
        foreground=false
        posture.stop()
        page.evaluateJavascript("if(window.mbSuspend)window.mbSuspend()",null)
        page.onPause()
        super.onPause()
    }
    override fun onDestroy(){
        posture.stop()
        removeBackListener?.invoke()
        removeBackListener=null
        cm.unregisterNetworkCallback(watch)
        chooser?.onReceiveValue(null)
        page.removeJavascriptInterface("MathBankAndroid")
        page.destroy()
        if(isFinishing) tasks.execute{connectionVersion++;Mobile.stop()}
        super.onDestroy()
    }
}
