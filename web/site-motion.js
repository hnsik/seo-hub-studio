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
