import {button,el} from './workspace-ui.js?v=2';
import {rate} from './operations-data.js';

const names={single:'逐单快线',batch:'协同快线',eco:'协同节能'};
const colors={single:'#ad5917',batch:'#03785d',eco:'#5762bb'};

function control(title,value,min,max){
  const label=el('label',title),input=el('input');
  Object.assign(input,{type:'number',min,max,value,required:true,inputMode:'numeric'});
  label.append(input);
  return {label,input};
}

function settings(source,waves){
  const form=el('form',null,'panel sim-settings');
  const group=el('div',null,'wave-fields');
  const periods=waves.map((n,i)=>control(i*15+'–'+(i+1)*15+' 分',n,0,80));
  group.append(...periods.map(p=>p.label));
  const fleet=control('设备数',6,1,12),slots=control('每站取餐位',3,1,8);
  const capacity=el('div',null,'wave-fields');
  capacity.append(fleet.label,slots.label);
  const submit=el('button','运行仿真','primary');
  submit.type='submit';
  const error=el('p');
  error.setAttribute('role','status');
  const demand=el('h3');
  function read(){
    return {waves:periods.map(p=>p.input.valueAsNumber),devices:fleet.input.valueAsNumber,slots:slots.input.valueAsNumber};
  }
  function validate(){
    const sum=read().waves.reduce((x,y)=>x+y,0);
    demand.textContent='分时订单量　'+(Number.isFinite(sum)?sum+' 单':'');
    const valid=sum>=1&&sum<=80;
    periods[3].input.setCustomValidity(valid?'':'四个时段合计须为 1 至 80 单');
    return valid;
  }
  validate();
  form.append(el('h2','仿真参数'),el('p',source,'muted'),demand,group,
    el('h3','模拟运力'),capacity,el('p','两站共用 1–12 架设备，每站 1–8 个取餐位。合计最多 80 单。','muted'),submit,error);
  return {form,submit,error,read,validate};
}

function comparison(data,total){
  const panel=el('section',null,'panel sim-results');
  const head=el('header',null,'panel-head');
  head.append(el('h2','60 分钟结果'),el('span',total+' 单 / '+data.devices+' 架 / 每站 '+data.slots+' 位','muted'));
  const grid=el('div',null,'sim-table');
  for(const label of ['策略','到站','15 分钟内','平均耗时','估算耗电'])grid.append(el('span',label));
  for(const c of data.cases){
    const label=el('strong',names[c.strategy]);
    label.style.color=colors[c.strategy];
    const timely=el('b',rate(c.on_time,total));
    timely.append(el('small',c.on_time+' / '+total+' 单'));
    grid.append(label,el('b',c.frames.at(-1).arrived+' 单'),timely,
      el('b',c.minutes==null?'—':c.minutes+' 分'),el('b',c.energy==null?'—':c.energy+'%'));
  }
  const [single,batch,eco]=data.cases;
  const delta=batch.on_time-single.on_time;
  const note=el('p',delta?'协同快线比逐单快线在 15 分钟内'+(delta>0?'多':'少')+'送达 '+Math.abs(delta)+' 单。':
    '两种快线在 15 分钟内送达的单量相同。','sim-finding');
  if(eco.energy!=null&&batch.energy!=null){
    const saved=batch.energy-eco.energy;
    note.append(saved?'协同节能的单均估算耗电比协同快线'+(saved>0?'低':'高')+' '+Math.abs(saved).toFixed(1)+' 个百分点。':
      '两种协同策略的单均估算耗电相同。');
  }
  panel.append(head,grid,note);
  return panel;
}

