// Read the native updater state. Only explicit button clicks may build or restart.
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const slot = byId('updateSlot'), check = byId('updateCheck');
  const arrow = slot.content.querySelector('button');
  const dialog = byId('updateDialog'), title = byId('updateTitle');
  const version = byId('updateVersion'), notes = byId('updateNotes');
  const message = byId('updateMessage'), action = byId('updateAction');
  const dismiss = byId('updateDismiss');
  const api = () => window.pywebview?.api;
  let snapshot = {state: 'idle'};
  let generation = 0;
  let restartError = '';
  let timer, reading = false, command = false;

  function text(element, value) {
    if (element.textContent !== value) element.textContent = value;
  }

  function render(result) {
    if (result.state !== 'ready' || result.version !== snapshot.version) restartError = '';
    snapshot = result;
    const {state, current, version: next, error} = result;
    const pending = Boolean(next) && ['available', 'manual', 'building', 'ready', 'error'].includes(state);
    const ready = state === 'ready';
    const busy = state === 'building' || state === 'checking';
    const heading = {
      checking: 'Checking for updates…', current: 'Up to date',
      available: 'Update available', manual: 'Update available', building: 'Building update…',
      ready: 'Update ready', error: pending ? 'Update failed' : 'Couldn’t check for updates'
    }[state] || 'Updates';

    if (pending && !arrow.isConnected) slot.after(arrow);
    if (!pending && arrow.isConnected) arrow.remove();
    arrow.hidden = !pending;
    arrow.setAttribute('aria-label', heading);
    check.hidden = state === 'idle';
    text(check, pending ? 'View update' : 'Check for updates');
    text(title, heading);
    text(version, [current, pending && next].filter(Boolean).join(' → '));
    version.hidden = !version.textContent;
    text(notes, pending ? result.notes || '' : '');
    notes.hidden = !notes.textContent;
    const hint = {
      manual: 'Download the signed Windows package from Limdex to update.',
      available: 'Requires Git and Python 3.12.',
      building: 'You can keep working.',
      ready: 'Save your work before restarting.'
    }[state];
    text(message, restartError || error || hint || '');
    message.classList.toggle('update-error', Boolean(restartError || error));
    const canBuild = pending && ['available', 'error'].includes(state);
    const canRetry = state === 'error' && !pending;
    if (action === document.activeElement && (busy || command)) dismiss.focus();
    action.hidden = !(ready || canBuild || canRetry);
    action.disabled = command || busy;
    text(action, ready ? 'Restart and update' : canBuild ? 'Build update' : 'Try again');
    text(dismiss, pending && !busy ? 'Later' : 'Close');
  }

  function schedule() {
    clearTimeout(timer);
    if (snapshot.state === 'idle' || document.hidden) return;
    const busy = ['checking', 'building'].includes(snapshot.state);
    timer = setTimeout(refresh, busy ? 1500 : 30000);
  }

  async function refresh() {
    const bridge = api();
    if (!bridge?.get_update || reading || command || document.hidden) return;
    const requested = generation;
    reading = true;
    try {
      const result = await bridge.get_update();
      if (requested === generation && result) render(result);
    } catch {
      // A missing bridge during startup or shutdown should not interrupt work.
    } finally {
      reading = false;
      schedule();
    }
  }

  async function run(method) {
    if (command) return;
    generation++; // A poll begun before this click may finish after the command.
    command = true;
    clearTimeout(timer);
    const before = snapshot;
    const restart = method === 'restart_update';
    restartError = '';
    render({...before, error: '', state: restart ? 'ready' :
      method === 'start_update' ? 'building' : 'checking'});
    let result;
    try {
      if (restart) {
        restartError = await window.Workspace.saveForUpdate();
        if (restartError) {
          result = before;
          return;
        }
      }
      result = await api()[method]();
    } catch {
      // Keep bridge exceptions, paths and tracebacks out of the UI.
    } finally {
      command = false;
      render(result || {...before, state: restart ? 'ready' : 'error',
        error: 'The app couldn’t finish that step. Try again.'});
      schedule();
    }
  }

  function open() {
    dialog.showModal();
    notes.scrollTop = 0;
  }
  new ResizeObserver(() => {
    notes.tabIndex = notes.scrollHeight > notes.clientHeight ? 0 : -1;
  }).observe(notes);
  arrow.addEventListener('click', open);
  check.addEventListener('click', () => {
    open();
    if (arrow.hidden && snapshot.state !== 'checking') run('check_update');
  });
  action.addEventListener('click', () => {
    if (action.hidden) return;
    if (snapshot.state === 'ready') run('restart_update');
    else if (!arrow.hidden) run('start_update');
    else run('check_update');
  });
  dismiss.addEventListener('click', () => dialog.close());
  dialog.addEventListener('keydown', event => {
    // Escape and Tab here must not dismiss or focus the Settings panel underneath.
    event.stopPropagation();
    if (event.key !== 'Tab') return;
    const stops = [notes, dismiss, action].filter(el => !el.hidden && !el.disabled && el.tabIndex >= 0);
    const first = stops[0], last = stops.at(-1);
    if ((event.shiftKey && event.target === first) || (!event.shiftKey && event.target === last)) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  });
  window.addEventListener('pywebviewready', refresh);
  window.addEventListener('focus', refresh);
  document.addEventListener('visibilitychange', refresh);
  refresh();
})();
