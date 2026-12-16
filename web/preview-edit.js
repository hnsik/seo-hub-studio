'use strict';

(() => {
  const {channel} = document.currentScript.dataset;
  const parentOrigin = location.origin;
  const send = (type, details = {}) => {
    parent.postMessage({channel, type, ...details}, parentOrigin);
  };
  const blocks = [...document.querySelectorAll('body > [data-block], [data-container] > [data-block]')];
  let draft = null;

  function select(block) {
    send('select', {block: block.dataset.block});
  }

  function finish(apply, switching = false) {
    const {field, block, panel, control, before} = draft;
    draft = null;
    if (apply && control.value !== before) {
      field.textContent = control.value;
      send('apply', {block: block.dataset.block, field: field.dataset.previewField, before, value: control.value});
    }
    panel.remove();
    field.hidden = false;
    if (!switching) {
      field.focus({preventScroll: true});
      send('draft', {active: false});
    }
  }

  function start(field, block) {
    if (draft) finish(false, true);
    const multiline = field.dataset.previewField === 'body';
    const panel = document.createElement('div');
    panel.className = 'preview-text-editor';
    const control = document.createElement(multiline ? 'textarea' : 'input');
    const overline = field.dataset.previewField === 'overline';
    const tagline = field.dataset.previewField === 'tagline';
    control.maxLength = multiline ? 12000 : overline || tagline ? 160 : 240;
    control.setAttribute('aria-label', multiline ? 'Абзац в предпросмотре'
      : tagline ? 'Подпись шапки в предпросмотре'
      : overline ? 'Надзаголовок в предпросмотре' : 'Заголовок в предпросмотре');
    const before = field.textContent;
    control.value = before;
    const apply = document.createElement('button');
    apply.type = 'button';
    apply.textContent = 'Применить';
    apply.onclick = () => finish(true);
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.textContent = 'Отмена';
    cancel.onclick = () => finish(false);
    panel.append(control, apply, cancel);
    field.after(panel);
    field.hidden = true;
    draft = {field, block, panel, control, before};
    control.focus();
    send('draft', {active: true});
  }

  document.addEventListener('click', (event) => {
    if (event.target.closest('a')) event.preventDefault();
    if (event.target.closest('.preview-text-editor')) return;
    const block = event.target.closest('[data-block]');
    if (!block) return;
    select(block);
    const field = event.target.closest('[data-preview-field]');
    if (field) start(field, block);
  });
  document.addEventListener('auxclick', (event) => {
    if (event.target.closest('a')) event.preventDefault();
  });
  document.addEventListener('focusin', (event) => {
    const block = event.target.closest('[data-block]');
    if (block) select(block);
  });
  document.addEventListener('keydown', (event) => {
    if (event.isComposing) return;
    if (draft && draft.panel.contains(event.target)) {
      if (event.key === 'Escape') {
        event.preventDefault();
        finish(false);
      } else if (event.target === draft.control && event.key === 'Enter'
                 && (draft.control.tagName === 'INPUT' || event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        finish(true);
      }
      return;
    }
    const field = event.target.closest('[data-preview-field]');
    if (event.key === 'Enter' && field) {
      event.preventDefault();
      start(field, field.closest('[data-block]'));
    }
  });

  let scrollFrame = null;
  window.addEventListener('scroll', () => {
    if (scrollFrame !== null) return;
    scrollFrame = requestAnimationFrame(() => {
      scrollFrame = null;
      send('scroll', {scroll: scrollY});
    });
  }, {passive: true});
  window.addEventListener('message', ({source, origin, data}) => {
    if (source !== parent || origin !== parentOrigin || data?.channel !== channel) return;
    for (const block of blocks) {
      block.classList.toggle('preview-selected', block.dataset.block === data.selected);
    }
    if (Number.isFinite(data.scroll)) requestAnimationFrame(() => scrollTo(0, data.scroll));
  });
  send('ready');
})();
