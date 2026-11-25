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
  const robots = { allowed: 'явного запрета для указанного URL нет', blocked: 'путь запрещён',
    missing: 'файл отсутствует', unknown: 'проверить не удалось' };
  const sitemap = { present: 'обнаружен XML sitemap', missing: 'файл отсутствует',
    invalid: 'формат не распознан', unknown: 'проверить не удалось' };

  async function refresh() {
    const reports = await api('site-health/' + project.id);
    history.replaceChildren(...reports.map((report, index) => {
      const card = element('details');
      card.open = index === 0;
      card.append(element('summary', [new Date(report.created).toLocaleString(),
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
    label, scan, statusLine, history
  ]);
  await refresh();
});
