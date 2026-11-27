'use strict';

const captureProfiles = [['mobile', 390, 844], ['tablet', 768, 1024], ['desktop', 1366, 900]];
const captureText = ['color', 'font-family', 'font-size', 'font-weight', 'letter-spacing', 'text-align'];
const captureBlock = ['background-color', 'background-image', 'border-radius', 'padding-block', 'padding-inline',
  'max-width', 'display', 'gap', 'align-items', 'flex-direction'];

function sourceMeasurements(doc) {
  const view = doc.defaultView;
  return Object.fromEntries([...doc.querySelectorAll('[data-studio-probe]')].map(node => {
    const computed = view.getComputedStyle(node);
    const properties = node.matches('body') ? ['background-color', 'color', 'font-family']
      : node.matches('section,article,aside,header,footer,nav,div,figure') ? [...captureText, ...captureBlock] : captureText;
    const declarations = properties.map(name => [name, computed.getPropertyValue(name)]);
    const fontSize = parseFloat(computed.fontSize);
    if (!node.matches('body') && computed.lineHeight.endsWith('px') && fontSize > 0) {
      declarations.push(['line-height', Math.round(parseFloat(computed.lineHeight) / fontSize * 100) + '%']);
    }
    if (computed.display === 'none' && !properties.includes('display')) declarations.push(['display', 'none']);
    if (computed.display === 'grid') {
      const tracks = computed.gridTemplateColumns.trim().split(/\s+/);
      const values = tracks.map(value => /^\d+(?:\.\d+)?px$/.test(value) ? Number.parseFloat(value) : NaN);
      if (values.length <= 4 && values.every(value => value > 0 && Math.abs(value - values[0]) < 2)) {
        declarations.push(['grid-template-columns', values.map(() => '1fr').join(' ')]);
      } else if (computed.gridTemplateColumns !== 'none') {
        declarations.push(['grid-template-columns', 'unsupported']);
      }
    }
    return [node.dataset.studioProbe, declarations.filter(([, value]) =>
      value && value.length <= 200 && !/[;{}]/.test(value)).map(([name, value]) => name + ':' + value).join(';')];
  }));
}

function openSourceFrame(frame, token, signal, holder = document.body) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(signal.reason); return; }
    const timer = setTimeout(() => finish(Error('Исходный макет не загрузился за 10 с.')), 10000);
    function finish(error) {
      clearTimeout(timer);
      frame.removeEventListener('load', loaded);
      signal.removeEventListener('abort', aborted);
      if (error) reject(error);
      else resolve();
    }
    function loaded() {
      if (frame.contentDocument?.URL === 'about:blank') return;
      if (!frame.contentDocument?.querySelector('[data-studio-probe]')) finish(Error('Исходный макет недоступен.'));
      else finish();
    }
    function aborted() { finish(signal.reason); }
    frame.addEventListener('load', loaded);
    signal.addEventListener('abort', aborted, {once: true});
    frame.src = '/import-capture/' + token;
    holder.append(frame);
  });
}

async function measureSourcePage(options, signal, local = false, dynamic = false) {
  const fileEndpoint = dynamic ? 'import-capture/file?dynamic=1' : 'import-capture/file';
  const {token, sections} = await api(local ? fileEndpoint : 'import-capture/start', options, local);
  const frame = element('iframe', undefined, 'mobile-audit-probe');
  frame.title = 'Измерение исходного макета';
  frame.setAttribute('aria-hidden', 'true');
  frame.setAttribute('sandbox', 'allow-same-origin');
  frame.tabIndex = -1;
  const styles = {};
  try {
    await openSourceFrame(frame, token, signal);
    for (const [device, width, height] of captureProfiles) {
      signal.throwIfAborted();
      Object.assign(frame.style, {width: width + 'px', height: height + 'px'});
      await new Promise(resolve => requestAnimationFrame(resolve));
      signal.throwIfAborted();
      styles[device] = sourceMeasurements(frame.contentDocument);
    }
    return {token, styles, sections};
  } finally {
    frame.remove();
  }
}

