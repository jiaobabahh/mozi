import {forget,remember,requestJson,route,sessionRequest,sessionToken,signOut} from './session.js?v=4';
import {button,el} from './workspace-ui.js?v=2';

const $=id=>document.getElementById(id);
const groups=[
  ['调度',['dispatch','observer']],['商家',['merchant']],['配送方',['carrier']],
  ['取餐站',['station']],['小程序',['customer']]
];
const query=new URLSearchParams(location.search);

function busy(value){
  for(const node of document.querySelectorAll('button'))node.disabled=value;
}

function showError(error){
  $('status').textContent=error.message||'暂时无法进入，请稍后重试。';
  $('retry').hidden=false;
}

function enter(account){
  if(account.portal!=='customer'){route(account.portal);return}
  $('heading').textContent='微信小程序点餐';
  $('picker').hidden=true;
  $('customer').hidden=false;
  $('open-mini').focus();
}

async function choose(name){
  busy(true);
  $('status').textContent='';
  $('retry').hidden=true;
  try{
    const account=await requestJson('/api/local/session',{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});
    if(account.portal==='customer'){
      try{await openMini(account.session)}
      finally{await sessionRequest('DELETE',account.session).catch(()=>{})}
      return;
    }
    if(sessionToken())await signOut();
    remember(account.session,true);
    enter(account);
  }catch(error){
    showError(error);
    if($('picker').hidden)await showRoles();
  }finally{busy(false)}
}

async function showRoles(){
  $('heading').textContent='选择工作身份';
  $('customer').hidden=true;
  $('picker').hidden=false;
  try{
    const actors=await requestJson('/api/local/roles');
    $('roles').replaceChildren();
    for(const [label,roles] of groups){
      const section=el('section');
      section.append(el('h2',label));
      for(const actor of actors.filter(a=>roles.includes(a.role))){
        const option=button(actor.role==='customer'?'打开小程序点餐':actor.name,()=>choose(actor.name));
        option.className=actor.role;
        section.append(option);
        if(actor.role==='customer')break;
      }
      if(section.childElementCount>1)$('roles').append(section);
    }
    if(!actors.length)showError(new Error('当前没有可用的试用身份。'));
  }catch(error){showError(error)}
}

$('retry').onclick=()=>location.reload();
$('open-mini').onclick=()=>openMini(sessionToken());
async function openMini(token){
  busy(true);
  try{
    await sessionRequest('POST',token,'/api/local/open-miniprogram');
    $('status').textContent='请切换到微信开发者工具查看小程序。';
  }catch(error){$('status').textContent=error.message}
  finally{busy(false)}
}
$('switch').onclick=async()=>{
  busy(true);
  await signOut();
  location.replace('/?roles');
};

async function start(){
  if(query.has('roles'))return showRoles();
  const token=sessionToken();
  if(token){
    try{return enter(await sessionRequest('GET',token))}
    catch(error){
      if(error.status!==401){showError(error);return}
      forget();
    }
  }
  await choose('调度员');
}

window.addEventListener('pageshow',event=>{if(event.persisted)location.reload()});
start().catch(showError);
