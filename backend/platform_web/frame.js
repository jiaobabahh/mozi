import {destinations, currentPage, searchPages} from './destinations.js';
import {icon} from './icons.js';
import {hasVisibleModal} from './map-controls.js';

const brand = '<svg class="mz-mark" aria-hidden="true" viewBox="0 0 32 32"><path d="M2 25 10.5 6l5.7 11L22 6l8 19h-6l-2.5-7-5.3 9-5.3-9-2.8 7z" fill="#58e0c5"/><path d="m11 4 5 2 5-2-5 8z" fill="#e1fffa"/></svg>';
const railKey = 'mozi.ui.navigation';
const lastPageKey = area=>'mozi.ui.last.'+area;
const small = matchMedia('(max-width:920px)');
const compact = matchMedia('(max-width:1259px)');
const root = document.documentElement;

function links() {
  let html='', previous='';
  for (const item of destinations) {
    if (item.extra) continue;
    if (item.area!==previous && previous) html+='<div class="mz-label"><span>'+item.group+'</span></div>';
    previous=item.area;
    const target=item.target?' data-target="'+item.area+'"':'';
    const issue=item.page==='incidents'?'<span class="mz-count" hidden></span>':'';
    html+='<a href="'+item.href+'" data-key="'+item.key+'"'+target+' aria-label="'+item.label+'" title="'+item.label+'">'+
      icon(item.icon)+'<span class="mz-text">'+item.label+'</span>'+issue+'</a>';
  }
  return html;
}

// With no visible rail the three workspaces are still one tap away.
// Remember a public destination key, never a raw URL, filter or linked run.
function workspaceSwitch(area) {
  const names={hub:brand+'<b>MOZI</b>',dispatch:'调度台',sky:'SkyMind'};
  const items=destinations.filter(item=>item.target).map(item=>{
    let target=item;
    try {
      const key=sessionStorage.getItem(lastPageKey(item.area));
      target=destinations.find(page=>page.key===key && page.area===item.area && !page.extra)||item;
    } catch { /* Storage may be disabled. */ }
    const active=area===item.area;
    const tag=active?'span':'a';
    const link=active?'aria-current="location"':'href="'+target.href+'"';
    const name=item.area==='hub'?'MOZI 运行中心':active?item.group:item.group+' · '+target.label;
    return '<'+tag+' data-scope="'+item.area+'" '+link+' aria-label="'+name+'" title="'+name+'">'+names[item.area]+'</'+tag+'>';
  });
  return '<div class="mz-scopes" role="navigation" aria-label="切换工作区">'+items.join('')+'</div>';
}

function createHeader(area) {
  const header=document.createElement('header');
  header.id='mozi-bar';
  const scope={hub:'低空配送平台',dispatch:'调度工作台',sky:'SkyMind 三维仿真'};
  header.innerHTML='<div class="mz-top">'+
    '<button class="mz-toggle" aria-controls="mz-side" type="button">'+icon('panel')+'</button>'+
    workspaceSwitch(area)+'<div class="mz-area">'+scope[area]+'</div>'+
    '<span class="mz-mode">'+(area==='sky'?'合成仿真':'本机试用')+'</span>'+
    '<div class="mozi-context"></div>'+
    '<button class="mz-search" type="button" title="快速跳转 (Ctrl+K)" aria-label="快速跳转" aria-haspopup="dialog" aria-keyshortcuts="Control+k Meta+k">'+
      icon('find')+'<span>快速跳转</span><kbd>Ctrl K</kbd></button></div>'+
    '<div class="mz-shade" hidden></div>'+
    '<div id="mz-side"><div class="mz-logo-line"><a class="mozi-brand" href="/" aria-label="MOZI 运行中心">'+
      brand+'<b>MOZI</b><span>低空配送</span></a>'+
      '<button type="button" aria-label="关闭导航" class="mz-close">'+icon('close')+'</button></div>'+
    '<nav aria-label="平台导航">'+links()+'</nav></div>';
  document.body.prepend(header);
  // Give the flight map the space formerly occupied by a second title bar.
  // Move the existing live nodes so refresh, focus and return handlers survive.
  const row=area!=='sky' && document.querySelector(area==='hub'?'.title-row':'.topbar');
  if (row) {
    const title=row.firstElementChild, sync=row.querySelector('.sync');
    const titleSlot=header.querySelector('.mz-area');
    const layout=()=>{
      if (small.matches) {
        titleSlot.textContent='';
        row.append(title,sync);
      } else {
        titleSlot.replaceChildren(title);
        header.querySelector('.mz-search').before(sync);
      }
      row.hidden=!small.matches;
    };
    small.addEventListener('change',layout);
    layout();
  }
  return header;
}

