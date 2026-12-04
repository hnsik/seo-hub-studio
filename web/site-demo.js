'use strict';

document.querySelectorAll('button[data-demo-url]').forEach((button) => {
  const stage = document.getElementById(button.getAttribute('aria-controls'));
  const start = button.textContent;
  button.hidden = false;
  button.addEventListener('click', () => {
    const opening = button.getAttribute('aria-expanded') === 'false';
    if (opening) {
      const frame = document.createElement('iframe');
      frame.title = button.dataset.demoTitle;
      frame.sandbox.add('allow-scripts');
      frame.referrerPolicy = 'no-referrer';
      frame.src = button.dataset.demoUrl;
      stage.replaceChildren(frame);
    } else {
      stage.replaceChildren();
    }
    button.setAttribute('aria-expanded', String(opening));
    button.textContent = opening ? button.dataset.demoStop : start;
  });
});
