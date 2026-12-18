(() => {
  'use strict';
  const tabs = Array.from(document.querySelectorAll('.case-tab'));
  const keys = new Set(tabs.map(tab => tab.dataset.case));
  const panels = new Map(tabs.map(tab => [tab.dataset.case, document.getElementById(tab.getAttribute('aria-controls'))]));
  const navigation = document.getElementById('case-navigation');
  const exportLink = document.getElementById('offline-replay-link');

  function selectCase(key, {focusPanel = false, updateHash = false} = {}) {
    if (!keys.has(key)) return;
    for (const tab of tabs) {
      const selected = tab.dataset.case === key;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      panels.get(tab.dataset.case).hidden = !selected;
    }
    document.body.dataset.activeCase = key;
    if (exportLink) exportLink.href = '/incident-replay?case=' + encodeURIComponent(key) + '&download=true';
    if (updateHash && location.hash !== '#' + key) location.hash = key;
    if (focusPanel) {
      navigation.scrollIntoView({block: 'start'});
      const heading = panels.get(key).querySelector('.case-title, .github-title');
      (heading || panels.get(key)).focus({preventScroll: true});
    }
  }

  for (const tab of tabs) {
    tab.addEventListener('click', () => selectCase(tab.dataset.case, {updateHash: true}));
    tab.addEventListener('keydown', event => {
      let next = tabs.indexOf(tab);
      if (event.key === 'ArrowRight') next = (next + 1) % tabs.length;
      else if (event.key === 'ArrowLeft') next = (next - 1 + tabs.length) % tabs.length;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = tabs.length - 1;
      else return;
      event.preventDefault();
      tabs[next].focus();
      selectCase(tabs[next].dataset.case, {updateHash: true});
    });
  }
  document.querySelectorAll('[data-case-target]').forEach(button => {
    button.addEventListener('click', () => selectCase(button.dataset.caseTarget, {focusPanel: true, updateHash: true}));
  });
  function applyHash() {
    const key = location.hash.slice(1);
    if (keys.has(key)) selectCase(key);
  }
  window.addEventListener('hashchange', applyHash);
  applyHash();
})();