function playback(cases,total){
  const panel=el('section',null,'panel sim-player');
  const head=el('header',null,'panel-head'),switcher=el('div',null,'ops-toggle');
  head.append(el('h2','逐分钟对比'),switcher);
  const host=el('div',null,'sim-plot');
  const svg=(tag,attrs)=>{
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [name,val] of Object.entries(attrs))node.setAttribute(name,val);
    return node;
  };
  const chart=svg('svg',{viewBox:'0 0 600 160',preserveAspectRatio:'none','aria-hidden':true});
  const y=n=>156-150*n/total;
  for(const i of [0,1,2,3,4])chart.append(svg('path',{d:'M'+i*150+' 0V160',stroke:'#dce6e2','stroke-dasharray':'4 4'}));
  for(const n of [0,total/2,total])chart.append(svg('path',{d:'M0 '+y(n)+' H600',stroke:'#dce6e2'}));
  const lines=svg('g',{}),cursor=svg('path',{d:'M0 0V160',stroke:'#334744','stroke-width':2});
  chart.append(lines,cursor);
  host.append(chart,el('span',total+' 单'),el('span','0'));
  const axis=el('div',null,'sim-axis');
  for(const n of [0,15,30,45,60])axis.append(el('span',n+' 分'));
  const parts=el('div',null,'sim-counts');
  const readings=cases.map(c=>{
    const row=el('div'),value=el('strong');
    row.style.color=colors[c.strategy];
    row.append(el('span',names[c.strategy]),value);
    parts.append(row);
    return value;
  });
  const controls=el('div',null,'sim-controls'),scrub=el('input'),stamp=el('strong');
  Object.assign(scrub,{type:'range',min:0,max:60,step:1});
  scrub.setAttribute('aria-label','仿真进度，分钟');
  let minute=60,timer=null,field='arrived';
  function draw(t){
    minute=t;
    scrub.value=t;
    stamp.textContent='第 '+t+' 分钟';
    cursor.setAttribute('transform','translate('+t*10+' 0)');
    readings.forEach((label,i)=>label.textContent=cases[i].frames[t][field]+' 单');
    if(t===60)stop();
  }
  const play=button('播放',()=>{
    if(timer){stop();return}
    if(minute===60)draw(0);
    play.textContent='暂停';
    timer=setInterval(()=>draw(minute+1),260);
  });
  function stop(){
    clearInterval(timer);timer=null;
    play.textContent=minute!==60&&minute!==0?'继续':'播放';
  }
  function seek(n){draw(n);stop()}
  scrub.oninput=()=>seek(Number(scrub.value));
  chart.onclick=e=>{
    const rect=chart.getBoundingClientRect();
    seek(Math.min(60,Math.max(0,Math.round((e.clientX-rect.left)*60/rect.width))));
  };
  controls.append(play,scrub,stamp);
  function trace(next){
    field=next;
    for(const node of switcher.children)node.setAttribute('aria-pressed',String(node.dataset.metric===next));
    lines.replaceChildren(...cases.map((c,i)=>{
      const d=c.frames.map((f,m)=>(m?'H'+m*10+'V':'M0 ')+y(f[field])).join(' ');
      return svg('path',{d,stroke:colors[c.strategy],'stroke-width':i===0?4:3,'stroke-dasharray':['none','8 3','3 4'][i],
        'vector-effect':'non-scaling-stroke',fill:'none'});
    }));
    draw(minute);
  }
  for(const [key,title] of [['arrived','已到站'],['active','配送中'],['waiting','待派单']]){
    const b=button(title,()=>trace(key));
    b.dataset.metric=key;
    switcher.append(b);
  }
  trace(field);
  panel.append(head,parts,host,axis,controls);
  return {panel,stop};
}

export function createSandbox(host,api,input,current,back){
  const source=input?(current.scenario==='peak'?'午高峰示例':'业务数据')+'仅带入单量，含积压。':'午高峰预设，可修改后重新运行。';
  const ui=settings(source,input||[8,8,9,8]);
  const top=el('div',null,'ops-tools'),layout=el('div',null,'sandbox-layout');
  const exit=button('返回运营分析',back);
  top.append(exit,el('h2','调度仿真'),el('span','独立模拟，不写入业务订单或设备状态。','muted'));
  const result=el('div',null,'sim-output');
  layout.append(ui.form,result);
  const rules=el('details',null,'ops-method');
  rules.append(el('summary','仿真条件与指标'),
    el('p','三种策略使用同一批模拟订单，每 15 分钟集中进入队列。两家门店、两座试用站点，设备初始电量 80%–95%，载重上限 400–1500 克。快线优先耗时，节能优先耗电。每分钟检查变化，到站后 1 分钟释放设备、4 分钟释放站位。设备下次从本站出发，持续扣减模拟电量，期间不充电。'),
    el('p','15 分钟内到站比例以全部输入订单为分母，含未完成的订单。平均耗时从入队到到站，估算耗电含取货段，均仅计 60 分钟内到站的订单。这里的 15 分钟目标与业务报表的首次预计到站时间不同。'));
  host.replaceChildren(top,layout,rules);
  let player,ticket=0;
  ui.form.oninput=()=>{
    ticket++;
    ui.submit.disabled=false;
    player?.stop();
    ui.error.toggleAttribute('data-alert',true);
    ui.error.textContent=ui.validate()?(player?'参数已变更，结果仍为上次运行。':''):'四个时段合计须为 1 至 80 单。';
  };
  async function run(){
    const request=++ticket;
    ui.submit.disabled=true;
    player?.stop();
    ui.error.removeAttribute('data-alert');
    ui.error.textContent='正在计算三种策略…';
    const config=ui.read();
    try{
      const data=await api('dispatch/simulation',config);
      if(request!==ticket)return;
      const total=data.waves.reduce((a,b)=>a+b,0);
      player?.stop();
      player=playback(data.cases,total);
      result.replaceChildren(comparison(data,total),player.panel);
      ui.error.textContent='仿真完成，可逐分钟回放。';
    }catch{
      if(request===ticket){
        ui.error.toggleAttribute('data-alert',true);
        ui.error.textContent='运行失败，请重试。'+(player?'当前仍显示上次结果。':'');
      }
    }finally{
      if(request===ticket)ui.submit.disabled=false;
    }
  }
  ui.form.onsubmit=e=>{e.preventDefault();run()};
  exit.focus({preventScroll:true});
  run();
  return {dispose(){ticket++;player?.stop();host.replaceChildren()}};
}
