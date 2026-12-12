/** Minimal local platform declarations. Not an official SDK compatibility certification. */
declare function setTimeout(fn:()=>void,ms:number):number;
declare function clearTimeout(id:number):void;
declare function App(options:Record<string,unknown>):void;
declare function Page(options:Record<string,unknown>):void;
interface NativeCanvas {
  width:number;height:number;
  getContext(context:'2d'):{
    setTransform(a:number,b:number,c:number,d:number,e:number,f:number):void;
    fillStyle:string;strokeStyle:string;lineWidth:number;
    font:string;textAlign:string;textBaseline:string;fillText(text:string,x:number,y:number):void;
    fillRect(x:number,y:number,width:number,height:number):void;
    beginPath():void;moveTo(x:number,y:number):void;lineTo(x:number,y:number):void;closePath():void;
    fill():void;stroke():void;setLineDash(pattern:number[]):void;
  };
}
interface NativeSelectorQuery {
  in(scope:unknown):NativeSelectorQuery;
  select(selector:string):{
    fields(options:{node:boolean;size:boolean},callback:(result:{node:NativeCanvas;width:number;height:number}|null)=>void):NativeSelectorQuery;
    boundingClientRect(callback:(result:{left:number;top:number}|null)=>void):NativeSelectorQuery;
  };
  exec():void;
}
declare const wx:{
  login(options:{timeout:number;success:(r:{code:string})=>void;fail:()=>void}):void;
  getStorageSync(key:string):unknown;
  setStorageSync(key:string,value:unknown):void;
  removeStorageSync(key:string):void;
  getDeviceInfo():{platform:string};
  getWindowInfo():{pixelRatio:number};
  getAppBaseInfo?():{fontSizeSetting?:number};
  createSelectorQuery():NativeSelectorQuery;
  getAccountInfoSync():{miniProgram:{envVersion:string}};
  getClipboardData(options:{success:(r:{data:string})=>void;fail:()=>void}):void;
  request(options:{url:string;method:'GET'|'POST'|'DELETE';data?:unknown;header:Record<string,string>;timeout:number;dataType:'json';
    success:(r:{statusCode:number;data:unknown;header?:Record<string,unknown>})=>void;fail:(r?:{errMsg?:string})=>void}):{abort():void};
  navigateTo(options:{url:string}):void;
  pageScrollTo?(options:{scrollTop:number;duration:number}):void;
  navigateBack(options:{fail:()=>void}):void;
  reLaunch(options:{url:string}):void;
  onNetworkStatusChange(fn:(r:{isConnected:boolean})=>void):void;
  offNetworkStatusChange(fn:(r:{isConnected:boolean})=>void):void;
  createMapContext(id:string,scope:unknown):{
    includePoints(options:{points:{latitude:number;longitude:number}[];padding:number[]}):void;
  };
};
