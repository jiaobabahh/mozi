import {button, el} from './workspace-ui.js?v=2';

// The server returns local calendar hours through the current hour (inclusive).
export function createTrend(){
  const chart=document.getElementById('hour-chart');
  const readout=document.getElementById('hour-readout');
  let previous='',selected=null;
  return daily=>{
    const placed=daily.placed_by_hour, picked=daily.picked_by_hour;
    const signature=JSON.stringify(daily);
    if (signature===previous)return;
    previous=signature;
    if (selected>=placed.length)selected=null;
    const focus=chart.contains(document.activeElement);
    const current=placed.length-1, maximum=Math.max(1,...placed,...picked);
    const sums=document.getElementById('trend-summary');
    sums.replaceChildren();
    for (const [name,value] of [['下单',placed.reduce((a,b)=>a+b,0)],['已取餐',daily.collected],['取消',daily.cancelled]]){
      const stat=el('span',name);
      stat.append(el('strong',value));
      sums.append(stat);
    }
    const hour=i=>String(i).padStart(2,'0')+':00';
    const axis=document.getElementById('hour-axis');
    axis.replaceChildren();
    const interval=Math.max(1,Math.ceil(current/4));
    for(let i=0;i<=current;i++){
      if(i!==current&&(i%interval||current-i<interval/2))continue;
      const label=el('span',String(i).padStart(2,'0')+'时');
      label.style.left=(i+.5)/placed.length*100+'%';
      axis.append(label);
    }
    chart.classList.toggle('no-volume',!daily.collected&&!placed.some(Boolean));
    function show(i){
      for(const node of chart.children)node.classList.toggle('highlight',Number(node.dataset.hour)===i);
      readout.replaceChildren(el('time',hour(i)+(i===current?' 至今':' – '+hour(i+1))),
        el('span','下单 '+placed[i],'placed'),el('span','取餐 '+picked[i],'picked'));
    }
    chart.replaceChildren();
    for(let i=0;i<placed.length;i++){
      const bar=button('',()=>{selected=selected===i?null:i;show(selected??current)});
      bar.dataset.hour=i;
      bar.setAttribute('aria-label',hour(i)+' 起，下单 '+placed[i]+' 单，取餐 '+picked[i]+' 单');
      bar.onmouseenter=bar.onfocus=()=>show(i);
      bar.onblur=()=>show(selected??current);
      for (const n of [placed[i],picked[i]]){
        const stroke=el('i');
        stroke.style.height=n?Math.max(5,n*100/maximum)+'%':'0';
        bar.append(stroke);
      }
      chart.append(bar);
    }
    chart.onmouseleave=()=>show(selected??current);
    show(selected??current);
    if(focus)chart.children[selected??current].focus({preventScroll:true});
    const duration=daily.delivery_seconds==null?'暂无到站记录':(daily.delivery_seconds/60).toFixed(1)+' 分钟';
    document.getElementById('daily-summary').replaceChildren(el('span','接货到站平均用时'),el('strong',duration));
    document.getElementById('support-queue').textContent='售后待答复 '+daily.support_open+' ›';
  };
}
