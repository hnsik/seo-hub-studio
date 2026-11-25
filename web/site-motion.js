'use strict';

if ('IntersectionObserver' in window) {
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        entry.target.setAttribute('data-motion-visible', '');
        observer.unobserve(entry.target);
      }
    }
  });
  document.querySelectorAll('.motion [data-motion-watch]').forEach((block) => observer.observe(block));
}

const parallaxLayers = document.querySelectorAll('.motion [data-bg-parallax]');
if (parallaxLayers.length && 'IntersectionObserver' in window) {
  const preference = matchMedia('(prefers-reduced-motion:no-preference)');
  const visible = new Set();
  let frame = null;
  function updateParallax() {
    frame = null;
    if (!preference.matches) return;
    for (const layer of visible) {
      const box = layer.parentElement.getBoundingClientRect();
      const distance = (box.top + box.height / 2 - innerHeight / 2) / (innerHeight + box.height);
      const progress = Math.max(-1, Math.min(1, distance * 2));
      layer.style.setProperty('--studio-parallax', (Number(layer.dataset.bgParallax) * progress).toFixed(2) + 'px');
    }
  }
  function scheduleParallax() {
    if (frame === null && visible.size && preference.matches) frame = requestAnimationFrame(updateParallax);
  }
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) visible.add(entry.target);
      else visible.delete(entry.target);
    }
    scheduleParallax();
  });
  parallaxLayers.forEach((layer) => observer.observe(layer));
  window.addEventListener('scroll', scheduleParallax, {passive: true});
  window.addEventListener('resize', scheduleParallax);
  preference.addEventListener('change', scheduleParallax);
}
