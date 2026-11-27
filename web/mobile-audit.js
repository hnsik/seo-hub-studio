'use strict';

const mobileAuditWidths = [320, 390, 430];

function auditText(value) {
  return value.replace(/\s+/g, ' ').trim();
}

function auditVisible(node) {
  return node.getClientRects().length && (node.checkVisibility?.({checkOpacity: true, checkVisibilityCSS: true}) ??
    node.ownerDocument.defaultView.getComputedStyle(node).visibility !== 'hidden');
}

function auditLabel(node) {
  return auditText(node.getAttribute('aria-label') || node.getAttribute('alt') || node.textContent || node.tagName).slice(0, 90);
}

function mainAuditContent(doc) {
  const content = new Map();
  for (const block of doc.querySelectorAll('[data-block], .page-code-fragment')) {
    if (block.matches('header,footer,aside,.navigation,.breadcrumbs,.language_selector') || !auditVisible(block)) continue;
    const text = auditText([block.innerText, ...[...block.querySelectorAll('img[alt]')]
      .filter(auditVisible).map(image => image.alt)].join(' '));
    if (text) content.set(block.dataset.block || 'page-code', {text, label: auditLabel(block.querySelector('h1,h2,h3') || block)});
  }
  return content;
}

function renderedMobileAudit(frame, desktop) {
  const doc = frame.contentDocument;
  const view = frame.contentWindow;
  const text = [];
  for (const node of doc.querySelectorAll('h1,h2,h3,h4,h5,h6,p,li,td,th,summary,figcaption,dt,dd')) {
    if (auditVisible(node) && auditText(node.textContent) && parseFloat(view.getComputedStyle(node).fontSize) < 16) {
      text.push(auditLabel(node));
    }
  }
  const taps = [];
  for (const node of doc.querySelectorAll('a[href],button,summary,input:not([type=hidden]),select,textarea')) {
    if (!auditVisible(node) || node.disabled || (node.matches('a') && node.closest('p') &&
        view.getComputedStyle(node).display === 'inline')) continue;
    const bounds = node.getBoundingClientRect();
    if (bounds.width < 44 || bounds.height < 44) taps.push(auditLabel(node));
  }
  const images = [];
  let sampled = 0;
  for (const node of doc.images) {
    if (!auditVisible(node) || !node.naturalWidth || /\.svg(?:$|[?#])/i.test(node.currentSrc)) continue;
    const width = Math.round(node.getBoundingClientRect().width * view.devicePixelRatio);
    if (!width) continue;
    sampled++;
    if (node.naturalWidth < width || node.naturalWidth > width * 2) {
      images.push(`${auditLabel(node)} · ${node.naturalWidth} → ${width} px`);
    }
  }
  const local = mainAuditContent(doc);
  const difference = [...desktop].filter(([id, entry]) => local.get(id)?.text !== entry.text).map(([, entry]) => entry.label);
  const headings = [...doc.querySelectorAll('h1')].filter(node => auditVisible(node) && auditText(node.textContent)).length;
  const viewport = doc.querySelector('meta[name=viewport]')?.content || '';
  const timing = view.performance.getEntriesByType('navigation')[0];
  return {
    ...mobileGeometry(frame), text, taps, images, sampled, difference, headings,
    viewport: /(?:^|[,;])\s*width\s*=\s*device-width(?:\s*[,;]|\s*$)/i.test(viewport),
    domReady: timing?.domContentLoadedEventEnd ? Math.round(timing.domContentLoadedEventEnd) : null,
    loaded: timing?.loadEventEnd ? Math.round(timing.loadEventEnd) : null,
  };
}

function loadAuditFrame(frame, url, width, signal, timeoutMs = 10000) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(signal.reason); return; }
    let timeout;
    function finish(error) {
      clearTimeout(timeout);
      frame.removeEventListener('load', loaded);
      signal.removeEventListener('abort', aborted);
      if (error) reject(error);
      else resolve();
    }
    function aborted() { finish(signal.reason); }
    function loaded() {
      if (frame.contentDocument?.URL === 'about:blank') return;
      if (!frame.contentDocument?.querySelector('.site')) finish(Error('Предпросмотр не загрузился.'));
      else finish();
    }
    frame.addEventListener('load', loaded);
    signal.addEventListener('abort', aborted, {once: true});
    timeout = setTimeout(() => finish(Error(`Предпросмотр не загрузился за ${timeoutMs / 1000} с.`)), timeoutMs);
    frame.style.width = `${width}px`;
    frame.src = url;
  });
}

