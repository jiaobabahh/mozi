export function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function button(text, click, primary = false) {
  const node = el('button', text, primary ? 'primary' : '');
  node.type = 'button';
  node.onclick = click;
  return node;
}

export function etaText(eta) {
  if (!eta) return '';
  if (eta.minutes==null) return eta.state==='stale'?'位置过期 · 预估暂停':'暂缺到站预估';
  const target=new Date(eta.at*1000).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Shanghai'});
  return (eta.state==='delayed'?'延误 · ':'')+
    (eta.minutes?'预计 '+target+' 到站 · 约 '+eta.minutes+' 分钟':'等待到站确认');
}

export function time(stamp) {
  return stamp ? new Date(stamp * 1000).toLocaleString('zh-CN', {hour12: false}) : '暂无记录';
}

export function waitTime(asOf, since) {
  const minutes=Math.max(0,Math.floor((asOf-since)/60));
  if(!minutes)return '刚刚';
  if(minutes<60)return minutes+' 分钟';
  const hours=Math.floor(minutes/60);
  if(hours<24)return hours+' 小时'+(minutes%60?' '+minutes%60+' 分':'');
  return Math.floor(hours/24)+' 天'+(hours%24?' '+hours%24+' 小时':'');
}

export function pager(host,total,page,pageSize,select) {
  const pages=Math.ceil(total/pageSize);
  host.replaceChildren();
  if (pages<=1) return;
  const prev=button('上一页',()=>select(page-1)), next=button('下一页',()=>select(page+1));
  prev.disabled=page===1;
  next.disabled=page===pages;
  host.append(prev,el('span',page+' / '+pages),next);
}
