import type {CustomerWorkspace,OrderProgress,SupportRequest} from '../core/fulfillment';
import {serviceOrigin,localPort,wechatEnabled} from './fulfillment-config';
import {pendingKey,type Intent} from './pending-order';

export class FulfillmentError extends Error {
  constructor(message:string,readonly status:number){super(message)}
}

function origin(){
  if(/^https:\/\/[a-zA-Z0-9.-]+(:\d+)?$/.test(serviceOrigin))return serviceOrigin;
  if(!serviceOrigin&&wx.getDeviceInfo().platform==='devtools'&&
      wx.getAccountInfoSync().miniProgram.envVersion==='develop'){
    return 'http://127.0.0.1:'+localPort;
  }
  throw Error('请先配置配送服务的 HTTPS 域名');
}

function request<T>(key:string,path:string,data?:unknown,method:'POST'|'GET'|'DELETE'=data?'POST':'GET'):Promise<T>{
  const header:Record<string,string>={'Content-Type':'application/json'};
  if(key)header.Authorization='Bearer '+key;
  if(path==='local/customer-session')header['X-Mozi-Miniprogram']='1';
  return new Promise((resolve,reject)=>wx.request({
    url:origin()+'/api/'+path,method,header,data,dataType:'json',timeout:8000,
    success:r=>{
      if(r.statusCode>=200&&r.statusCode<300){
        resolve(r.data as T);
        return;
      }
      const detail=(r.data as {detail?:unknown})?.detail;
      reject(new FulfillmentError(typeof detail==='string'?detail:'提交内容无效，请检查',r.statusCode));
    },
    fail:()=>reject(Error('连接配送服务失败，请检查网络后重试'))
  }));
}

export function revoke(key:string){
  if(key.startsWith('ws.'))void request(key,'session',undefined,'DELETE').catch(()=>{});
}

async function openSession(current:()=>boolean){
  type Session={session:string;portal:string};
  let auth:Session;
  // Evaluate the current build settings for each login, before obtaining a temporary code.
  if(serviceOrigin||wechatEnabled){
    origin();
    const code=await new Promise<string>((resolve,reject)=>wx.login({
      timeout:8000,success:r=>r.code?resolve(r.code):reject(Error('未获取微信登录凭证')),
      fail:()=>reject(Error('微信登录暂不可用，请稍后重试'))
    }));
    if(!current())return;
    auth=await request<Session>('','session/wechat',{code});
  }else{
    auth=await request<Session>('','local/customer-session',{});
  }
  if(typeof auth?.session!=='string'||!auth.session.startsWith('ws.'))throw Error('未能获取顾客会话，请重试');
  if(auth.portal!=='customer'){
    revoke(auth.session);
    throw Error('当前身份无法进入顾客端');
  }
  return auth.session;
}

// Only the page owns session lifetime and retry policy. A write is sent exactly once per call.
export const customer={
  openSession,
  receiptKey(scope:string){return pendingKey(origin(),scope)},
  workspace(key:string,history:boolean,page:number,intent:Intent|null){
    const path='workspace/customer?phase='+(history?'finished':'current')+'&page='+page;
    return request<CustomerWorkspace>(key,path+(intent?'&pending_key='+encodeURIComponent(intent.request_key):''));
  },
  progress(key:string,id:string){
    return request<OrderProgress>(key,'orders/'+encodeURIComponent(id)+'/progress');
  },
  purchase(key:string,intent:Intent){
    return request<{id:string}>(key,'orders',intent);
  },
  change(key:string,id:string,action:'cancel'|'collect'|'undo_collect',version:number){
    return request(key,'orders/'+encodeURIComponent(id)+'/actions',{action,version});
  },
  support(key:string,id:string,intent:SupportRequest){
    return request(key,'orders/'+encodeURIComponent(id)+'/support',intent);
  }
};