async function reconstructionImage(file) {
  if (file.size > 15 * 1024 * 1024 || !['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
    throw Error('Выберите PNG, JPEG или WebP размером до 15 МБ.');
  }
  const image = await createImageBitmap(file);
  try {
    if (image.width * image.height > 24_000_000) throw Error('Снимок превышает 24 мегапикселя.');
    const canvas = element('canvas');
    const scale = Math.min(1, 1536 / Math.max(image.width, image.height));
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const drawing = canvas.getContext('2d', {alpha: false});
    drawing.fillStyle = '#fff';
    drawing.fillRect(0, 0, canvas.width, canvas.height);
    drawing.drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.84).split(',')[1];
  } finally {
    image.close();
  }
}

function openDesignReconstruction(initialUrl) {
  const budgetProject = state.project;
  const from = comparisonSelect('Референс', [['URL страницы', 'url'], ['Локальный снимок', 'screenshot']]);
  const provider = comparisonSelect('Провайдер', [['OpenAI', 'openai'], ['Google Gemini', 'gemini'], ['Anthropic Claude', 'anthropic']]);
  const link = element('input');
  link.type = 'url';
  link.value = initialUrl;
  const file = element('input');
  file.type = 'file';
  file.accept = 'image/png,image/jpeg,image/webp';
  const model = element('input');
  model.maxLength = 150;
  model.required = true;
  const key = element('input');
  key.type = 'password';
  key.autocomplete = 'off';
  key.required = true;
  const language = element('input');
  language.value = state.project ? activePage().lang : 'ru';
  language.maxLength = 24;
  language.required = true;
  const goal = element('textarea');
  goal.maxLength = 2000;
  goal.required = true;
  const consent = element('input');
  consent.type = 'checkbox';
  consent.required = true;
  const cost = apiSpendQuote(budgetProject, provider.input, model, () => 'design', consent);
  const confirmation = element('label');
  const consentText = document.createTextNode('');
  confirmation.append(consentText, consent);
  const generate = element('button', 'Подготовить проект');
  const saveDraft = element('button', 'Создать редактируемый проект', 'primary');
  const saveTemplate = element('button', 'Сохранить как шаблон');
  saveDraft.disabled = saveTemplate.disabled = true;
  const actions = element('div', undefined, 'segments');
  actions.append(saveDraft, saveTemplate);
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const review = element('div');
  const controller = new AbortController();
  $('dialog').addEventListener('close', () => controller.abort(), {once: true});
  let draft;

  function label(text, control) {
    const field = element('label', text);
    field.append(control);
    return field;
  }
  const urlField = label('URL референса', link);
  const fileField = label('Снимок страницы', file);
  urlField.classList.add('reconstruction-source');
  fileField.classList.add('reconstruction-source');
  from.input.onchange = () => {
    const screenshot = from.input.value === 'screenshot';
    urlField.hidden = screenshot;
    fileField.hidden = !screenshot;
    link.required = !screenshot;
    file.required = screenshot;
    consent.checked = false;
    consentText.data = screenshot
      ? 'Разрешаю отправить уменьшенную копию снимка и задание провайдеру. Запрос может быть платным.'
      : 'Разрешаю отправить характеристики блоков и палитры страницы и задание провайдеру. Запрос может быть платным.';
  };
  generate.onclick = async () => {
    const screenshot = from.input.value === 'screenshot';
    if (![screenshot ? file : link, goal, model, key, language, consent].every(field => field.reportValidity())) return;
    const payload = {provider: provider.input.value, model: model.value, key: key.value,
      budget_project: budgetProject?.id, budget_quote: cost.confirmation(),
      goal: goal.value, language: language.value, max_tokens: 2000, confirmed: true};
    draft = undefined;
    generate.disabled = saveDraft.disabled = saveTemplate.disabled = true;
    review.replaceChildren();
    consent.checked = false;
    feedback.textContent = 'Готовим референс и черновик…';
    try {
      if (screenshot) payload.screenshot = await reconstructionImage(file.files[0]);
      else {
        const source = await measureSourcePage({url: link.value}, controller.signal);
        Object.assign(payload, {token: source.token, styles: source.styles});
      }
      controller.signal.throwIfAborted();
      const result = await api('design-reconstruction/draft', payload);
      if (controller.signal.aborted) return;
      draft = result.draft;
      const frame = element('iframe', undefined, 'template-preview');
      frame.title = 'Черновик нового сайта';
      frame.setAttribute('sandbox', '');
      frame.src = '/design-reconstruction/' + draft;
      const blocks = element('ul');
      for (const item of result.blocks) blocks.append(element('li', item.title || catalog.types[item.kind]));
      review.append(element('h3', result.name), element('p', result.description), frame, blocks);
      feedback.textContent = 'Проверьте черновик перед созданием проекта.';
      saveDraft.disabled = saveTemplate.disabled = false;
    } catch (error) {
      if (!controller.signal.aborted) feedback.textContent = error.message;
    } finally {
      generate.disabled = false;
    }
  };
  async function complete(event) {
    saveDraft.disabled = saveTemplate.disabled = generate.disabled = true;
    try {
      if (event.currentTarget === saveTemplate) {
        await api('design-reconstruction/create', {draft, template: true});
        if (!controller.signal.aborted) feedback.textContent = 'Шаблон сохранён в разделе «Мои шаблоны».';
      } else {
        await create('design-reconstruction/create', {draft});
        if (!controller.signal.aborted) $('dialog').close();
      }
    } catch (error) {
      if (!controller.signal.aborted) feedback.textContent = error.message;
      saveDraft.disabled = saveTemplate.disabled = false;
    } finally {
      generate.disabled = false;
    }
  }
  saveDraft.onclick = saveTemplate.onclick = complete;
  $('dialog-title').textContent = 'Реконструкция с AI';
  $('dialog-body').replaceChildren(from.field, urlField, fileField, label('Тема и назначение нового сайта', goal),
    label('Код языка', language), provider.field, label('Модель', model), label('Ключ API', key));
  if (budgetProject) $('dialog-body').append(element('small', 'Проект для учёта расходов · ' + budgetProject.name));
  $('dialog-body').append(cost.panel, confirmation,
    generate, feedback, review, actions);
  from.input.onchange();
  from.input.focus();
}

