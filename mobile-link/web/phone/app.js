'use strict';
(function(){
 const $=id=>document.getElementById(id);
 const mobile=window.MathBankAndroid;
 // The APK positions its entire WebView inside the system bars. Some
 // WebViews still expose the screen's cutout through CSS environment values.
 if(mobile)document.documentElement.classList.add('android-host');
 const saved=(key,def='')=>{try{return localStorage.getItem('link.'+key)||def}catch(e){return def}};
 const save=(key,value)=>{try{localStorage.setItem('link.'+key,value);return true}catch(e){return false}};
 let mode=mobile?saved('mode',saved('host')?'embedded':'lan'):'system',host=mobile?saved('host'):location.hostname;
 let scanOnStart=false,disconnected=saved('connect')==='no';
 let screen='',version=0,seq=0,timer,checking=-1,transferring=false,figure=null,waiting=false;
 let pairing='',startedAt=0,needLookup=false,lookupTries=0;
 let paused=false,failures=0,suspended=false,resumeGeneration=0;
 const inBackground=()=>suspended||document.hidden;
 let settings=null,lastReturn=0,lastSource='';
 let lastHost=saved('verified',host),lastMode=saved('verifiedMode',mode),level='sample',library=null;
 let tabletop=false;
 if(mobile)window.mbTabletop=value=>{
   tabletop=value===true;
   library?.posture(tabletop);
 };
 const stopCodes=new Set(['changed','host','certificate','identity','origin','request','storage','unsupported','integrity','conflict','protocol']);
 const calls=new Map();
 const labels={lan:'局域网直连',direct:'直连',peer:'节点中继',derp:'DERP 中继',unknown:'路径待确认'};
 const routes={
  lan:'手机和电脑在当前局域网内直接加密通信。离开这个网络后，需要两端切到跨网连接。',
  direct:'手机和电脑通过 Tailscale 直接传输加密数据，通常延迟更低。网络变化时可能自动切换到中继。',
  peer:'同一私网中的另一台设备转发加密数据。中继无法读取题目。网络允许时会自动尝试直连。',
  derp:'Tailscale 的 DERP 服务器转发加密数据，无法读取题目。多一次转发可能稍慢，刚连上时很常见。网络允许时会自动尝试直连。',
  unknown:'正在确认传输路径，稍后可点「测速」刷新。'
 };
 function routeInfo(route,ms){
   const label=labels[route]||labels.unknown;
   $('path').textContent=label+(ms==null?'':' · '+ms+' ms');
   $('routeTitle').textContent=label;
   $('routeNote').textContent=routes[route]||routes.unknown;
 }
 function routePanel(open){
   $('routeInfo').hidden=!open;
   $('path').setAttribute('aria-expanded',String(open));
   navigation();
 }
 $('path').onclick=()=>routePanel($('routeInfo').hidden);
 const retentionNote=$('holdNote').textContent;
 function retained(value){
   $('hold').setAttribute('aria-checked',String(value.enabled===true));
 }
 async function checkRetention(){
   if(!mobile||!settings||$('hold').disabled)return;
   const current=settings;
   try{
     const value=await native('background');
     if(current===settings)retained(value);
   }catch(_){if(current===settings)$('retention').hidden=true}
 }
 $('hold').onclick=async()=>{
   if(!mobile||!settings)return;
   const current=settings;
   const enabled=$('hold').getAttribute('aria-checked')!=='true';
   $('hold').disabled=true;
   $('holdNote').classList.remove('warn');$('holdNote').textContent=retentionNote;
   try{
     const value=await native('background',{enabled});
     if(current===settings)retained(value);
   }catch(e){
     if(current!==settings)return;
     $('holdNote').classList.add('warn');
     $('holdNote').textContent=e.message==='notification'?'未开启。请在系统设置中允许 MathBank Link 显示连接通知，再重试。':'未能更改后台设置，请回到题库后重试。';
   }finally{$('hold').disabled=false}
 };
 const messages={
  invitation:'邀请已过期、已使用或设备授权已撤销。请在电脑上生成新的局域网二维码。',
  badQR:'请扫描电脑「手机连接」中的局域网二维码。跨网二维码需要在「应用内连接」模式下使用。',
  localOnly:'请让手机和电脑接入同一 Wi-Fi，确认电脑选择了正确的网卡，再重试。',
  protocol:'电脑端与手机的通信版本不一致。请更新两端后重新连接。',
  changed:'相同地址对应的私网设备已变化。请先在电脑上确认是否重新注册了这台电脑，核实后再扫码。',
  host:'请扫描管理页上的二维码，或输入完整的 ts.net 私网地址。',login:'登录链接尚未就绪，请稍后再试。',browser:'无法打开浏览器，请检查手机的默认浏览器。',
  storage:'无法保存设备信息，请检查可用空间和浏览器存储权限。',identity:'电脑未能验证这台设备的私网身份。',peer:'私网里找不到这台电脑。请确认两端属于同一网络，且地址正确。',startup:'内置连接未能启动。可以切到官方客户端再连接。',offline:'连接尚未启动。请重新连接。',connection:'连不上电脑。请检查电脑是否唤醒、是否已开启手机连接。',timeout:'连接超时。请检查网络，稍后重试。',camera:'相机暂不可用，仍可手动输入电脑地址。',certificate:'无法验证电脑的 HTTPS 证书，连接已停止。',unpaired:'这台设备尚未配对，或授权已经撤销。',request:'请求未完成，请重试。',size:'图片过大。请选择较小的 JPG 或 PNG。',image:'图片无法读取。请选择 JPG 或 PNG。',conflict:'这个请求编号对应另一张图片，请核对回执。',missing:'电脑暂时查不到这份回执。可以稍后再查询。',busy:'当前请求较多，请稍后再试。',closed:'请先在电脑上点「允许新配对」。',integrity:'图片校验结果不一致，请重新连接。',unexpected:'未收到有效的题库响应。请检查私网地址。',origin:'地址与已配对的电脑不符。',unsupported:'需要支持安全连接和图片校验的浏览器，请更新 Safari 或 Android WebView。'
 };
 function notice(err){
   const code=err && err.message;
   $('error').hidden=!err||code==='cancel';
   $('error').textContent=err?(messages[code]||messages.connection):'';
 }
 function screenTo(id){
   if(screen===id)return;
   if(mobile&&screen==='online')native('release').catch(()=>{});
   $('retention').hidden=true;
   routePanel(false);
   settings=null;$('change').textContent='连接设置';
   version++;clearTimeout(timer);waiting=false;
   for(const key of ['welcome','login','choose','pair','online'])$(key).hidden=key!==id;
   $('change').hidden=!mobile||id==='welcome';
   if(id!=='online'){
     if(library){library.close();library=null}
     $('bank').hidden=true;document.body.classList.remove('inBank');
     figure=null;$('diagram').removeAttribute('src');$('diagram').hidden=true;
     pairing='';needLookup=false;lookupTries=0;
     $('receipt').hidden=true;
     $('sample').querySelector('details').open=false;
     $('stem').textContent='';$('solution').textContent='';$('send').disabled=true;
   }
   screen=id;notice(null);window.scrollTo(0,0);navigation();
 }
 function showSettings(){
   if(settings){returnSettings();return}
   if(transferring||(library&&library.isBusy()))return;
   if(screen==='online'){
     settings={mode,host,y:window.scrollY};
     $('retention').hidden=false;
     $('holdNote').classList.remove('warn');$('holdNote').textContent=retentionNote;
     checkRetention();
     $('online').hidden=true;$('welcome').hidden=false;
     document.body.classList.remove('inBank');
     $('change').textContent=library?'返回题库':'返回演示';
     window.scrollTo(0,0);
   }else screenTo('welcome');
   setMode(mode);$('disconnect').hidden=false;
 }
 function returnSettings(){
   if(!settings)return;
   const previous=settings;
   settings=null;mode=previous.mode;host=previous.host;
   $('welcome').hidden=true;$('online').hidden=false;
   $('change').textContent='连接设置';
   document.body.classList.toggle('inBank',!!library);
   window.scrollTo(0,previous.y);
   library?.resize();
   ping();
 }
 const about=window.createAboutPage({
   android:!!mobile,back:()=>window.mbBack('button'),navigation,
   read:async()=>{
     if(mobile)return native('licenses');
     const response=await fetch('/licenses.json',{credentials:'omit',cache:'no-store',redirect:'error'});
     if(!response.ok)throw new Error('unavailable');
     return response.json();
   }
 });
 function canGoBack(){
   if(about.opened())return true;
   if(settings||transferring||!$('routeInfo').hidden)return true;
   if(screen==='online')return library?library.canReturn():!!$('sample').querySelector('details[open]');
   return !!mobile&&!!screen&&screen!=='welcome';
 }
 function navigateBack(source){
   const now=performance.now();
   // Some Android navigation implementations deliver both the completed
   // touch gesture and a system callback. Consume that pair just once.
   if(now-lastReturn<350 && ((source==='system'&&lastSource==='edge')||
      (source==='edge'&&lastSource==='system')))return true;
   lastReturn=now;lastSource=source;
   // On three-button navigation a swipe can reach the page while the IME
   // is still open. Match the first press of the system Back key.
   if(source==='edge'&&document.body.classList.contains('typing')&&document.activeElement?.matches(editable)){
     document.activeElement.blur();return true;
   }
   if(about.opened()){about.back();return true}
   if(settings){returnSettings();return true}
   if(transferring)return true;
   if(!$('routeInfo').hidden){routePanel(false);return true}
   if(screen==='online'){
     if(library)return library.back();
     const expanded=$('sample').querySelector('details[open]');
     if(expanded){expanded.open=false;return true}
     return false;
   }
   if(!mobile)return false;
   if(screen==='pair'&&!paused){chooseComputer();return true}
   if(screen&&screen!=='welcome'){showSettings();return true}
   return false;
 }
 window.mbBack=(source='button')=>{
   const consumed=navigateBack(source);
   navigation();
   return consumed;
 };
 // Safari owns its own edge gestures. Keep only a same-document back entry,
 // containing no peer ID, question text or credential.
 let browserPop=false,scheduled=false;
 function navigation(){
   if(mobile||scheduled)return;
   scheduled=true;
   Promise.resolve().then(()=>{
     scheduled=false;
     if(browserPop)return;
     const armed=!!(history.state&&history.state.mbLink);
     if(canGoBack()&&!armed)history.pushState({mbLink:true},'');
     else if(!canGoBack()&&armed){browserPop=true;history.back()}
   });
 }
 if(!mobile){
   if('scrollRestoration' in history)history.scrollRestoration='manual';
   if(history.state&&history.state.mbLink)history.replaceState(null,'');
   window.addEventListener('popstate',()=>{
     if(browserPop){browserPop=false;navigation();return}
     if(!(history.state&&history.state.mbLink)&&canGoBack())window.mbBack('browser');
   });
   document.addEventListener('toggle',navigation,true);
   document.addEventListener('click',navigation,true);
 }else{
   // Three-button Android and OEM WebViews may send raw edge swipes instead
   // of system back. Keep selection, zoom, formula scrolling and vertical
   // page gestures independent. Only commit on release, never on cancel.
   let drag=null;
   const cue=document.createElement('div');
   cue.className='back-cue';cue.setAttribute('aria-hidden','true');cue.hidden=true;
   document.body.appendChild(cue);
   function reset(){drag=null;cue.hidden=true}
   document.addEventListener('touchstart',event=>{
     reset();
     if(event.touches.length!==1||!canGoBack()||window.visualViewport&&window.visualViewport.scale>1.03)return;
     const t=event.touches[0],edge=Math.min(30,innerWidth*.08);
     const dir=t.clientX<edge?1:t.clientX>innerWidth-edge?-1:0;
     if(!dir||event.target.closest('input,textarea,select,[contenteditable],.bk-nav,.bk-picture,.bk-eq,.crop-surface,.fold-sheet'))return;
     const math=event.target.closest('.bk-math');
     if((math&&math.scrollWidth>math.clientWidth+2)||String(window.getSelection()||''))return;
     drag={x:t.clientX,y:t.clientY,dir,threshold:Math.max(62,Math.min(100,innerWidth*.2)),active:false};
   },{passive:true});
   document.addEventListener('touchmove',event=>{
     if(!drag)return;
     if(event.touches.length!==1){reset();return}
     const t=event.touches[0],dx=(t.clientX-drag.x)*drag.dir,dy=Math.abs(t.clientY-drag.y);
     if(!drag.active){
       if(dy>10&&dy>dx*.65||dx< -8){reset();return}
       if(dx<14||dx<dy*1.6)return;
       drag.active=true;cue.hidden=false;
       cue.classList.toggle('right',drag.dir<0);
       cue.textContent=drag.dir>0?'‹':'›';
       cue.style.top=Math.max(30,Math.min(drag.y,innerHeight-30))+'px';
     }
     if(event.cancelable)event.preventDefault();
     cue.classList.toggle('ready',dx>=drag.threshold&&dx>dy*1.45);
     cue.style.transform='translate('+drag.dir*(Math.min(1,Math.max(0,dx/drag.threshold))*34-9)+'px,-50%)';
   },{passive:false});
   document.addEventListener('touchcancel',reset,{passive:true});
   document.addEventListener('touchend',event=>{
     const d=drag;reset();
     if(!d||!d.active||event.touches.length)return;
     if(event.cancelable)event.preventDefault();
     const t=event.changedTouches[0],dx=(t.clientX-d.x)*d.dir;
     if(dx>=d.threshold&&dx>1.45*Math.abs(t.clientY-d.y))window.mbBack('edge');
   },{passive:false});
   window.addEventListener('blur',reset);
 }
 document.addEventListener('keydown',event=>{
   if(event.key==='Escape'&&!event.defaultPrevented){
     if(event.target.matches('input,textarea,select'))event.target.blur();
     else if(window.mbBack('keyboard'))event.preventDefault();
   }
 });
 // The Android host has already resized the WebView for the IME. A fixed
 // tab strip must not sit on top of the caret in that reduced viewport.
 const editable='textarea,input:not([type="file"]):not([type="radio"]),[contenteditable]';
 function revealField(){
   const target=document.activeElement;
   if(!target||!target.matches(editable)||!document.body.classList.contains('typing'))return;
   const rect=target.getBoundingClientRect(),vv=window.visualViewport;
   const top=(vv?vv.offsetTop:0)+(document.querySelector('.bk-toolbar')?62:10);
   const bottom=(vv?vv.offsetTop+vv.height:innerHeight)-15;
   if(rect.height>bottom-top){
     if(rect.top>=bottom||rect.bottom<=top)target.scrollIntoView({block:'center'});
   }else if(rect.bottom>bottom||rect.top<top)target.scrollIntoView({block:'center'});
 }
 let revealTimer;
 function afterResize(){
    clearTimeout(revealTimer);revealTimer=setTimeout(revealField,115);
 }
 window.mbKeyboard=visible=>{
   document.body.classList.toggle('typing',visible);
   if(visible)afterResize();
 };
 let tall=innerHeight;
 function resized(){
    const height=window.visualViewport?window.visualViewport.height:innerHeight;
    if(window.visualViewport&&window.visualViewport.scale>1.04)return;
    tall=Math.max(tall,innerHeight);
    if(document.activeElement?.matches(editable))window.mbKeyboard(tall-height>116);
    afterResize();
 }
 window.addEventListener('resize',resized);
 window.addEventListener('orientationchange',()=>{tall=0;window.mbKeyboard(false)});
 if(window.visualViewport)window.visualViewport.addEventListener('resize',resized);
 document.addEventListener('focusin',afterResize);
 document.addEventListener('focusout',()=>requestAnimationFrame(()=>{
   if(!document.activeElement?.matches(editable))window.mbKeyboard(false);
 }));
 function valid(v){if(v.error)throw Object.assign(new Error(v.error),{info:v});return v}
 window.mbResponse=(id,raw)=>{
   const cb=calls.get(id);if(!cb)return;
   calls.delete(id);clearTimeout(cb[2]);
   try{cb[0](valid(JSON.parse(raw)))}catch(e){cb[1](e)}
 };
 function native(op,body={}){
   return new Promise((resolve,reject)=>{
    if(calls.size>=8){reject(new Error('busy'));return}
    const id=++seq;
    const expiry=setTimeout(()=>{calls.delete(id);reject(new Error('timeout'))},['scan','photo','save'].includes(op)?300000:95000);
    calls.set(id,[resolve,reject,expiry]);
    try{mobile.post(id,op,JSON.stringify(body))}catch(e){clearTimeout(expiry);calls.delete(id);reject(e)}
   });
 }
 function encode(bytes){
   let t='';for(let i=0;i<bytes.length;i+=16384)t+=String.fromCharCode.apply(null,bytes.subarray(i,i+16384));
   return btoa(t);
 }
 function hex(bytes){return Array.from(bytes,x=>x.toString(16).padStart(2,'0')).join('')}
 async function sha(bytes){
   if(!window.crypto||!crypto.subtle)throw new Error('unsupported');
   return hex(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)));
 }
 async function api(op,id='',bytes,home=false){
   function checked(reply){
    if(op==='status'||op==='pair'){
     if(reply.protocol!==1||!['pending','closed','idle','ready'].includes(reply.state))throw new Error('protocol');
     if(reply.state==='ready'&&!/^[0-9a-f]{32}$/.test(reply.pairing))throw new Error('protocol');
     if(reply.state==='pending'&&!/^[0-9]{6}$/.test(reply.code))throw new Error('protocol');
    }
    return reply;
   }
   if(mobile)return checked(await native('api',{host,op,id,home,image:bytes?encode(bytes):undefined}));
   const options={headers:{'X-MathBank-Link':'1'},credentials:'same-origin',redirect:'error',cache:'no-store'};
   if(home)options.headers['X-Link-Home']='1';
   if(op==='pair'||op==='upload')options.method='POST';
   if(bytes)options.body=bytes;
   const abort=new AbortController();options.signal=abort.signal;
   const timeout=setTimeout(()=>abort.abort(),op==='upload'?75000:20000);
   try{
    const res=await fetch('/v1/'+op+(id?'/'+id:''),options);
    return checked(valid(await res.json()));
   }catch(e){if(abort.signal.aborted)throw new Error('timeout');throw e;
   }finally{clearTimeout(timeout)}
 }
 function setMode(current){
  mode=current;
   for(const id of ['lan','embedded','system']) $(id).setAttribute('aria-pressed',String(mode===id));
   const remembered=saved('computer.'+mode,mode===lastMode?lastHost:'');
   $('newHost').hidden=!remembered;
   if(mode==='lan'){
    $('welcomeTitle').textContent=remembered?'上次连接 · 局域网电脑':'连接你的电脑';
    $('welcomeNote').textContent='电脑与手机在同一网络时，从电脑上的「手机连接」打开局域网直连，首次扫码即可配对。';
    $('explain').textContent='无需登录或启动 Tailscale。外出时可切换到应用内连接。';
    $('begin').textContent=remembered?'重新连接上次电脑':'局域网扫码直连';
    return;
   }
  $('explain').textContent=mode==='embedded'?'内置 Tailscale，只连接题库，无需系统 VPN 权限。':'先打开官方 Tailscale 并连接私网，无需选择出口节点。';
  $('begin').textContent=mode==='embedded'?'连接 Tailscale':'通过官方客户端连接';
   if(remembered){
    $('welcomeTitle').textContent='上次连接 · '+remembered.split('.')[0];
    $('welcomeNote').textContent=disconnected?'已暂时断开，配对仍保留。点下方按钮重新连接。':'已记住这台电脑。关闭或重启应用后会自动重连。';
    $('begin').textContent='重新连接上次电脑';
   }else{
    $('welcomeTitle').textContent='连接你的电脑';
    $('welcomeNote').textContent='两端登录同一个 Tailscale 私网。第一次由电脑确认，之后自动重连。';
   }
 }
 function soon(fn,ms){clearTimeout(timer);timer=setTimeout(fn,ms)}
 function retryDelay(){
   const cap=Math.min(30000,2000*Math.pow(2,Math.min(4,failures++)));
   return Math.round(cap*(.9+Math.random()*.1));
 }
 // A different peer must never trigger silent trust or a switch to the other transport.
 function halt(err){
   if(err.message==='reauth'){start();return true}
   if(mode==='lan'&&['invitation','badQR','certificate'].includes(err.message)){
    screenTo('pair');paused=true;clearTimeout(timer);
    $('pairTitle').textContent='请重新核对电脑';
    $('pairHelp').textContent='确认电脑身份后，从电脑上的「手机连接」获取新的二维码。';
    for(const id of ['number','waiting','request','retry','forget'])$(id).hidden=true;
    $('scanAgain').hidden=false;notice(err);return true;
   }
   if(!stopCodes.has(err.message))return false;
   screenTo('pair');paused=true;clearTimeout(timer);
   const changed=!!mobile&&err.message==='changed';
   $('pairHost').textContent=host;
   $('pairTitle').textContent=changed?'电脑身份发生变化':'连接已暂停';
   $('pairHelp').textContent='请核对后再继续。';
   $('number').hidden=$('waiting').hidden=$('request').hidden=true;
   $('retry').hidden=changed;$('forget').hidden=!changed;
   notice(err);
   return true;
 }
 async function start(){
   paused=false;failures=0;
   screenTo('login');
   startedAt=Date.now();
   const v=version;notice(null);
   $('loginTitle').textContent='正在连接私网';$('sign').hidden=true;
   $('loginHint').textContent='首次连接可能需要一点时间。';
   try{
    const status=await native('start',{mode,host});if(v!==version)return;
    disconnected=false;save('mode',mode);save('connect','yes');
    await nodeStatus(status);
   }catch(e){if(v===version){$('loginTitle').textContent='启动未完成';notice(e)}}
 }
 async function nodeStatus(initial){
   if(screen!=='login'||checking===version||inBackground())return;
   const v=version;checking=v;
   try{
    const n=initial?.state?initial:await native('state');if(v!==version)return;
    if(n.state==='Running'){
      if(mode==='lan'&&host&&host!==n.lanHost)host='';
      if(host)openPair();
      else{chooseComputer();if(scanOnStart&&mode==='lan')$('scan').click()}
      scanOnStart=false;return;
    }
    const slow=Date.now()-startedAt>16000;
    $('sign').hidden=!n.canLogin;
    if(n.state==='NeedsMachineAuth'){
     $('loginTitle').textContent='等待设备审批';$('loginHint').textContent='请在 Tailscale 管理页批准这部手机，然后返回。';
    }else if(n.state==='NeedsLogin'||n.canLogin){
     $('loginTitle').textContent='登录 Tailscale';
     $('loginHint').textContent=n.canLogin?'使用与电脑相同的私网账号。登录完成后回到这里。':slow?'暂时没有拿到登录链接。请检查手机网络，也可以在连接设置中选择官方客户端。':'正在获取登录链接，稍后可在浏览器完成登录。';
    }else{
     $('loginTitle').textContent=slow?'仍在尝试连接':'正在连接私网';
     $('loginHint').textContent=slow?'请检查网络能否访问 Tailscale。恢复联网后会自动重试，也可在连接设置中切换模式。':'请保持联网，等待私网就绪。';
    }
    // Poll only local state while the embedded node starts. No additional
    // desktop requests, pairing attempts or uploads are triggered here.
    const elapsed=Date.now()-startedAt;
    soon(nodeStatus,n.canLogin||elapsed>5000?1600:elapsed<1500?120:280);
   }catch(e){if(v===version){notice(e);soon(nodeStatus,1500)}}finally{if(checking===v)checking=-1}
 }
 async function chooseComputer(){
   screenTo('choose');
   $('desks').textContent='';
   $('manual').hidden=mode==='lan';
   $('chooseNote').textContent=mode==='lan'?'请扫描电脑「手机连接」中的一次性局域网二维码。两端需接入同一网络。':'先在电脑上点「允许新配对」。点选发现的电脑，或扫描管理页上的二维码。';
   if(mode!=='embedded')return;
   const v=version;
   const peers=await native('desks').catch(()=>[]);
   if(v!==version||!Array.isArray(peers))return;
   for(const name of peers){
     const b=document.createElement('button');
     b.className='secondary';b.textContent='连接 '+name.split('.')[0];
     b.onclick=()=>chooseHost(name);$('desks').append(b);
   }
 }
 async function chooseHost(value){
   const v=version;
   try{
    const h=(await native('host',{host:value})).host;
    if(v!==version)return;
    host=h;$('host').value=h;openPair();
   }catch(e){notice(e)}
 }
 function openPair(){
   paused=false;failures=0;$('forget').hidden=true;
   screenTo('pair');$('pairHost').textContent=mode==='lan'?'局域网电脑':host;
   $('scanAgain').hidden=mode!=='lan';
   $('number').hidden=$('waiting').hidden=$('retry').hidden=$('request').hidden=true;
   $('pairTitle').textContent='正在连接电脑';$('pairHelp').textContent='验证这台电脑的私网身份。';checkPair();
 }
 async function checkPair(request=false){
   if(screen!=='pair'||waiting||paused||inBackground())return;
   const v=version;waiting=true;notice(null);$('request').disabled=true;
   try{
    const info=await api(request?'pair':'status','',undefined,!request);
    if(v!==version||inBackground())return;
    failures=0;
    if(info.state==='ready'){connected(info);return}
    const pending=info.state==='pending',closed=info.state==='closed';
    $('number').hidden=$('waiting').hidden=!pending;
    $('request').hidden=pending||closed;$('retry').hidden=!closed;
    $('pairTitle').textContent=pending?'请在电脑上确认':closed?'等待电脑开启配对':'与这台电脑配对';
    $('pairHelp').textContent=pending?'确认两边的六位数字一致后，在电脑上点「允许」。':closed?'请在管理页点「允许新配对」，然后在这里重新连接。':'点击下方按钮，再到电脑上确认你的设备。';
    if(pending){
     $('number').textContent=info.code.slice(0,3)+' '+info.code.slice(3);
     $('waiting').textContent='剩余 '+Math.floor(info.remaining/60)+' 分 '+(info.remaining%60)+' 秒';
     soon(()=>checkPair(),1500)
    }else if(closed){soon(()=>checkPair(),4500)}
   }catch(e){
     if(v!==version)return;
     if(halt(e))return;
     $('number').hidden=$('waiting').hidden=true;$('retry').hidden=false;
     $('pairTitle').textContent='连接未完成';$('pairHelp').textContent=mode==='lan'?'若电脑地址变化，请在电脑上生成新二维码。':mode==='system'&&mobile?'请检查官方 Tailscale 客户端的连接。':'可以检查网络后重试。';
     const delay=retryDelay();
     $('pairHelp').textContent+=' '+Math.ceil(delay/1000)+' 秒后自动检查。';
     notice(e);soon(()=>checkPair(),delay);
   }finally{waiting=false;$('request').disabled=false}
 }
 function receiptKey(){return 'receipt.'+(mobile?mode:'web')+'.'+host+'.'+pairing}
 function remember(value){if(!save(receiptKey(),JSON.stringify(value)))throw new Error('storage')}
 function previous(){try{return JSON.parse(saved(receiptKey(),'null'))}catch(e){return null}}
 function renderReceipt(r){
   $('receipt').hidden=!r;if(!r)return;
   $('verdict').dataset.pending=String(!r.confirmed);
   $('verdict').textContent=r.confirmed?'已核对回执，图片一致':'等待核对回执';
   $('meta').textContent=(r.confirmed?r.width+' × '+r.height+' · ':'')+r.bytes.toLocaleString()+' 字节';
   $('ref').textContent='编号 '+r.id.slice(0,8)+' · SHA-256 '+r.sha.slice(0,12)+'…';
 }
 function controls(busy){
   transferring=busy;
   for(const b of ['change','query','other'])$(b).disabled=busy;
   $('send').disabled=busy||!figure;
 }
 async function business(body,preload){
   if(mobile)return native('library',{host,body,preload});
   const abort=new AbortController(),timeout=setTimeout(()=>abort.abort(),75000);
   try{
    const res=await fetch('/v1/library',{method:'POST',headers:{'Content-Type':'application/json','X-MathBank-Link':'1'},
     credentials:'same-origin',redirect:'error',cache:'no-store',signal:abort.signal,body:JSON.stringify(body)});
    return valid(await res.json());
   }finally{clearTimeout(timeout)}
 }
 function permissions(scope,firstPage){
   level=scope||'sample';
   if(library){library.close();library=null}
   const real=level!=='sample';
   $('bank').hidden=!real;$('sample').hidden=real;document.body.classList.toggle('inBank',real);
   if(real){
    const v=version;
    library=window.createLibrary({
      scope:level, key:receiptKey(), phone:!!mobile, firstPage,inBackground,tabletop,
      navigation,back:()=>window.mbBack('button'),
      native, encode, sha, hex,
      call:async (request,preload)=>{
        if(v!==version)throw new Error('unpaired');
        const owner=library;
        try{return await business(request,preload)}catch(e){
         if(v===version&&(!owner||owner===library)){
          if(e.message==='unpaired')openPair();
          else if(e.message==='forbidden'){library?.invalidate();soon(ping,50)}
          else if(['changed','certificate','reauth','identity','origin','protocol'].includes(e.message))halt(e);
         }
         throw e;
        }
      }
    });
   }else if(!figure)download();
 }
 function connected(info){
   screenTo('online');
   pairing=info.pairing||'';
   needLookup=!!previous()&&!previous().confirmed;
   $('nodeName').textContent=mode==='lan'?'我的电脑':host.split('.')[0];
   routeInfo(info.route);
   $('nodeName').parentElement.classList.remove('offline');
   $('download').textContent='正在读取';
   $('receipt').hidden=true;
   renderReceipt(previous());
   if(mobile){
      lastHost=host;lastMode=mode;save('host',host);save('verified',host);save('verifiedMode',mode);
      save('computer.'+mode,host);
      native('remember',{host,mode,pairing}).catch(()=>{});
   }
   permissions(info.scope,info.home);
   // The initial status already authenticated the connection. Let the first
   // screen finish before the next heartbeat. Manual speed tests stay live.
   if(library)soon(ping,15000);
 }
 async function download(){
   const v=version;
   try{
    const q=await api('question');
    const bytes=Uint8Array.from(atob(q.picture),ch=>ch.charCodeAt(0));
    if((await sha(bytes))!==q.sha256)throw new Error('integrity');
    if(v!==version)return;
    figure=bytes;$('stem').textContent=q.content;$('solution').textContent=q.solution;
    $('diagram').src='data:image/png;base64,'+q.picture;$('diagram').hidden=false;
    $('download').textContent=bytes.length.toLocaleString()+' 字节 · 已校验';
    $('send').disabled=transferring;
    ping();
   }catch(e){
    if(v!==version)return;
    if(e.message==='unpaired'){openPair();return}
    if(halt(e))return;
    $('download').textContent='配图读取失败，点测速重试';notice(e);soon(ping,8000);
   }
 }
 let pinging=false;
 async function ping(){
   if(screen!=='online'||settings||pinging||inBackground())return;
   const v=version,stamp=resumeGeneration;pinging=true;$('ping').disabled=true;
   const begin=performance.now();
   try{
    const info=await api('status');
    if(v!==version||stamp!==resumeGeneration)return;
    if(info.state!=='ready'||(info.pairing||'')!==pairing){openPair();return}
    failures=0;
    routeInfo(info.route,Math.round(performance.now()-begin));
    $('nodeName').parentElement.classList.remove('offline');
    if((info.scope||'sample')!==level)permissions(info.scope);
    if(library)library.reconnected();
    else if(!figure)download();
    else if(needLookup&&!transferring&&lookupTries<3)await queryReceipt();
   }catch(e){
    if(v===version&&stamp===resumeGeneration){
      if(halt(e))return;
      library?.invalidate();
      $('path').textContent='正在重连';
      $('routeTitle').textContent='正在重连';
      $('routeNote').textContent='请确认电脑已唤醒、手机连接已开启，网络恢复后会自动检查。';
      $('nodeName').parentElement.classList.add('offline');
    }
   }finally{
    pinging=false;$('ping').disabled=false;
    if(v===version&&!inBackground()){
      const delay=$('nodeName').parentElement.classList.contains('offline')?retryDelay():(needLookup&&lookupTries<3?5000:15000);
      soon(ping,stamp===resumeGeneration?delay:0);
    }
   }
 }
 async function queryReceipt(){
   const r=previous();
   if(!r||transferring)return;
   const v=version;
   controls(true);notice(null);
   $('verdict').textContent='正在查询原回执…';
   lookupTries++;
   try{
    const data=await api('receipt',r.id);
    if(v!==version)return;
    if(r.sha!==data.sha256||r.id!==data.id||r.bytes!==data.bytes)throw new Error('integrity');
    const updated={...r,confirmed:true,width:data.width,height:data.height};
    remember(updated);renderReceipt(updated);needLookup=false;
   }catch(e){
    if(v!==version)return;
    if(e.message==='unpaired'){openPair();return}
    if(halt(e))return;
    $('verdict').textContent='尚未核对原回执';
    needLookup=['connection','timeout','missing'].includes(e.message)||e instanceof TypeError;
    notice(e);
   }
   finally{controls(false)}
 }
 async function send(bytes){
   if(!bytes||transferring)return;
   const v=version;
   const last=previous();
   if(last&&!last.confirmed&&!confirm('上一张图还未核对回执。要开始新测试并替换本机回执编号吗？'))return;
   controls(true);notice(null);
   let sent=false;
   try{
    if(bytes.length>2097152)throw new Error('size');
    const r={id:hex(crypto.getRandomValues(new Uint8Array(16))),sha:await sha(bytes),bytes:bytes.length,confirmed:false};
    if(v!==version)return;
    remember(r);renderReceipt(r);needLookup=true;lookupTries=0;
    $('verdict').textContent='正在回传图片…';
    $('receipt').scrollIntoView({block:'nearest'});
    sent=true;
    const res=await api('upload',r.id,bytes);
    if(v!==version)return;
    if(res.id!==r.id||res.sha256!==r.sha)throw new Error('integrity');
    controls(false);
    await queryReceipt();
   }catch(e){
    if(v!==version)return;
    if(e.message==='unpaired'){openPair();return}
    if(halt(e))return;
    renderReceipt(previous());notice(e);
    if(!sent)return;
    const unknown=e instanceof TypeError||['connection','unexpected','timeout'].includes(e.message);
    needLookup=unknown;
    if(unknown){
      $('verdict').textContent='回传结果待确认';
      $('error').hidden=false;
      $('error').textContent='正在按原编号核对结果，不会自动重传图片。';
      soon(ping,2500);
    }else{$('verdict').textContent='未能确认本次回传'}
   }finally{controls(false)}
 }
 async function importPhoto(file){
   const photo=await window.MathBankPhoto.load(file);
   const {url}=await window.MathBankPhoto.render(photo);
   return Uint8Array.from(atob(url.split(',')[1]),ch=>ch.charCodeAt(0));
 }
 $('picker').onchange=async()=>{
  const file=$('picker').files[0];$('picker').value='';
  if(!file||transferring)return;
  const v=version;
  try{const image=await importPhoto(file);if(v===version)await send(image)}catch(e){notice(e)}
 };
 $('other').onclick=()=>$('picker').click();
 $('send').onclick=()=>send(figure);
 $('query').onclick=queryReceipt;$('ping').onclick=ping;
 $('retry').onclick=openPair;
 $('forget').onclick=async()=>{
  if(!mobile||!paused||!confirm('忘记这台电脑后，需要重新扫码并在电脑上批准。仍可访问旧电脑时，请在旧电脑的「手机连接」中撤销手机授权。'))return;
  try{
   await native('forget',{host});
   host='';lastHost='';save('host','');save('verified','');save('computer.'+mode,'');$('host').value='';paused=false;chooseComputer();
  }catch(e){notice(e)}
 };
 $('request').onclick=()=>checkPair(true);
 window.mbSuspend=()=>{
  if(suspended)return;
  suspended=true;resumeGeneration++;clearTimeout(timer);
  library?.invalidate();
 };
 window.mbResume=()=>{
  if(document.hidden)return;
  suspended=false;
  if(settings){checkRetention();return}
  if(screen==='login')nodeStatus();
  if(screen==='pair')checkPair();
  if(screen==='online')ping();
 };
 document.addEventListener('visibilitychange',()=>{
   if(document.hidden)window.mbSuspend();
   else window.mbResume();
 });
 window.addEventListener('offline',()=>library?.invalidate());
 window.addEventListener('online',()=>{if(!suspended)window.mbResume()});
 if(mobile){
   setMode(mode);
   $('host').value=host;
   for(const id of ['lan','embedded','system'])$(id).onclick=()=>setMode(id);
   $('begin').onclick=()=>{host=saved('computer.'+mode,mode===lastMode?lastHost:'');scanOnStart=mode==='lan'&&!host;start()};
   $('newHost').onclick=()=>{host='';$('host').value='';start()};
   $('sign').onclick=async()=>{try{await native('login')}catch(e){notice(e)}};
   $('check').onclick=start;
   $('scan').onclick=async()=>{
    const v=version;
    try{
      const found=await native('scan',{lan:mode==='lan'});
      if(v!==version)return;
      if(mode==='lan'){host=found.host;openPair()}else await chooseHost(found.host);
    }catch(e){notice(e)}
   };
   $('scanAgain').onclick=()=>{chooseComputer();$('scan').click()};
   $('connect').onclick=()=>chooseHost($('host').value);
   $('host').onkeydown=e=>{if(e.key==='Enter')chooseHost($('host').value)};
   $('change').onclick=showSettings;
   $('disconnect').onclick=async()=>{
    screenTo('welcome');
    disconnected=true;save('connect','no');setMode(mode);$('disconnect').hidden=true;
    $('begin').disabled=true;
    try{await native('stop')}finally{$('begin').disabled=false}
   };
   (async()=>{
    // A force-stop can precede WebView's localStorage flush. Always consult
    // the native disconnect decision, including when an old host is cached.
    const restore=await native('restore').catch(()=>({}));
    if(typeof restore.resume==='boolean')disconnected=!restore.resume;
    if(restore.host){
      lastHost=host=restore.host;lastMode=mode=restore.mode||'embedded';
      $('host').value=host;setMode(mode);
    }
    const auto=typeof restore.resume==='boolean'?restore.resume:
      saved('connect')==='yes'||(lastHost&&saved('connect')!=='no');
    if(auto){host=lastHost;mode=lastMode;start()}
    else screenTo('welcome');
   })();
 }else openPair();
})();
