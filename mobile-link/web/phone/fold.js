'use strict';
(function(){
 // Handwriting is a temporary layer for the current pairing, never a question
 // field or upload. Keep vector strokes so rotating does not stretch a sketch.
 function scratch(parent,book,key,{el,button,note}){
   const tools=el(parent,'div','fold-inkbar');
   const sheet=el(parent,'div','fold-sheet');
   const canvas=el(sheet,'canvas');
   canvas.setAttribute('aria-label','本题草稿纸，可用手指或笔书写');
   const hint=el(sheet,'div','fold-inkhint','在这里演算');
   el(hint,'small','','本次连接内按题保留，断开后清除');
   const ctx=canvas.getContext('2d');
   const page=book.get(key)||{lines:[],redo:[],w:0,h:0};
   let tool='ink',stroke=null,scale=1,ratio=1,frame=0;
   const pens={ink:['黑笔','#193653'],red:['红笔','#bb4239'],rubber:['橡皮',null]};
   const choices=[];
   for(const [name,[label]] of Object.entries(pens)){
     const b=button(tools,label,()=>{tool=name;sync()},'fold-pen '+name);
     choices.push([b,name]);
   }
   function command(label,fn){
     return button(tools,label,()=>{if(!stroke){fn();redraw()}},'fold-history');
   }
   const undo=command('撤销',()=>page.redo.push(page.lines.pop()));
   const redo=command('重做',()=>page.lines.push(page.redo.pop()));
   const clear=command('清空',()=>{
     if(confirm('清空这道题的手写草稿？')){
       page.lines=[];page.redo=[];page.w=page.h=0;book.delete(key);fit();
     }
   });
   function sync(){
     for(const [b,name] of choices)b.setAttribute('aria-pressed',String(name===tool));
     undo.disabled=clear.disabled=!page.lines.length;
     redo.disabled=!page.redo.length;
     hint.hidden=!!(page.lines.length||stroke);
   }
   function draw(line,from=0){
     const points=line.points;
     ctx.globalCompositeOperation=line.pen==='rubber'?'destination-out':'source-over';
     ctx.lineCap='round';ctx.lineJoin='round';ctx.lineWidth=line.width;
     ctx.strokeStyle=pens[line.pen][1]||'#000';ctx.beginPath();
     ctx.moveTo(points[from],points[from+1]);
     if(points.length===2)ctx.lineTo(points[0]+.01,points[1]);
     for(let i=from+2;i<points.length;i+=2)ctx.lineTo(points[i],points[i+1]);
     ctx.stroke();
   }
   function redraw(){
     ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,canvas.width,canvas.height);
     ctx.setTransform(ratio*scale,0,0,ratio*scale,0,0);
     for(const line of page.lines)draw(line);
     sync();
   }
   function fit(){
     const {width,height}=canvas.getBoundingClientRect();
     if(!width||!height)return;
     stop();
     ratio=Math.min(3,window.devicePixelRatio||1);
     canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
     scale=page.w&&page.h?Math.min(width/page.w,height/page.h):1;
     redraw();
   }
   function schedule(){cancelAnimationFrame(frame);frame=requestAnimationFrame(fit)}
   function add(e){
     if(!stroke||stroke.pointer!==e.pointerId)return;
     const r=canvas.getBoundingClientRect();
     const x=Math.max(0,Math.min(e.clientX-r.left,r.width))/scale;
     const y=Math.max(0,Math.min(e.clientY-r.top,r.height))/scale;
     const a=stroke.points;
     if(a.length&&Math.hypot(a[a.length-2]-x,a[a.length-1]-y)*scale<.65)return;
     a.push(x,y);
     page.w=Math.max(page.w,x);page.h=Math.max(page.h,y);
     draw(stroke,Math.max(0,a.length-4));
   }
   function stop(e){
     if(!stroke||e&&e.pointerId!==stroke.pointer)return;
     if(e?.type==='pointerup')add(e);
     page.lines.push(stroke);
     stroke=null;sync();
   }
   canvas.onpointerdown=e=>{
     if(stroke||e.button!==0||!e.isPrimary)return;
     let count=0;
     for(const item of book.values()){
       for(const line of item.lines)count+=line.points.length;
       for(const line of item.redo)count+=line.points.length;
     }
     if(count>400000){note('手写草稿较多，请先清空不再需要的草稿。',true);return}
     e.preventDefault();canvas.setPointerCapture(e.pointerId);
     if(!page.w||!page.h){
       const r=canvas.getBoundingClientRect();
       page.w=r.width;page.h=r.height;
     }
     page.redo=[];book.set(key,page);
     stroke={pen:tool,pointer:e.pointerId,width:(tool==='rubber'?22:2.4)/scale,points:[]};
     add(e);sync();
   };
   canvas.onpointermove=e=>{
     if(!stroke||stroke.pointer!==e.pointerId)return;
     const samples=e.getCoalescedEvents?.();
     for(const s of samples?.length?samples:[e])add(s);
     if(stroke.points.length>=24000)stop();
   };
   canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=stop;
   const observer=new ResizeObserver(schedule);observer.observe(sheet);
   fit();
   return ()=>{stop();observer.disconnect();cancelAnimationFrame(frame);canvas.width=canvas.height=1};
 }

 const views={browse:'双栏浏览',solve:'题解对照',compare:'双题对比',pad:'草稿纸'};
 window.createFoldWorkspace=function(api){
   const {root,work,panes,el,button,state}=api;
   const strip=el(null,'div','fold-strip');work.insertBefore(strip,panes);strip.hidden=true;
   const choices=el(strip,'div','fold-choices');
   choices.setAttribute('role','group');choices.setAttribute('aria-label','大屏阅读方式');
   const actions=el(strip,'div','fold-switch');
   const pages=new Map();
   let tabletop=!!api.tabletop,stacked=tabletop,manualStack=false,deskChoice=false;
   let split=false,single=false,pin=null,readerMode='',spare=null;
   let release=null,moveBack=null,frame=0,closed=false,wasWide=false,lastWidth=0;
   let mounted=null,master=null;
   // Estimate usable panes, not a device model or physical pixel resolution.
   // A landscape bar phone is usually wider but much too short.
   function eligible(){
     const w=innerWidth,h=innerHeight;
     const editing=document.activeElement?.matches('input,select,textarea');
     if(w>=600&&(editing||document.body.classList.contains('typing'))&&Math.abs(lastWidth-w)<12)return wasWide;
     lastWidth=w;
     wasWide=w>=600&&h>=470&&(w/h<=1.55||Math.min(w,h)>=600);
     return wasWide;
   }
   function remember(node){
     if(!node?.clientHeight)return;
     node.foldY=node.scrollTop;
     if(!node.items)return;
     const bounds=node.getBoundingClientRect();
     const card=Array.from(node.querySelectorAll('.bk-question')).find(item=>{
       const rect=item.getBoundingClientRect();
       return rect.bottom>bounds.top+40&&rect.top<bounds.bottom;
     });
     node.foldAnchor=card&&node.scrollTop>0?{card,y:card.getBoundingClientRect().top-bounds.top}:null;
   }
   function unmount(){
     if(release){release();release=null}
     if(split){
       for(const child of panes.children)remember(child);
       if(moveBack){moveBack();moveBack=null}
       if(master)master.remove();
       if(spare)spare.remove();
       if(pin)pin.node.remove();
       if(mounted){
         mounted.classList.remove('fold-current');
         for(const b of mounted.querySelectorAll('.fold-extra'))b.remove();
       }
     }
     mounted=master=spare=null;
     split=false;readerMode='';
     work.removeAttribute('data-mode');work.classList.remove('fold-stacked');
     document.body.classList.remove('fold-wide');
     strip.hidden=true;choices.textContent='';actions.textContent='';
   }
   function leave(next){
     unmount();
     if(next!=='home'&&next!=='detail')pin=null;
   }
   function shift(node,target){
     const marker=document.createComment('pane');
     node.before(marker);
     target.append(node);
     moveBack=()=>marker.replaceWith(node);
   }
   function currentList(){
     const {scene,parent,body}=state();
     return scene==='home'?body:parent?.scene==='home'?parent.body:null;
   }
   function choose(item,items){
     if(!split)pin=null;
     if(pin?.q.id===item.id){api.note('这道题已固定，请选择另一道题。');return}
     api.select(item,items,false);
   }
   function mode(next){
     const {body,busy,overlay}=state();
     if(busy||overlay)return;
     deskChoice=tabletop;
     const reader=body.reader;
     if(next==='compare'&&!pin&&reader?.q){
       const node=el(null,'div','fold-fixed');
       const head=el(node,'div','bk-between bk-toolbar');
       el(head,'strong','','已固定');
       button(head,'取消固定',()=>mode('browse'));
       api.renderFixed(el(node,'div','bk-panel'),reader.q);
       pin={q:reader.q,node};
       api.home();
       return;
     }
     if(next==='compare'&&pin)return;
     if(reader){reader.presentation=next;reader.automatic=false}
     unmount();pin=null;
     refresh();api.notify();
   }
   function setDirection(){
     manualStack=true;stacked=!stacked;
     work.classList.toggle('fold-stacked',stacked);
     directionLabel();align();
   }
   function posture(value){
     if(value===tabletop||closed)return;
     tabletop=value;
     deskChoice=false;
     if(!manualStack){
       stacked=tabletop;
       if(split){
         const {scene,body,parent}=state();
         if(scene==='detail'&&parent?.scene==='home'&&body.reader?.presentation==='browse'&&!pin&&
            !parent.body.querySelector('.bk-filter[open],.bk-jump[open]')&&!document.body.classList.contains('typing')){
           refresh();
         }else{
           work.classList.toggle('fold-stacked',stacked);
           directionLabel();align();
         }
       }
     }else if(stacked===tabletop)manualStack=false;
     resize();
   }
   function directionLabel(){
     const b=actions.querySelector('.fold-direction');
     if(!b)return;
     b.textContent=stacked?'左右分栏':'上下分栏';
     b.setAttribute('aria-label',stacked?'切换左右分栏':'切换上下分栏');
   }
   function align(){
     if(!split||!stacked)return;
     const r=panes.getBoundingClientRect();
     if(r.height)panes.style.setProperty('--fold-first',Math.max(r.height*.32,Math.min(r.height*.64,innerHeight/2-r.top-9))+'px');
   }
   const observer=new ResizeObserver(align);observer.observe(panes);
   function controls(current,canBrowse,ready){
     strip.hidden=false;
     if(split&&current!=='editor'){
       for(const [id,label] of Object.entries(views)){
         if(!canBrowse&&(id==='browse'||id==='compare'))continue;
         const b=button(choices,label,()=>mode(id),'fold-mode');
         b.setAttribute('aria-pressed',String(id===current));
         b.disabled=!ready&&!(id==='browse'&&pin);
         if(id===current)b.disabled=false;
       }
     }else if(current==='editor')el(choices,'strong','','录入与预览');
     if(split){
       button(actions,'',setDirection,'fold-direction');
       directionLabel();
     }
     button(actions,single?'开启双栏':'单栏',()=>{
       single=!single;
       if(single&&pin){unmount();pin=null}
       refresh();api.notify();
     },'fold-width');
   }
   function markSelected(list,reader){
     if(!list)return;
     let selected;
     for(const card of list.querySelectorAll('.bk-question')){
       const focus=String(reader?.id)===card.dataset.questionId;
       const locked=String(pin?.q.id)===card.dataset.questionId;
       card.classList.toggle('fold-locked',locked);
       if(focus){card.setAttribute('aria-current','true');selected=card}
       else card.removeAttribute('aria-current');
     }
     if(selected){
       const b=selected.getBoundingClientRect(),c=list.getBoundingClientRect();
       if(b.bottom>c.bottom||b.top<c.top)list.scrollTop+=b.top-c.top-8;
     }
   }
   function place(item){
     const {body,scene,parent}=state();
     const list=currentList(),reader=body.reader;
     const canBrowse=!!list;
     const choosing=pin&&scene==='home';
     if(scene==='detail'&&pin&&reader?.id===pin.q.id){
       unmount();pin=null;reader.presentation='browse';
       api.note('这道题已固定，请选择另一道题。');
     }
     let type=scene==='edit'?'editor':pin?'compare':scene==='home'?'browse':reader?.presentation||'browse';
     if(type==='browse'&&scene==='detail'){
       if(!canBrowse)type='solve';
       else if(tabletop&&stacked&&!deskChoice)type='pad';
     }
     const answer=reader?.solution;
     mounted=body;split=true;readerMode=type;
     work.dataset.mode=type;
     work.classList.toggle('fold-stacked',stacked);
     document.body.classList.add('fold-wide');
     controls(type,canBrowse,!!reader?.q);
     if(type==='editor'){
       const {preview,refresh:render}=body.editorPreview;
       const previous=preview.open;
       spare=el(panes,'div','fold-preview');
       shift(preview,spare);
       const restore=moveBack;
       moveBack=()=>{restore();preview.open=previous};
       preview.open=true;render();
     }else if(choosing){
       panes.prepend(pin.node);
       body.prepend(el(null,'div','fold-pick-label fold-extra','选一道题与第 '+pin.q.seq_num+' 题对比'));
     }else if(scene==='home'){
       spare=el(panes,'div','fold-blank');
       el(spare,'strong','',item?'正在打开题目…':!body.items?'正在读取题目…':
         body.items.length?'轻点题干查看完整题目':'当前没有匹配题目');
     }else{
       body.classList.add('fold-current');
       if(type==='browse'){
         master=parent.body;panes.prepend(master);
         reader.h.prepend(el(null,'strong','fold-extra','题目详情'));
       }else if(type==='compare'){
         panes.prepend(pin.node);
         reader.h.prepend(button(null,'换一题',()=>api.home(),'fold-extra'));
       }else{
         spare=el(panes,'div',type==='pad'?'fold-pad':'fold-solution');
         if(type==='pad'&&reader.q){
           if(answer)answer.hidden=true;
           moveBack=()=>{if(answer)answer.hidden=false};
           release=scratch(spare,pages,reader.q.id+':'+reader.q.edit_revision,api);
         }else if(answer){
           const container=el(spare,'div','bk-panel');
           shift(answer,container);answer.open=true;
         }else el(spare,'div','bk-hint','读取题目后可使用此栏。');
       }
       reader.updateSteps?.();
     }
     align();
     for(const child of panes.children)child.scrollTop=child.foldY||0;
     markSelected(list,reader);
     for(const b of panes.querySelectorAll('.bk-add'))b.syncSelection();
     if(type==='compare'&&pin)pin.node.scrollTop=pin.node.foldY||0;
     window.scrollTo(0,0);
   }
   function refresh(){
     if(closed)return;
     const {scene,body,active,overlay,hidden,busy,parent}=state();
     if(!active||overlay||hidden||!root.offsetWidth)return;
     const reader=body.reader;
     const wasSplit=split;
     const offset=wasSplit?body.scrollTop:window.scrollY;
     const allowed=eligible()&&(scene==='home'||scene==='detail'&&reader||scene==='edit'&&body.editorPreview);
     const list=currentList();
     let choice=null;
     if(allowed&&!single&&scene==='home'&&body.items?.length&&!pin&&!busy&&!body.querySelector('.bk-filter[open],.bk-jump[open]')){
       const cards=Array.from(body.querySelectorAll('.bk-question'));
       const suggested=cards.find(c=>c.classList.contains('bk-expanded')&&c.getBoundingClientRect().bottom>0&&c.getBoundingClientRect().top<innerHeight);
       const current=cards.find(c=>c.dataset.questionId===String(body.preferred));
       const visible=cards.find(c=>c.getBoundingClientRect().bottom>60);
       const card=suggested||current||visible||cards[0];
       choice=body.items.find(q=>String(q.id)===card?.dataset.questionId);
     }
     unmount();
     if(!allowed||single){
       if(allowed)controls('',false,false);
       if(scene==='home')pin=null;
       if(wasSplit&&parent?.scene==='home'&&list){
         parent.offset=list.foldY||0;
         parent.anchor=list.foldAnchor;
       }
       if(wasSplit&&reader?.automatic&&parent?.scene==='home'){
         api.home();return;
       }
       if(wasSplit){
         window.scrollTo(0,offset+(body.getBoundingClientRect().top+window.scrollY));
         if(offset<1)window.scrollTo(0,0);
       }
       return;
     }
     if(!wasSplit&&offset>0)body.foldY=Math.max(0,-body.getBoundingClientRect().top);
     if(list&&reader?.id)list.preferred=reader.id;
     place(choice);
     if(choice&&state().body===body)api.select(choice,body.items,true);
   }
   function resize(){
     if(closed)return;
     cancelAnimationFrame(frame);
     if(innerWidth<600&&split){refresh();api.notify();return}
     frame=requestAnimationFrame(()=>{
       const {body,active,hidden,overlay}=state();
       if(!active||hidden||overlay||!root.offsetWidth)return;
       const available=eligible();
       if(available===strip.hidden||(split&&body!==mounted)){refresh();api.notify()}
       else align();
     });
   }
   function engaged(e){
     const {body}=state();
     if(body.reader&&(body.contains(e.target)||spare?.contains(e.target)))body.reader.automatic=false;
   }
   work.addEventListener('pointerdown',engaged,true);
   work.addEventListener('keydown',engaged,true);
   window.addEventListener('resize',resize);
   return {
     refresh,resize,leave,posture,select:choose,
     split:()=>split,picking:()=>!!pin,
     next(direction){
       const {body}=state();
       return direction==='replace'?body.reader?.presentation||'browse':'browse';
     },
     sibling(items,index,step){
       let i=index+step;
       if(pin&&items[i]?.id===pin.q.id)i+=step;
       return items[i];
     },
     back(){
       if(!split)return false;
       // A navigation event may arrive after the viewport has shrunk but
       // before its resize event. Apply cover navigation on that same press.
       if(!eligible()){
         const previous=state().body;
         refresh();
         return previous!==state().body;
       }
       if(pin||readerMode!=='browse'&&state().parent?.scene==='home'&&state().scene==='detail'){
         mode('browse');return true;
       }
       return false;
     },
     toList(){
       if(!split)return false;
       if(pin||readerMode!=='browse')mode('browse');
       const list=currentList();
       if(!list)return false;
       list.scrollTop=0;return true;
     },
     close(){
       closed=true;cancelAnimationFrame(frame);
       window.removeEventListener('resize',resize);observer.disconnect();
       work.removeEventListener('pointerdown',engaged,true);
       work.removeEventListener('keydown',engaged,true);
       unmount();pin=null;pages.clear();
     }
   };
 };
})();
