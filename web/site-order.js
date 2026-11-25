'use strict';

(() => {
  const mobile = matchMedia('(max-width: 599px)');
  const tablet = matchMedia('(min-width: 600px) and (max-width: 1023px)');
  const groups = [];
  const roots = [document.body, ...document.querySelectorAll('[data-container]')];
  for (const root of roots) {
    let members = [];
    for (const child of root.children) {
      if (child.hasAttribute('data-content-order')) {
        members.push(child);
      } else if (members.length) {
        groups.push({root, members, end: child});
        members = [];
      }
    }
    if (members.length) groups.push({root, members, end: null});
  }

  function update() {
    const device = mobile.matches ? 'mobile' : tablet.matches ? 'tablet' : 'desktop';
    const active = document.activeElement;
    for (const {root, members, end} of groups) {
      const order = (node) => Number(node.getAttribute('data-order-' + device) ?? node.dataset.contentOrder);
      const sorted = [...members].sort((left, right) => order(left) - order(right));
      let next = end;
      for (const node of sorted.reverse()) {
        if (node.nextElementSibling !== next) {
          if (root.moveBefore) root.moveBefore(node, next);
          else root.insertBefore(node, next);
        }
        next = node;
      }
    }
    if (active !== document.body && document.activeElement !== active) active?.focus({preventScroll: true});
  }

  mobile.addEventListener('change', update);
  tablet.addEventListener('change', update);
  update();
})();


(() => {
  const bar = document.querySelector('.mobile_cta[data-show-after]');
  if (!bar) return;
  const threshold = Number(bar.dataset.showAfter);
  let frame = 0;
  function update() {
    frame = 0;
    // Keep a keyboard user's active link available until focus moves away.
    const focused = bar.contains(document.activeElement);
    bar.classList.toggle('cta-await-scroll', !focused && window.scrollY < threshold);
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(update);
  }
  window.addEventListener('scroll', schedule, {passive: true});
  window.addEventListener('pageshow', schedule);
  bar.addEventListener('focusout', schedule);
  update();
})();
