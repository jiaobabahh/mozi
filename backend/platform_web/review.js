import {el} from '/assets/workspace-ui.js?v=3';
import {clock} from './timeline.js';

const methods={shortest:'最短航程',nearest:'就近分配',distance_eta:'里程与时效'};
const states={READY:'待启动',RUNNING:'运行中',PAUSED:'已暂停',STOPPED:'已结束'};

// This strip is scoped to the order opened from the simulation. Dropping the
// order filter immediately removes it, even if a previous read is still pending.
export function createReview(table,orderId,runId,api) {
  const strip=el('section',null,'platform-review');
  strip.setAttribute('aria-label','联动推演摘要');
  const open=el('a','查看推演 →');
  open.href='/sky#run='+runId;
  const body=el('div','正在核对仿真记录…');
  strip.append(body,open);
  strip.hidden=true;
  table.before(strip);
  let busy=false, lastVersion=null, stopped=false, latest=null;
  return async (screen,scope,model)=>{
    latest=screen==='tasks' && scope?.field==='id' && scope.value===orderId
      ? model?.orders?.find(o=>o.id===orderId) : null;
    strip.hidden=!latest;
    if (!latest||busy||(stopped&&latest.version===lastVersion)) return;
    busy=true;
    try {
      const {linked}=await api('platform/runs/'+runId);
      const source=linked?.sources.find(o=>o.id===orderId);
      if (!source) { strip.hidden=true; return; }
      const result=await api('delivery/runs/'+runId);
      if (!latest) return;
      const job=result.orders.find(o=>o.id===source.task);
      const status=result.end_reason==='COMPLETED'?'自然完成':result.end_reason==='MANUAL'?'手动结束':states[result.state];
      const summary=[methods[linked.method],job?.drone_id,job?.state||'未派出'];
      if (job?.estimated_delivery_at!=null && result.state!=='STOPPED') {
        summary.push('预计送达 '+clock(job.estimated_delivery_at));
      }
      const changed=source.changed||source.version!==latest.version;
      const note=changed?'原单已变更，仅供复盘':'仿真结果不改变业务状态';
      body.replaceChildren(el('strong','SkyMind · '+status),el('span',summary.filter(Boolean).join(' · ')),
        el('small',note,changed?'changed':''));
      stopped=result.state==='STOPPED';
      lastVersion=source.version;
    } catch {
      body.textContent='暂时无法读取推演摘要，业务订单可正常操作。';
    } finally { busy=false; }
  };
}
