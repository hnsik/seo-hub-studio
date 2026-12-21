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

const backgroundVideos = document.querySelectorAll('.motion video[data-bg-video]');
if (backgroundVideos.length && 'IntersectionObserver' in window) {
  const preference = matchMedia('(prefers-reduced-motion:no-preference)');
  const connection = navigator.connection;
  const visible = new Set();
  const playing = new Set();
  const videos = new Map(Array.from(backgroundVideos, (video) => [video.parentElement, video]));
  function syncVideo(video) {
    const saveData = connection?.saveData;
    if (saveData && video.hasAttribute('src')) {
      video.removeAttribute('src');
      video.load();
    }
    const enable = visible.has(video) && !document.hidden && preference.matches && !saveData;
    if (enable === playing.has(video)) return;
    if (enable) {
      playing.add(video);
      video.muted = true;
      if (!video.hasAttribute('src')) video.src = video.dataset.bgVideo;
      video.play().catch(() => {});
    } else {
      playing.delete(video);
      video.pause();
      video.removeAttribute('data-bg-playing');
    }
  }
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      const video = videos.get(entry.target);
      if (entry.isIntersecting) visible.add(video);
      else visible.delete(video);
      syncVideo(video);
    }
  });
  for (const [layer, video] of videos) {
    observer.observe(layer);
    video.addEventListener('playing', () => {
      if (playing.has(video)) video.setAttribute('data-bg-playing', '');
    });
    for (const event of ['pause', 'error']) {
      video.addEventListener(event, () => video.removeAttribute('data-bg-playing'));
    }
  }
  const syncAll = () => backgroundVideos.forEach(syncVideo);
  preference.addEventListener('change', syncAll);
  connection?.addEventListener('change', syncAll);
  document.addEventListener('visibilitychange', syncAll);
}
