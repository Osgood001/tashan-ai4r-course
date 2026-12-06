(()=>{
 const sidebar=document.querySelector('.sidebar'),menu=document.querySelector('.menu');
 const mobile=matchMedia('(max-width:1024px)');
 sidebar.id='course-navigation';menu.setAttribute('aria-controls',sidebar.id);
 const heading=document.createElement('div');heading.className='drawer-head';
 const headingText=document.createElement('strong');headingText.textContent='课程目录';
 const close=document.createElement('button');close.type='button';close.className='menu-close';close.setAttribute('aria-label','关闭课程目录');close.textContent='×';heading.append(headingText,close);sidebar.prepend(heading);
 const actions=document.createElement('nav');actions.className='drawer-actions';actions.setAttribute('aria-label','Notebook 与源码');
 document.querySelectorAll('.toplinks a').forEach(link=>actions.append(link.cloneNode(true)));sidebar.append(actions);
 const backdrop=document.createElement('button');backdrop.type='button';backdrop.className='nav-backdrop';backdrop.hidden=true;backdrop.tabIndex=-1;backdrop.setAttribute('aria-label','关闭课程目录遮罩');document.body.append(backdrop);
 let previousFocus;
 function setOpen(open,restore=true){
  open=!!open&&mobile.matches;
  if(open)previousFocus=document.activeElement;
  sidebar.classList.toggle('open',open);document.body.classList.toggle('nav-open',open);menu.setAttribute('aria-expanded',String(open));menu.setAttribute('aria-label',open?'关闭课程目录':'打开课程目录');backdrop.hidden=!open;
  sidebar.inert=mobile.matches&&!open;sidebar.setAttribute('aria-hidden',String(mobile.matches&&!open));
  if(open){sidebar.setAttribute('role','dialog');sidebar.setAttribute('aria-modal','true');close.focus()}
  else{sidebar.removeAttribute('role');sidebar.removeAttribute('aria-modal');if(restore&&previousFocus?.isConnected)previousFocus.focus()}
 }
 menu.addEventListener('click',()=>setOpen(!sidebar.classList.contains('open')));close.addEventListener('click',()=>setOpen(false));backdrop.addEventListener('click',()=>setOpen(false));
 sidebar.addEventListener('click',e=>{if(e.target.closest('a'))setOpen(false,false)});
 document.addEventListener('keydown',e=>{
  if(!sidebar.classList.contains('open'))return;
  if(e.key==='Escape'){e.preventDefault();setOpen(false)}
  if(e.key==='Tab'){
   const targets=[...sidebar.querySelectorAll('a[href],button,input')].filter(el=>el.getClientRects().length&&!el.disabled);const first=targets[0],last=targets.at(-1);
   if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}
  }
 });
 mobile.addEventListener('change',()=>setOpen(false,false));setOpen(false,false);
 document.querySelector('.search').addEventListener('input',e=>{
  const q=e.target.value.toLocaleLowerCase();let n=0;
  document.querySelectorAll('.chapters li').forEach(li=>{const ok=li.textContent.toLocaleLowerCase().includes(q);li.hidden=!ok;n+=ok});document.querySelector('.empty-search').style.display=n?'none':'block';
 });
 document.querySelectorAll('.notebook table').forEach(table=>{
  if(table.parentElement.classList.contains('table-scroll'))return;
  const wrapper=document.createElement('div');wrapper.className='table-scroll';wrapper.tabIndex=0;wrapper.setAttribute('role','region');wrapper.setAttribute('aria-label','表格，可左右滚动');table.before(wrapper);wrapper.append(table);
 });
 const icon=(paths)=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${paths}</svg>`;
 const playIcon=icon('<path d="m8 5 11 7-11 7Z"/>');
 const copyIcon=icon('<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V4a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h4"/>');
 const copiedIcon=icon('<path d="m5 12 4 4L19 6"/>');
 const tooltip=document.createElement('div');tooltip.className='code-tooltip';tooltip.id='code-action-tooltip';tooltip.setAttribute('role','tooltip');tooltip.hidden=true;document.body.append(tooltip);
 let tooltipOwner;
 function hideTooltip(){tooltip.hidden=true;tooltipOwner?.removeAttribute('aria-describedby');tooltipOwner=null}
 function showTooltip(owner,text=owner.dataset.tooltip){
  if(tooltipOwner!==owner)hideTooltip();tooltipOwner=owner;tooltip.textContent=text;tooltip.hidden=false;owner.setAttribute('aria-describedby',tooltip.id);
  const r=owner.getBoundingClientRect(),w=tooltip.offsetWidth,h=tooltip.offsetHeight;
  tooltip.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left+(r.width-w)/2))+'px';
  tooltip.style.top=(r.top-h-8>=8?r.top-h-8:r.bottom+8)+'px';
 }
 function addTooltip(owner,label){
  owner.dataset.tooltip=label;owner.setAttribute('aria-label',label);
  owner.addEventListener('mouseenter',()=>showTooltip(owner));owner.addEventListener('focus',()=>showTooltip(owner));
  owner.addEventListener('mouseleave',hideTooltip);owner.addEventListener('blur',hideTooltip);
 }
 document.addEventListener('scroll',hideTooltip,true);window.addEventListener('resize',hideTooltip);window.addEventListener('blur',hideTooltip);document.addEventListener('keydown',e=>{if(e.key==='Escape')hideTooltip()});
 document.querySelectorAll('.notebook pre').forEach(pre=>{
  pre.classList.add('code-scroll');pre.tabIndex=0;pre.setAttribute('role','region');pre.setAttribute('aria-label','代码或输出内容，可左右滚动');
  const block=pre.closest('.highlight');
  if(block){
   const preStyle=getComputedStyle(pre);block.style.setProperty('--code-line-center',(parseFloat(preStyle.paddingTop)+parseFloat(preStyle.lineHeight)/2)+'px');
   const copy=document.createElement('button');copy.type='button';copy.className='copy';copy.innerHTML=copyIcon;addTooltip(copy,'复制');copy.addEventListener('click',async()=>{
    try{await navigator.clipboard.writeText(pre.innerText)}catch(e){const t=document.createElement('textarea');t.value=pre.innerText;document.body.append(t);t.select();document.execCommand('copy');t.remove()}
    copy.innerHTML=copiedIcon;copy.classList.add('copied');showTooltip(copy,'已复制');setTimeout(()=>{copy.innerHTML=copyIcon;copy.classList.remove('copied');if(tooltipOwner===copy){if(copy.matches(':hover')||document.activeElement===copy)showTooltip(copy);else hideTooltip()}},1200);
   });
   const toolbar=document.createElement('div');toolbar.className='code-actions';
   const runUrl=document.body.dataset.runUrl;
   if(runUrl){
    const run=document.createElement('a');run.className='run-code';run.innerHTML=playIcon;run.href=runUrl;run.target='_blank';run.rel='noopener noreferrer';addTooltip(run,'在魔搭Notebook中运行');toolbar.append(run);
   }
   toolbar.append(copy);block.append(toolbar);
  }
 });
})();
