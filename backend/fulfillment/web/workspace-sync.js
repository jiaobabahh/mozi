// One snapshot stream per signed-in desk. Search, navigation and manual reload
// supersede the previous read, never a business command already sent to the server.
export function createWorkspaceSync({load, render, stale, expire, clock = globalThis}) {
  let pending = null, timer, stopped = false, connected = false, saving = false;

  function supersede() {
    clock.clearTimeout(timer);
    pending?.abort();
    pending = null;
  }

  function stop() {
    stopped = true;
    connected = false;
    supersede();
  }

  async function refresh() {
    if (stopped) return;
    supersede();
    const read = pending = new AbortController();
    try {
      const snapshot = await load(read.signal);
      // The response may already have been decoded when the request was cancelled.
      if (read !== pending) return;
      connected = true;
      render(snapshot);
    } catch (error) {
      if (read !== pending) return;
      connected = false;
      if (error.status === 401 || error.status === 403) {
        stop();
        expire(error.status);
      } else {
        stale(error);
      }
    } finally {
      if (read === pending) {
        pending = null;
        timer = clock.setTimeout(refresh, 4000);
      }
    }
  }

  function scheduleSearch() {
    if (stopped) return;
    // Invalidate immediately, before the user has finished entering the query.
    supersede();
    timer = clock.setTimeout(refresh, 220);
  }

  async function commit(command, {success, failure}) {
    if (!connected || saving) return;
    saving = true;
    try {
      let result;
      try {
        result = await command();
      } catch (error) {
        if (stopped) return;
        // A rejected action (403) need not revoke access to the whole desk.
        if (error.status === 401) {
          stop();
          expire(401);
        } else failure(error);
        return;
      }
      if (!stopped) success(result);
    } finally {
      saving = false;
      // Even if the dialog was dismissed, a timed-out write may have succeeded.
      // Only an accepted read started after settlement can authorize another write.
      connected = false;
      if (!stopped) await refresh();
    }
  }

  return {
    refresh, scheduleSearch, stop, commit,
    get connected() { return connected; },
    get saving() { return saving; }
  };
}
