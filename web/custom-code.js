'use strict';

const codeTokens = {
  html: /<!--[\s\S]*?-->|<\/?[a-z][^>]*>/gi,
  css: /\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|@[\w-]+|[\w-]+(?=\s*:)|#[\da-f]{3,8}\b/g,
  js: /\/\/[^\n]*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b(?:let|const|var|function|return|if|else|for|while|new|throw|try|catch|async|await|class|true|false|null)\b/g,
};

function highlightCode(input, mirror, language) {
  const nodes = [];
  let start = 0;
  for (const match of input.value.matchAll(codeTokens[language])) {
    const word = match[0];
    const kind = /^\/|^<!--/.test(word) ? 'comment' : /^["'`]/.test(word) ? 'string' : 'keyword';
    nodes.push(input.value.slice(start, match.index), element('span', word, 'code-' + kind));
    start = match.index + word.length;
  }
  mirror.replaceChildren(...nodes, input.value.slice(start) + '\n');
  mirror.scrollTop = input.scrollTop;
  mirror.scrollLeft = input.scrollLeft;
}

async function openCodeEditor(project, page, block) {
  await save();
  const wholePage = !block;
  const matches = () => state.project === project && activePage() === page && (wholePage || page.blocks.includes(block));
  if (!matches()) return;
  const scope = wholePage ? 'страницы' : 'фрагмента';
  const pageCode = page.page_code ?? {};

  const root = $('dialog');
  const tabs = element('div', undefined, 'segments');
  const editors = element('div');
  const inputs = {};
  const sections = {};
  const buttons = {};
  const titles = {html: 'HTML', css: 'CSS', js: 'JavaScript'};
  for (const [language, title] of Object.entries(titles)) {
    const button = element('button', title);
    const input = element('textarea');
    const mirror = element('pre');
    mirror.setAttribute('aria-hidden', 'true');
    input.setAttribute('aria-label', title + ' ' + scope);
    input.wrap = 'off';
    input.spellcheck = false;
    input.maxLength = 12000;
    input.value = (wholePage ? pageCode[language] : language === 'html' ? block.body : block.code?.[language]) ?? '';
    const wrap = element('div', undefined, 'code-field');
    wrap.append(mirror, input);
    input.oninput = () => highlightCode(input, mirror, language);
    input.onscroll = () => { mirror.scrollTop = input.scrollTop; mirror.scrollLeft = input.scrollLeft; };
    highlightCode(input, mirror, language);
    button.onclick = () => {
      for (const name of Object.keys(sections)) {
        sections[name].hidden = name !== language;
        buttons[name].setAttribute('aria-pressed', String(name === language));
      }
      input.focus();
    };
    wrap.hidden = language !== 'html';
    button.setAttribute('aria-pressed', String(!wrap.hidden));
    inputs[language] = input;
    sections[language] = wrap;
    buttons[language] = button;
    tabs.append(button);
    editors.append(wrap);
  }
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const diagnostics = element('ul', undefined, 'code-diagnostics');
  const resultPanel = element('div');
  const check = element('button', 'Проверить код');
  const previewCode = element('button', 'Запустить предпросмотр');
  const keep = element('button', 'Сохранить код', 'primary');
  const controls = element('div', undefined, 'segments');
  controls.append(check, previewCode, keep);
  let frame = null;
  let pending = null;
  let closed = false;
  const sourcePanel = element('details');
  const sourceView = element('textarea');
  sourceView.readOnly = true;
  sourceView.wrap = 'off';
  sourceView.rows = 8;
  sourceView.setAttribute('aria-label', 'Сгенерированный HTML');
  sourcePanel.append(element('summary', 'Сгенерированный HTML'), sourceView);
  async function refreshSource() {
    if (!sourcePanel.open) return;
    try {
      const params = new URLSearchParams({id: project.id, page: page.slug ?? ''});
      const result = await api('page-source?' + params);
      if (!closed) sourceView.value = result.html;
    } catch (error) { if (!closed) feedback.textContent = error.message; }
  }
  sourcePanel.ontoggle = refreshSource;

  function finish(error, messages) {
    if (!pending) return;
    const task = pending;
    pending = null;
    clearTimeout(task.timer);
    if (error) task.reject(error);
    else task.resolve(messages);
  }

  function receive(event) {
    if (!frame || event.source !== frame.contentWindow || event.origin !== 'null') return;
    if (event.data?.type === 'code-ready' && pending && !pending.sent) {
      pending.sent = true;
      frame.contentWindow.postMessage(pending.payload, '*');
    } else if (event.data?.type === 'code-result' && pending && Array.isArray(event.data.errors)) {
      finish(null, event.data.errors.filter((item) => typeof item === 'string').slice(0, 20));
    } else if (event.data?.type === 'code-runtime' && typeof event.data.message === 'string'
        && diagnostics.childElementCount < 20) {
      diagnostics.append(element('li', 'JavaScript · ' + event.data.message.slice(0, 300), 'warn'));
    }
  }

  async function assess(draft, run) {
    const result = wholePage
      ? await api('code-page', {...draft, id: project.id, revision: project.revision, page: page.slug ?? '', preview: run})
      : await api('code-fragment', draft);
    if (closed) return null;
    frame = element('iframe', undefined, 'code-preview');
    frame.title = 'Предпросмотр кода';
    frame.setAttribute('sandbox', 'allow-scripts');
    const errors = await new Promise((resolve, reject) => {
      pending = {resolve, reject, payload: {type: 'code-fragment', html: result.html, document: result.document,
        css: draft.css, js: draft.js, run: run && !result.errors.length},
        timer: setTimeout(() => finish(Error('Предпросмотр кода не ответил.')), 10000)};
      frame.src = '/code-lab';
      resultPanel.replaceChildren(frame);
    });
    return {errors: [...result.errors, ...errors], warnings: result.warnings};
  }

  async function run(mode) {
    const draft = Object.fromEntries(Object.entries(inputs).map(([language, input]) => [language, input.value]));
    const controls = [check, previewCode, keep, ...Object.values(inputs)];
    for (const item of controls) item.disabled = true;
    feedback.textContent = 'Проверяем код…';
    diagnostics.replaceChildren();
    try {
      const result = await assess(draft, mode === 'preview');
      if (closed || !result) return;
      diagnostics.replaceChildren(...[...result.errors, ...result.warnings].map((message) => element('li', message, 'warn')));
      if (result.errors.length) {
        feedback.textContent = 'Исправьте ошибки кода.';
        return;
      }
      if (mode !== 'save') {
        feedback.textContent = mode === 'preview' ? 'Предпросмотр запущен.' : 'Синтаксическая проверка пройдена.';
        return;
      }
      if (!matches()) return;
      const previous = {body: block?.body, code: wholePage ? page.page_code : block.code, dirty: state.dirty};
      if (wholePage) {
        if (Object.values(draft).some(Boolean)) page.page_code = draft;
        else delete page.page_code;
      } else {
        block.body = draft.html;
        block.code = {css: draft.css, js: draft.js};
      }
      state.dirty = true;
      try { await save(); }
      catch (error) {
        if (wholePage) {
          if (previous.code) page.page_code = previous.code;
          else delete page.page_code;
        } else {
          block.body = previous.body;
          if (previous.code) block.code = previous.code;
          else delete block.code;
        }
        state.dirty = previous.dirty;
        throw error;
      }
      rememberEdit();
      fields();
      if (wholePage) await refreshSource();
      feedback.textContent = 'Код сохранён в истории проекта.';
    } catch (error) {
      if (!closed) feedback.textContent = error.message;
    } finally { for (const item of controls) item.disabled = false; }
  }

  check.onclick = () => run('check');
  previewCode.onclick = () => run('preview');
  keep.onclick = () => run('save');
  window.addEventListener('message', receive);
  const content = wholePage ? [sourcePanel, element('p', 'HTML дополняет блоки, CSS оформляет страницу. JavaScript запускается в изолированном предпросмотре.')] : [];
  dialog('Редактор кода ' + scope, [...content, tabs, editors, controls, feedback, diagnostics, resultPanel]);
  root.classList.add('code-dialog');
  root.addEventListener('close', () => {
    closed = true;
    root.classList.remove('code-dialog');
    window.removeEventListener('message', receive);
    finish(Error('Предпросмотр закрыт.'));
    resultPanel.replaceChildren();
  }, {once: true});
}
