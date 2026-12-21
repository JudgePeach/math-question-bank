'use strict';
const $=id=>document.getElementById(id);
let secret=location.hash.slice(1);
if(secret)sessionStorage.setItem('mb.admin',secret);else secret=sessionStorage.getItem('mb.admin')||'';
history.replaceState(null,'',location.pathname);
const phases={
 choose:['未连接','选择手机的连接方式','同一 Wi-Fi 可用局域网扫码直连，不需要登录。电脑有多个地址时，选择与手机同网的网卡。外出访问或使用 iPhone 时，选择跨网连接。'],
 localError:['局域网未连接','请重新选择电脑地址','网卡地址已变化，或本地端口暂不可用。请选择和手机在同一网络的地址，再开启局域网直连。'],
 starting:['正在连接','正在连接 Tailscale','请保持这台 Mac 联网。首次连接可能需要一点时间。'],
 retry:['正在重连','暂时无法连接私网','助手会自动重试。请检查电脑网络和代理是否允许 Tailscale 通信。'],
 failed:['未能启动','私网启动失败','请停止助手，检查可写空间和网络，随后重新启动。'],
 login:['等待登录','登录电脑的 Tailscale','用手机和电脑共同加入的私网账号登录。完成后回到这一页。'],
 approval:['等待审批','批准这台电脑加入私网','请在 Tailscale 管理页中确认名为 mb-desk 的新设备。'],
 dns:['等待设置','启用 MagicDNS 和 HTTPS','在 Tailscale 的 DNS 页打开 MagicDNS 和 HTTPS Certificates。申请证书会公开该节点的完整域名，请使用不含个人信息的设备名。'],
 cert:['准备证书','正在验证私网域名','首次 HTTPS 证书申请可能需要一两分钟。'],
 'cert-error':['等待重试','尚未取到证书','请检查 DNS 设置和网络是否正常，助手会在允许的时间自动重试。'],
 ready:['私网已连接'],
 stopped:['已停止','通信助手已停止','关闭此页面即可。下次双击启动文件可以重新连接。'],
 lost:['已断开','暂时无法联系通信助手','请确认启动窗口仍在运行，或从终端重新打开本机管理页。'],
 admin:['需要验证','请使用本机管理地址','请从通信助手的启动窗口打开完整的本机地址。']
};
let open=false,closed=false,busy=false,timer,serial=0;
let previous='',currentQR='',mode='choose',choices='';
function error(message=''){$('warn').hidden=!message;$('warn').textContent=message}
function present(phase,login){
 const meta=phases[phase]||phases.lost;
 const ready=phase==='ready';
 $('state').textContent=meta[0];$('state').classList.toggle('live',ready);
 $('ready').hidden=!ready;$('setup').hidden=ready;
 $('stop').disabled=closed||phase==='admin'||phase==='lost';
 if(ready){$('login').removeAttribute('href');return}
 $('headline').textContent=meta[1];$('hint').textContent=meta[2];
 let url='',label='登录 Tailscale';
 if(phase==='login'&&login)url=login;
 if(phase==='approval'){url='https://login.tailscale.com/admin/machines';label='检查设备审批'}
 if(phase==='dns'||phase==='cert-error'){url='https://login.tailscale.com/admin/dns';label='前往 DNS 设置'}
 $('login').hidden=!url;$('login').textContent=label;
 if(url)$('login').href=url;else $('login').removeAttribute('href');
}
async function call(action,id,scope){
 const cfg={cache:'no-store',redirect:'error',headers:{'X-Link-Admin':secret}};
 if(action!=='status'){
  cfg.method='POST';cfg.headers['Content-Type']='application/json';cfg.body=JSON.stringify(action==='mode'?{mode:id,ip:scope}:{id:id||'',scope});
 }
 const res=await fetch('/admin/'+action,cfg);
 const body=await res.json();
 if(!res.ok)throw new Error(body.error||'lost');
 return body;
}
function tag(parent,type,content,cls=''){
 const e=document.createElement(type);e.className=cls;if(content)e.textContent=content;parent.appendChild(e);return e;
}
const routes={lan:'局域网直连',direct:'直连',peer:'节点中继',derp:'DERP 中继',unknown:'路径待确认'};
const rights={
 sample:['仅演示','可检查连接和图片回传。'],
 read:['只读查题','浏览题目、配图、解析及已保存试卷。'],
 paper:['查题和组卷','可暂存选题、保存正式试卷和导出文件。'],
 edit:['允许录入和编辑','可新增、修改正式题目和上传配图，不能删题。'],
 ocr:['允许识图','还可调用已配置的 OCR，图片可能发给模型服务商并产生费用。']
};
function chooseScope(d){
 $('who').textContent=d.name+' 的题库权限';
 $('levels').textContent='';
 Object.entries(rights).forEach(([id,labels])=>{
  const line=tag($('levels'),'label');
  const field=tag(line,'input');field.type='radio';field.name='level';field.value=id;
  field.checked=(d.scope||'sample')===id;
  const block=tag(line,'div');tag(block,'strong',labels[0]);tag(block,'small',labels[1]);
 });
 $('applyScope').onclick=()=>{
    const choice=$('levels').querySelector(':checked');
    if(!choice)return;
    $('permissions').close();act('grant',d.id,choice.value);
 };
 $('permissions').showModal();
}
$('noScope').onclick=()=>$('permissions').close();
function device(parent,d,pending){
 const e=tag(parent,'div','','entry');
 const row=tag(e,'div','','row'),description=tag(row,'div');
 tag(description,'h3',d.name+' · '+d.client);
 tag(description,'p',[d.account,d.os].filter(Boolean).join(' · '));
 if(pending){
   const line=tag(e,'div','','row');tag(line,'div',d.code.slice(0,3)+' '+d.code.slice(3),'code');
   const actions=tag(line,'div','','actions');
   tag(actions,'button','拒绝').onclick=()=>act('deny',d.id);
   tag(actions,'button','允许','primary').onclick=()=>act('allow',d.id);
 }else{
   tag(row,'button','撤销','remove').onclick=()=>confirmAction('revoke',d.id,d.name);
   const scope=tag(e,'div','','row privilege');
   tag(scope,'strong',(rights[d.scope]||rights.sample)[0]);
   tag(scope,'button','题库权限').onclick=()=>chooseScope(d);
   tag(e,'p','最近连接 · '+new Date(d.lastSeen*1000).toLocaleString('zh-CN',{hour12:false})+' · '+(routes[d.route]||routes.unknown));
   if(d.last){
     tag(e,'p',new Date(d.last.at*1000).toLocaleTimeString('zh-CN',{hour12:false})+' 已回传 '+d.last.bytes.toLocaleString()+' 字节 · 编号 '+d.last.id.slice(0,8),'result');
     tag(e,'p',d.last.width+' × '+d.last.height+' · SHA-256 '+d.last.sha256.slice(0,12)+'…');
   }
 }
}
function render(s){
 present(s.phase,s.login);
 mode=s.mode||'tailscale';
 const local=mode==='lan';
 $('modes').hidden=!s.switchable;
 const options=s.choices||[];
 const next=JSON.stringify(options);
 if(next!==choices){
  choices=next;
  const old=$('network').value;
  $('network').textContent='';
  for(const item of options)$('network').add(new Option((item.label||item.iface)+' · '+item.ip,item.ip));
  if(!options.length)$('network').add(new Option('未找到活动网卡',''));
  const active=local&&s.address?s.address.split(':')[0]:old;
  if(options.some(x=>x.ip===active))$('network').value=active;
 }
 $('useLan').disabled=!options.length;$('pause').hidden=mode==='choose';
 $('useTail').disabled=mode==='tailscale'&&s.phase!=='failed';
 $('useLan').textContent=local&&s.phase==='ready'?'切换网卡 / 刷新码':'局域网扫码直连';
 $('useTail').textContent=mode==='tailscale'?'跨网已选':'跨网 · Tailscale';
 if(local&&s.phase==='ready')$('state').textContent='局域网直连已开启';
 if(mode==='choose')$('availability').textContent='两种连接方式任选其一。切换会断开当前通道，已授权设备仍会保留。';
 if(s.phase!=='ready')return;
 $('availability').textContent=s.library?'本机题库已就绪，手机再次打开时会自动重连。':'私网已连接。请启动此项目的新版题库，助手需保留在原试用目录。';
 const remaining=Math.max(0,s.until-Math.floor(Date.now()/1000));
 open=remaining>0;
 $('window').textContent=open?'停止新配对':(local?'生成一次性二维码':'允许新配对');
 $('timer').textContent=open?(s.scanned?'此码已使用。请在右侧核对设备。':'剩余 '+Math.floor(remaining/60)+' 分 '+(remaining%60)+' 秒'):'开启后 5 分钟内可申请配对。';
 $('host').textContent=local?'仅限同网 · '+s.address:s.address.slice(8);
 $('copy').hidden=local;
 $('pairHelp').textContent=local?'安卓打开 MathBank Link，选「局域网」，扫码后核对六位数。二维码仅供一次申请，请勿转发。':'安卓点选发现的电脑或扫码。iPhone 连接 Tailscale 后用系统相机扫码。';
 const shown=open&&!!s.qr;
 $('qrBox').classList.toggle('active',shown);
 $('qrBox').classList.toggle('lan-qr',local);
 $('closed').toggleAttribute('hidden',shown);$('qr').hidden=!shown;
 if(s.qr!==currentQR){currentQR=s.qr;if(s.qr)$('qr').src='data:image/png;base64,'+s.qr;else $('qr').removeAttribute('src')}
 const id=JSON.stringify([s.pending,s.devices]);
 if(previous===id)return;
 previous=id;
 $('pending').hidden=!s.pending.length;
 $('empty').hidden=!!s.devices.length;
 $('count').textContent=s.devices.length+' 台';
 for(const [k,list] of [['requests',s.pending],['devices',s.devices]]){
  const container=$(k);container.textContent='';
  for(const d of list)device(container,d,k==='requests');
 }
}
async function update(){
 clearTimeout(timer);if(closed||busy)return;
 const n=++serial;
 try{
  const data=await call('status');
  if(n===serial)render(data);
 }catch(e){if(n===serial)present(e.message==='admin'?'admin':'lost')}
 if(n===serial&&!closed)timer=setTimeout(update,1500);
}
async function act(action,id,scope){
 if(busy||closed)return;
 busy=true;serial++;clearTimeout(timer);error();
 try{
  await call(action,id,scope);
  if(action==='stop'){
    closed=true;sessionStorage.removeItem('mb.admin');present('stopped');
  }
 }catch(e){
   const note={missing:'申请已过期或设备已移除。',storage:'配对记录未保存，请检查磁盘空间。',busy:'设备数量已达上限。请先移除闲置设备。'};
   error(e.message==='desktop'?'请先打开这份项目中的本地题库。若题库已运行，请检查助手是否放在原目录。':note[e.message]||'未完成操作，请检查助手状态后重试。');
 }finally{busy=false;if(!closed)update()}
}
function confirmAction(action,id,name){
 const stop=action==='stop';
 $('confirmTitle').textContent=stop?'停止通信助手？':'撤销 '+name+' 的访问？';
 $('confirmInfo').textContent=stop?'手机将暂时无法连接。已配对的设备会在下次启动后恢复使用。':'该设备将不能继续访问题库。已受理的任务可能继续完成，重新连接需要再次配对。';
 $('yes').textContent=stop?'停止助手':'确认撤销';
 $('yes').onclick=()=>{$('confirm').close();act(action,id)};
 $('confirm').showModal();
}
$('cancel').onclick=()=>$('confirm').close();
$('window').onclick=()=>act(open?'close':'open');
$('useLan').onclick=()=>act('mode','lan',$('network').value);
$('useTail').onclick=()=>act('mode','tailscale');
$('pause').onclick=()=>act('mode','choose');
$('stop').onclick=()=>confirmAction('stop');
$('copy').onclick=async()=>{
 try{await navigator.clipboard.writeText('https://'+$('host').textContent);$('copy').textContent='已复制';setTimeout(()=>$('copy').textContent='复制地址',1800)}
 catch(e){error('浏览器未允许复制，请手动选择私网地址。')}
};
update();
