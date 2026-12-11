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
  const source = document.querySelector('video[data-mobile-source] source[media]');
  if (!source) return;
  const breakpoint = matchMedia(source.media);
  breakpoint.addEventListener('change', () => {
    for (const video of document.querySelectorAll('video[data-mobile-source]')) {
      if (video.paused && video.readyState === HTMLMediaElement.HAVE_NOTHING) {
        // A new element reselects its source while retaining preload="none".
        const focused = document.activeElement === video;
        const replacement = video.cloneNode(true);
        video.replaceWith(replacement);
        if (focused) replacement.focus({preventScroll: true});
      }
    }
  });
})();


(() => {
  const bar = document.querySelector('.mobile_cta');
  const headers = [...document.querySelectorAll('header.sticky_header')];
  if (!bar && !headers.length) return;
  const root = document.documentElement.style;
  function measure() {
    const headerHeight = Math.max(0, ...headers.map(header => header.offsetHeight));
    root.setProperty('--site-header-space', headerHeight + 'px');
    if (bar?.offsetHeight) root.setProperty('--site-cta-space', Math.ceil(bar.getBoundingClientRect().height) + 8 + 'px');
    else root.removeProperty('--site-cta-space');
  }
  const observer = new ResizeObserver(measure);
  for (const header of headers) observer.observe(header);
  if (bar) observer.observe(bar);
  measure();
  if (!bar?.hasAttribute('data-show-after')) return;
  const threshold = Number(bar.dataset.showAfter);
  let frame = 0;
  function update() {
    frame = 0;
    // Keep a keyboard user's active link available until focus moves away.
    const focused = bar.contains(document.activeElement);
    bar.classList.toggle('cta-await-scroll', !focused && window.scrollY < threshold);
    measure();
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(update);
  }
  window.addEventListener('scroll', schedule, {passive: true});
  window.addEventListener('pageshow', schedule);
  bar.addEventListener('focusout', schedule);
  update();
})();
