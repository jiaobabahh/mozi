import {el,button,pager} from './workspace-ui.js?v=2';
import {canReview,outcome} from './advisor-state.js';

const $=id=>document.getElementById(id);
const verbs={assign:'分配',reassign:'改派',follow:'受理跟进'};
const time=stamp=>new Date(stamp*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false,
  month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
const duration=seconds=>seconds<60?seconds+' 秒':Math.floor(seconds/60)+' 分 '+seconds%60+' 秒';
function grade(level){
  return el('span',level,'tag '+({'紧急':'danger','重要':'warn','一般':'moving'}[level]||''));
}
function evidence(items){
  const list=el('dl',null,'case-evidence');
  for(const [label,text] of items){
    const row=el('div');
    row.append(el('dt',label),el('dd',text));
    list.append(row);
  }
  return list;
}

function reviewPanel(item,decision,api,connected){
  const accept=decision==='approve',effect=accept?item.advice:'保留当前订单、设备和异常状态，仅记录驳回原因。';
  const title=accept?'复核'+verbs[item.action]:'驳回建议';
  const header=el('div',null,'case-dialog');
  header.append(el('strong',item.order_id||item.device),el('p',item.cause),el('p',effect,'detail-line'));
  if(accept){
    const note=item.target?'仅变更本单配送绑定，同步配送任务与顾客预计到站时间。':
      '受理关联的 '+item.count+' 条异常。'+item.interval+' 分钟后仍未解除将提醒复查，不会改派、发消息或直接关闭异常。';
    header.append(el('p',note,'muted'));
  }
  const label=el('label',accept?'核实情况（仅内部可见）':'驳回原因（仅内部可见）'),reason=el('textarea');
  reason.maxLength=240;
  reason.rows=3;
  reason.required=true;
  reason.id=label.htmlFor='advisor-reason';
  reason.placeholder=accept?'写下已核实的情况和接下来的安排':'写下暂不采纳建议的原因';
  const check=el('input'),ack=el('label',null,'case-check');
  check.type='checkbox';check.required=true;
  ack.append(check,el('span',!accept?'确认驳回本次建议':item.action==='reassign'?'已确认原配送方尚未接货，同意改派':
    item.action==='assign'?'已核实设备和站位，同意分配':'已核实情况，由我继续跟进'));
  const warn=el('p',null,'case-warn');
  let valid=true;
  function update(){
    $('confirm').disabled=!valid||!connected()||!reason.value.trim()||!check.checked;
  }
  check.onchange=reason.oninput=update;
  return {title,fields:[header,label,reason,ack,warn],refresh(model){
    valid=valid&&canReview(model,item,connected());
    warn.textContent=valid?'':'建议已变化或暂停同步，请返回重新核对。';
    reason.disabled=check.disabled=!valid;
    $('confirm').textContent=accept?'批准'+verbs[item.action]:'确认驳回';
    update();
  },async submit(){
    if(!valid||!connected()||!check.checked||!reason.value.trim())throw Error('请重新核对当前方案。');
    const result=await api('dispatch/review',{issue:item.id,token:item.token,decision,reason:reason.value.trim()});
    return (accept?'已'+verbs[item.action]+(item.target?'至 '+item.target:''):'已驳回建议')+'，可查看处置复盘 #'+result.id;
  }};
}

function comparison(item){
  const list=el('div',null,'advice-choices');
  list.append(el('h3','设备比较'),el('small','最多展示 3 架，优先列出建议设备。分数越高越适合当前任务。'));
  for(const d of item.choices){
    const row=el('div');
    const score=d.score==null?'未评分':d.score+' 分';
    row.append(el('strong',d.id),el('span',d.id===item.target?'建议使用':d.id===item.device?'原设备':score),
      el('b',d.id===item.target?score:(d.battery==null?'电量未知':(d.fresh?'电量 ':'上次电量 ')+d.battery+'%')),el('p',d.reason));
    if(d.id===item.target)row.classList.add('preferred');
    list.append(row);
  }
  return list;
}

function projected(item){
  const box=el('div',null,'advice-preview');
  const preview=item.preview;
  box.append(el('h3','模拟批准后'),evidence([
    ['关联未结异常',item.count+' → '+preview.remaining+' 条'],
    ['配送设备',(item.device||'未分配')+' → '+(preview.device||'未分配')]
  ]));
  box.append(el('p',preview.remaining?'系统登记跟进。现场情况仍需核实，原异常继续跟踪。':
    '原订单异常已解除。原设备离线仍单独跟踪，送达结果待确认。'));
  box.append(el('small','本次预演使用独立数据，不会产生业务审批记录。'));
  return box;
}

function recommendation(item,model,controls){
  const box=el('section',null,'advice-action');
  const head=el('div',null,'advice-heading');
  head.append(el('strong',item.target?'建议'+verbs[item.action]:'建议人工跟进'),
    el('span',item.target?'接货前':'保留当前状态'));
  box.append(head);
  if(item.target){
    const flow=el('div',null,'device-flow');
    flow.append(el('b',item.device||'待分配'),el('i',null,'flow-line'),el('b',item.target));
    box.append(flow,el('p','预计 '+duration(item.seconds)+' 到站，预计到站余电 '+item.arrival+'%。'));
  }else box.append(el('p',item.advice,'follow-advice'));
  box.append(el('p',item.rationale,'case-rationale'));
  const actions=el('div',null,'case-actions');
  if(item.preview){
    const trial=button('预演处置',()=>{
      const panel=projected(item);
      controls.openPanel({title:'演练结果',fields:[el('strong',item.cause),panel],refresh(){}});
    });
    actions.append(trial);
  }else if(model.role==='observer'){
    actions.append(el('span','运维观察员仅可查看。'));
  }else if(item.token){
    const launch=decision=>controls.openPanel(reviewPanel(item,decision,controls.api,controls.connected));
    actions.append(button(item.overdue?'再次核实':item.last?.decision==='decline'?'重新复核':item.action==='follow'?'受理跟进':'复核'+verbs[item.action],()=>launch('approve')),
      button('驳回建议',()=>launch('decline')));
    for(const b of actions.children)b.dataset.review='true';
  }else actions.append(el('span','已受理，等待触发条件解除。'));
  box.append(actions);
  return box;
}

function detail(item,model,controls){
  const head=el('header',null,'case-title');
  const meta=el('div');
  meta.append(grade(item.severity),el('span',item.order_id||item.device));
  if(item.store)meta.append(el('span',item.store+' → '+item.station));
  if(!item.preview){
    const link=item.order_id?button('查看订单',()=>controls.openOrders('all',{field:'id',value:item.order_id})):
      button('查看设备',()=>controls.openFleet('all',item.device));
    link.className='text-button';
    meta.append(link);
  }
  head.append(meta,el('h2',item.cause));
  const facts=el('div',null,'case-facts');
  for(const issue of item.issues){
    const label=(issue.status==='等待分配'?'资源已恢复':issue.label)+' · '+issue.status;
    const chip=item.preview?el('span',label):button(label,()=>controls.issueHistory(issue));
    chip.title=time(issue.opened)+' 发现，负责人 '+issue.owner;
    facts.append(chip);
  }
  head.append(facts);
  const body=el('div',null,'advice-content');
  const observations=[...item.evidence];
  if(item.since)observations.push(['进入当前阶段',time(item.since)]);
  if(item.heartbeat)observations.push(['最近心跳',time(item.heartbeat)]);
  if(item.due)observations.push(['首次预计到站',time(item.due)]);
  if(item.estimate)observations.push(['当前预计到站',time(item.estimate)]);
  body.append(evidence(observations),recommendation(item,model,controls));
  if(item.last){
    const last=item.last;
    const note=el('div',null,'prior-review');
    note.append(el('strong',(last.decision==='approve'?'上次批准':'上次驳回')+' · '+last.actor+' · '+time(last.at)),
      el('p',last.reason));
    if(item.check_at)note.append(el('p',item.overdue?'已到复查时间，请再次核实。':'若仍未解除，将于 '+time(item.check_at)+' 提醒复查。'));
    body.append(note);
  }
  if(item.choices.length)body.append(comparison(item));
  return [head,body];
}

function audit(report,changePage){
  const stats=el('div',null,'review-stats');
  for(const [label,value,description] of [
    ['审批总数',report.total,'已驳回 '+(report.total-report.approved)+' 项'],
    ['批准执行',report.approved,'派单或改派 '+report.assigned+' 项'],
    ['原异常已解除',report.resolved,'仅统计获批方案'],
    ['原方案到站',report.arrived,'其中预估内 '+report.on_time+' 单']
  ]){
    const summary=el('div');
    summary.append(el('span',label),el('strong',value),el('small',description));
    stats.append(summary);
  }
  const list=el('section',null,'panel review-feed');
  const header=el('header',null,'panel-head'),pages=el('div',null,'pager');
  pager(pages,report.total,report.page,report.page_size,changePage);
  header.append(el('h2','近 7 天审批记录'),pages);
  list.append(header);
  for(const row of report.rows){
    const card=el('details');
    const summary=el('summary');
    const status=el('span',outcome(row),'tag '+(row.decision==='decline'?'warn':row.actual!=null?'good':'moving'));
    const subject=el('div');
    subject.append(el('strong',row.cause),el('small','#'+row.id+' · '+(row.order_id||row.source)+' · '+row.actor+' · '+time(row.at)));
    summary.append(status,subject,el('b',(row.decision==='decline'?'建议':'')+verbs[row.action]+(row.target?'至 '+row.target:'')));
    const content=el('div',null,'review-content');
    content.append(el('p',row.labels.join('、')),evidence(row.evidence),el('p','原建议　'+row.advice),
      el('p',(row.decision==='approve'?'核实情况　':'驳回原因　')+row.reason));
    if(row.decision==='approve'){
      const closed=row.resolved_at!=null?'全部解除于 '+time(row.resolved_at):'仍在跟踪';
      content.append(el('p',row.signals+' 条原异常，'+closed+'。'));
      if(row.target){
        const measured=row.diverted?'后续已改派，不计入原方案到站量。':
          row.actual!=null?'实际 '+duration(row.actual)+'，'+(row.actual<=row.seconds+60?'在预估范围内。':'超过预估范围。'):'尚无到站记录。';
        content.append(el('p','审批时预计耗时 '+duration(row.seconds)+'，'+measured));
      }
    }
    card.append(summary,content);
    list.append(card);
  }
  if(!report.rows.length)list.append(el('p','近 7 天没有审批记录。实时研判通过或驳回后，处理依据与后续结果会显示在这里。','review-empty'));
  $('advisor-report').replaceChildren(stats,list,el('p','按最近 7 天审批时间统计。原异常全部关闭才计为解除。后续改派不计入原方案到站量，预估内允许晚 60 秒。','muted'));
}

export function createAdvisor(controls){
  let tab='live',focus=0,page=1,connected=false,scrollToCase=false;
  const tools={...controls,connected:()=>connected};
  function reset(id=0){
    tab='live';focus=id;page=1;scrollToCase=!!id;
  }
  function switchTab(next){
    reset();
    tab=next;
    controls.refresh();
  }
  const buttons=document.querySelectorAll('[data-advisor]');
  for(const node of buttons)node.onclick=()=>switchTab(node.dataset.advisor);
  $('advisor-issues').onclick=controls.returnToIssues;
  $('advisor-support').onclick=()=>controls.openIssues('','support');
  function changePage(next){
    page=next;
    focus=0;
    controls.refresh();
  }
  function render(model){
    const data=model.advisor;
    const sample=data.scenario==='peak';
    connected=true;
    for(const node of buttons)node.setAttribute('aria-pressed',String(node.dataset.advisor===tab));
    $('advisor-report').hidden=!data.report;
    $('advisor-body').hidden=!!data.report;
    $('advisor-support').hidden=!data.support;
    $('advisor-support').textContent='待答复售后 '+(data.support||0);
    const source=$('advisor-source');
    const mode={recommend:'智能推荐',manual:'手动派单',auto:'全自动派单'}[model.policy.mode];
    source.textContent=data.report?'':sample?'演练使用独立订单和模拟设备，不会触发业务派单。':
      data.overdue?data.overdue+' 组异常已到复查时间，请核实进展。':'当前为'+mode+'模式。相同订单或设备的异常会合并展示。';
    source.classList.toggle('example',sample||data.overdue>0);
    if(data.report){
      page=data.report.page;
      audit(data.report,changePage);
      return;
    }
    page=data.page;
    // Keep the requested id across polling, even after its case closes.
    if (!data.focus_missing) focus=data.selected?.id||0;
    $('case-totals').textContent=data.signals+' 条异常 · '+data.total+' 组';
    const rows=$('case-items');
    rows.replaceChildren(...data.cases.map(row=>{
      const entry=button('',()=>{
        focus=row.id;
        scrollToCase=true;
        controls.refresh();
      });
      entry.setAttribute('aria-pressed',String(row.id===focus));
      const top=el('div');
      top.append(grade(row.severity),el('strong',row.title));
      entry.append(top,el('span',row.order_id||row.device),
        el('small',row.overdue?'待复查 · '+time(row.check_at):time(row.opened)+' 发现 · '+row.count+' 条'));
      entry.classList.toggle('due',row.overdue);
      return entry;
    }));
    pager($('case-pages'),data.total,page,data.page_size,changePage);
    const active=rows.querySelector('[aria-pressed=true]');
    if(active&&rows.scrollWidth>rows.clientWidth)rows.scrollLeft=active.offsetLeft-rows.offsetLeft;
    const file=$('case-file');
    if(data.selected)file.replaceChildren(...detail(data.selected,model,tools));
    else if(data.focus_missing){
      const empty=el('div',null,'advice-empty');
      empty.setAttribute('role','status');
      empty.append(el('h2','这条异常已解除或发生变化'),
        el('p',data.total?'请从处置队列重新选择要核实的异常。':'当前没有其他待研判的异常。'),
        button('查看异常明细',controls.returnToIssues,true));
      file.replaceChildren(empty);
    }else{
      rows.append(el('p','当前没有待研判的异常。','review-empty'));
      const empty=el('div',null,'advice-empty');
      empty.append(el('h2','暂无运行异常'),el('p','可用异常演练预览改派和跟进流程。'),button('进入异常演练',()=>switchTab('peak'),true));
      file.replaceChildren(empty);
    }
    if(scrollToCase&&window.matchMedia('(max-width:760px)').matches)file.scrollIntoView({block:'start'});
    scrollToCase=false;
  }
  function stale(){
    connected=false;
    for(const node of document.querySelectorAll('[data-review]'))node.disabled=true;
    if($('advisor-reason'))$('confirm').disabled=true;
  }
  function query(params){
    params.set('page',page);
    if(tab==='archive')params.set('archive','true');
    if(tab==='peak')params.set('scenario','peak');
    if(focus)params.set('focus',focus);
  }
  return {render,stale,query,reset};
}
