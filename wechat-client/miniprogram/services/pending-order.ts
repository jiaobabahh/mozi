export interface Intent {request_key:string;product:string;station:string;scheduled:number|null}
export class BrokenIntent extends Error {}

// This is an unconfirmed request, never an account, a credential or an order history.
export function pendingKey(origin:string,scope:string){
  return /^[a-f0-9]{24}$/.test(scope)?'mozi.pending.v1:'+origin+':'+scope:'';
}

export function readIntent(key:string):Intent|null{
  const value=wx.getStorageSync(key);
  if(value==null||value==='')return null;
  const {request_key,product,station,scheduled}=value as Partial<Intent>;
  if(typeof request_key!=='string'||request_key.length<8||request_key.length>100||
     typeof product!=='string'||!product||typeof station!=='string'||!station||
     !(scheduled===null||typeof scheduled==='number'&&Number.isSafeInteger(scheduled))){
    throw new BrokenIntent('上次下单记录不完整');
  }
  return {request_key,product,station,scheduled};
}

export function persist(key:string,intent:Intent){
  if(!key)throw Error('正在核对本机订单记录，请稍后再试');
  try{wx.setStorageSync(key,intent)}
  catch{throw Error('本机存储空间不足或暂不可用，订单尚未发送。请检查后重试。')}
}

export function forgetIntent(key:string,intent:Intent){
  try{
    if(key&&readIntent(key)?.request_key===intent.request_key)wx.removeStorageSync(key);
  }catch{
    // If cleanup failed, the next login checks this receipt again before any POST.
  }
}

export function clearBroken(key:string){
  // Reread on the click. Another page may already have replaced the damaged record.
  try{readIntent(key)}
  catch(error){
    if(!(error instanceof BrokenIntent))throw error;
    wx.removeStorageSync(key);
  }
}
