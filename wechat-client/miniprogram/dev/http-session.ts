import {loopbackOrigin} from '../services/http';

export interface DevelopmentTarget {
  activate():void;
  setSession(identity:string,token:string):void;
  clearSession():void;
  setTestCoordinates(allow:boolean):void;
  fallback():void;
  status():{mode:string;sessionConfigured:boolean;allowTestCoordinates:boolean};
}
export function inDeveloperTools():boolean {
  try{return wx.getDeviceInfo().platform==='devtools'
    &&wx.getAccountInfoSync().miniProgram.envVersion==='develop'}catch{return false}
}
/** No credential argument, persistence, console output or credential-returning API. */
export function createDevelopmentBridge(target:DevelopmentTarget){
  let importEpoch=0;
  return {
    enableLoopback(){if(!inDeveloperTools())return false;importEpoch++;target.activate();return true},
    importSessionFromClipboard(identity:string):Promise<boolean>{
      if(!inDeveloperTools()||target.status().mode!=='HTTP'||typeof identity!=='string'
        ||!identity.trim()||identity.length>128)return Promise.resolve(false);
      const epoch=++importEpoch;
      return new Promise(resolve=>{
        try{wx.getClipboardData({success:result=>{
          if(epoch!==importEpoch||!inDeveloperTools()||target.status().mode!=='HTTP'){resolve(false);return}
          const token=result.data.trim();
          if(!/^[A-Za-z0-9._~-]{1,8192}$/.test(token)){resolve(false);return}
          target.setSession(identity.trim(),token);resolve(true);
        },fail:()=>resolve(false)})}catch{resolve(false)}
      });
    },
    authorizeTestCoordinates(allow:boolean){
      if(!inDeveloperTools()||typeof allow!=='boolean')return false;
      target.setTestCoordinates(allow);return true;
    },
    clearSession(){if(!inDeveloperTools())return false;importEpoch++;target.clearSession();return true},
    useFixture(){if(!inDeveloperTools())return false;importEpoch++;target.fallback();return true},
    status(){return {...target.status(),loopbackOrigin}},
  };
}
