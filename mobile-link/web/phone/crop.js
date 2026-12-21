'use strict';
// Local-only photo preparation. Neither the original file nor the crop editor
// has access to a transport. Coordinates are normalized in the rotated image.
(function(){
 const clamp=(n,lo,hi)=>Math.max(lo,Math.min(n,hi));
 const full=()=>({l:0,t:0,r:1,b:1,turn:0});
 function whole(a){return a.l===0&&a.t===0&&a.r===1&&a.b===1}
 async function load(file){
   if(file.size>24*1024*1024)throw new Error('size');
   if(!['image/jpeg','image/png'].includes(file.type))throw new Error('image');
   const img=new Image(),url=URL.createObjectURL(file);
   try{
     await new Promise((resolve,reject)=>{
       img.onload=()=>resolve();img.onerror=()=>reject(new Error('image'));img.src=url;
     });
     if(!img.naturalWidth||!img.naturalHeight)throw new Error('image');
     return img;
   }finally{URL.revokeObjectURL(url)}
 }
 function pixels(img,box){
   const w=img.naturalWidth,h=img.naturalHeight;
   const width=box.turn%2?h:w,height=box.turn%2?w:h;
   const x=clamp(Math.round(box.l*width),0,width-1);
   const y=clamp(Math.round(box.t*height),0,height-1);
   const right=clamp(Math.round(box.r*width),x+1,width);
   const bottom=clamp(Math.round(box.b*height),y+1,height);
   const cw=right-x,ch=bottom-y;
   const [sx,sy,sw,sh]=[
     [x,y,cw,ch],[y,h-right,ch,cw],[w-right,h-bottom,cw,ch],[w-bottom,x,ch,cw]
   ][box.turn];
   return {cw,ch,sx,sy,sw,sh};
 }
 function draw(canvas,img,box,maxSide){
   const p=pixels(img,box);
   const factor=Math.min(1,maxSide/Math.max(p.cw,p.ch));
   canvas.width=Math.max(1,Math.round(factor*p.cw));
   canvas.height=Math.max(1,Math.round(factor*p.ch));
   const ctx=canvas.getContext('2d',{alpha:false});
   if(!ctx)throw new Error('image');
   ctx.fillStyle='white';ctx.fillRect(0,0,canvas.width,canvas.height);
   ctx.imageSmoothingEnabled=true;ctx.imageSmoothingQuality='high';
   ctx.translate(canvas.width/2,canvas.height/2);
   ctx.rotate(box.turn*Math.PI/2);
   const dw=box.turn%2?canvas.height:canvas.width;
   const dh=box.turn%2?canvas.width:canvas.height;
   ctx.drawImage(img,p.sx,p.sy,p.sw,p.sh,-dw/2,-dh/2,dw,dh);
 }
 async function render(img,box=full()){
   const canvas=document.createElement('canvas');
   try{
     // Crop the actual source before the 1400px bound. Never recompress a
     // previous preview, even after repeated crops or quarter turns.
     draw(canvas,img,box,1400);
     for(const quality of [.86,.72,.58]){
       const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',quality));
       if(!blob)throw new Error('image');
       if(blob.size>2*1024*1024)continue;
       const url=await new Promise((resolve,reject)=>{
         const reader=new FileReader();
         reader.onload=()=>resolve(reader.result);
         reader.onerror=()=>reject(new Error('image'));
         reader.readAsDataURL(blob);
       });
       if(!url.startsWith('data:image/jpeg;base64,'))throw new Error('image');
       return {url,width:canvas.width,height:canvas.height};
     }
     throw new Error('size');
   }finally{canvas.width=canvas.height=0}
 }
 function element(parent,tag,cls,text){
   const node=document.createElement(tag);node.className=cls;
   if(text)node.textContent=text;
   parent.appendChild(node);return node;
 }
 function button(parent,cls,label,fn){
   const node=element(parent,'button',cls,label);
   node.type='button';node.onclick=fn;return node;
 }
 function open(parent,img,initial,cancel,done){
   let box={...initial},drag=null,closed=false,working=false;
   const modal=element(parent,'div','crop-dialog');
   modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');
   modal.setAttribute('aria-label','裁切题目');
   const top=element(modal,'div','crop-bar');
   const quit=button(top,'crop-cancel','取消',cancel);
   element(top,'strong','','裁切题目');
   const apply=button(top,'crop-done','完成',commit);
   const workspace=element(modal,'div','crop-stage');
   const surface=element(workspace,'div','crop-surface');
   const mask=element(surface,'div','crop-mask');
   const canvas=element(mask,'canvas','crop-photo');
   canvas.setAttribute('aria-label','原始照片，仅在手机上调整');
   const cutout=element(mask,'div','crop-cutout');
   const selection=element(surface,'div','crop-selection');
   selection.tabIndex=0;selection.setAttribute('role','group');
   selection.setAttribute('aria-label','移动选区，可用方向键微调');
   const sides={lt:'左上角',t:'上边',rt:'右上角',l:'左边',r:'右边',lb:'左下角',b:'下边',rb:'右下角'};
   for(const [dir,name] of Object.entries(sides)){
     const handle=element(selection,'span','crop-handle');
     handle.dataset.dir=dir;
     handle.tabIndex=0;handle.setAttribute('role','button');
     handle.setAttribute('aria-label','调整'+name+'，用方向键微调');
   }
   const foot=element(modal,'div','crop-foot');
   const hint=element(foot,'div','crop-instructions','拖动边角裁切，按住选区移动');
   const actions=element(foot,'div','crop-tools');
   const rotate=button(actions,'crop-rotate','↻ 旋转',()=>{
     drag=null;
     box={l:1-box.b,t:box.l,r:1-box.t,b:box.r,turn:(box.turn+1)%4};
     repaint();
   });
   rotate.setAttribute('aria-label','顺时针旋转 90 度');
   const size=element(actions,'output','crop-size');
   const reset=button(actions,'crop-reset','重置',()=>{drag=null;box=full();repaint()});
   function paint(){
     const style={left:box.l*100+'%',top:box.t*100+'%',width:(box.r-box.l)*100+'%',height:(box.b-box.t)*100+'%'};
     Object.assign(cutout.style,style);Object.assign(selection.style,style);
     const p=pixels(img,box);
     size.textContent=p.cw+' × '+p.ch;
     reset.disabled=working||(!box.turn&&whole(box));
   }
   function layout(){
     if(closed)return;
     drag=null;
     const {cw,ch}=pixels(img,{...full(),turn:box.turn});
     const scale=Math.min(Math.max(1,workspace.clientWidth-52)/cw,Math.max(1,workspace.clientHeight-44)/ch);
     surface.style.width=cw*scale+'px';surface.style.height=ch*scale+'px';
     paint();
   }
   function repaint(){
     draw(canvas,img,{...full(),turn:box.turn},1800);
     layout();
   }
   function adjust(initial,dir,dx,dy,w,h){
     const minW=Math.min(1,Math.max(1/w,Math.min(34/w,initial.r-initial.l)));
     const minH=Math.min(1,Math.max(1/h,Math.min(30/h,initial.b-initial.t)));
     const next={...initial};
     if(dir==='move'){
       dx=clamp(dx,-initial.l,1-initial.r);
       dy=clamp(dy,-initial.t,1-initial.b);
       next.l+=dx;next.r+=dx;next.t+=dy;next.b+=dy;
     }else{
       if(dir.includes('l'))next.l=clamp(initial.l+dx,0,initial.r-minW);
       if(dir.includes('r'))next.r=clamp(initial.r+dx,initial.l+minW,1);
       if(dir.includes('t'))next.t=clamp(initial.t+dy,0,initial.b-minH);
       if(dir.includes('b'))next.b=clamp(initial.b+dy,initial.t+minH,1);
     }
     box=next;paint();
   }
   surface.onpointerdown=e=>{
     if(working||drag||!e.isPrimary||e.button!==0)return;
     const rect=surface.getBoundingClientRect();
     if(!rect.width||!rect.height)return;
     const x=(e.clientX-rect.left)/rect.width,y=(e.clientY-rect.top)/rect.height;
     let dir=e.target.dataset.dir;
     if(!dir){
       const dx=Math.min(Math.abs(x-box.l),Math.abs(x-box.r))*rect.width;
       const dy=Math.min(Math.abs(y-box.t),Math.abs(y-box.b))*rect.height;
       dir='';
       if(dx<=13&&y>=box.t&&y<=box.b)dir+=Math.abs(x-box.l)<Math.abs(x-box.r)?'l':'r';
       if(dy<=13&&x>=box.l&&x<=box.r)dir+=Math.abs(y-box.t)<Math.abs(y-box.b)?'t':'b';
       if(!dir)dir=whole(box)||x<box.l||x>box.r||y<box.t||y>box.b?'draw':'move';
     }
     drag={id:e.pointerId,x,y,dir,rect,start:{...box}};
     surface.setPointerCapture(e.pointerId);e.preventDefault();
   };
   surface.onpointermove=e=>{
     if(!drag||e.pointerId!==drag.id||working)return;
     const {x,y,rect,dir,start}=drag;
     const u=clamp((e.clientX-rect.left)/rect.width,0,1);
     const v=clamp((e.clientY-rect.top)/rect.height,0,1);
     if(dir==='draw'){
       if(Math.abs(u-x)*rect.width<34||Math.abs(v-y)*rect.height<30)return;
       box={l:Math.min(x,u),t:Math.min(y,v),r:Math.max(x,u),b:Math.max(y,v),turn:start.turn};
       paint();
     }else{
       const dx=(e.clientX-rect.left)/rect.width-x,dy=(e.clientY-rect.top)/rect.height-y;
       adjust(start,dir,dx,dy,rect.width,rect.height);
     }
     e.preventDefault();
   };
   surface.onpointerup=e=>{
     if(drag?.id===e.pointerId)drag=null;
   };
   surface.onpointercancel=surface.onlostpointercapture=e=>{
     if(drag?.id===e.pointerId){box=drag.start;drag=null;paint()}
   };
   surface.onkeydown=e=>{
     const arrows={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};
     const motion=arrows[e.key];
     if(!Array.isArray(motion)||working)return;
     e.preventDefault();
     const step=e.shiftKey?10:1;
     const {cw,ch}=pixels(img,{...full(),turn:box.turn});
     adjust(box,e.target.dataset.dir||'move',motion[0]*step/cw,motion[1]*step/ch,surface.clientWidth,surface.clientHeight);
   };
   async function commit(){
     if(closed||working)return;
     drag=null;working=true;
     apply.disabled=rotate.disabled=reset.disabled=true;apply.textContent='处理中';
     try{
       const result=await render(img,box);
       if(!closed)done({...box},result);
     }catch(_){
       if(closed)return;
       working=false;apply.disabled=rotate.disabled=false;apply.textContent='完成';
       hint.textContent='处理失败，请缩小选区或重新选择照片。';paint();
     }
   }
   try{repaint()}catch(error){modal.remove();throw error}
   quit.focus({preventScroll:true});
   window.addEventListener('resize',layout);
   const resize=window.ResizeObserver?new ResizeObserver(layout):null;
   if(resize)resize.observe(workspace);
   return {close(){
     if(closed)return;
     closed=true;drag=null;
     window.removeEventListener('resize',layout);
     if(resize)resize.disconnect();
     modal.remove();canvas.width=canvas.height=0;
   }};
 }
 window.MathBankPhoto={load,render,open,full,whole};
})();