// Keep the small-screen drawer modal without making the host application's
// existing form dialog inert after closing it.
function bindRail(bar) {
  const toggle=bar.querySelector('.mz-toggle');
  const panel=bar.querySelector('#mz-side');
  const close=bar.querySelector('.mz-close');
  const shade=bar.querySelector('.mz-shade');
  let preferred='', drawer=false, blocked=[];
  try { preferred=localStorage.getItem(railKey)||''; } catch { /* Private browsing. */ }
  function render() {
    const narrow=small.matches;
    const reduced=!narrow && (preferred==='compact'||(!preferred&&compact.matches));
    root.dataset.mzNav=narrow?(drawer?'drawer':'hidden'):reduced?'compact':'full';
    const expanded=narrow?drawer:!reduced;
    const label=narrow?'打开导航':expanded?'收起导航':'展开导航';
    toggle.setAttribute('aria-expanded',String(expanded));
    toggle.setAttribute('aria-label',label);
    toggle.title=label;
    toggle.innerHTML=icon(narrow?'menu':'panel');
    shade.hidden=!drawer;
    panel.inert=narrow&&!drawer;
    if (narrow) {
      panel.setAttribute('role','dialog');
      panel.setAttribute('aria-modal','true');
      panel.setAttribute('aria-label','页面导航');
    } else {
      for(const attr of ['role','aria-modal','aria-label']) panel.removeAttribute(attr);
    }
  }
  function hide(restore=true) {
    if (!drawer) return;
    drawer=false;
    for (const node of blocked) node.inert=false;
    blocked=[];
    render();
    if (restore) toggle.focus({preventScroll:true});
  }
  function resize() {
    hide(false);
    render();
  }
  toggle.onclick=()=>{
    if (small.matches) {
      drawer=true;
      blocked=[...document.body.children,bar.querySelector('.mz-top')].filter(node=>
        node!==bar && !node.inert && !node.matches('script,link,style,dialog'));
      for (const node of blocked) node.inert=true;
      render();
      (panel.querySelector('[aria-current]')||close).focus();
    } else {
      preferred=root.dataset.mzNav==='full'?'compact':'full';
      try { localStorage.setItem(railKey,preferred); } catch { /* Keep the current layout. */ }
      render();
    }
  };
  panel.addEventListener('keydown',event=>{
    if (!drawer) return;
    if(event.key==='Escape') { event.preventDefault(); event.stopPropagation(); hide(); }
    if (event.key==='Tab') {
      const controls=panel.querySelectorAll('a,button');
      const first=controls[0], last=controls[controls.length-1];
      if (event.shiftKey?event.target===first:event.target===last) {
        event.preventDefault();
        (event.shiftKey?last:first).focus();
      }
    }
  });
  close.onclick=shade.onclick=()=>hide();
  compact.addEventListener('change',resize);
  small.addEventListener('change',resize);
  render();
  return hide;
}