async function chooseImportedComponent(source, project, slug, signal) {
  const device = comparisonSelect('Профиль исходного макета', comparisonDevices);
  const picker = comparisonSelect('Секция исходного макета', []);
  const holder = element('div', undefined, 'component-source-viewport');
  const frame = element('iframe');
  frame.title = 'Выбор секции в исходном макете';
  frame.setAttribute('sandbox', 'allow-same-origin');
  const name = element('input');
  name.maxLength = 120;
  name.required = true;
  const nameField = element('label', 'Название импортируемого компонента');
  nameField.append(name);
  const prepare = element('button', 'Проверить состав секции');
  const keep = element('button', 'Сохранить в мои компоненты');
  const insert = element('button', 'Вставить в текущий проект', 'primary');
  const actions = element('div', undefined, 'segments');
  actions.append(keep, insert);
  const progress = element('p', 'Открываем исходный макет…');
  progress.setAttribute('role', 'status');
  const contents = element('div');
  const available = new Map();
  let draft;
  let busy = false;
  let highlighted;
  let previousOutline;

  function refresh() {
    prepare.disabled = busy || !picker.input.value;
    keep.disabled = busy || !draft;
    insert.disabled = busy || !draft || !project;
  }
  function fit() {
    const width = Number(device.input.value);
    const height = captureProfiles.find(([, size]) => size === width)[2];
    const scale = Math.min(1, holder.clientWidth / width);
    holder.style.height = Math.round(height * scale) + 'px';
    frame.style.width = width + 'px';
    frame.style.height = height + 'px';
    frame.style.transform = `scale(${scale})`;
    frame.style.transformOrigin = 'top left';
  }
  function selectSection() {
    if (highlighted) highlighted.style.outline = previousOutline;
    const item = available.get(picker.input.value);
    if (!item) return;
    highlighted = item.node;
    previousOutline = highlighted.style.outline;
    highlighted.style.outline = '3px solid #6d4aff';
    highlighted.scrollIntoView({block: 'nearest', inline: 'nearest'});
    name.value = item.title;
    draft = undefined;
    contents.replaceChildren();
    progress.textContent = 'Проверьте состав выбранной секции перед сохранением или вставкой.';
    refresh();
  }
  async function run(operation) {
    busy = true;
    refresh();
    try {
      await operation();
    } catch (error) {
      if (!signal.aborted) progress.textContent = error.message;
    } finally {
      busy = false;
      refresh();
    }
  }
  prepare.onclick = () => run(async () => {
    const section = picker.input.value;
    draft = undefined;
    contents.replaceChildren();
    progress.textContent = 'Преобразуем выбранную секцию…';
    const result = await api('import-capture/component/prepare', {token: source.token, styles: source.styles, section});
    if (signal.aborted || picker.input.value !== section) return;
    draft = result.draft;
    const blocks = element('ul');
    for (const item of result.blocks) blocks.append(element('li',
      item.title ? `${catalog.types[item.kind]} · ${item.title}` : catalog.types[item.kind]));
    contents.replaceChildren(blocks);
    if (result.report.warnings.length) {
      const warnings = element('ul');
      for (const warning of result.report.warnings) warnings.append(element('li', warning));
      contents.append(warnings);
    }
    progress.textContent = `Готово к вставке · Блоков: ${result.report.blocks} · Контейнеров: ${result.report.containers}`;
  });
  keep.onclick = () => run(async () => {
    if (!name.reportValidity()) return;
    await api('import-capture/component/save', {token: source.token, draft, name: name.value});
    if (!signal.aborted) progress.textContent = 'Компонент сохранён в библиотеке.';
  });
  insert.onclick = () => run(async () => {
    const inserted = await insertComponent('import-capture/component/insert', {token: source.token, draft}, project, slug);
    if (inserted) {
      $('dialog').close();
      status('✓ Компонент вставлен.');
    }
  });
  picker.input.onchange = selectSection;
  device.input.onchange = fit;

  $('dialog-title').textContent = 'Импорт отдельной секции';
  $('dialog-body').replaceChildren(device.field, picker.field, holder, prepare, contents, nameField, actions, progress);
  refresh();
  const observer = new ResizeObserver(fit);
  observer.observe(holder);
  signal.addEventListener('abort', () => { observer.disconnect(); frame.remove(); }, {once: true});
  fit();
  try {
    await openSourceFrame(frame, source.token, signal, holder);
    const doc = frame.contentDocument;
    const keys = new Set(source.sections);
    const labels = {section: 'Секция', article: 'Статья', aside: 'Боковой блок', header: 'Шапка',
      footer: 'Подвал', nav: 'Навигация', div: 'Контейнер', figure: 'Иллюстрация'};
    for (const node of doc.querySelectorAll('[data-studio-probe]')) {
      const key = node.dataset.studioProbe;
      if (!keys.has(key)) continue;
      const heading = node.querySelector('h1,h2,h3,h4,h5,h6')?.textContent || node.textContent;
      const title = (heading.replace(/\s+/g, ' ').trim() || node.querySelector('img')?.alt || '').slice(0, 120);
      if (!title) continue;
      available.set(key, {node, title});
      picker.input.add(new Option(`${labels[node.localName]} · ${title}`, key));
    }
    if (!available.size) {
      progress.textContent = 'В исходном макете нет секций с переносимым содержимым.';
      return;
    }
    doc.addEventListener('click', event => {
      event.preventDefault();
      for (let node = event.target; node?.dataset; node = node.parentElement) {
        const key = node.dataset.studioProbe;
        if (!available.has(key)) continue;
        picker.input.value = key;
        selectSection();
        break;
      }
    });
    selectSection();
    picker.input.focus();
  } catch (error) {
    if (!signal.aborted) progress.textContent = error.message;
  }
}

