import {button, el} from './workspace-ui.js';

export function executing(order) {
  return ['assigned', 'transit', 'arrived'].includes(order.stage);
}

function backdrop(ctx, width, height) {
  ctx.fillStyle = '#183b40';
  ctx.fillRect(0, 0, width, height);
  ctx.save();
  ctx.translate(width * .42, height * .45);
  ctx.rotate(-.24);
  // Unlabelled blocks provide visual contrast for the schematic, in screen units.
  const reach = Math.ceil(Math.hypot(width, height));
  const shades = ['#1d4044', '#224649', '#1e4144', '#244749'];
  for (let row = -Math.ceil(reach / 38); row <= reach / 38; row++) {
    for (let col = -Math.ceil(reach / 65); col <= reach / 65; col++) {
      const block = Math.abs(row * 11 + col * 7 + row * col);
      const x = col * 65 + (row % 3) * 4, y = row * 38;
      ctx.fillStyle = shades[block % shades.length];
      if (block % 6 === 0) {
        ctx.fillStyle = '#244b47';
        ctx.fillRect(x + 4, y + 3, 55, 29);
      } else {
        const split = 16 + block % 24;
        ctx.fillRect(x + 3, y + 3, split, 26);
        ctx.fillRect(x + split + 8, y + 3, 50 - split, 10);
        ctx.fillRect(x + split + 8, y + 16, 50 - split, 13);
      }
    }
  }
  ctx.restore();
  ctx.beginPath();
  ctx.moveTo(-12, height * .57);
  ctx.bezierCurveTo(width * .22, height * .16, width * .64, height * 1.27, width + 12, height * .64);
  ctx.lineWidth = 11;
  ctx.strokeStyle = '#173a40';
  ctx.stroke();
  ctx.lineWidth = 1;
  ctx.strokeStyle = '#39595b';
  ctx.stroke();
}