function installFinder(bar,visit,hide) {
  const modal=document.createElement('dialog');
  modal.id='mz-finder';
  modal.setAttribute('aria-label','快速跳转');
  modal.innerHTML='<div class="mz-query">'+icon('find')+
    '<input type="text" role="combobox" placeholder="搜索页面或功能" autocomplete="off" autofocus aria-label="搜索页面或功能" aria-controls="mz-matches" aria-expanded="true" aria-autocomplete="list">'+
    '<button type="button" title="关闭" aria-label="关闭快速跳转">'+icon('close')+'</button></div>'+
    '<div id="mz-matches" role="listbox" aria-label="匹配页面"></div><p role="status" hidden>没有匹配的页面，试试「订单」或「仿真」。</p>'+
    '<footer><span>↑ ↓ 选择</span><span>Enter 打开</span><span>Esc 关闭</span></footer>';
  document.body.append(modal);
  const results=modal.querySelector('#mz-matches');
  const input=modal.querySelector('input');
  let matches=[], selected=-1;
  function highlight(index,scroll=true) {
    results.children[selected]?.setAttribute('aria-selected','false');
    selected=index;
    const row=results.children[index];
    if (!row) { input.removeAttribute('aria-activedescendant'); return; }
    row.setAttribute('aria-selected','true');
    input.setAttribute('aria-activedescendant',row.id);
    if (scroll) row.scrollIntoView({block:'nearest'});
  }
  function filter() {
    matches=searchPages(input.value);
    results.replaceChildren();
    matches.forEach((item,index)=>{
      const row=document.createElement('div');
      row.setAttribute('role','option');
      row.setAttribute('aria-selected','false');
      row.id='mz-page-'+index;
      row.innerHTML=icon(item.icon)+'<strong>'+item.label+'</strong><span>'+item.group+'</span>'+icon('go');
      row.onpointermove=()=>highlight(index,false);
      row.onclick=()=>{ modal.close(); visit(item); };
      results.append(row);
    });
    modal.querySelector('p').hidden=!!matches.length;
    highlight(matches.length?0:-1);
    results.scrollTop=0;
  }
  function launch() {
    if (modal.open) { modal.close(); return; }
    if (hasVisibleModal()) return;
    hide();
    input.value='';
    modal.showModal();
    filter();
    input.focus();
  }
  input.oninput=filter;
  input.onkeydown=event=>{
    if (event.isComposing || !matches.length) return;
    if (event.key==='Enter') {
      event.preventDefault();
      results.children[selected]?.click();
    } else if (event.key==='ArrowDown'||event.key==='ArrowUp') {
      event.preventDefault();
      highlight((selected+(event.key==='ArrowUp'?-1:1)+matches.length)%matches.length);
    }
  };
  modal.onkeydown=event=>{ if(event.key==='Escape') event.stopPropagation(); };
  modal.querySelector('button').onclick=()=>modal.close();
  modal.onclick=event=>{ if (event.target===modal) modal.close(); };
  bar.querySelector('.mz-search').onclick=launch;
  document.addEventListener('keydown',event=>{
    if ((event.ctrlKey||event.metaKey) && !event.shiftKey && !event.altKey && !event.isComposing &&
      event.key.toLowerCase()==='k' && !event.repeat) {
      event.preventDefault();
      launch();
    }
  });
}

export function installFrame(area) {
  const bar=createHeader(area);
  if (area==='dispatch') {
    // Keep the form fields first in the dialog's focus order. Reuse the
    // original cancel path, including its handling of in-flight submissions.
    const close=document.createElement('button');
    close.type='button';
    close.className='mz-dismiss';
    close.setAttribute('aria-label','关闭窗口');
    close.innerHTML=icon('close');
    close.onclick=()=>document.querySelector('#cancel').click();
    document.querySelector('#edit').append(close);
  }
  const hide=bindRail(bar);
  const menu=bar.querySelector('nav');
  const count=bar.querySelector('.mz-count');
  const mode=bar.querySelector('.mz-mode'), modeName=mode.textContent;
  const initialTitle=document.title;
  let current;
  function highlight() {
    const next=currentPage(area,location.hash);
    if (next===current) return;
    current=next;
    const key=next.extra?'dispatch/'+(next.page==='advisor'?'incidents':'coordination'):next.key;
    if (area!=='hub' && !location.hash.startsWith('#run=')) {
      try { sessionStorage.setItem(lastPageKey(area),key); } catch { /* Public default is still usable. */ }
    }
    for (const a of menu.querySelectorAll('a')) {
      if (a.dataset.key===key) {
        a.setAttribute('aria-current','page');
        if (!small.matches) a.scrollIntoView({block:'nearest'});
      } else a.removeAttribute('aria-current');
    }
    document.title=next.key==='dispatch/overview' ? initialTitle : next.label+' · '+(area==='sky'?'SkyMind · ':'')+'MOZI';
  }
  function visit(item) {
    hide();
    if (item!==currentPage(area,location.hash)) location.assign(item.href);
  }
  menu.addEventListener('click',event=>{
    const link=event.target.closest('a');
    if(!link||event.button!==0||event.ctrlKey||event.altKey||event.shiftKey||event.metaKey) return;
    event.preventDefault();
    visit(destinations.find(item=>item.key===link.dataset.key));
  });
  window.addEventListener('mozi:view',event=>{
    if (event.detail?.role) mode.textContent=modeName+(event.detail.role==='observer'?' · 只读':'');
    if(event.detail?.incidents===null || Number.isInteger(event.detail?.incidents)) {
      const value=event.detail.incidents??0;
      count.hidden=value===0;
      count.textContent=value>99?'99+':String(value);
      count.closest('a').setAttribute('aria-label',value?'异常处置，'+value+' 件未结':'异常处置');
    }
    highlight();
  });
  window.addEventListener('hashchange',highlight);
  highlight();
  installFinder(bar,visit,hide);
  return bar;
}
