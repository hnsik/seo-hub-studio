'use strict';

const mobileWeightFormat = new Intl.NumberFormat('ru', {minimumFractionDigits: 1, maximumFractionDigits: 1});

function mobileWeight(bytes) {
  return mobileWeightFormat.format(bytes / 1024) + ' КиБ';
}

function mobileLoadMeasurements(frame, url) {
  const performance = frame.contentWindow.performance;
  const navigation = performance.getEntriesByType('navigation')[0];
  if (!navigation?.loadEventEnd) throw Error('Браузер не вернул время завершения загрузки.');
  const prefix = new URL(url, location.origin).href;
  const resources = performance.getEntriesByType('resource').filter(entry =>
    entry.name.startsWith(prefix) && entry.responseEnd > 0 && entry.responseEnd <= navigation.loadEventEnd);
  const bytes = resources.reduce((total, entry) => total + entry.encodedBodySize, navigation.encodedBodySize);
  return [`DOM готов за ${Math.round(navigation.domContentLoadedEventEnd)} мс.`,
    `Страница загрузилась за ${Math.round(navigation.loadEventEnd)} мс.`,
    `До завершения загрузки получено ${mobileWeight(bytes)} · запросов ${resources.length + 1}.`].join(' ');
}

async function openMobilePerformance() {
  await save();
  const project = state.project;
  const slug = state.slug;
  if (!project) return;
  const revision = project.revision;
  const report = await api('mobile-performance', {...project, audit_page: slug});
  if (state.project !== project || state.slug !== slug || project.revision !== revision) return;
  const labels = {initial: 'Начальные ресурсы', deferred: 'Отложенные изображения', video: 'Видео'};
  const totals = Object.entries(labels).map(([key, label]) => element('p', `${label} · ${mobileWeight(report.totals[key])}`));
  const files = element('ol');
  for (const resource of report.resources) {
    const description = resource.blocks.length ? resource.blocks.join(', ') + ' · ' : '';
    files.append(element('li', `${mobileWeight(resource.bytes)} · ${description}${resource.name} · ${labels[resource.group]}`));
  }
  const items = [...totals, element('small', 'Размер файлов мобильного макета до сетевого сжатия.'), files];
  if (report.resource_count > report.resources.length) items.push(element('small', 'Показаны 20 самых тяжёлых файлов.'));
  if (report.missing.length) items.push(element('p', `Отсутствуют файлы: ${report.missing.join(', ')}`, 'warn'));

  const field = element('label', 'Профиль соединения');
  const profile = element('select');
  for (const [key, text] of [['limited', 'Медленное · 400 кбит/с, задержка 400 мс'],
    ['mobile', 'Мобильное · 1 600 кбит/с, задержка 150 мс']]) {
    const option = element('option', text);
    option.value = key;
    profile.append(option);
  }
  field.append(profile);
  const start = element('button', 'Измерить загрузку');
  const result = element('p');
  result.setAttribute('role', 'status');
  const controller = new AbortController();
  const root = $('dialog');
  root.addEventListener('close', () => controller.abort(), {once: true});
  start.onclick = async () => {
    start.disabled = profile.disabled = true;
    result.textContent = 'Измеряем загрузку при ширине 390 px…';
    const frame = element('iframe', undefined, 'mobile-audit-probe');
    frame.title = 'Измерение загрузки страницы';
    frame.setAttribute('aria-hidden', 'true');
    frame.tabIndex = -1;
    let url;
    try {
      ({url} = await api('mobile-load/start', {id: project.id, revision, page: slug, profile: profile.value}));
      if (controller.signal.aborted) return;
      const loading = loadAuditFrame(frame, url, 390, controller.signal, 25000);
      result.after(frame);
      await loading;
      await new Promise(resolve => requestAnimationFrame(resolve));
      if (!controller.signal.aborted) result.textContent = mobileLoadMeasurements(frame, url);
    } catch (error) {
      if (!controller.signal.aborted) result.textContent = error.message;
    } finally {
      frame.remove();
      if (url) await api('mobile-load/stop', {token: url.split('/')[2]}).catch(() => {});
      start.disabled = profile.disabled = false;
    }
  };
  dialog('Вес страницы на смартфоне', [field, start, result, element('small',
    'Эмуляция в локальном браузере. Ограничиваются пропускная способность и время до заголовков ответа. Результат описывает локальную копию страницы.'), ...items]);
}

$('mobile-performance').onclick = action(openMobilePerformance);