export function createNetwork(openOrders) {
  const stage = document.getElementById('network-stage');
  const canvas = document.getElementById('lines');
  const nodes = document.getElementById('network-nodes');
  const inspector = document.getElementById('network-inspector');
  const layers = document.getElementById('layers');
  const bound = document.getElementById('active-routes');
  let model = null, layer = 'all', selection = null;
  let origins = [], destinations = [], traffic = new Map();

  function hasFocus(point) {
    return selection?.field === point.field && selection.value === point.name;
  }

  function place(names, field) {
    const station = field === 'station';
    return names.map((name, index) => ({
      field, name,
      x: (station ? .69 : .18) + (index % 2 ? .10 : 0),
      y: (index + (station ? .48 : .62)) / (names.length + .17),
    }));
  }

  function draw() {
    const width = stage.clientWidth, height = stage.clientHeight;
    if (!model || !width || !height) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    backdrop(ctx, width, height);
    const edges = [];
    for (const origin of origins) {
      for (const dest of destinations) {
        const counts = traffic.get(origin.name)?.get(dest.name);
        const active = counts?.active || 0, waiting = counts?.waiting || 0;
        if (layer === 'active' && !active) continue;
        const selected = hasFocus(origin) || hasFocus(dest);
        if (!active && !waiting && !selected && origins.length * destinations.length > 64) continue;
        edges.push({origin, dest, active, waiting, selected});
      }
    }
    // Paint idle links first so current tasks remain legible at crossings.
    edges.sort((a, b) => Number(!!a.active) - Number(!!b.active) || a.waiting - b.waiting);
    for (const {origin, dest, active, waiting, selected} of edges) {
      const x = origin.x * width, y = origin.y * height;
      const endX = dest.x * width, endY = dest.y * height;
      const midX = (x + endX) / 2;
      ctx.save();
      ctx.strokeStyle = active ? '#9de8c5' : waiting ? '#f3c074' : '#94aaa7';
      ctx.globalAlpha = selection && !selected ? .23 : active || waiting || selected ? 1 : .74;
      ctx.lineWidth = active || selected ? 2.7 : 1.6;
      ctx.setLineDash(active ? [] : waiting ? [7, 4] : [3, 5]);
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.bezierCurveTo(midX, y, midX, endY, endX, endY);
      ctx.stroke();
      if (active && waiting && layer === 'all') {
        ctx.save();
        ctx.strokeStyle = '#f3c074';
        ctx.lineWidth = 1.6;
        ctx.setLineDash([7, 4]);
        ctx.beginPath();
        ctx.moveTo(x, y + 4);
        ctx.bezierCurveTo(midX, y + 4, midX, endY + 4, endX, endY + 4);
        ctx.stroke();
        ctx.restore();
      }
      if (active || waiting || selected) {
        ctx.setLineDash([]);
        // Place the chevron beyond the middle where opposing diagonals usually cross.
        const t = .72, u = 1 - t;
        ctx.translate(u ** 3 * x + 3 * u * t * midX + t ** 3 * endX,
          (u ** 3 + 3 * u * u * t) * y + (t ** 3 + 3 * u * t * t) * endY);
        ctx.rotate(Math.atan2(2 * u * t * (endY - y), u * u * (midX - x) + t * t * (endX - midX)));
        ctx.beginPath();
        ctx.moveTo(-3, -3.5); ctx.lineTo(2, 0); ctx.lineTo(-3, 3.5);
        ctx.stroke();
      }
      ctx.restore();
    }
  }

  function updateSelection() {
    for (const node of nodes.querySelectorAll('button')) {
      node.setAttribute('aria-pressed', String(!!selection && node.dataset.field === selection.field && node.dataset.name === selection.value));
    }
    inspector.replaceChildren();
    inspector.hidden = !selection;
    if (selection) {
      const linked = model.orders.filter(o => o[selection.field] === selection.value);
      const count = linked.filter(executing).length;
      const actions = el('div', null, 'actions');
      const view = button('查看关联订单', () => openOrders(selection));
      const reset = button('取消选择', () => { selection = null; updateSelection(); });
      actions.append(view, reset);
      inspector.append(el('strong', selection.value + ' · 执行中 ' + count + ' 单'), actions);
    }
    draw();
  }

  function marker(point, summary) {
    const node = button('', () => {
      selection = hasFocus(point) ? null : {field: point.field, value: point.name};
      updateSelection();
    });
    node.className = 'map-node ' + point.field;
    node.dataset.field = point.field;
    node.dataset.name = point.name;
    node.style.left = point.x * 100 + '%';
    node.style.top = point.y * 100 + '%';
    const station = point.field === 'station';
    node.setAttribute('aria-label', (station ? '取餐站 ' : '发货点 ') + point.name + '，' + summary);
    node.append(el('span', station ? '收' : '发', 'node-marker'),
      el('span', point.name, 'node-name'), el('small', summary, 'node-count'));
    return node;
  }

  function render(next) {
    model = next;
    const storeNames = [...new Set([...(next.stores || []), ...next.orders.map(o => o.store)])].sort();
    origins = place(storeNames, 'store');
    destinations = place(next.stations.map(s => s.id), 'station');
    if (selection && ![...origins, ...destinations].some(hasFocus)) selection = null;
    traffic = new Map();
    const queued = new Map();
    function route(store,station) {
      if (!traffic.has(store)) traffic.set(store, new Map());
      const routes = traffic.get(store);
      if (!routes.has(station)) routes.set(station, {waiting:0, active:0, devices:[]});
      return routes.get(station);
    }
    for (const {store,station,waiting} of next.routes) {
      route(store,station).waiting=waiting;
      queued.set(store,(queued.get(store)||0)+waiting);
    }
    for (const order of next.orders.filter(executing)) {
      const counts=route(order.store,order.station);
      counts.active++;
      if (order.device&&!counts.devices.includes(order.device)) counts.devices.push(order.device);
    }
    stage.style.minHeight = Math.max(245, Math.max(origins.length, destinations.length) * 90 + 45) + 'px';
    const counts = origins.length + ' 个发货点 · ' + destinations.length + ' 个取餐站';
    document.getElementById('network-counts').textContent = layer === 'all' ? counts : counts + ' · 执行中 ' + next.orders.filter(executing).length + ' 单';
    nodes.replaceChildren(
      ...origins.map(p => marker(p, (queued.get(p.name) || 0) + ' 单待派')),
      ...destinations.map((p, i) => marker(p, next.stations[i].load + ' / ' + next.stations[i].capacity + ' 位占用'))
    );
    const activeLinks = [];
    for (const [store, routes] of traffic) {
      for (const [station, flow] of routes) {
        if (!flow.active) continue;
        const item = button('', () => openOrders({field:'station', value:station, fromStore:store}, 'active'));
        item.append(el('strong', flow.devices.join('、') || (flow.active + ' 单')),
          el('span', store + ' → ' + station));
        activeLinks.push(item);
      }
    }
    bound.hidden = !activeLinks.length;
    bound.replaceChildren(el('small', '执行连接'), ...activeLinks);
    updateSelection();
  }

  layers.addEventListener('click', event => {
    const target = event.target.closest('button[data-layer]');
    if (!target || !model) return;
    layer = target.dataset.layer;
    for (const control of layers.querySelectorAll('button')) {
      control.setAttribute('aria-pressed', String(control.dataset.layer === layer));
    }
    render(model);
  });
  const observer = new ResizeObserver(draw);
  observer.observe(stage);
  return {render,dispose:()=>observer.disconnect()};
}
