/* Submit a server-side filter form while the user types in its search box, so results
   update without pressing Apply. The field keeps focus and caret after the reload. */
(() => {
  const searchSelector = 'input[type="search"], input[name="q"], input[name$="_search"], ' +
    'input[placeholder*="search" i], input[aria-label*="search" i]';
  const KEY = 'qb-live-search-focus';
  const DELAY = 400;
  let store = null;
  try { store = window.sessionStorage; } catch (e) { store = null; }

  const isSearchInput = input => !input.disabled && !input.readOnly && !input.matches(
    '.flatpickr-input, [type="hidden"], [type="date"], [type="number"], [type="email"], [type="password"], [type="file"]'
  );

  const isLiveSearchInput = input => isSearchInput(input) && !input.hasAttribute('data-filter') &&
    input.form && input.form.method.toLowerCase() === 'get';
  const inputs = [...document.querySelectorAll(searchSelector)].filter(isLiveSearchInput);
  if (!inputs.length) return;

  const submitLater = (input, state) => {
    window.clearTimeout(state.timer);
    state.timer = window.setTimeout(() => {
      if (input.value === state.value) return;
      state.value = input.value;
      try { if (store) store.setItem(KEY, location.pathname + '\n' + input.name); } catch (e) { /* blocked */ }
      if (!input.form) return;
      if (typeof input.form.requestSubmit === 'function') input.form.requestSubmit();
      else input.form.submit();
    }, DELAY);
  };

  inputs.forEach(input => {
    const state = { value: input.value, timer: 0 };
    input.addEventListener('input', () => {
      if (input.isComposing) return;
      submitLater(input, state);
    });
    input.addEventListener('keydown', event => {
      if (event.key === 'Enter') window.clearTimeout(state.timer);
    });
  });

  if (!store) return;
  let saved = null;
  try { saved = store.getItem(KEY); } catch (e) { return; }
  if (!saved) return;
  try { store.removeItem(KEY); } catch (e) { /* ignore */ }
  const separator = saved.indexOf('\n');
  if (separator < 0 || saved.slice(0, separator) !== location.pathname) return;
  const input = inputs.find(candidate => candidate.name === saved.slice(separator + 1));
  if (!input) return;
  input.focus({ preventScroll: true });
  if (typeof input.setSelectionRange === 'function') {
    const end = input.value.length;
    input.setSelectionRange(end, end);
  }
})();
