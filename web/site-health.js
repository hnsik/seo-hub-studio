'use strict';

$('site-health').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const url = element('input');
  url.type = 'url';
  url.placeholder = 'https://example.org/';
  url.value = project.base;
  const label = element('label', 'Публичный URL');
  label.append(url);
  const scan = element('button', 'Запустить проверку', 'primary');
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const history = element('div', undefined, 'deployments');
  const schedule = element('details');
  const scheduleUrl = element('input');
  scheduleUrl.type = 'url';
  scheduleUrl.placeholder = 'https://example.org/';
  scheduleUrl.value = project.base;
  const scheduleLabel = element('label', 'URL для автоматической проверки');
  scheduleLabel.append(scheduleUrl);
  const interval = element('select');
  for (const [value, text] of [[15, '15 минут'], [60, '1 час'], [360, '6 часов'], [1440, '1 день'], [10080, '1 неделя']]) {
    interval.add(new Option(text, value));
  }
  interval.value = '60';
  const intervalLabel = element('label', 'Интервал проверки');
  intervalLabel.append(interval);
  const enabled = element('input');
  enabled.type = 'checkbox';
  const enabledLabel = element('label', undefined, 'link-selection');
  enabledLabel.append(enabled, element('span', 'Проверять по расписанию'));
  const saveSchedule = element('button', 'Сохранить расписание');
  saveSchedule.disabled = true;
  const reload = element('button', 'Обновить историю проверок');
  const scheduleStatus = element('p');
  scheduleStatus.setAttribute('aria-live', 'polite');
  const fields = element('div', undefined, 'geo-fields');
  fields.append(scheduleLabel, intervalLabel, enabledLabel, saveSchedule);
  schedule.append(element('summary', 'Расписание проверок'),
    element('p', 'Автоматические проверки выполняются, пока приложение открыто.'), fields, scheduleStatus);
  let revision = 0;
  const robots = { allowed: 'явного запрета для указанного URL нет', blocked: 'путь запрещён',
    missing: 'файл отсутствует', unknown: 'проверить не удалось' };
  const sitemap = { present: 'обнаружен XML sitemap', missing: 'файл отсутствует',
    invalid: 'формат не распознан', unknown: 'проверить не удалось' };

  function showSchedule(saved, setFields = false) {
    if (setFields) {
      revision = saved?.revision ?? 0;
      scheduleUrl.value = saved?.url ?? project.base;
      interval.value = String(saved?.interval_minutes ?? 60);
      enabled.checked = saved?.enabled ?? false;
    }
    if (!saved?.enabled) {
      scheduleStatus.textContent = saved ? 'Расписание приостановлено.' : 'Расписание пока не задано.';
      return;
    }
    const localDate = (seconds) => new Date(seconds * 1000).toLocaleString('ru');
    scheduleStatus.textContent = saved.running ? 'Автоматическая проверка выполняется.'
      : 'Следующая проверка · ' + localDate(saved.next_at);
    if (saved.last_checked !== null) scheduleStatus.textContent += ' · Последняя проверка ' + localDate(saved.last_checked);
  }

  async function refresh(setFields = false) {
    const [reports, saved] = await Promise.all([
      api('site-health/' + project.id), api('site-health/schedule/' + project.id)
    ]);
    showSchedule(saved, setFields);
    history.replaceChildren(...reports.map((report, index) => {
      const card = element('details');
      card.open = index === 0;
      card.append(element('summary', [new Date(report.created).toLocaleString(),
        ...(report.source === 'scheduled' ? ['По расписанию'] : []),
        report.http ? 'HTTP ' + report.http : 'HTTP неизвестен', report.url].join(' · ')));
      if (report.headers_ms !== null) card.append(element('p', 'До заголовков ответа: ' + report.headers_ms + ' мс'));
      if (report.tls_failed) card.append(element('p', 'Не удалось проверить HTTPS-сертификат.', 'warn'));
      if (report.tls_expires) card.append(element('p', 'Сертификат действителен до ' + new Date(report.tls_expires).toLocaleString()));
      if (report.robots) card.append(element('p', 'robots.txt — ' + robots[report.robots]));
      if (report.sitemap) card.append(element('p', 'Sitemap — ' + sitemap[report.sitemap]));
      if (report.error) card.append(element('p', report.error, 'warn'));
      for (const finding of report.findings) card.append(element('p', finding, 'warn'));
      return card;
    }));
    if (!reports.length) history.append(element('p', 'Проверок пока нет.'));
  }

  saveSchedule.onclick = async () => {
    saveSchedule.disabled = true;
    try {
      const saved = await api('site-health/schedule', {id: project.id, revision, url: scheduleUrl.value,
        enabled: enabled.checked, interval_minutes: Number(interval.value)});
      showSchedule(saved, true);
      statusLine.textContent = 'Расписание сохранено.';
    } catch (error) { statusLine.textContent = error.message; }
    finally { saveSchedule.disabled = false; }
  };
  reload.onclick = async () => {
    reload.disabled = true;
    try {
      await refresh();
      statusLine.textContent = 'История обновлена.';
    } catch (error) { statusLine.textContent = error.message; }
    finally { reload.disabled = false; }
  };
  scan.onclick = async () => {
    scan.disabled = true;
    statusLine.textContent = 'Проверяем страницу и файлы индексации…';
    try {
      await api('site-health/check', { id: project.id, url: url.value });
      await refresh();
      statusLine.textContent = 'Результат сохранён.';
    } catch (error) { statusLine.textContent = error.message; }
    finally { scan.disabled = false; }
  };
  dialog('Проверка опубликованного URL', [
    element('small', 'Доступность, HTTPS, canonical, noindex, robots.txt и sitemap. Результат показывает технические признаки и не подтверждает наличие страницы в поисковом индексе.'),
    label, scan, schedule, reload, statusLine, history
  ]);
  try { await refresh(true); }
  finally { saveSchedule.disabled = false; }
});
