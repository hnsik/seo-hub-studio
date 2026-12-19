'use strict';

(() => {
  const {trial, metric} = document.currentScript.dataset;
  const send = value => fetch('/_studio/event', {
    method: 'POST', headers: {'X-Studio-Trial': trial}, keepalive: true,
    credentials: 'same-origin', body: value ? '1' : '0'
  }).catch(() => {});
  if (metric === 'fast') {
    window.addEventListener('load', () => setTimeout(() => {
      const entry = performance.getEntriesByType('navigation')[0];
      if (entry?.loadEventEnd > 0) send(entry.loadEventEnd <= 2500);
    }, 0), {once: true});
    return;
  }
  send(false);
  let reached = false;
  function goal() {
    if (reached) return;
    reached = true;
    send(true);
  }
  document.addEventListener('click', event => {
    const link = event.target.closest('a[href]');
    if (link && (metric === 'click' || link.classList.contains('cta'))) goal();
  }, true);
})();
