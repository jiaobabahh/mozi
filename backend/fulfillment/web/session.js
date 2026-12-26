const storageKey = 'mozi.web.session';
const trialKey = 'mozi.web.trial';

export function sessionToken() {
  return sessionStorage.getItem(storageKey);
}

export function isTrial() {
  return sessionStorage.getItem(trialKey)==='1';
}

export function remember(token, trial=false) {
  sessionStorage.setItem(storageKey, token);
  if (trial) sessionStorage.setItem(trialKey,'1');
  else sessionStorage.removeItem(trialKey);
}

export function forget() {
  sessionStorage.removeItem(storageKey);
  sessionStorage.removeItem(trialKey);
}

export async function requestJson(path, options, timeout=12000) {
  const controller = new AbortController();
  const caller = options?.signal;
  const cancel = () => controller.abort();
  if (caller?.aborted) throw caller.reason;
  caller?.addEventListener('abort', cancel, {once:true});
  const timer = setTimeout(()=>controller.abort(),timeout);
  try {
    const response = await fetch(path,{cache:'no-store',...options,signal:controller.signal});
    if (response.status===204) return;
    const body=await response.json().catch(()=>null);
    if (!response.ok) {
      const message=response.status===404 && path==='/api/local/open-miniprogram'
        ? '请在微信开发者工具中手动导入下方项目目录' : body?.detail;
      throw Object.assign(new Error(typeof message==='string'?message:'配送服务暂时不可用，请稍后重试'),
        {status:response.status});
    }
    if (body===null) throw new Error('配送服务返回内容异常，请刷新核对');
    return body;
  } catch (error) {
    if (caller?.aborted) throw caller.reason;
    if (controller.signal.aborted) throw new Error('请求超时，请刷新核对最新状态');
    if (error instanceof TypeError) throw new Error('网络连接中断，请检查网络并核对最新状态');
    throw error;
  } finally {
    caller?.removeEventListener('abort', cancel);
    clearTimeout(timer);
  }
}

export function sessionRequest(method, token, path = '/api/session') {
  const timeout=method==='DELETE'?4000:path==='/api/local/open-miniprogram'?35000:12000;
  return requestJson(path,{method,headers:{Authorization:'Bearer '+token}},timeout);
}

export async function signOut() {
  const token = sessionToken();
  forget();
  if (!token) return true;
  try {
    await sessionRequest('DELETE',token);
    return true;
  } catch (error) {
    return error.status===401;
  }
}

export const offlineExit='已退出本机，未收到服务器的注销确认。原会话可能仍有效，最长 8 小时。';

export function route(portal) {
  if (portal === 'partner' || portal === 'dispatch') location.replace('/' + portal);
  else location.replace('/');
}
