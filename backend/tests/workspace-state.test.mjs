import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

async function webModule(name) {
  const source = await readFile(new URL('../fulfillment/web/' + name, import.meta.url));
  return import('data:text/javascript;base64,' + source.toString('base64'));
}

const {createWorkspaceSync} = await webModule('workspace-sync.js');
const {createDispatchNavigation} = await webModule('dispatch-navigation.js');
const {requestJson} = await webModule('session.js');

function desk() {
  const reads = [], events = [], timers = new Map();
  const clock = {
    setTimeout(run, delay) {
      const id = Symbol();
      timers.set(id, {run, delay});
      return id;
    },
    clearTimeout(id) { timers.delete(id); }
  };
  const sync = createWorkspaceSync({
    clock,
    load(signal) {
      return new Promise((resolve, reject) => reads.push({signal, resolve, reject}));
    },
    render: model => events.push(model),
    stale: () => events.push('stale'),
    expire: status => events.push(status)
  });
  function tick(delay) {
    assert.equal(timers.size, 1);
    const [[id, timer]] = timers;
    assert.equal(timer.delay, delay);
    timers.delete(id);
    return timer.run();
  }
  return {sync, reads, events, timers, tick};
}

test('切换页面立即中止旧查询，迟到的鉴权失败不会清空新页面', async () => {
  const {sync, reads, events, timers} = desk();
  const first = sync.refresh();
  const current = sync.refresh();
  assert.equal(reads[0].signal.aborted, true);
  reads[1].resolve('新页面');
  await current;
  reads[0].reject({status:401});
  await first;
  assert.deepEqual(events, ['新页面']);
  assert.equal(timers.size, 1);
  assert.ok(sync.connected);
});

test('开始输入时丢弃轮询结果，连续搜索只读取最终条件，下一次轮询从请求结束起算', async () => {
  const {sync, reads, events, timers, tick} = desk();
  const first = sync.refresh();
  sync.scheduleSearch();
  sync.scheduleSearch();
  reads[0].resolve('旧筛选');
  await first;
  assert.deepEqual(events, []);
  const search = tick(220);
  assert.equal(timers.size, 0);
  reads[1].resolve('最终筛选');
  await search;
  const poll = tick(4000);
  reads[2].resolve('最新状态');
  await poll;
  assert.deepEqual(events, ['最终筛选', '最新状态']);
});

test('网络故障后暂停操作，成功恢复后继续轮询，退出后禁止迟到响应重启', async () => {
  const {sync, reads, events, timers, tick} = desk();
  const initial = sync.refresh();
  reads[0].resolve('初次');
  await initial;
  const offline = tick(4000);
  reads[1].reject(new Error('offline'));
  await offline;
  assert.equal(sync.connected, false);
  const retry = tick(4000);
  reads[2].resolve('恢复');
  await retry;
  assert.ok(sync.connected);
  const pending = tick(4000);
  sync.stop();
  assert.equal(reads[3].signal.aborted, true);
  reads[3].resolve('已退出');
  await pending;
  await sync.refresh();
  sync.scheduleSearch();
  assert.equal(sync.connected, false);
  assert.equal(reads.length, 4);
  assert.equal(timers.size, 0);
  assert.deepEqual(events, ['初次','stale','恢复']);
});

test('当前会话过期或无权访问时结束轮询，并保留各自的 HTTP 状态', async () => {
  for (const status of [401,403]) {
    const {sync, reads, events, timers} = desk();
    const first = sync.refresh();
    reads[0].reject({status});
    await first;
    assert.deepEqual(events, [status]);
    assert.equal(timers.size, 0);
    assert.equal(sync.connected, false);
  }
});

test('只提交一次，写入完成后必须收到新快照，提交前发出的迟到轮询不能解锁', async () => {
  const {sync, reads, events, tick} = desk();
  let finish, sent = 0;
  const send = () => sync.commit(() => new Promise(resolve => {
    sent++;
    finish = resolve;
  }), {success: result => events.push(result), failure: assert.fail});
  await send();
  assert.equal(sent, 0);
  const initial = sync.refresh();
  reads[0].resolve('待接单');
  await initial;
  const outdated = tick(4000);
  const action = send();
  assert.ok(sync.saving);
  await send();
  assert.equal(sent, 1);
  finish('接单成功');
  await Promise.resolve();
  assert.equal(reads[1].signal.aborted, true);
  reads[1].resolve('过期快照');
  await outdated;
  assert.equal(sync.connected, false);
  const current = sync.refresh();
  reads[2].resolve('被新查询取代');
  await action;
  await send();
  assert.equal(sent, 1);
  reads[3].resolve('备餐中');
  await current;
  assert.ok(sync.connected);
  assert.equal(sync.saving, false);
  assert.deepEqual(events, ['待接单', '接单成功', '备餐中']);
});

