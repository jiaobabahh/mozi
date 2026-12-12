import {Clock,MapApi} from '../core/types';
import {FixtureApi} from '../dev/fixtures';
import type {FixtureJourneyAction} from '../dev/fixture-journey';
import {development} from '../dev/config';
import {allowedOrigin,HttpMapApi,loopbackOrigin} from './http';
import {SessionBoundary} from './session';
import {createWxTransport} from './wx-transport';
import {createDevelopmentBridge,inDeveloperTools} from '../dev/http-session';
import {requestAudit} from '../dev/request-audit';
export const clock:Clock={now:()=>Date.now(),setTimeout:(fn,ms)=>setTimeout(fn,ms),clearTimeout:id=>clearTimeout(id)};
let mode=development.mode,credential:string|null=null,loopbackEnabled=false,httpTestCoordinates=false;
export let isFixture=mode==='FIXTURE';
const fixtureUser='CLIENT_FIXTURE_USER';
export const session=new SessionBoundary(isFixture?fixtureUser:null);
const httpConfig=()=>({baseUrl:loopbackEnabled?loopbackOrigin:development.baseUrl,token:credential,
  allowLoopbackHttp:loopbackEnabled&&inDeveloperTools()});
const transport=createWxTransport(url=>{
  const c=httpConfig();return allowedOrigin(c)&&url.startsWith(c.baseUrl+'/api/v1/orders')
    &&/^\/api\/v1\/orders(?:\?|\/|$)/.test(url.slice(c.baseUrl.length));
});
const fixtureApi=new FixtureApi(clock),httpApi=new HttpMapApi(transport,httpConfig);
export function canControlFixtureJourney(){return isFixture&&session.identity===fixtureUser}
export function runFixtureJourney(action:FixtureJourneyAction){
  return canControlFixtureJourney()&&fixtureApi.journeyCommand(action);
}
const selected=()=>isFixture?fixtureApi:httpApi;
// Stable proxy: controllers retain the same object when an explicit mode switch occurs.
export const api:MapApi={orders:cursor=>selected().orders(cursor),order:id=>selected().order(id),
  snapshot:id=>selected().snapshot(id),track:(id,q)=>selected().track(id,q)};
export const controllerConfig={pollFallbackMs:development.pollFallbackMs,trackRefreshMs:development.trackRefreshMs,
  get allowTestCoordinates(){return isFixture||httpTestCoordinates}};
export function sourceNotice(){return isFixture?'客户端测试夹具 · 仿真配送 · 测试坐标，非腾讯实测':
  '开发HTTP · 仿真配送 · '+(httpTestCoordinates?'测试坐标显示已授权':'测试坐标显示未授权')+' · 非腾讯实测'}
function notifyIdentity(identity:string|null){if(identity===session.identity)session.invalidate();else session.setIdentity(identity)}
const sessionBridge=createDevelopmentBridge({
  activate(){if(mode==='HTTP'&&loopbackEnabled)return;
    mode='HTTP';isFixture=false;credential=null;loopbackEnabled=true;httpTestCoordinates=false;notifyIdentity(null)},
  setSession(identity,token){const changed=credential!==token;credential=token;
    if(identity!==session.identity)session.setIdentity(identity);else if(changed)session.invalidate()},
  clearSession(){credential=null;notifyIdentity(null)},
  setTestCoordinates(allow){if(httpTestCoordinates===allow)return;httpTestCoordinates=allow;session.invalidate()},
  fallback(){if(isFixture)return;credential=null;loopbackEnabled=false;httpTestCoordinates=false;
    mode='FIXTURE';isFixture=true;notifyIdentity(fixtureUser)},
  status(){return {mode,sessionConfigured:credential!==null,allowTestCoordinates:controllerConfig.allowTestCoordinates}},
});
export const developmentBridge={...sessionBridge,
  requestRecords(){return inDeveloperTools()?requestAudit.read():[]},
  requestRecordStatus(){return inDeveloperTools()?requestAudit.status():null},
  clearRequestRecords(){if(!inDeveloperTools())return false;requestAudit.clear();return true},
};
let foreground=true;
const listeners=new Set<(active:boolean)=>void>();
export const lifecycle={
  get foreground(){return foreground},
  set(active:boolean){foreground=active;listeners.forEach(fn=>fn(active))},
  subscribe(fn:(active:boolean)=>void){listeners.add(fn);return ()=>{listeners.delete(fn)}},
};
