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

export function time(stamp) {
  return stamp ? new Date(stamp * 1000).toLocaleString('zh-CN', {hour12: false}) : '暂无记录';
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
