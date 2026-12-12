import {inDeveloperTools} from './http-session';

export const requestIdHeader='X-MOZI-Request-ID';
export type Correlation='MATCHED'|'UNLINKED_MISSING'|'UNLINKED_MISMATCH'|'UNLINKED_INVALID'|'NO_RESPONSE';
export type InterfaceKind='ORDERS'|'ORDER'|'SNAPSHOT'|'TRACK'|'OTHER';
export interface RequestEvent {
  request_id:string;interface_kind:InterfaceKind;status:number|null;
  outcome:'STARTED'|'SUCCESS'|'FAILURE'|'THREW'|'CANCEL_REQUESTED'|'CANCELLED'|'FAILURE_AFTER_CANCEL'|'CANCEL_THROWN'|'SUCCESS_AFTER_CANCEL'|'LATE_SUCCESS'|'LATE_FAILURE';
  correlation:Correlation;cancel_requested:boolean;
}
let serial=0;
/** Ephemeral randomness + process-local serial only; never user/order/session/device input. */
export function newRequestId():string {
  const random=Array.from({length:4},()=>Math.floor(Math.random()*0x100000000).toString(16).padStart(8,'0')).join('');
  return 'mozi-'+random+'-'+(++serial).toString(36);
}
export function interfaceKind(url:string):InterfaceKind {
  const path=url.split('?')[0];
  if(/\/api\/v1\/orders$/.test(path))return 'ORDERS';
  if(/\/api\/v1\/orders\/[^/]+\/map-snapshot$/.test(path))return 'SNAPSHOT';
  if(/\/api\/v1\/orders\/[^/]+\/map-track$/.test(path))return 'TRACK';
  if(/\/api\/v1\/orders\/[^/]+$/.test(path))return 'ORDER';
  return 'OTHER';
}
/** Do not retain the echoed value: a malformed/mismatched header may contain private data. */
export function echoCorrelation(headers:Record<string,unknown>|undefined,expected:string):Correlation {
  if(!headers||typeof headers!=='object'||Array.isArray(headers))return 'UNLINKED_MISSING';
  const keys=Object.keys(headers).filter(key=>key.toLowerCase()===requestIdHeader.toLowerCase());
  if(!keys.length)return 'UNLINKED_MISSING';
  if(keys.length!==1||typeof headers[keys[0]]!=='string')return 'UNLINKED_INVALID';
  return headers[keys[0]]===expected?'MATCHED':'UNLINKED_MISMATCH';
}
const records:RequestEvent[]=[];
let droppedEvents=0;
export function recordRequestEvent(event:RequestEvent):void {
  if(!inDeveloperTools())return;
  // Copy a fixed whitelist; no request headers, URLs, queries, bodies or raw errors.
  records.push({request_id:event.request_id,interface_kind:event.interface_kind,status:event.status,
    outcome:event.outcome,correlation:event.correlation,cancel_requested:event.cancel_requested});
  if(records.length>500){records.shift();droppedEvents++}
}
export const requestAudit={read:()=>records.map(event=>({...event})),
  status:()=>({retained_events:records.length,dropped_events:droppedEvents,capacity:500}),
  clear(){records.length=0;droppedEvents=0}};