function showMobileWidth(width, result) {
  const group = element('details', undefined, 'mobile-audit-width');
  const entries = [
    ['Viewport для ширины устройства', result.viewport ? 'Да' : 'Нет', !result.viewport],
    ['Видимые заголовки H1', result.headings, result.headings !== 1],
    ['Горизонтальная прокрутка', `${result.overflow} px`, result.overflow > 0],
    ['Перекрытия блоков', result.overlaps, result.overlaps > 0],
    ['Текст меньше 16 px', result.text.length, result.text.length > 0],
    ['Сенсорные цели меньше 44 × 44 px', result.taps.length, result.taps.length > 0],
    ['Несоразмерные изображения', `${result.images.length} из ${result.sampled} загруженных`, result.images.length > 0],
    ['Отличия от основного контента десктопа', result.difference.length, result.difference.length > 0],
    ['Готовность DOM', result.domReady === null ? 'Нет замера' : `${result.domReady} мс`, false],
    ['Загрузка локального предпросмотра', result.loaded === null ? 'Нет замера' : `${result.loaded} мс`, false],
  ];
  const suspicious = entries.filter(([, , warn]) => warn).length;
  group.append(element('summary', `${width} px · ${suspicious ? `Замечаний ${suspicious}` : 'Проверки пройдены'}`));
  const data = element('dl');
  for (const [name, value, warn] of entries) {
    data.append(element('dt', name), element('dd', String(value), warn ? 'warn' : ''));
  }
  group.append(data);
  for (const [label, findings] of [['Мелкий текст', result.text], ['Мелкие ссылки и элементы управления', result.taps],
    ['Размеры изображений', result.images], ['Изменившиеся или пропавшие блоки', result.difference]]) {
    if (!findings.length) continue;
    const list = element('ul');
    for (const finding of findings.slice(0, 8)) list.append(element('li', finding));
    group.append(element('strong', label), list);
  }
  return group;
}

async function openMobileAudit() {
  await save();
  const project = state.project;
  const slug = state.slug;
  if (!project) return;
  const checks = await api('audit-mobile', {...project, audit_page: slug});
  if (state.project !== project || state.slug !== slug) return;
  const statuses = checks.map(([label, ok]) => element('p', (ok ? '✓ ' : '△ ') + label, ok ? 'pass' : 'warn'));
  const results = element('div', undefined, 'mobile-audit-results');
  const status = element('p', 'Измеряем макеты в браузере…');
  status.setAttribute('role', 'status');
  const frame = element('iframe', undefined, 'mobile-audit-probe');
  frame.title = 'Измерение мобильного макета';
  frame.setAttribute('aria-hidden', 'true');
  frame.tabIndex = -1;
  const controller = new AbortController();
  const root = $('dialog');
  const adapt = element('button', 'Посмотреть предложения по адаптации');
  adapt.onclick = action(switchToAutoResponsive);
  dialog('Мобильные проверки', [...statuses, status, results, adapt, frame, element('small',
    'Время измеряется в локальном браузере. Размеры изображений проверяются для загруженных ресурсов.')]);
  root.addEventListener('close', () => { controller.abort(); frame.remove(); }, {once: true});
  const url = '/preview/' + project.id + '?' + new URLSearchParams({page: slug, version: project.revision});
  try {
    await loadAuditFrame(frame, url, 1366, controller.signal);
    const desktop = mainAuditContent(frame.contentDocument);
    for (const width of mobileAuditWidths) {
      await loadAuditFrame(frame, url, width, controller.signal);
      await new Promise(resolve => requestAnimationFrame(resolve));
      if (controller.signal.aborted) return;
      results.append(showMobileWidth(width, renderedMobileAudit(frame, desktop)));
    }
    status.textContent = 'Браузерные измерения завершены.';
  } catch (error) {
    if (!controller.signal.aborted) status.textContent = error.message;
  } finally { frame.remove(); }
}

$('audit-mobile').onclick = action(openMobileAudit);
