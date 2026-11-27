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
      : node.matches('section,article,div') ? [...captureText, ...captureBlock] : captureText;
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

function openSourceFrame(frame, token, signal) {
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
    document.body.append(frame);
  });
}

async function measureSourcePage(options, signal, local = false) {
  const {token} = await api(local ? 'import-capture/file' : 'import-capture/start', options, local);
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
    return {token, styles};
  } finally {
    frame.remove();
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
