import {drawDistrict,DistrictSurface} from '../delivery-map/district';
import {distance,shortestRoute,stations,sampleRoute,SitePoint} from './network';

interface Simulation {
  data:{selected:number;phase:string;percent:number};
  setData(value:object):void;
  surface:DistrictSurface|null; route:SitePoint[]; elapsed:number; duration:number; last:number; timer:number|null;
  configure(index:number):void; draw():void; tick():void; stop():void;
}

Page({
  data:{stations,selected:0,phase:'ready',percent:0},surface:null,route:[],elapsed:0,duration:0,last:0,timer:null,
  onLoad(this:Simulation){this.configure(0)},
  onReady(this:Simulation){
    wx.createSelectorQuery().in(this).select('#simulation').fields({node:true,size:true},surface=>{
      if(surface?.node){this.surface=surface;this.draw();}
    }).exec();
  },
  configure(this:Simulation,index:number){
    this.stop();
    this.route=shortestRoute(stations[index].node);
    const units=this.route.slice(1).reduce((sum,p,i)=>sum+distance(this.route[i],p),0);
    this.duration=units*130;
    this.elapsed=0;
    this.setData({selected:index,percent:0,phase:'ready'});
    this.draw();
  },
  choose(this:Simulation,e:{detail:{value:string}}){
    const index=Number(e.detail.value);
    if(stations[index] && this.data.phase!=='flying')this.configure(index);
  },
  draw(this:Simulation){
    if(this.surface)drawDistrict(this.surface,{perspective:true,yaw:-.24,zoom:.85,focus:null,selected:'pickup'},
      {...sampleRoute(this.route,this.elapsed/this.duration),name:stations[this.data.selected].name});
  },
  stop(this:Simulation){if(this.timer!==null)clearTimeout(this.timer);this.timer=null;},
  tick(this:Simulation){
    if(this.data.phase!=='flying')return;
    const now=Date.now();
    this.elapsed=Math.min(this.duration,this.elapsed+Math.max(0,now-this.last));
    this.last=now;
    const arrived=this.elapsed>=this.duration;
    this.setData({percent:Math.floor(this.elapsed/this.duration*100),phase:arrived?'arrived':'flying'});
    this.draw();
    this.timer=arrived?null:setTimeout(()=>this.tick(),100);
  },
  action(this:Simulation){
    if(this.data.phase==='arrived'){this.setData({phase:'received'});return;}
    if(this.data.phase==='received'){this.configure(this.data.selected);return;}
    if(this.data.phase==='ready'){this.last=Date.now();this.setData({phase:'flying'});this.tick();}
  },
  onHide(this:Simulation){this.stop()},
  onShow(this:Simulation){if(this.data.phase==='flying'){this.last=Date.now();this.tick();}},
  onUnload(this:Simulation){this.stop();this.surface=null;}
});