function comparableText(doc) {
  const view = doc.defaultView;
  const groups = new Map();
  for (const node of [...doc.querySelectorAll('h1,h2,h3,h4,h5,h6,p,figcaption')].slice(0, 180)) {
    const text = node.textContent.replace(/\s+/g, ' ').trim();
    const box = node.getBoundingClientRect();
    const css = view.getComputedStyle(node);
    if (!text || !box.width || !box.height || css.visibility !== 'visible') continue;
    const key = (/^H[1-6]$/.test(node.tagName) ? 'heading:' : 'body:') + text;
    const parent = node.parentElement ? view.getComputedStyle(node.parentElement) : css;
    const item = {text, position: [box.x + view.scrollX, box.y + view.scrollY], size: [box.width, box.height],
      color: [css.color], typography: [css.fontFamily, css.fontSize, css.fontWeight, css.lineHeight],
      spacing: [css.marginBlockStart, css.marginBlockEnd, parent.paddingBlockStart, parent.paddingInlineStart]};
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  }
  return groups;
}

function showCaptureComparison(report, originals, rebuilt) {
  const first = comparableText(originals);
  const second = comparableText(rebuilt);
  const labels = {position: 'Положение', size: 'Размеры', color: 'Цвет текста', typography: 'Типографика',
    spacing: 'Отступы'};
  const counts = Object.fromEntries(Object.keys(labels).map(key => [key, 0]));
  let matches = 0;
  const mismatches = [];
  for (const [key, items] of first) {
    const candidates = second.get(key) || [];
    for (let index = 0; index < Math.min(items.length, candidates.length); index++) {
      const left = items[index];
      const right = candidates[index];
      matches++;
      const changes = [];
      for (const [field, label] of Object.entries(labels)) {
        const different = left[field].some((value, position) => typeof value === 'number'
          ? Math.abs(value - right[field][position]) > 2
          : value !== right[field][position]);
        if (different) {
          counts[field]++;
          changes.push(label);
        }
      }
      if (changes.length && mismatches.length < 8) mismatches.push(
        element('li', `${left.text.slice(0, 90)} · ${changes.join(', ')}`));
    }
  }
  const total = groups => [...groups.values()].reduce((count, items) => count + items.length, 0);
  const overflow = doc => Math.max(0, doc.documentElement.scrollWidth - doc.defaultView.innerWidth);
  const list = element('ul');
  list.append(...mismatches);
  report.replaceChildren(element('p',
    `Сопоставлено текстовых элементов: ${matches} · Только в исходном: ${total(first) - matches} · Только в проекте: ${total(second) - matches}`),
  element('p', Object.entries(labels).map(([field, label]) => `${label}: ${counts[field]}`).join(' · ')),
  element('p', `Выход за ширину экрана · Исходный макет: ${overflow(originals)} px · Проект: ${overflow(rebuilt)} px`));
  if (mismatches.length) report.append(list);
}