test('提交超时或操作权限变化后只重读、不重发，刷新失败时等待恢复', async () => {
  for (const status of [undefined, 403, 409]) {
    const {sync, reads, events, tick} = desk();
    const initial = sync.refresh();
    reads[0].resolve('任务');
    await initial;
    const error = Object.assign(new Error('待核对'), {status});
    let sent = 0;
    const send = () => sync.commit(() => { sent++; throw error; }, {
      success: assert.fail, failure: reason => events.push(reason.message)
    });
    const action = send();
    reads[1].reject(new Error('断网'));
    await action;
    await send();
    assert.equal(sent, 1);
    const retry = tick(4000);
    reads[2].resolve('最新任务');
    await retry;
    assert.deepEqual(events, ['任务', '待核对', 'stale', '最新任务']);
    assert.ok(sync.connected);
  }
});

test('提交时会话过期立即停止，退出后迟到的写入结果不会刷新工作台', async () => {
  for (const logout of [false, true]) {
    const {sync, reads, events, timers} = desk();
    const initial = sync.refresh();
    reads[0].resolve('任务');
    await initial;
    let finish;
    const action = sync.commit(() => new Promise((resolve, reject) => {
      finish = logout ? resolve : () => reject({status:401});
    }), {success: assert.fail, failure: assert.fail});
    if (logout) sync.stop();
    finish();
    await action;
    assert.equal(sync.connected, false);
    assert.deepEqual(events, logout ? ['任务'] : ['任务', 401]);
    assert.equal(timers.size, 0);
    assert.equal(reads.length, 1);
  }
});

test('快照取消向下传递到 fetch，未发出的请求直接终止，不混淆为网络超时', async t => {
  const controller = new AbortController();
  const fetch = t.mock.method(globalThis, 'fetch', (_, {signal}) => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(signal.reason));
  }));
  const load = () => requestJson('/api/workspace/partner', {signal:controller.signal});
  const read = load();
  controller.abort();
  await assert.rejects(read, error => error.name === 'AbortError');
  await assert.rejects(load(), error => error.name === 'AbortError');
  assert.equal(fetch.mock.callCount(), 1);
});

function navigation(screen, state = null) {
  const controls = {
    'order-filter': {value:'all'}, 'order-query': {value:''},
    'issue-filter': {value:'open'}, 'issue-level': {value:''}, 'issue-query': {value:''},
    'fleet-filter': {value:'all'}
  };
  const history = {state, replaceState(next) { this.state = next; }};
  const nav = createDispatchNavigation({screen, control:id => controls[id], history});
  return {nav, controls, history};
}

test('连续跳转合送单后一步回到原筛选、页码、门店到站点范围和焦点', () => {
  const {nav, controls} = navigation('overview');
  const scope = {field:'station', value:'南门站', fromStore:'食堂'};
  nav.open('tasks', {selection:{filter:'active', scope}});
  controls['order-query'].value = '  包子  ';
  nav.setPage(3);
  const position = {scroll:200, focus:{key:'order-A'}};
  for (const id of ['B','A','B']) {
    nav.open('tasks', {position, selection:{filter:'all', scope:{field:'id', value:id}}});
    assert.equal(nav.query().get('oid'), id);
    assert.equal(nav.query().get('q'), '');
    assert.equal(nav.query().get('page'), '1');
  }
  assert.deepEqual(nav.back(), position);
  assert.deepEqual(Object.fromEntries(nav.query()), {
    screen:'tasks', compact:'true', phase:'active', page:'3', q:'包子', station:'南门站', store:'食堂'
  });
  assert.equal(nav.returnScreen, undefined);
});

test('跨页多次进入同一列表，逐层返回恢复原定位，直接导航清空往返记录', () => {
  const {nav} = navigation('overview');
  nav.open('resources', {selection:{filter:'busy', scope:'D-01'}});
  nav.open('overview', {position:{scroll:390}});
  nav.open('resources', {position:{scroll:20}, selection:{filter:'all', scope:'D-02'}});
  assert.equal(nav.scope, 'D-02');
  assert.equal(nav.back().scroll, 20);
  assert.equal(nav.back().scroll, 390);
  assert.equal(nav.scope, 'D-01');
  nav.open('advisor', {position:{scroll:0}});
  nav.open('tasks');
  assert.equal(nav.returnScreen, undefined);
});

test('异常列表保留服务端修正后的页码与已知设备，其他自由文本和订单定位不写入历史', () => {
  const {nav, controls, history} = navigation('incidents');
  const model = {devices:[{id:'D-01'}], incident_page:3};
  controls['issue-query'].value = 'D-01';
  controls['issue-level'].value = '紧急';
  nav.setPage(7);
  nav.remember(model);
  const restored = navigation('incidents', history.state).nav.query();
  assert.equal(restored.get('page'), '3');
  assert.equal(restored.get('level'), '紧急');
  assert.equal(restored.get('q'), 'D-01');
  controls['issue-query'].value = '临时输入';
  nav.remember(model);
  assert.equal(history.state.page, 1);
  assert.ok(!JSON.stringify(history.state).includes('临时输入'));
  nav.open('tasks', {position:{scroll:0}, selection:{filter:'all', scope:{field:'id', value:'私有订单'}}});
  nav.remember({page:1, devices:[]});
  assert.ok(!JSON.stringify(history.state).includes('私有订单'));
  nav.back();
  assert.equal(nav.query().get('q'), '临时输入');
});
