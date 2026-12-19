(async (id) => {
    const pause=()=>new Promise(resolve=>setTimeout(resolve,100));
    const require=(condition,label)=>{if(!condition)throw Error(label);};
    for(let i=0;i<80&&!(window.PaperStore&&window.katex&&document.querySelector('#nativeDocumentPreview'));i++) await pause();
    require(window.__mathbankNativeOnly && !window.MathBankClient.desktop,'browser startup');
    require(window.PaperStore&&window.katex,'offline web assets');
    require(document.querySelector('#nativeDocumentPreview'),'native import panel');
    const item=await (await fetch('/api/questions/'+id)).json();
    require(item.content.includes('$x+1=2$'),'real Axum question read');
    window.toggleCartItem?.(id);
    if (!window.isInCart(id)) window.addToCart?.(id);
    require(window.isInCart(id),'cart');
    document.getElementById('appNavPaper').click();
    for(let i=0;i<75&&!document.querySelector('.a4-paper-sheet .katex');i++) await pause();
    require(document.body.dataset.workspace==='paper','paper UI');
    require(document.querySelector('.a4-paper-sheet .katex'),'KaTeX rendered');
    return {core:'ready',cart:true,formula:true,offline_assets:true};
})
