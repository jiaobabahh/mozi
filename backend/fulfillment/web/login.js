import {forget, offlineExit, remember, route, sessionRequest, sessionToken, signOut} from './session.js?v=3';

const $ = id => document.getElementById(id);
const input = $('key');
function enter(account) {
  if (account.portal === 'customer') {
    $('customer-name').textContent = account.name;
    $('signin').hidden = true;
    $('customer').hidden = false;
    $('open-mini').focus();
  } else {
    route(account.portal);
  }
}

$('visibility').onclick = () => {
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  $('visibility').textContent = show ? '隐藏' : '显示';
  $('visibility').setAttribute('aria-pressed', String(show));
};

$('login').onsubmit = async event => {
  event.preventDefault();
  if ($('submit').disabled) return;
  const key = input.value.trim();
  if (!key) { input.focus(); return; }
  $('status').textContent = '';
  $('submit').disabled = true;
  $('submit').textContent = '正在登录…';
  try {
    const account = await sessionRequest('POST', key);
    remember(account.session);
    input.value = '';
    enter(account);
  } catch (error) {
    $('status').textContent = error.status === 401 ? '访问码无效，请核对后再试。' : '登录失败，请检查本机配送服务后重试。';
    input.focus();
    input.select();
  } finally {
    $('submit').disabled = false;
    $('submit').textContent = '登录';
  }
};

$('switch').onclick = async () => {
  $('customer-name').textContent='';
  $('customer').hidden=true;
  $('signin').hidden=false;
  $('submit').disabled=true;
  $('status').textContent='本机已退出，正在注销服务器会话…';
  if (input.type==='text') $('visibility').click();
  $('status').textContent=await signOut()?'':offlineExit;
  $('submit').disabled=false;
  input.focus();
};
$('open-mini').onclick = async () => {
  const active=sessionToken();
  $('open-mini').disabled = true;
  $('status').textContent = '正在打开微信开发者工具…';
  try {
    await sessionRequest('POST', active, '/api/local/open-miniprogram');
    if (active!==sessionToken()) return;
    $('status').textContent = '请切换到微信开发者工具，在「点餐与配送」中继续。';
  } catch (error) {
    if (active!==sessionToken()) return;
    if (error.status === 401) { forget(); location.replace('/'); return; }
    $('status').textContent = error.message;
  } finally { $('open-mini').disabled = false; }
};

const token = sessionToken();
if (token) {
  $('submit').disabled = true;
  try { enter(await sessionRequest('GET', token)); }
  catch (error) {
    if (error.status === 401) forget();
    else $('status').textContent = '暂时无法恢复登录，请重试。';
  } finally { $('submit').disabled = false; }
}
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
