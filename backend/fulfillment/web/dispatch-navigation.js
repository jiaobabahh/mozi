// The workbench keeps each list's controls mounted between screens. A drill-down
// may revisit the same list with a new scope, so save values before changing them.
const fields = {
  tasks: ['order-filter', 'order-query'],
  incidents: ['issue-filter', 'issue-level', 'issue-query'],
  resources: ['fleet-filter']
};

export function createDispatchNavigation({screen, control, history}) {
  const lists = {
    tasks: {page: 1, scope: null},
    incidents: {page: 1},
    resources: {scope: null}
  };
  const trail = [];

  function readFilters() {
    const values = {};
    for (const id of fields[screen] || []) values[id] = control(id).value;
    return {screen, ...lists[screen], values};
  }

  function apply({values, page = 1, scope = null}) {
    if (!lists[screen]) return;
    lists[screen] = {scope, page};
    for (const id of fields[screen]) {
      if (values?.[id] != null) control(id).value = values[id];
    }
    if (screen === 'incidents') {
      const level = control('issue-level');
      level.disabled = control('issue-filter').value === 'closed';
      if (level.disabled) level.value = '';
    }
  }
  if (history.state?.screen === screen) apply(history.state);

  function open(next, {position, selection} = {}) {
    if (!position) trail.length = 0;
    // Switching back and forth between two companion orders is a single detail.
    else if (!(screen === 'tasks' && next === screen && lists.tasks.scope?.field === 'id')) {
      trail.push({filters: readFilters(), position});
    }
    screen = next;
    if (selection) {
      const {filter, scope, term = ''} = selection;
      if (screen === 'tasks') apply({scope, values: {'order-filter':filter, 'order-query':''}});
      if (screen === 'resources') apply({scope, values: {'fleet-filter':filter}});
      if (screen === 'incidents') {
        apply({values: {'issue-filter':filter, 'issue-level':'', 'issue-query':term}});
      }
    }
    history.replaceState(null, '', '#' + screen);
  }

  function back() {
    if (!trail.length) return;
    const {filters, position} = trail.pop();
    screen = filters.screen;
    apply(filters);
    history.replaceState(null, '', '#' + screen);
    return position;
  }

  function query() {
    const params = new URLSearchParams({screen, compact:true});
    if (screen === 'tasks') {
      const {page, scope} = lists.tasks;
      params.set('phase', control('order-filter').value);
      params.set('page', page);
      params.set('q', control('order-query').value.trim());
      if (scope) params.set(scope.field === 'id' ? 'oid' : scope.field, scope.value);
      if (scope?.fromStore) params.set('store', scope.fromStore);
    } else if (screen === 'incidents') {
      params.set('status', control('issue-filter').value);
      params.set('level', control('issue-level').value);
      params.set('page', lists.incidents.page);
      params.set('q', control('issue-query').value.trim());
    }
    return params;
  }

  function remember(model) {
    if (!lists[screen]) return;
    if (screen === 'tasks') lists.tasks.page = model.page;
    if (screen === 'incidents') lists.incidents.page = model.incident_page;
    // Never put a free-text search, an order scope or a return trail in browser history.
    const {values, scope, page} = readFilters();
    let partial = !!scope;
    for (const [id,value] of Object.entries(values)) {
      if (id.endsWith('-query') && value && !model.devices.some(d => d.id === value)) {
        delete values[id];
        partial = true;
      }
    }
    history.replaceState({screen, values, page:partial ? 1 : page}, '');
  }

  return {
    open, back, query, remember,
    get screen() { return screen; },
    get returnScreen() { return trail.at(-1)?.filters.screen; },
    get scope() { return lists[screen]?.scope; },
    clearScope() { lists[screen].scope = null; },
    setPage(page) { lists[screen].page = page; }
  };
}