function compareCapturedImport(token, project) {
  const device = comparisonSelect('Профиль', comparisonDevices);
  const capture = element('button', 'Снять PNG для сравнения');
  const controls = element('div', undefined, 'comparison-controls');
  controls.append(device.field, capture);
  capture.onclick = () => {
    const width = device.input.value;
    comparisonDialog.addEventListener('close', () => compareImages(token, width), {once: true});
    comparisonDialog.close();
  };
  const grid = element('div', undefined, 'comparison-grid');
  const sources = [['Исходный макет', '/import-capture/' + token, 'allow-same-origin'],
    ['Импортированный проект', '/preview/' + project.id + '?version=' + project.revision, 'allow-same-origin']];
  const report = element('div', undefined, 'import-comparison-report');
  report.setAttribute('aria-live', 'polite');
  let pending = 0;
  function measure() {
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(() => {
      const [original, rebuilt] = panels.map(({frame}) => frame.contentDocument);
      if (original?.querySelector('[data-studio-probe]') && rebuilt?.querySelector('.site')) {
        showCaptureComparison(report, original, rebuilt);
      } else if (panels.every(({frame}) => frame.contentDocument?.URL !== 'about:blank')) {
        report.textContent = 'Одна из страниц недоступна для сравнения.';
      }
    });
  }
  const panels = sources.map(([title, src, sandbox]) => {
    const section = element('section');
    const holder = element('div', undefined, 'comparison-viewport');
    const frame = element('iframe');
    frame.title = title;
    frame.setAttribute('sandbox', sandbox);
    frame.addEventListener('load', measure);
    frame.src = src;
    if (sandbox === 'allow-same-origin') frame.tabIndex = -1;
    holder.append(frame);
    section.append(element('h3', title), holder);
    grid.append(section);
    return {holder, frame};
  });
  function fit() {
    const width = Number(device.input.value);
    const height = captureProfiles.find(([, size]) => size === width)[2];
    for (const {holder, frame} of panels) {
      const scale = Math.min(1, holder.clientWidth / width);
      holder.style.height = Math.round(height * scale) + 'px';
      frame.style.width = width + 'px';
      frame.style.height = height + 'px';
      frame.style.transform = `scale(${scale})`;
      frame.style.transformOrigin = 'top left';
    }
    measure();
  }
  const observer = new ResizeObserver(fit);
  observer.observe(grid);
  device.input.onchange = fit;
  openComparison('Сравнение после импорта', [controls, element('small',
    'Исходный макет доступен 10 минут. В нём показаны разрешённые изображения, которые удалось загрузить.'),
  grid, report], () => { cancelAnimationFrame(pending); observer.disconnect(); });
  fit();
}
