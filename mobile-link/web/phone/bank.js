'use strict';
(function(){
 const labels={read:'只读',paper:'可组卷',edit:'可编辑',ocr:'可识图'};
 const messages={
  desktop:'请在电脑上启动本地题库，并开启手机连接。',
  unavailable:'暂时无法读取本地题库，请确认电脑仍在运行。',
  invalid:'内容或格式不正确，请检查必填项、题型、分值和图片。',
  missing:'没有找到这道题或试卷，请刷新列表。',
  forbidden:'没有这项权限，请在电脑「手机连接」中检查这台手机的题库权限。',
  unknown:'提交结果尚不确定。请先在电脑上核对记录，避免重复提交。',
  noReceipt:'暂时查不到原回执。请先在电脑上核对是否已保存。',
  conflict:'请求编号与原内容不符，请核对后重新操作。',
  stale:'题目或教材版本已改变。已保留你的输入，请打开最新题目对照后再编辑。',
  draftConflict:'电脑上的暂存选题已经更新，请先核对再继续。',
  exportExpired:'导出已过期，请重新生成。',exportFailed:'未能导出，请在电脑检查排版、字体和转换工具。',
  recognition:'识图未完成，请在电脑检查识图设置。原输入已保留。',
  busy:'任务较多，请稍后重试。',cancel:'已取消保存。',save:'文件未能保存，请选择其他位置。',
  size:'文件过大，请换较小的图片或减少题目数量。',image:'图片无法读取，请改用 JPG 或 PNG。',
  asset:'图片未找到，请检查外置盘或重新添加配图。',integrity:'下载校验失败，已停止保存。',
  camera:'相机暂不可用，请允许相机权限或使用相册。',storage:'手机或电脑无法保存，请检查存储空间和权限。',duplicate:'有相近题，请核对。'
 };
 const jobs={write:'保存题目',paperSave:'保存试卷',draftSave:'暂存选题',upload:'上传配图',ocr:'图片识别',export:'导出试卷'};
 function el(parent,tag,cls,text){
  const node=document.createElement(tag);
  if(cls)node.className=cls;
  if(text!=null)node.textContent=String(text);
  if(parent)parent.appendChild(node);
  return node;
 }
 function button(parent,text,fn,cls='bk-plain'){
  const b=el(parent,'button',cls,text);b.type='button';b.onclick=fn;return b;
 }
 function setOptions(node,values,empty,selected){
  node.textContent='';
  if(empty)node.add(new Option(empty,''));
  for(const v of values){
   const data=typeof v==='string'?{label:v,value:v}:v;
   node.add(new Option(data.label||data.value,data.value));
  }
  if(selected&&!Array.from(node.options).some(o=>o.value===selected))node.add(new Option(selected,selected));
  if(selected)node.value=selected;
 }
 function decode(b64){
   return Uint8Array.from(atob(b64),c=>c.charCodeAt(0));
 }
 function excerpt(node,q,formulas){
    const stem=q.content.slice(0,850);
    const at=stem.search(/\\begin\{choices\}/);
    const source=at<0?stem:stem.slice(0,at);
    math(node,source.trim()||'查看题目',null,formulas);
 }
 function loadPicture(node,ref,file){
    const img=el(node,'img','bk-picture');
    img.alt='题目配图';
    img.onload=()=>img.closest('.bk-expanded')?.fitQuestion?.();
    const hint=el(node,'span','bk-pic-note','正在取图…');
    img.hidden=true;
    const load=async()=>{
      try{
        const data=await file(ref);
        img.src='data:image/jpeg;base64,'+data.image;
        img.hidden=false;hint.remove();
      }catch(e){
        hint.textContent='配图暂时不可用。';
        button(hint,'重试',load);
      }
    };
    img.tabIndex=0;img.setAttribute('role','button');img.setAttribute('aria-label','放大题目配图');
    img.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();img.click()}};
    load();
 }
 // Render text and known math delimiters directly as DOM nodes. Never parse user HTML.
 function math(parent,raw,photo,formulas){
   const wrap=el(parent,'div','bk-math');
   let counter=0;
   const text=String(raw||'')
    .replace(/<!--[\s\S]*?-->/g,'')
    .replace(/\\begin\{choices\}(?:\[[^\]]*\])?/g,()=>{counter=0;return ''})
    .replace(/\\end\{choices\}/g,'\n')
    .replace(/\\item\b(?:\[([^\]]+)\])?/g,(_,label)=>'\n'+(label||String.fromCharCode(65+counter++)+'.')+' ')
    .replace(/\\begin\{(?:enumerate|itemize)\}|\\end\{(?:enumerate|itemize)\}/g,'')
    .replace(/\\paren\b/g,'（　　）')
    .replace(/\\fillin(?:\[[^\]]*\]){0,2}/g,'________')
    .replace(/\\(?:textbf|textit|emph)\{([^{}]*)\}/g,'$1')
    .replace(/(?:!\[[^\]]*\]\(\s*<?(mb-image-[\da-f]+)>?\s*\)|\\includegraphics\*?(?:\[[^\]]*\])?\{(mb-image-[\da-f]+)\}|<img\b[^>]*?(mb-image-[\da-f]+)[^>]*>)/gi,
        (_,a,b,c)=>'\uE041'+(a||b||c)+'\uE042')
    .replace(/\*\*([^*\n]+)\*\*/g,'$1').trim();
   const tokens=/(\uE041mb-image-[\da-f]+\uE042|\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\[^\n]|[^$\\])+\$|\\begin\{(align\*?|equation\*?|gather\*?)\}[\s\S]*?\\end\{\2\}|<(sup|sub)>[^<>]{1,48}<\/\3>)/gi;
   let pos=0,match;
   while((match=tokens.exec(text))){
     const s=match[0];
     if(match.index>pos)wrap.append(document.createTextNode(text.slice(pos,match.index)));
     pos=tokens.lastIndex;
     if(s[0]==='\uE041'){
       if(photo)photo(wrap,s.slice(1,-1));else wrap.append(document.createTextNode('〔配图〕'));
     }else if(match[3]){
       el(wrap,match[3].toLowerCase(),null,s.slice(5,-6));
     }else{
       const display=s.startsWith('$$')||s.startsWith('\\[')||!!match[2];
       const pad=match[2]?0:s[0]==='$'&&!display?1:2;
       const value=pad?s.slice(pad,-pad):s;
       const existing=formulas?.get(s);
       if(existing){wrap.append(existing.cloneNode(true));continue}
       const span=el(wrap,display?'div':'span','bk-eq');
       try{window.katex.render(value.replace(/_{4,}/g,'\\underline{\\qquad}'),span,
          {displayMode:display,strict:'ignore',throwOnError:true,trust:false,maxExpand:800,maxSize:24});
          // Keep small, sanitized math nodes only, never the enclosing page.
          if(formulas&&s.length<=240&&span.getElementsByTagName('*').length<=160){
            if(formulas.size>=64)formulas.delete(formulas.keys().next().value);
            formulas.set(s,span.cloneNode(true));
          }
       }
       catch(_){span.textContent=s;span.classList.add('bk-tex')}
     }
   }
   if(pos<text.length)wrap.append(document.createTextNode(text.slice(pos)));
   return wrap;
 }
 function controls(parent,title,data,field,values,prompt,changed){
   const label=el(parent,'label','bk-field');el(label,'span','',title);
   const select=el(label,'select');setOptions(select,values,prompt,data[field]);
   select.onchange=()=>{data[field]=select.value;if(changed)changed()};return select;
 }
 function field(parent,title,state,prop,options={}){
   const wrap=el(parent,'label','bk-field');el(wrap,'span','',title);
   const input=el(wrap,options.rows?'textarea':'input');
   if(options.rows)input.rows=options.rows;
   input.value=state[prop]||'';
   input.setAttribute('autocapitalize','none');input.spellcheck=false;
   if(options.placeholder)input.placeholder=options.placeholder;
   input.maxLength=options.limit||200;
   input.oninput=()=>{state[prop]=input.value;if(options.changed)options.changed()};
   return input;
 }
 const lineIcons={
    home:'M4 4h16v16H4z M8 4v16 M12 9h5 M12 13h5',
    edit:'M14 6l4 4 M5 15L16 4l4 4L9 19l-5 1z',
    cart:'M7 3h10v4H7z M7 5H4v16h16V5h-3 M8 12h8 M8 16h5',
    papers:'M4 12a8 8 0 1 0 2-5 M4 3v5h5 M12 7v6l4 2',
    expand:'M5 9l7 7 7-7',
    detail:'M9 5l7 7-7 7',
    answer:'M3 12Q12-3 21 12Q12 27 3 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
    filter:'M3 6h11m4 0h3M3 18h3m4 0h11M14 4h4v4h-4zM6 16h4v4H6z'
 };
 function icon(parent,id){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
    const path=document.createElementNS(svg.namespaceURI,'path');path.setAttribute('d',lineIcons[id]);
    svg.append(path);parent.prepend(svg);
 }
 window.createLibrary=function(ctx){
   const root=document.getElementById('bank');root.textContent='';
   const rank=['sample','read','paper','edit','ocr'].indexOf(ctx.scope);
   const canPaper=rank>=2,canEdit=rank>=3,canOCR=rank>=4;
   const prefix='bank.'+ctx.key+'.';
   let active=true,view=0,serial=0,cfg=null,tab='home',page=1,filter={},busy=false;
   let checking=false,tipTimer,loadError=false;
   let scene='empty',parent=null,homeFrame=null;
   const read=(key,def)=>{try{return JSON.parse(localStorage.getItem(prefix+key))||def}catch(_){return def}};
   const save=(key,data)=>{
     try{
       if(data===null)localStorage.removeItem(prefix+key);
       else localStorage.setItem(prefix+key,JSON.stringify(data));
       return true;
     }catch(_){note(messages.storage,true);return false}
   };
   const state=el(root,'div','bk-notice');state.setAttribute('role','status');state.hidden=true;
   const recovery=el(root,'div','bk-recovery');recovery.hidden=true;
   const work=el(root,'div','bk-work');
   const panes=el(work,'div','bk-panes');
   let body=el(panes,'div','bk-body');
   const nav=el(root,'nav','bk-nav');nav.setAttribute('aria-label','手机题库');
   let picture=null,crop=null;
   const wide=window.createFoldWorkspace({
     work,panes,el,button,note,root,tabletop:ctx.tabletop,notify:ctx.navigation,
     state:()=>({body,scene,parent,active,busy,overlay:!!(picture||crop),hidden:ctx.inBackground()}),
     select:(item,items,automatic)=>detail({id:item.id},items,scene==='detail'?'replace':'child',automatic),
     home:returnHome,renderFixed:(node,q)=>drawQuestion(node,q,false),
   });
   function hideCrop(){
     if(!crop)return;
     const {panel,trigger}=crop;crop=null;
     panel.close();nav.inert=work.inert=false;
     document.body.classList.remove('viewing');
     if(active&&trigger.isConnected)trigger.focus({preventScroll:true});
     wide.resize();ctx.navigation();
   }
   function showPicture(target){
     if(picture||crop||busy||!target.naturalWidth)return;
     const dialog=el(root,'div','bk-viewer');
     dialog.setAttribute('role','dialog');dialog.setAttribute('aria-label','配图查看');dialog.setAttribute('aria-modal','true');
     const bar=el(dialog,'div','bk-photo-bar');
     const close=button(bar,'‹ 返回',ctx.back);
     el(bar,'span','','题目配图');
     const stage=el(dialog,'div','bk-photo-stage');
     const image=el(stage,'img','zoom');
     image.alt=target.alt;image.src=target.src;image.draggable=false;
     const tools=el(dialog,'div','bk-photo-tools');
     let scale=1,x=0,y=0,anchor,previousTap=0,moved=false;
     const fingers=new Map();
     const zoomOut=button(tools,'−',()=>zoom(scale/1.5));
     const fit=button(tools,'100%',()=>zoom(1));
     const zoomIn=button(tools,'＋',()=>zoom(scale*1.5));
     zoomOut.setAttribute('aria-label','缩小');fit.setAttribute('aria-label','适合屏幕');zoomIn.setAttribute('aria-label','放大');
     function draw(){
       const limitX=Math.max(0,(image.offsetWidth*scale-stage.clientWidth)/2);
       const limitY=Math.max(0,(image.offsetHeight*scale-stage.clientHeight)/2);
       x=Math.min(limitX,Math.max(-limitX,x));y=Math.min(limitY,Math.max(-limitY,y));
       image.style.transform='translate('+x+'px,'+y+'px) scale('+scale+')';
       fit.textContent=Math.round(scale*100)+'%';
       zoomOut.disabled=scale<=1;zoomIn.disabled=scale>=5;
     }
     function zoom(next,cx=0,cy=0){
       const ratio=Math.min(5,Math.max(1,next))/scale;
       x=cx+(x-cx)*ratio;y=cy+(y-cy)*ratio;scale*=ratio;draw();
     }
     function center(){
       const [a,b=a]=Array.from(fingers.values());
       const rect=stage.getBoundingClientRect();
       return {x:(a.x+b.x)/2-rect.left-rect.width/2,y:(a.y+b.y)/2-rect.top-rect.height/2,
          span:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))};
     }
     stage.onpointerdown=e=>{
       fingers.set(e.pointerId,{x:e.clientX,y:e.clientY});
       if(stage.setPointerCapture)stage.setPointerCapture(e.pointerId);
       anchor=center();moved=fingers.size>1;
     };
     stage.onpointermove=e=>{
       if(!fingers.has(e.pointerId))return;
       fingers.set(e.pointerId,{x:e.clientX,y:e.clientY});
       const next=center();
       if(!moved&&Math.hypot(next.x-anchor.x,next.y-anchor.y)<5)return;
       moved=true;x+=next.x-anchor.x;y+=next.y-anchor.y;
       zoom(fingers.size>1?scale*next.span/anchor.span:scale,next.x,next.y);
       anchor=next;
     };
     stage.onpointerup=stage.onpointercancel=e=>{
       if(!fingers.delete(e.pointerId))return;
       if(fingers.size){moved=true;anchor=center();return}
       const now=performance.now();
       if(!moved&&e.type==='pointerup'){
         if(previousTap&&now-previousTap<330){zoom(scale>1?1:2.5,anchor.x,anchor.y);previousTap=0}
         else previousTap=now;
       }else previousTap=0;
     };
     picture={dialog,target,draw};
     document.body.classList.add('viewing');
     nav.inert=work.inert=true;
     close.focus({preventScroll:true});
     image.onload=draw;draw();ctx.navigation();
     window.addEventListener('resize',draw);
   }
   function hidePicture(){
     if(!picture)return;
     const {dialog,target,draw}=picture;picture=null;
     window.removeEventListener('resize',draw);
     dialog.remove();nav.inert=work.inert=false;
     document.body.classList.remove('viewing');
     if(active&&target.isConnected)target.focus({preventScroll:true});
     wide.resize();ctx.navigation();
   }
   function surfaceClick(event){
     for(const drop of panes.querySelectorAll('.bk-jump[open]')){
        if(!drop.contains(event.target))drop.open=false;
     }
     if(event.target.matches('.bk-picture'))showPicture(event.target);
   }
   root.addEventListener('click',surfaceClick);
   const idleCart=()=>({title:'课堂小练',subtitle:'',paper_type:'quiz',questions:[],revision:0});
   let cart=canPaper?read('cart',idleCart()):idleCart();
   let draft=canEdit?read('editor',null):null;
   let pending=read('job',null);
   function note(message,bad=false){
     if(!active)return;
     state.className='bk-notice'+(bad?' bk-bad':'');state.textContent=message;state.hidden=false;
     clearTimeout(tipTimer);tipTimer=setTimeout(()=>{state.hidden=true},bad?7500:3200);
   }
   function error(e){return messages[e.message]||'连接暂时中断，请稍后重试。'}
   async function call(action,data={},request,preload=false){
     if(!active)throw new Error('cancel');
     const result=await ctx.call({action,data,request},preload);
     if(!active)throw new Error('cancel');
     return result;
   }
   // Short-lived read snapshots belong to this one active pairing and grant.
   // Never put them in browser history, localStorage or a service worker.
   const cache=new Map(),reads=new Map(),formulas=new Map();
   const maxBytes=6*1024*1024,ttl=15000;
   let bytes=0,epoch=0,warmTimer,searchTimer;
   function invalidate(){
     epoch++;clearTimeout(warmTimer);clearTimeout(searchTimer);
     cache.clear();reads.clear();formulas.clear();bytes=0;
   }
   function discard(key){
     const entry=cache.get(key);
     if(entry){bytes-=entry.size;cache.delete(key)}
   }
   function cached(key){
     const entry=cache.get(key);
     if(!entry)return;
     if(ctx.inBackground()||Date.now()>=entry.expires){discard(key);return}
     cache.delete(key);cache.set(key,entry);
     return entry.value;
   }
   function keep(key,value,expires){
     if(!active||ctx.inBackground())return;
     const size=2*(value.image?.length||JSON.stringify(value).length);
     discard(key);
     if(size>maxBytes/2)return;
     while(cache.size>=64||bytes+size>maxBytes)discard(cache.keys().next().value);
     bytes+=size;cache.set(key,{size,value,expires});
   }
   function keepPage(key,data,expires){
     keep(key,data,expires);
     for(const q of data.items){
       if(q.edit_revision&&Array.isArray(q.images))keep('detail:'+q.id,q,expires);
     }
   }
   function readOnce(key,action,data,preload=false){
     const hit=cached(key);
     if(hit)return Promise.resolve(hit);
     if(reads.has(key))return reads.get(key);
     const stamp=epoch;
     const task=call(action,data,undefined,preload).then(value=>{
       if(active&&stamp===epoch&&!value.deferred){
         const expires=Date.now()+ttl;
         if(action==='search')keepPage(key,value,expires);
         else keep(key,value,expires);
       }
       return value;
     }).finally(()=>{if(reads.get(key)===task)reads.delete(key)});
     reads.set(key,task);
     return task;
   }
   function pageKey(args){
     return 'page:'+JSON.stringify([args.page,args.q,args.qtype,args.difficulty,args.source,
       args.compulsory,args.chapter,args.knowledge,args.point,args.rules]);
   }
   function readPage(args,preload=false){
     return readOnce(pageKey(args),'search',{...args,expand:true},preload);
   }
   function readImage(q,ref,preload=false){
     if(q.picture?.ref===ref&&q.picture.image)return Promise.resolve(q.picture);
     const data={id:q.id,ref,revision:q.edit_revision||q.revision};
     // Uploaded drafts use a different ownership check. Do not cache them.
     if(!data.id||!data.revision||!/^mb-image-\d+$/.test(ref))return call('image',data);
     const key='image:'+data.id+':'+data.revision+':'+ref;
     const task=readOnce(key,'image',preload?{...data,preload:true}:data,preload);
     // A tap can join an in-flight prefetch. Oversized figures are deferred
     // until an explicit tap, then fetched once at their normal quality.
     return preload?task:task.then(value=>value.deferred?readOnce(key,'image',data):value);
   }
   function allowPreload(){
     const connection=navigator.connection;
     return active&&!!catalog()&&!busy&&!ctx.inBackground()&&navigator.onLine!==false&&catalog().offsetWidth>0&&
         !(connection&&(connection.saveData||/2g/.test(connection.effectiveType)));
   }
   function catalog(){
     return scene==='home'?body:parent?.scene==='home'&&parent.body.isConnected?parent.body:null;
   }
   function scheduleWarm(){
     clearTimeout(warmTimer);
     const current=catalog();
     if(!active||!current?.warm)return;
     warmTimer=setTimeout(()=>{
       if(current===catalog()&&allowPreload())current.warm();
     },160);
   }
   window.addEventListener('scroll',scheduleWarm,{passive:true});
   // Keep just the active drill-down chain. Sibling questions replace each
   // other; a new tab only remembers the question list. Never persist DOM or
   // question data into browser history or reuse it across authorizations.
   function snapshot(){
     return {body,scene,tab,view,parent,offset:window.scrollY,cart:JSON.stringify(cart.questions)};
   }
   function tabs(){
     nav.textContent='';
     for(const [id,label,fn,show] of [['home','题库',returnHome,true],['edit','录题',()=>editor('root'),canEdit],
         ['cart','组卷',()=>basket(),canPaper],['papers','试卷',()=>papers(),true]]){
        if(!show)continue;
        const b=button(nav,label,()=>{
          if(tab===id&&id==='home'&&wide.toList())return;
          if(tab===id&&scene===id){body.scrollTop=0;window.scrollTo(0,0);return}
          fn();
        },'bk-tab');b.dataset.tab=id;icon(b,id);
        if(id===tab)b.setAttribute('aria-current','page');
        if(id==='cart'&&cart.questions.length)el(b,'small','',cart.questions.length);
     }
   }
   function open(next,kind=next,direction='root'){
     if(!active||busy)return false;
     clearTimeout(searchTimer);clearTimeout(warmTimer);
     hideCrop();hidePicture();
     wide.leave(kind);
     if(scene==='home'&&kind!=='home')homeFrame=snapshot();
     if(kind==='home'){parent=null;homeFrame=null}
     else if(direction==='child')parent=scene==='home'?homeFrame:snapshot();
     else if(direction!=='replace')parent=homeFrame;
     view=++serial;tab=next;scene=kind;
     body.remove();body=el(null,'div','bk-body');body.dataset.scene=scene;
     panes.append(body);
     tabs();window.scrollTo(0,0);ctx.navigation();return true;
   }
   function restore(frame){
     if(!active||busy)return;
     if(!frame){home();return}
     if(frame.scene==='cart'&&frame.cart!==JSON.stringify(cart.questions)){
       basket(frame.offset);
       return;
     }
     wide.leave(frame.scene);body.remove();
     ({body,scene,tab,view,parent}=frame);
     panes.append(body);
     if(scene==='home')homeFrame=null;
     tabs();
     for(const b of body.querySelectorAll('.bk-add'))b.syncSelection();
     const restoreView=view;
     function restoreOffset(){
       const position=frame.anchor?.card.isConnected?
         frame.anchor.card.getBoundingClientRect().top+window.scrollY-frame.anchor.y:frame.offset;
       window.scrollTo(0,Math.max(0,position));
     }
     restoreOffset();
     wide.refresh();
     requestAnimationFrame(()=>{if(active&&restoreView===view&&!wide.split())restoreOffset()});
     scheduleWarm();
     ctx.navigation();
   }
   function returnHome(){restore(homeFrame)}
   function canReturn(){
     if(!active)return false;
     if(busy||picture||crop||wide.picking()||panes.querySelector('.bk-filter[open],.bk-capture img,.bk-jump[open]'))return true;
     const list=catalog();
     // The master and its visible reader share one root back entry.
     if(list)return !!(list.querySelector('.bk-expanded')||list.querySelector('.bk-search input')?.value||Object.values(filter).some(Boolean));
     return !!parent||tab!=='home'||scene==='detail';
   }
   function back(){
     if(!active)return false;
     if(crop){hideCrop();return true}
     if(busy){note('操作正在进行中，请等待回执。');return true}
     if(picture){hidePicture();return true}
     const overlay=panes.querySelector('.bk-jump[open]')||panes.querySelector('.bk-filter[open]');
     if(overlay){overlay.open=false;overlay.querySelector('summary').scrollIntoView({block:'nearest'});return true}
     const capture=body.querySelector('.bk-capture img');
     if(capture){capture.parentElement.textContent='';return true}
     if(wide.back())return true;
     if(catalog()){
       const expanded=Array.from(catalog().querySelectorAll('.bk-expanded'));
       if(expanded.length){
         const visible=expanded.filter(card=>card.getBoundingClientRect().bottom>0&&card.getBoundingClientRect().top<innerHeight-72);
         const card=(visible.length?visible:expanded).pop();
         const target=card.querySelector('.bk-toggle-answer[aria-expanded=true]')||card.querySelector('.bk-toggle');
         target.click();
         return true;
       }
       const input=catalog().querySelector('.bk-search input');
       if(input&&input.value!==(filter.q||'')){input.value=filter.q||'';return true}
       if(Object.values(filter).some(Boolean)){page=1;filter={};home();return true}
       return false;
     }
     if(scene==='empty')return false;
     if(scene==='edit'&&draft&&draft.dirty){
       if(!save('editor',draft))return true;
       note('草稿已保留，点「录题」可继续。');
     }
     restore(parent);
     return true;
   }
   function backBar(where,caption){
     const b=button(where,'‹ '+caption,ctx.back,'bk-back');
     b.setAttribute('aria-label',caption);
     return b;
   }
   function heading(title,info){
     const row=el(body,'div','bk-between');el(row,'h1','',title);
     if(info)el(row,'span','bk-role',info);
     return row;
   }
   function pane(where=body){return el(where,'div','bk-panel')}
   function explanation(where,text){return el(where,'div','bk-hint',text)}
   function failed(where,e,retry){
     where.textContent='';explanation(where,error(e));button(where,'重新读取',retry,'secondary');
   }
   function type(q){return (cfg.types.find(x=>x.value===q.question_type)||{}).label||q.question_type||'未分类'}
   function difficulty(q){return (cfg.difficulty.find(x=>x.value===q.difficulty)||{}).label||q.difficulty||''}
   function title(q){return (q.seq_num?'第 '+q.seq_num+' 题':'题目')+' · '+type(q)}
   function setBusy(value){
     busy=value;
     for(const node of root.querySelectorAll('button,textarea,select,input')){
       if(value&&!node.disabled){node.dataset.blocked='1';node.disabled=true}
       if(!value&&node.dataset.blocked){node.disabled=false;delete node.dataset.blocked}
     }
   }
   function setCart(){save('cart',cart)}
   function inCart(q){return cart.questions.some(x=>x.id===q.id)}
   function badge(){
     const node=nav.querySelector('[data-tab="cart"]');
     if(node){const prev=node.querySelector('small');if(prev)prev.remove();if(cart.questions.length)el(node,'small','',cart.questions.length)}
   }
   function cartButton(where,q){
     if(!canPaper)return;
     const b=button(where,'',()=>{
       if(inCart(q)){cart.questions=cart.questions.filter(x=>x.id!==q.id);note('已从选题篮移除')}
       else{if(cart.questions.length>=200){note('每份试卷最多 200 题。',true);return}
        cart.questions.push({id:q.id,score:q.question_type==='detailed_answer'?12:5});note('已加入选题篮')}
       setCart();badge();
       for(const item of panes.querySelectorAll('.bk-add'))item.syncSelection();
     },'bk-add');
     function sync(){b.textContent=inCart(q)?'✓ 已选':'＋ 选题';b.setAttribute('aria-pressed',String(inCart(q)))}
     b.syncSelection=sync;
     sync();
   }
   function categories(where,data,prefix,changed){
    const flat=cfg.curriculum||{},comp=prefix+'compulsory',chap=prefix+'chapter',know=prefix+'knowledge';
    const group=el(where,'div','bk-grid');
    const columns=controls(group,'教材分册',data,comp,Object.keys(flat),'全部分册',()=>{
      data[chap]='';data[know]='';setOptions(c,Object.keys(flat[data[comp]]||{}),'全部章节');setOptions(k,[],'全部小节');changed();
    });
    const sections=()=>((flat[data[comp]]||{})[data[chap]]||[]);
    const c=controls(group,'章节',data,chap,Object.keys(flat[data[comp]]||{}),'全部章节',()=>{
      data[know]='';setOptions(k,sections(),'全部小节');changed();
    });
    const k=controls(where,'小节',data,know,sections(),'全部小节',changed);
   }
   function points(where,data,editing,changed){
      const chips=el(where,'div','bk-badges');
      const search=el(where,'input');search.type='search';search.placeholder='输入知识点名称或编号';search.setAttribute('aria-label','搜索知识点');
      const list=el(where,'div','bk-suggestions');
      let timer,id=0;
      function selected(){
       chips.textContent='';
       if(editing){
        for(const p of data.points){
         const token=el(chips,'div','bk-tag');
         button(token,(p.role==='main'?'主 · ':'辅 · ')+p.name,()=>{p.role=p.role==='main'?'auxiliary':'main';selected();changed()});
         const remove=button(token,'×',()=>{data.points=data.points.filter(z=>z!==p);selected();changed()});
         remove.setAttribute('aria-label','移除'+p.name);
        }
       }else if(data.point)button(chips,data.pointName+' ×',()=>{data.point='';data.pointName='';selected()},'bk-tag');
      }
      selected();
      search.oninput=()=>{
       clearTimeout(timer);const expected=++id;list.textContent='';
       if(!search.value.trim())return;
       timer=setTimeout(async()=>{
        try{
         const res=await call('points',{q:search.value.trim()});if(id!==expected||!list.isConnected)return;
         if(!res.items.length)explanation(list,'没有匹配的知识点。');
         for(const item of res.items)button(list,item.name,()=>{
            if(editing){if(!data.points.some(x=>x.code===item.code))data.points.push({...item,role:'main'})}
            else {data.point=item.code;data.pointName=item.name}
            search.value='';list.textContent='';id++;selected();changed();
         });
        }catch(e){if(id===expected)explanation(list,error(e))}
       },300);
      };
   }
   function pagination(where,index,total,fn){
     if(total<=1)return;
     const row=el(where,'div','bk-between bk-pager');
     button(row,'上一页',()=>fn(index-1)).disabled=index===1;
     jump(row,index,total,fn);
     button(row,'下一页',()=>fn(index+1)).disabled=index>=total;
   }
   function jump(row,index,total,fn){
     const menu=el(row,'details','bk-jump');
     const toggle=el(menu,'summary','',index.toLocaleString()+' / '+total.toLocaleString()+' 页');
     toggle.setAttribute('aria-label','跳转页码');
     const panel=el(menu,'div','bk-jump-panel');
     const input=el(panel,'input');
     input.type='number';input.min='1';input.max=String(total);input.inputMode='numeric';
     input.setAttribute('aria-label','目标页码');input.placeholder='1 – '+total;
     const submit=()=>{
       const n=Number(input.value);
       if(!Number.isInteger(n)||n<1||n>total){note('请输入 1 到 '+total+' 之间的页码。',true);return}
       input.blur();menu.open=false;fn(n);
     };
     input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)submit()};
     button(panel,'前往',submit,'bk-search-btn');
     menu.ontoggle=()=>{
       if(!menu.open)return;
       for(const other of panes.querySelectorAll('.bk-jump[open]'))if(other!==menu)other.open=false;
       input.value=String(index);input.focus();input.select();
     };
   }
   const ruleFields={all:'全部文本',content:'题干',answer_markdown:'解析',review:'教师评析',source:'来源',tags:'标签'};
   const ruleModes={include:'包含',exclude:'排除'};
   function keywordRules(sheet,submit){
     const spec=cfg.keyword_rules;
     if(!spec){
       explanation(sheet,'更新电脑端后可使用多条关键词条件。');
       return ()=>[];
     }
     const heading=el(sheet,'div','bk-between');
     el(heading,'strong','','关键词条件');
     const add=button(heading,'＋ 添加条件',()=>append(null,true),'bk-new-rule');
     const hint=explanation(sheet,'每条包含条件都要满足，命中任一排除条件就会隐藏。');
     const list=el(sheet,'div','bk-rules');
     function sync(){
       add.disabled=list.children.length>=spec.limit;
       add.textContent=add.disabled?'已达 '+spec.limit+' 条':'＋ 添加条件';
       hint.hidden=!list.children.length;
       Array.from(list.children).forEach((row,i)=>row.setAttribute('aria-label','条件 '+(i+1)));
     }
     function select(row,label,values,value){
       const input=el(row,'select');input.setAttribute('aria-label',label);
       setOptions(input,Object.entries(values).map(([value,label])=>({value,label})),null,value);
       return input;
     }
     function append(rule,focus=false){
       const row=el(list,'div','bk-rule');row.setAttribute('role','group');
       select(row,'匹配字段',ruleFields,rule?.field);
       const mode=select(row,'匹配方式',ruleModes,rule?.operator);
       mode.onchange=()=>row.classList.toggle('bk-exclude',mode.value==='exclude');
       mode.onchange();
       const remove=button(row,'×',()=>{row.remove();sync();add.focus({preventScroll:true})},'bk-remove');
       remove.setAttribute('aria-label','移除条件');
       const term=el(row,'input');term.setAttribute('aria-label','条件关键词');
       term.placeholder='输入关键词';term.maxLength=spec.length;term.autocomplete='off';
       term.value=rule?.keyword||'';
       term.oninput=()=>{
         term.removeAttribute('aria-invalid');
         row.querySelector('.bk-rule-error')?.remove();
       };
       term.onkeydown=event=>{if(event.key==='Enter'&&!event.isComposing)submit()};
       sync();
       if(focus)term.focus();
     }
     for(const rule of filter.rules||[])append(rule);
     sync();
     return ()=>{
       const result=[];
       for(const row of list.children){
         const [field,operator]=row.querySelectorAll('select');
         const term=row.querySelector('input'),keyword=term.value.trim();
         if(!keyword){
           term.setAttribute('aria-invalid','true');
           if(!row.querySelector('.bk-rule-error')){
             el(row,'span','bk-rule-error','请输入关键词，或移除空白条件。').setAttribute('role','alert');
           }
           term.focus();return null;
         }
         result.push({field:field.value,operator:operator.value,keyword});
       }
       return result;
     };
   }
   function home(firstPage){
     if(!cfg){init();return}
     if(!open('home'))return;
     const generation=view;
     heading('我的题库',labels[ctx.scope]);
     const row=el(body,'div','bk-search');
     const input=el(row,'input');input.type='search';input.placeholder='关键词或 #题号';input.value=filter.q||'';input.maxLength=350;
     input.setAttribute('aria-label','搜索题库');
     // Debounce completed input only. Do not change the current list, submit
     // partial IME compositions, or start work while another search is pending.
     let composing=false;
     const anticipate=event=>{
       clearTimeout(searchTimer);
       const q=input.value.trim();
       if(composing||event.isComposing||pick.open||q.length<2||q.length>100||q.startsWith('#')||q===filter.q)return;
       searchTimer=setTimeout(()=>{
         if(catalog()===listBody&&!pick.open&&document.activeElement===input&&input.value.trim()===q&&allowPreload()&&
             !Array.from(reads.keys()).some(k=>k.startsWith('page:'))){
           readPage({...filter,q,page:1},true).catch(()=>{});
         }
       },320);
     };
     input.oninput=anticipate;
     input.addEventListener('compositionstart',()=>{composing=true;clearTimeout(searchTimer)});
     input.addEventListener('compositionend',event=>{composing=false;anticipate(event)});
     const submit=()=>{
       clearTimeout(searchTimer);
       const term=input.value.trim();
       if(pick.open){
         const rules=collectRules();
         if(!rules)return;
         filter={...f};
         if(rules.length)filter.rules=rules;else delete filter.rules;
       }
       if(!pick.open&&!Object.keys(filter).some(k=>k!=='q'&&filter[k])&&/^#\d+$/.test(term)){
         input.blur();detail({sequence:Number(term.slice(1))},[],scene==='detail'?'replace':'child');return;
       }
       input.blur();filter.q=term;page=1;home();
     };
     input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing&&!composing)submit()};
     button(row,'搜索',submit,'bk-search-btn');
     const pick=el(body,'details','bk-filter');
     const names=[filter.pointName,filter.source,filter.knowledge||filter.chapter||filter.compulsory,
                  filter.qtype?type({question_type:filter.qtype}):'',difficulty(filter)].filter(Boolean);
     const summary=el(pick,'summary');
     icon(summary,'filter');
     el(summary,'span','','组合筛选');
     el(summary,'small','',names.length?names.join(' / '):cfg.keyword_rules?'包含、排除、知识点、题型等':'知识点、教材、题型、难度等');
     const sheet=pane(pick),f={...filter};
     const collectRules=keywordRules(sheet,submit);
     if(filter.rules){
       const applied=el(body,'div','bk-applied');
       for(const rule of filter.rules){
         const description=ruleFields[rule.field]+ruleModes[rule.operator]+'「'+rule.keyword+'」';
         const remove=button(applied,description+' ×',()=>{
           filter.rules=filter.rules.filter(item=>item!==rule);
           if(!filter.rules.length)delete filter.rules;
           page=1;home();
         },rule.operator==='exclude'?'bk-exclude':'bk-include');
         remove.setAttribute('aria-label','移除'+description);
       }
     }
     if(names.length||filter.q||filter.rules){
       button(body,'清空搜索和筛选',()=>{filter={};page=1;home()},'bk-reset');
     }
     el(sheet,'h3','','知识点与教材');
     points(sheet,f,false,()=>{});
     categories(sheet,f,'',()=>{});
     const group=el(sheet,'div','bk-grid');
     controls(group,'题型',f,'qtype',cfg.types,'全部题型');
     controls(group,'难度',f,'difficulty',cfg.difficulty,'全部难度');
     field(sheet,'来源',f,'source');
     const opts=el(sheet,'div','bk-grid bk-pick-actions');
     button(opts,'重置',()=>{filter={};page=1;home()},'secondary');
     button(opts,'应用筛选',submit,'primary');
     const results=el(body,'div');
     const listBody=body;
     listBody.addEventListener('scroll',scheduleWarm,{passive:true});
     wide.refresh();
     const args={...filter,page};
     function show(data){
       if(!active||(view!==generation&&homeFrame?.view!==generation))return;
       results.textContent='';
       const bar=el(results,'div','bk-between bk-meta');
       el(bar,'span','',data.total.toLocaleString()+' 道题');
       if(data.total_pages>1)jump(bar,data.page,data.total_pages,i=>{page=i;home()});
       button(bar,'刷新',()=>{invalidate();home()});
       const diagrams=[];
       if(!data.items.length)explanation(results,'没有找到匹配的题目，试着减少筛选条件。');
       for(const q of data.items){
         const card=questionCard(results,q,data.items);
         if(q.edit_revision&&q.images?.length){
           const ref=visiblePictures(q)[0];
           if(ref)diagrams.push({card,q,ref});
         }
       }
       pagination(results,data.page,data.total_pages,i=>{page=i;home()});
       // Only prefetch near the pager, and at most one visible diagram per page.
       // A failed speculative read never replaces a foreground error or retries a write.
       const pager=results.querySelector('.bk-pager');
       let triedImage=false,triedPage=false;
       listBody.warm=()=>{
         if(!triedPage&&pager&&data.page<data.total_pages&&pager.getBoundingClientRect().top<innerHeight+280){
           triedPage=true;
           readPage({...args,page:data.page+1},true).catch(()=>{});
           return;
         }
         if(triedImage)return;
         const visible=diagrams.find(({card})=>{
           const rect=card.getBoundingClientRect();
           return rect.top<innerHeight-60&&rect.bottom>0;
         });
         if(visible){
           triedImage=true;readImage(visible.q,visible.ref,true).catch(()=>{});
         }
       };
       listBody.items=data.items;
       if(view===generation){wide.refresh();scheduleWarm()}
     }
     if(firstPage?.items){show(firstPage);return}
     const saved=cached(pageKey(args));
     if(saved){show(saved);return}
     explanation(results,'正在从电脑读取题目…');
     readPage(args).then(show).catch(e=>{if(active&&(view===generation||homeFrame?.body===listBody))failed(results,e,()=>home())});
   }
   function visiblePictures(q){
     const refs=s=>new Set(String(s||'').match(/mb-image-[\da-f]+/g)||[]);
     const stem=refs(q.content),solution=refs([q.answer_markdown,q.review].join(' '));
     return (q.images||[]).filter(ref=>stem.has(ref)||!solution.has(ref));
   }
   function photos(q){
     const used=new Set();
     const cache=new Map();
     const file=ref=>{
       if(!cache.has(ref)){
          const task=readImage(q,ref).catch(e=>{cache.delete(ref);throw e});
          cache.set(ref,task);
       }
       return cache.get(ref);
     };
     function add(where,ref){if(!(q.images||[]).includes(ref))return;used.add(ref);loadPicture(where,ref,file)}
     function extra(where){
       for(const ref of visiblePictures(q))if(!used.has(ref))add(where,ref);
     }
     return {add,extra};
   }
   function fullQuestion(where,q){
     const gfx=photos(q);
     math(where,q.content,gfx.add,formulas);
     gfx.extra(where);
     if(q.knowledge_points?.length)explanation(where,q.knowledge_points.map(p=>p.name).join(' · '));
     return gfx;
   }
   function answer(where,q,gfx){
     if(q.answer_markdown)math(where,q.answer_markdown,gfx.add,formulas);
     if(q.review){el(where,'h3','','教师评析');math(where,q.review,gfx.add,formulas)}
   }
   // Keep actions for one question separate from page navigation. Additional
   // teaching tools can use this row without adding a global tab.
   function questionTools(where){
     const row=el(where,'div','bk-tools');
     row.setAttribute('role','group');row.setAttribute('aria-label','题目操作');
     return row;
   }
   function questionCard(where,item,siblings){
     const card=pane(where);card.classList.add('bk-question');
     const head=el(card,'div','bk-between');
     const name=el(head,'strong','',title(item));cartButton(head,item);
     card.dataset.questionId=item.id;
     const openDetail=()=>wide.select(item,siblings);
     const link=button(card,'',openDetail,'bk-stem');
     link.setAttribute('aria-description','查看题目详情');
     excerpt(link,item,formulas);
     const full=el(card,'div','bk-full');
     full.id='bk-full-'+item.id;full.hidden=true;
     const info=el(card,'small','bk-source');
     const metadata=q=>[difficulty(q),q.image_count?'含配图':'',q.source||q.category_knowledge].filter(Boolean).join(' · ');
     info.textContent=metadata(item);
     const tools=questionTools(card);
     const toggle=button(tools,'',()=>setOpen(full.hidden),'bk-toggle');
     toggle.setAttribute('aria-controls',full.id);
     const reveal=button(tools,'',()=>setAnswer(solution.hidden),'bk-toggle-answer');
     const more=button(tools,'详情',openDetail,'bk-detail');icon(more,'detail');
     const solution=el(card,'div','bk-solution');
     solution.id='bk-solution-'+item.id;solution.hidden=true;
     reveal.setAttribute('aria-controls',solution.id);
     let question=null,graphics=null,turn=0;
     // Keep the newly revealed controls above the tab bar when the whole card
     // fits. On a long question expose the top first, even if a photo loads late.
     card.fitQuestion=()=>{
       if(!card.isConnected||full.hidden||!solution.hidden||picture||crop)return;
       const rect=card.getBoundingClientRect();
       const bottom=(nav.offsetHeight?nav.getBoundingClientRect().top:innerHeight)-8;
       if(rect.top>12&&rect.top<bottom&&rect.bottom>bottom){
         window.scrollBy(0,Math.min(rect.top-10,rect.bottom-bottom));
       }
     };
     function label(b,expanded,text,glyph){
       b.setAttribute('aria-expanded',String(expanded));
       b.textContent=text;icon(b,glyph);
     }
     function setAnswer(open){
       if(open&&!question)return;
       solution.hidden=!open;
       label(reveal,open,open?'隐藏答案':'显示答案','answer');
       if(open&&!solution.hasChildNodes()){
         el(solution,'strong','','答案与解析');
         answer(solution,question,graphics);
       }
       if(open&&solution.getBoundingClientRect().top>innerHeight-150){
         tools.scrollIntoView({block:'start'});
       }
     }
     async function setOpen(expanded){
       const stamp=++turn;
       card.classList.toggle('bk-expanded',expanded);
       label(toggle,expanded,expanded?'收起题目':'展开题目','expand');
       link.hidden=expanded;full.hidden=!expanded;
       setAnswer(false);reveal.hidden=true;
       ctx.navigation();
       if(!expanded){
         full.textContent='';solution.textContent='';question=graphics=null;
         name.textContent=title(item);info.textContent=metadata(item);
         if(card.getBoundingClientRect().top<0)card.scrollIntoView({block:'start'});
         return;
       }
       try{
         let q=cached('detail:'+item.id);
         if(!q){
           full.textContent='';explanation(full,'正在读取完整题目…');
           q=await readOnce('detail:'+item.id,'detail',{id:item.id,picture:true});
         }
         // The card may be in a saved list while details are open.
         if(!active||stamp!==turn||(!card.isConnected&&!homeFrame?.body.contains(card)))return;
         question=q;name.textContent=title(q);info.textContent=metadata(q);
         full.textContent='';graphics=fullQuestion(full,q);
         if(q.answer_markdown||q.review)reveal.hidden=false;
         else explanation(full,'暂无答案与解析。');
         card.fitQuestion();
       }catch(e){
         if(active&&stamp===turn)failed(full,e,()=>setOpen(true));
       }
     }
     label(toggle,false,'展开题目','expand');
     reveal.hidden=true;
     return card;
   }
   function drawQuestion(content,q,primary){
     const heading=el(content,'div','bk-between');
     el(heading,'h2','',title(q));cartButton(heading,q);
     explanation(content,[difficulty(q),q.source].filter(Boolean).join(' · '));
     const gfx=fullQuestion(content,q);
     if(canEdit&&primary)button(questionTools(content),'编辑此题',()=>editQuestion(q));
     const solution=el(content,'details','bk-reveal');
     el(solution,'summary','','答案与解析');
     const show=()=>{
       if(!solution.open||solution.dataset.drawn)return;
       solution.dataset.drawn='true';
       if(q.answer_markdown||q.review)answer(solution,q,gfx);
       else explanation(solution,'暂无答案与解析。');
     };
     solution.open=primary;solution.ontoggle=show;show();
     return solution;
   }
   async function detail(args,siblings=[],direction='child',automatic=false){
     const presentation=wide.next(direction);
     if(!open(tab,'detail',direction))return;
     const generation=view;
     const h=el(body,'div','bk-between bk-toolbar');
     backBar(h,({paper:'返回试卷',cart:'返回选题篮'})[parent?.scene]||'返回题库');
     const content=pane();
     const reader=body.reader={presentation,automatic,h,content,id:args.id};
     const hit=args.id&&cached('detail:'+args.id);
     if(!hit){explanation(content,'正在读取完整题目…');wide.refresh()}
     try{
       const data={...args,picture:true};
       const q=hit||(args.id?await readOnce('detail:'+args.id,'detail',data):await call('detail',data));
       if(view!==generation||!active)return;
       content.textContent='';
       reader.q=q;reader.id=q.id;
       reader.solution=drawQuestion(content,q,true);
       const i=siblings.findIndex(x=>x.id===q.id);
       const step=delta=>{
         const next=wide.sibling(siblings,i,delta);
         if(next)detail({id:next.id},siblings,'replace');
       };
       if(i>=0){
         const tools=el(h,'div','bk-between bk-actions');
         const prev=button(tools,'上一题',()=>step(-1));
         el(tools,'small','bk-order',(i+1)+' / '+siblings.length);
         const next=button(tools,'下一题',()=>step(1));
         reader.updateSteps=()=>{
           prev.disabled=!wide.sibling(siblings,i,-1);
           next.disabled=!wide.sibling(siblings,i,1);
         };
         reader.updateSteps();
       }
       wide.refresh();scheduleWarm();
     }catch(e){if(generation===view){failed(content,e,()=>detail(args,siblings,'replace'));wide.refresh()}}
   }
   const nowId=()=>ctx.hex(crypto.getRandomValues(new Uint8Array(16)));
   const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
   function showJob(){
     recovery.textContent='';recovery.hidden=!pending;
     if(!pending)return;
     el(recovery,'span','',jobs[pending.action]+' · '+pending.request.slice(0,8));
     if(busy)explanation(recovery,'处理中，可稍后回到这里核对进度。');
     else{
       button(recovery,'查询结果',()=>runJob());
       button(recovery,'结束跟踪',()=>{
         if(!confirm('请先在电脑上核对结果。结束跟踪不会取消已受理的任务，重复提交可能重复入库或计费。'))return;
         pending=null;save('job',null);showJob();
       });
     }
   }
   function mark(value){
     if(!save('job',value))throw new Error('storage');
     pending=value;showJob();
   }
   async function runJob(action,data){
     if(busy||checking||!active)return;
     if(action&&pending){note('有待核对的操作，请先查询原结果。',true);return}
     if(!action&&!pending)return;
     if(action){
       const job={request:nowId(),action,stamp:draft&&draft.stamp,title:cart.title};
       try{mark(job)}catch(e){note(error(e),true);return}
     }
     const j=pending;
     checking=true;setBusy(true);showJob();
     try{
       let first=!!action,result;
       for(let attempt=0;active&&attempt<65;attempt++){
         if(document.hidden&&!first)break;
         try{
           result=await call(first?action:'receipt',first?data:{},j.request);
         }catch(e){
           if(!active)return;
           if(['unpaired','forbidden','certificate','identity','changed','reauth'].includes(e.message))throw e;
           if(['desktop','noReceipt','timeout','unknown','unavailable','unexpected','connection'].includes(e.message)||
                   e.name==='AbortError'||e instanceof TypeError){
             if(attempt<3&&e.message!=='unknown'){
               first=false;await wait(1100*(attempt+1));continue;
             }
             throw e;
           }
           mark(null);
           setBusy(false);checking=false;
           if(e.message==='duplicate'&&e.info){
             const candidates=e.info.candidates.map(c=>'第 '+c.seq_num+' 题　'+c.content.slice(0,95)).join('\n\n');
             if(j.stamp!==(draft&&draft.stamp))return note('草稿已变化，请重新查重。',true);
             if(confirm('发现相近题目\n\n'+candidates+'\n\n核对后仍要独立保存这道题吗？')){
               return runJob('write',{...draft,confirmed:e.info.stamp});
             }
             note('已取消保存，草稿保留。');return;
           }
           if(e.message==='stale'&&j.action==='write'&&draft&&draft.id){
              invalidate();editor();showConflict();return;
           }
           throw e;
         }
         first=false;
         if(!result.pending)break;
         await wait(Math.min(4600,900+attempt*400));
       }
       if(!active||!result||result.pending)return;
       if(j.action==='export')await receiveFile(j,result);
       mark(null);setBusy(false);checking=false;
       if(j.action==='write'){
         invalidate();
         homeFrame=null;parent=null;tab='home';
         if(draft&&j.stamp===draft.stamp){draft=null;save('editor',null)}
         if(result.id)detail({id:result.id},[],'replace');
         note('已保存'+(result.sequence?'第 '+result.sequence+' 题':'到题库')+(result.warning?'，查重索引可能不完整。':'。'));
       }else if(j.action==='upload'||j.action==='ocr'){
         if(!draft||draft.stamp!==j.stamp){
           note('原草稿已经变化，未自动写入图片或识别结果。',true);return;
         }
         if(j.action==='upload'){
            draft.images.push(result.ref);draft.dirty=true;
            draft.content+=(draft.content?'\n':'')+'![配图]('+result.ref+')';
         }else{
            draft.content+=(draft.content?'\n':'')+result.content;
            draft.images.push(...result.images);
         }
         keepDraft();editor();
         note(j.action==='ocr'?'识别结果已填入，请核对后保存。':'配图已插入题干，请检查预览。');
       }else if(j.action==='paperSave'){
         note('试卷已保存到电脑。');papers();
       }else if(j.action==='draftSave'){
         cart.revision=result.revision;setCart();
         note('已暂存。在电脑「试卷记录」中选择「接续手机选题」。');
       }else if(j.action==='export'){
         note(ctx.phone?'文件已保存。':'文件已生成，请在浏览器中查看下载。');
       }
     }catch(e){
       if(active)note(error(e),true);
     }finally{
       if(active&&(!pending||pending.request===j.request)){checking=false;setBusy(false);showJob()}
     }
   }
   async function receiveFile(j,file){
     if(!Number.isInteger(file.size)||file.size<1||file.size>24*1024*1024||!['docx','pdf'].includes(file.ext))throw new Error('size');
     const bytes=new Uint8Array(file.size);
     let offset=0;
     while(offset<file.size){
       const chunk=await call('file',{offset},j.request);
       const part=decode(chunk.chunk);
       if(!part.length||offset+part.length>bytes.length)throw new Error('integrity');
       bytes.set(part,offset);
       if(ctx.phone)await ctx.native('chunk',{offset,data:chunk.chunk});
       offset+=part.length;
       recovery.querySelector('span').textContent='下载中 · '+Math.round(offset*100/file.size)+'%';
     }
     if(await ctx.sha(bytes)!==file.sha256)throw new Error('integrity');
     const title=String(j.title||'试卷').replace(/[\\/:*?"<>|]/g,'_');
     if(ctx.phone){
       await ctx.native('save',{size:file.size,title,ext:file.ext});
     }else{
       const a=el(body,'a','','下载文件');
       a.href=URL.createObjectURL(new Blob([bytes],{type:file.ext==='pdf'?'application/pdf':'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}));
       a.download=title+'.'+file.ext;a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},60000);
     }
   }
   function keepDraft(){
     if(!draft)return;
     draft.stamp=nowId();
     save('editor',draft);
   }
   function editQuestion(q){
     if(draft&&draft.id===q.id&&draft.dirty){editor('child');return}
     if(draft&&draft.dirty&&!confirm('录题页已有未保存的输入。确定用这道题替换当前草稿？'))return;
     draft={id:q.id,content:q.content,question_type:q.question_type,difficulty:q.difficulty,source:q.source,
         answer_markdown:q.answer_markdown,review:q.review,tags:q.tags,images:q.images.slice(),
         revision:q.edit_revision,version_code:q.version_code,points:q.knowledge_points.map(p=>({...p})),
         category_compulsory:q.category_compulsory,category_chapter:q.category_chapter,
         category_knowledge:q.category_knowledge,seq_num:q.seq_num};
     keepDraft();editor(scene==='detail'?'child':'replace');
   }
   async function showConflict(){
      const owner=draft,board=pane();board.classList.add('bk-conflict');body.prepend(board);
      el(board,'h2','','题目已在其他设备上更新');
      explanation(board,'当前输入已保留。核对新内容后再决定使用哪个版本。');
      if(!owner||!owner.id)return;
      try{
        const latest=await call('detail',{id:owner.id});
        if(!board.isConnected||owner!==draft)return;
        el(board,'h3','','电脑上的最新题目');math(board,latest.content);
        math(board,latest.answer_markdown);
        button(board,'放弃本地草稿，使用新版',()=>{
          if(confirm('确定放弃当前输入？')){draft=null;editQuestion(latest)}
        },'secondary');
        button(board,'将本机文字另存为新题',()=>{
          if(owner.images.length){note('原题带图，请在电脑逐项核对后再调整，避免图文错位。',true);return}
          draft={...draft,id:null,seq_num:null,revision:null,version_code:cfg.version};
          keepDraft();editor();
        });
      }catch(e){note(error(e),true)}
   }
   function editor(direction=scene==='edit'?'replace':'root'){
     if(!canEdit||!open('edit','edit',direction))return;
     if(!draft){
        draft={question_type:cfg.types[0].value,difficulty:(cfg.difficulty.find(d=>d.value==='normal')||cfg.difficulty[0]).value,
        content:'',answer_markdown:'',source:'',review:'',tags:'',points:[],images:[],version_code:cfg.version,dirty:false};
        keepDraft();
     }
     const q=draft;
     const head=el(body,'div','bk-between bk-toolbar');
     backBar(head,parent?.scene==='detail'?'返回题目':'返回题库');
     button(head,q.id?'新建题目':'清空草稿',()=>{
       if(q.dirty&&!confirm('确定清空当前草稿？'))return;
       draft=null;save('editor',null);editor();
     });
     heading(q.id?'编辑第 '+q.seq_num+' 题':'录入新题');
     const block=pane();
     const changed=()=>{if(q===draft){q.dirty=true;keepDraft()}};
     const switcher=el(block,'div','bk-grid');
     const picker=el(block,'input');picker.type='file';picker.accept='image/png,image/jpeg';picker.hidden=true;
     const photoArea=el(block,'div','bk-capture');
     let selection=0;
     const photosLocal=window.MathBankPhoto;
     async function previewPhoto(file,autoCrop){
       const ticket=++selection;
       const current=()=>active&&draft===q&&block.isConnected&&selection===ticket;
       const source=await photosLocal.load(file);
       if(!current())return;
       const original=await photosLocal.render(source);
       if(!current()||busy)return;
       let box=photosLocal.full(),preview=original;
       photoArea.textContent='';
       const photo=el(photoArea,'img','bk-picture');
       photo.alt='上传前的本地预览';
       photo.tabIndex=0;photo.setAttribute('role','button');
       photo.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();photo.click()}};
       const meta=el(photoArea,'div','crop-preview-meta');
       const info=el(meta,'span','');
       const edit=button(meta,'裁切',()=>{
         if(!current()||crop||picture||busy)return;
         const panel=photosLocal.open(root,source,box,ctx.back,(next,output)=>{
           hideCrop();
           if(!current())return;
           box=next;preview=output;refreshPhoto();
         });
         crop={panel,trigger:edit};
         nav.inert=work.inert=true;document.body.classList.add('viewing');ctx.navigation();
       });
       const bar=el(photoArea,'div','bk-grid');
       function use(action){
         if(!current()||busy||crop)return;
         if(action==='ocr'&&!confirm('仅将当前预览图交给电脑配置的识图模型，可能产生费用。结果会追加到题干，确认后才入库。'))return;
         q.dirty=true;keepDraft();runJob(action,{image:preview.url.split(',')[1]});
       }
       button(bar,'插入题干',()=>use('upload'),'bk-accent');
       if(canOCR)button(bar,'识别为文字',()=>use('ocr'),'bk-accent');
       else explanation(bar,'在电脑开启识图权限后可用 OCR。');
       const options=el(photoArea,'div','crop-capture-actions');
       button(options,'取消选图',()=>{selection++;photoArea.textContent=''});
       const undo=button(options,'恢复原图',()=>{
         box=photosLocal.full();preview=original;refreshPhoto();
       });
       function refreshPhoto(){
         const changed=box.turn||!photosLocal.whole(box);
         photo.src=preview.url;
         edit.textContent=changed?'重新裁切':'裁切';
         info.textContent='待上传 · '+preview.width+' × '+preview.height;
         undo.hidden=!changed;
       }
       refreshPhoto();
       photoArea.scrollIntoView({block:'nearest'});
       if(autoCrop)edit.click();
     }
     if(ctx.phone)button(switcher,'拍摄题目',async()=>{
       try{
        const shot=await ctx.native('photo');
        await previewPhoto(new File([decode(shot.image)],'photo.jpg',{type:'image/jpeg'}),true);
       }catch(e){if(e.message!=='cancel')note(error(e),true)}
     },'bk-accent');
     button(switcher,ctx.phone?'选择图片':'拍照或选图',()=>picker.click(),'bk-accent');
     if(!ctx.phone)explanation(switcher,'可先在手机上裁切，再上传。');
     picker.onchange=async()=>{
       const file=picker.files[0];picker.value='';
       if(!file)return;
       try{
         await previewPhoto(file,false);
       }catch(e){note(error(e),true)}
     };
     const fields=el(block,'div','bk-grid');
     controls(fields,'题型',q,'question_type',cfg.types,null,changed);
     controls(fields,'难度',q,'difficulty',cfg.difficulty,null,changed);
     let refresh=()=>{};
     function textArea(where,label,key,settings){
       const display={};
       display[key]=(q[key]||'').replace(/\]\((mb-image-[a-f0-9]+)\)/g,(all,ref)=>{
         const index=q.images.indexOf(ref);return index<0?all:'](图'+(index+1)+')';
       });
       field(where,label,display,key,{...settings,changed:()=>{
         q[key]=display[key].replace(/\]\(图(\d+)\)/g,(all,id)=>q.images[id-1]?']('+q.images[id-1]+')':all);
         changed();refresh();
       }});
     }
     textArea(block,'题干','content',{rows:6,limit:200000,placeholder:'输入题目，数学公式放在 $…$ 之间'});
     textArea(block,'答案与解析','answer_markdown',{rows:4,limit:500000,placeholder:'选填'});
     const preview=el(block,'details','bk-reveal');
     el(preview,'summary','','公式与配图预览');
     const output=el(preview,'div');
     let timer;
     const gfx=photos(q);
     refresh=()=>{
       clearTimeout(timer);
       timer=setTimeout(()=>{
        if(!preview.open||!output.isConnected)return;
        output.textContent='';
        math(output,q.content,gfx.add);gfx.extra(output);math(output,q.answer_markdown,gfx.add);
       },180);
     };
     preview.ontoggle=refresh;
     field(block,'来源',q,'source',{changed,limit:500,placeholder:'例如 2026 年期中卷第 5 题'});
     const extra=el(block,'details','bk-reveal');
     el(extra,'summary','','教材、知识点、评析与标签');
     categories(extra,q,'category_',changed);
     explanation(extra,'点击知识点切换主辅，点 × 移除。');
     points(extra,q,true,changed);
     textArea(extra,'评析','review',{rows:3,limit:200000});
     field(extra,'标签',q,'tags',{limit:500,changed});
     if(q.id)explanation(block,'保留原配图和未修改的题目信息。');
     const saveButton=button(block,q.id?'查重并保存修改':'查重并入库',()=>{
       if(!q.content.trim()){note('请填写题干。',true);return}
       if(q.version_code!==cfg.version){note('教材已切换，请先在电脑上核对本题的教材位置。',true);return}
       runJob('write',q);
     },'primary');
     saveButton.id='bk-save';
     if(q.id)button(block,'查看最新题目',()=>{
       invalidate();
       if(parent?.scene==='detail'){tab=parent.tab;parent=parent.parent}
       else tab='home';
       detail({id:q.id},[],'replace');
     },'secondary');
     body.editorPreview={preview,refresh};wide.refresh();
   }
   function documents(group){
      for(const [format,label] of [['pdf','PDF'],['word','Word']]){
        button(group,label+' 学生卷',()=>runJob('export',{...cart,format,answers:false}),'secondary');
        button(group,label+' 含答案',()=>runJob('export',{...cart,format,answers:true}),'secondary');
      }
   }
   async function basket(scroll=0){
     if(!canPaper||!open('cart'))return;
     const generation=view;
     const titlebar=heading('选题篮');
     if(cart.questions.length)button(titlebar,'清空',()=>{
       if(!confirm('清空本机选题篮？已暂存在电脑的内容会保留。'))return;
       const revision=cart.revision;cart={...idleCart(),revision};setCart();basket();
     });
     const block=pane();
     field(block,'试卷标题',cart,'title',{changed:setCart});
     field(block,'副标题',cart,'subtitle',{changed:setCart});
     controls(block,'试卷模板',cart,'paper_type',[{value:'quiz',label:'日常小练'},{value:'exam',label:'常规试卷'},{value:'exam_19',label:'19 题高考卷'}],null,setCart);
     const total=el(block,'strong','bk-total');
     function scores(){total.textContent=cart.questions.length+' 题 · '+cart.questions.reduce((s,x)=>s+x.score,0)+' 分'}
     scores();
     const tools=el(block,'div','bk-grid');
     button(tools,'读取电脑暂存',loadDraft,'secondary');
     const hold=button(tools,'暂存到电脑',()=>runJob('draftSave',cart),'bk-accent');
     hold.disabled=!cart.questions.length;
     explanation(block,'暂存不计入使用次数。到电脑「试卷记录」可接续选题。');
     if(!cart.questions.length){explanation(block,'选题篮还是空的。');button(block,'去题库选题',()=>home(),'primary');return}
     const list=el(body,'div');
     explanation(list,'正在核对题目…');
     try{
        const data=await call('basket',{ids:cart.questions.map(x=>x.id)});
        if(view!==generation||!active)return;
        const byId=new Map(data.items.map(q=>[q.id,q]));
        function show(){
          list.textContent='';scores();badge();
          cart.questions.forEach((item,i)=>{
            const q=byId.get(item.id),row=pane(list);
            const top=el(row,'div','bk-between');
            el(top,'strong','',String(i+1)+' · '+title(q));
            const score=el(top,'input','bk-score');
            score.type='number';score.min='0';score.max='100';score.inputMode='numeric';
            score.setAttribute('aria-label','第 '+(i+1)+' 题分值');score.value=String(item.score);
            score.onchange=()=>{item.score=Math.max(0,Math.min(100,Math.floor(Number(score.value)||0)));score.value=String(item.score);scores();setCart()};
            const preview=button(row,'',()=>detail({id:item.id},cart.questions),'bk-stem');
            excerpt(preview,q,formulas);
            const actions=el(row,'div','bk-between');
            function step(d){const a=cart.questions;a.splice(i+d,0,a.splice(i,1)[0]);setCart();show()}
            button(actions,'上移',()=>step(-1)).disabled=i===0;
            button(actions,'下移',()=>step(1)).disabled=i===cart.questions.length-1;
            button(actions,'移除',()=>{cart.questions.splice(i,1);setCart();if(!cart.questions.length)basket();else show()});
          });
        }
        show();
        const actions=pane();
        button(actions,'保存正式试卷',()=>{
           if(confirm('保存后会增加题目引用次数。是否保存为一份新试卷？'))runJob('paperSave',cart);
        },'primary');
        documents(el(actions,'div','bk-grid'));
        if(typeof scroll==='number'&&scroll>0)window.scrollTo(0,scroll);
     }catch(e){if(view===generation)failed(list,e,basket)}
   }
   async function loadDraft(){
     const v=view;
     try{
       const other=await call('draft');
       if(v!==view||!active)return;
       if(!other.questions.length){note('电脑上还没有这台设备的暂存选题。');return}
       if(cart.questions.length&&!confirm('用电脑暂存的《'+other.title+'》替换本机选题篮？'))return;
       cart=other;setCart();basket();
     }catch(e){note(error(e),true)}
   }
   async function papers(number=1){
     if(!open('papers'))return;
     const v=view;
     heading('试卷记录');
     const panel=el(body,'div');
     explanation(panel,'正在读取试卷…');
     try{
       const res=await call('papers',{page:number});if(view!==v)return;
       panel.textContent='';if(!res.total)explanation(panel,'还没有保存试卷。');
       for(const row of res.items){
         const wrap=pane(panel);
         el(wrap,'h2','',row.title);
         if(row.subtitle)explanation(wrap,row.subtitle);
         explanation(wrap,row.question_count+' 题 · '+row.total_score+' 分');
         button(wrap,'查看试卷',()=>paperView(row.id,number),'secondary');
       }
       pagination(panel,number,Math.ceil(res.total/15),n=>papers(n));
     }catch(e){if(view===v)failed(panel,e,()=>papers(number))}
   }
   async function paperView(id,number,replace=false){
     if(!open('papers','paper',replace?'replace':'child'))return;
     const v=view;
     backBar(el(body,'div','bk-toolbar'),'返回试卷记录');
     const here=pane();
     try{
      const p=await call('paper',{id});if(view!==v)return;
      el(here,'h2','',p.title);explanation(here,p.subtitle);
      if(p.has_overrides)explanation(here,'本卷含卷内改动，手机仅显示题库原题。请在电脑载入原卷查看完整排版。');
      if(canPaper&&!p.has_overrides)button(here,'载入选题篮',()=>{
         if(cart.questions.length&&!confirm('替换本机选题篮？'))return;
         cart={...idleCart(),revision:cart.revision,title:p.title,subtitle:p.subtitle,paper_type:p.paper_type,questions:p.questions};setCart();basket();
      },'secondary');
      const ids=p.questions.map(q=>q.id);
      if(!ids.length)return;
      if(!canPaper){
         for(const [i,q] of p.questions.entries()){
           button(here,'第 '+(i+1)+' 题 · '+q.score+' 分',()=>detail({id:q.id},p.questions),'secondary');
         }
         return;
      }
      const res=await call('basket',{ids});if(v!==view)return;
      const byId=new Map(res.items.map(x=>[x.id,x]));
      p.questions.forEach((q,i)=>{
       const block=pane();
       el(block,'strong','',String(i+1)+' · '+q.score+' 分');
       const link=button(block,'',()=>detail({id:q.id},p.questions),'bk-stem');
       excerpt(link,byId.get(q.id),formulas);
      });
     }catch(e){if(view===v)failed(here,e,()=>paperView(id,number,true))}
   }
   async function init(initial){
     if(!active||checking)return;
     loadError=false;checking=true;body.textContent='';explanation(body,'正在连接本机题库…');
     try{
        // Older Macs omit the bundled first page or its configuration.
        const page=initial?.items?initial:await call('search',{page:1,home:true,expand:true});
        cfg=page.config||await call('config');
        if(!active)return;
        keepPage(pageKey({page:1}),page,Date.now()+ttl);
        checking=false;home(page);
        if(pending)runJob();
     }catch(e){
        loadError=true;checking=false;if(active)failed(body,e,init);
     }
   }
   init(ctx.firstPage);
   ctx.firstPage=null;
   return {
     back,canReturn,invalidate,resize:wide.resize,posture:wide.posture,
     isBusy(){if(busy)note('请等待本次操作完成。');return busy},
     reconnected(){if(loadError)init();else wide.resize()},
     close(){active=false;invalidate();wide.close();window.removeEventListener('scroll',scheduleWarm);view=++serial;parent=null;homeFrame=null;clearTimeout(tipTimer);hideCrop();hidePicture();root.removeEventListener('click',surfaceClick);root.textContent=''}
   };
 };
})();
