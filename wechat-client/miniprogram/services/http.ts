import {ApiError, MapApi, RequestHandle} from '../core/types';
import {decodeList, decodeOrder, decodeSnapshot, decodeTrack, record} from '../core/decode';
export interface HttpReply {statusCode: number; data: unknown;header?:Record<string,unknown>}
export interface GetTransport {
  get(url: string, headers: Record<string,string>): RequestHandle<HttpReply>;
}
export interface HttpConfig {baseUrl:string;token:string|null;allowLoopbackHttp?:boolean}
export const loopbackOrigin='http://127.0.0.1:18080';
/** Origins only: no credentials, path, query, fragments or ambiguous HTTP spellings. */
export function allowedOrigin(c:Pick<HttpConfig,'baseUrl'|'allowLoopbackHttp'>):boolean {
  return /^https:\/\/[a-zA-Z0-9.-]+(?::[0-9]{1,5})?$/.test(c.baseUrl)
    ||(c.allowLoopbackHttp===true&&c.baseUrl===loopbackOrigin);
}
export class HttpMapApi implements MapApi {
  constructor(private transport: GetTransport, private config: () => HttpConfig) {}
  private get<T>(path: string, query: Record<string,string|number|undefined>, decode: (v:unknown)=>T): RequestHandle<T> {
    const c = this.config();
    if (!allowedOrigin(c)) return {promise:Promise.reject(new ApiError(0,'ENDPOINT_NOT_ALLOWED')),cancel(){}};
    if (!c.token || !/^[A-Za-z0-9._~-]{1,8192}$/.test(c.token)) return {promise:Promise.reject(new ApiError(401,'SESSION_NOT_CONFIGURED')),cancel(){}};
    const qs = Object.keys(query).filter(k=>query[k]!==undefined).map(k=>encodeURIComponent(k)+'='+encodeURIComponent(String(query[k]))).join('&');
    const h = this.transport.get(c.baseUrl.replace(/\/$/,'')+'/api/v1'+path+(qs?'?'+qs:''),
      {Authorization:'Bearer '+c.token,Accept:'application/json','Cache-Control':'no-store'});
    return {cancel:()=>h.cancel(),promise:h.promise.then(reply=>{
      if(reply.statusCode<200||reply.statusCode>=300){
        let code='HTTP_ERROR';
        try {const e=record(record(reply.data).error); if(typeof e.code==='string'&&/^[A-Z0-9_]+$/.test(e.code))code=e.code;}catch{}
        throw new ApiError(reply.statusCode,code);
      }
      try{return decode(reply.data)}catch{throw new ApiError(0,'INVALID_RESPONSE')}
    })};
  }
  orders(cursor?:string){return this.get('/orders',{cursor},decodeList)}
  order(id:string){return this.get('/orders/'+encodeURIComponent(id),{},decodeOrder)}
  snapshot(id:string){return this.get('/orders/'+encodeURIComponent(id)+'/map-snapshot',{},decodeSnapshot)}
  track(id:string,q:{context?:string;cursor?:string;limit:number}){
    return this.get('/orders/'+encodeURIComponent(id)+'/map-track',q,decodeTrack);
  }
}
