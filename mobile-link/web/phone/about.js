'use strict';
(function(){
  function add(parent,tag,cls,value){
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(value!=null)node.textContent=value;
    parent.append(node);
    return node;
  }
  function button(parent,caption,action,cls){
    const node=add(parent,'button',cls,caption);
    node.type='button';node.onclick=action;
    return node;
  }

  window.createAboutPage=function({android,read,back,navigation}){
    const $=id=>document.getElementById(id);
    const page=$('aboutPage'),container=$('aboutContent'),title=$('aboutTitle');
    const trigger=$('aboutOpen'),exit=$('aboutBack'),main=document.querySelector('.page');
    let bundle=null,request=null,selected=null;
    const index=add(container,'div','about-index');
    const detail=add(container,'div','about-detail');
    detail.hidden=true;
    exit.onclick=back;

    function showEntry(item,source){
      selected=source;
      title.textContent=item===bundle.project?'项目许可':'许可与声明';
      detail.textContent='';
      const panel=add(detail,'div','about-box');
      add(panel,'h2','about-name',item.name);
      if(item.module&&item.module!==item.name)add(panel,'div','about-id',item.module);
      add(panel,'p','about-edition',item.license+' · '+item.version);
      add(panel,'p','about-purpose',item.purpose);
      add(panel,'div','about-source',item.source);
      const docList=add(detail,'div','about-docs');
      for(const doc of item.documents){
        const part=add(docList,'section','about-doc');
        add(part,'h3','',doc.label);
        // License bodies, attributions and URLs are inert text, including
        // embedded angle brackets and code examples in the upstream notices.
        add(part,'pre','',doc.text);
      }
      index.hidden=true;detail.hidden=false;detail.scrollTop=0;
      exit.focus({preventScroll:true});navigation();
    }
    function row(parent,item){
      const b=button(parent,'',()=>showEntry(item,b),'about-row');
      const labels=add(b,'span','about-labels');
      add(labels,'strong','',item.name);
      add(labels,'small','',item.license+(item===bundle.project?'':' · '+item.version));
      return b;
    }
    function showIndex(){
      index.textContent='';
      const summary=add(index,'div','about-summary');
      const image=add(summary,'img');
      image.src='logo.png';image.alt='';image.width=62;image.height=62;
      const text=add(summary,'div');
      add(text,'h2','','MathBank Link');
      add(text,'p','',(android?'安卓端':'手机网页版')+' · '+bundle.version);
      add(index,'p','about-caption','连接自己的电脑题库，查题、录题、组卷。');
      const project=add(index,'div','about-box');
      row(project,bundle.project);
      const heading=add(index,'div','about-heading');
      add(heading,'h2','','第三方开源许可');
      const total=add(heading,'span');
      total.setAttribute('role','status');
      add(index,'p','about-caption',android?'许可原文保存在本机，无需连接电脑。':'此处列出手机网页使用的组件。电脑通信组件的许可随电脑端提供。');
      const search=add(index,'input','about-search');
      search.type='search';search.placeholder='搜索组件或许可证';
      search.setAttribute('aria-label','搜索组件或许可证');
      search.autocomplete='off';search.spellcheck=false;
      const groups=add(index,'div','about-groups');
      function filter(){
        const terms=search.value.toLowerCase().trim().split(/\s+/);
        groups.textContent='';
        let count=0,box,last;
        for(const item of bundle.items){
          const key=[item.name,item.module,item.license,item.version,item.group,item.purpose].join(' ').toLowerCase();
          if(!terms.every(t=>key.includes(t)))continue;
          if(last!==item.group){
            add(groups,'h3','',item.group);box=add(groups,'div','about-box');last=item.group;
          }
          row(box,item);count++;
        }
        total.textContent=count+' 项';
        if(!count)add(groups,'p','about-empty','没有匹配项，请换个关键词。');
      }
      filter();search.oninput=filter;
    }
    async function load(){
      if(bundle||request)return;
      index.textContent='';
      add(index,'p','about-empty','正在读取许可…');
      try{
        request=read();
        const data=await request;
        if(data.schema!==1||data.platform!==(android?'android':'web')||!data.version||
          !data.project||!Array.isArray(data.items)||!data.items.length||
          ![data.project,...data.items].every(item=>item.name&&item.license&&item.documents?.length&&
            item.documents.every(doc=>typeof doc.text==='string'&&doc.text.length)))throw new Error('licenses');
        bundle=data;showIndex();
      }catch(_){
        bundle=null;index.textContent='';
        add(index,'p','about-empty','暂时无法读取许可文件。');
        button(index,'重新读取',load,'secondary');
      }finally{request=null}
    }
    trigger.onclick=()=>{
      if(!page.hidden)return;
      page.hidden=false;main.inert=true;
      document.body.classList.add('about-open');
      exit.focus({preventScroll:true});
      index.scrollTop=0;navigation();load();
    };
    function goBack(){
      if(selected){
        const source=selected;selected=null;
        detail.hidden=true;detail.textContent='';index.hidden=false;
        title.textContent='关于';source.focus({preventScroll:true});
      }else{
        page.hidden=true;main.inert=false;
        document.body.classList.remove('about-open');
        trigger.focus({preventScroll:true});
      }
      navigation();
    }
    page.addEventListener('keydown',event=>{
      if(event.key!=='Tab')return;
      const nodes=Array.from(page.querySelectorAll('button,input')).filter(n=>n.offsetWidth>0);
      const first=nodes[0],last=nodes[nodes.length-1];
      if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus()}
      if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}
    });
    return {opened:()=>!page.hidden,back:goBack};
  };
})();
