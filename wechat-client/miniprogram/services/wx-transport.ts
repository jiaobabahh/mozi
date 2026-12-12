import {ApiError} from '../core/types';
import {GetTransport,HttpReply} from './http';
import {echoCorrelation,interfaceKind,newRequestId,recordRequestEvent,requestIdHeader,RequestEvent} from '../dev/request-audit';

/** This calls the platform API. Tests substitute wx, never a real-WX acceptance result. */
export function createWxTransport(allowed:(url:string)=>boolean):GetTransport {
  return {get(url,headers){
    let abort=()=>{},started=false,terminal=false,cancelRequested=false;
    let requestId='';
    const kind=interfaceKind(url);
    const log=(outcome:RequestEvent['outcome'],reply?:HttpReply)=>{
      recordRequestEvent({request_id:requestId,interface_kind:kind,
        status:reply&&Number.isInteger(reply.statusCode)&&reply.statusCode>=100&&reply.statusCode<=599?reply.statusCode:null,
        outcome,correlation:reply?echoCorrelation(reply.header,requestId):'NO_RESPONSE',cancel_requested:cancelRequested});
    };
    const promise=new Promise<HttpReply>((resolve,reject)=>{
      if(!allowed(url)){reject(new ApiError(0,'ENDPOINT_NOT_ALLOWED'));return}
      requestId=newRequestId();started=true;
      const wireHeaders:Record<string,string>={};
      for(const key of Object.keys(headers))if(key.toLowerCase()!==requestIdHeader.toLowerCase())wireHeaders[key]=headers[key];
      wireHeaders[requestIdHeader]=requestId;log('STARTED');
      try{
        const request=wx.request({url,method:'GET',header:wireHeaders,timeout:10000,dataType:'json',
          success:reply=>{log(terminal?'LATE_SUCCESS':cancelRequested?'SUCCESS_AFTER_CANCEL':'SUCCESS',reply);terminal=true;resolve(reply)},
          fail:error=>{const aborted=error?.errMsg==='request:fail abort';
            log(terminal?'LATE_FAILURE':cancelRequested?(aborted?'CANCELLED':'FAILURE_AFTER_CANCEL'):'FAILURE');
            terminal=true;reject(new ApiError(0,'NETWORK_UNAVAILABLE'))}});
        abort=()=>request.abort();
      }catch{log('THREW');terminal=true;reject(new ApiError(0,'NETWORK_UNAVAILABLE'))}
    });
    return {promise,cancel:()=>{
      if(!started||terminal||cancelRequested)return;
      cancelRequested=true;log('CANCEL_REQUESTED');try{abort()}catch{log('CANCEL_THROWN')}
    }};
  }};
}
