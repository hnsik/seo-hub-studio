'use strict';

(() => {
  const mobile = matchMedia('(max-width: 599px)');
  const tablet = matchMedia('(min-width: 600px) and (max-width: 1023px)');
  const root = document.body;
  const groups = [];
  let members = [];
  for (const child of root.children) {
    if (child.hasAttribute('data-content-order')) {
      members.push(child);
    } else if (members.length) {
      groups.push({members, end: child});
      members = [];
    }
  }
  if (members.length) groups.push({members, end: null});

  function update() {
    const device = mobile.matches ? 'mobile' : tablet.matches ? 'tablet' : 'desktop';
    const active = document.activeElement;
    for (const {members, end} of groups) {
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
    if (active !== root && document.activeElement !== active) active?.focus({preventScroll: true});
  }

  mobile.addEventListener('change', update);
  tablet.addEventListener('change', update);
  update();
})();
