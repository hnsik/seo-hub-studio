'use strict';

$('indexing').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const target = element('input');
  target.placeholder = 'https://example.com/ или sc-domain:example.com';
  target.value = project.base;
  const url = element('input');
  url.type = 'url';
  url.placeholder = 'https://example.com/guide.html';
  if (project.base) {
    try { url.value = new URL(state.slug ? state.slug + '.html' : '', project.base).href; } catch (_) { /* Ошибка ввода проверяется сервером. */ }
  }
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const submit = element('button', 'Запросить статус', 'primary');
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');

  function label(caption, input) {
    const wrapper = element('label', caption);
    wrapper.append(input);
    return wrapper;
  }

  async function refresh() {
    const records = await api('indexing/' + project.id);
    list.replaceChildren(...records.map((item, index) => {
      const card = element('details');
      card.open = index === 0;
      const fields = item.report;
      card.append(element('summary', `${item.url} · ${fields.coverageState || fields.verdict || 'Статус неизвестен'}`));
      card.append(element('small', `${item.property} · ${new Date(item.created).toLocaleString()}`));
      for (const [key, caption] of [
        ['verdict', 'Результат Google'], ['indexingState', 'Индексирование'],
        ['robotsTxtState', 'robots.txt'], ['pageFetchState', 'Получение страницы'],
        ['lastCrawlTime', 'Последний обход'], ['googleCanonical', 'Canonical по версии Google'],
        ['userCanonical', 'Указанный canonical'], ['crawledAs', 'Тип робота']
      ]) if (fields[key]) card.append(element('p', caption + ' · ' + fields[key]));
      if (fields.sitemaps.length) card.append(element('p', 'Sitemap · ' + fields.sitemaps.join(', ')));
      return card;
    }));
    if (!records.length) list.append(element('p', 'Запросов к индексу пока нет.'));
  }
  submit.onclick = async () => {
    submit.disabled = true;
    statusLine.textContent = 'Запрашиваем Search Console…';
    try {
      await api('indexing/inspect', { id: project.id, url: url.value, property: target.value, token: token.value });
      await refresh();
      statusLine.textContent = 'Результат сохранён.';
    } catch (error) { statusLine.textContent = error.message; }
    finally { submit.disabled = false; token.value = ''; }
  };
  const diagnostics = element('button', 'Диагностика индексации');
  diagnostics.onclick = action(async () => {
    token.value = '';
    await openIndexDiagnostics();
  });
  dialog('Индекс Google', [
    diagnostics,
    element('small', 'Google возвращает сведения о версии страницы в своём индексе. Для текущего состояния сайта запустите проверку опубликованного URL.'),
    label('Ресурс Search Console', target), label('Проверяемый URL', url),
    label('OAuth Access Token', token), submit, statusLine, list
  ]);
  $('dialog').addEventListener('close', () => { token.value = ''; }, { once: true });
  await refresh();
});

async function openIndexDiagnostics() {
  await save();
  const project = state.project;
  if (!project) return;
  const context = {id: project.id, revision: project.revision};
  const report = await api('indexing/diagnostics', context);
  const names = {fact: 'Факты', risk: 'Предположения', unknown: 'Нет данных', info: 'Сведения'};
  const filter = element('select');
  filter.setAttribute('aria-label', 'Тип наблюдения');
  filter.add(new Option('Все наблюдения', ''));
  for (const [key, label] of Object.entries(names)) {
    filter.add(new Option(label + ' · ' + (report.totals[key] || 0), key));
  }
  const search = element('input');
  search.type = 'search';
  search.placeholder = 'Название или URL';
  search.setAttribute('aria-label', search.placeholder);
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');
  const controls = element('div', undefined, 'segments');
  const download = element('button', 'Скачать все наблюдения CSV');
  controls.append(search, filter, download);
  download.onclick = async () => {
    download.disabled = true;
    try {
      const data = await api('indexing/diagnostics-csv', context);
      const link = element('a');
      link.href = URL.createObjectURL(data);
      link.download = 'index-diagnostics.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } catch (error) { statusLine.textContent = error.message; }
    finally { download.disabled = false; }
  };

  function update() {
    list.replaceChildren();
    const needle = search.value.trim().toLocaleLowerCase();
    for (const row of report.pages) {
      if (![row.name, row.page, row.url].some(text => text.toLocaleLowerCase().includes(needle))) continue;
      const checks = row.checks.filter(c => !filter.value || c.kind === filter.value);
      if (filter.value && !checks.length) continue;
      const detail = element('details');
      detail.open = !list.childElementCount;
      detail.append(element('summary', row.page + ' · ' + row.name));
      if (row.url) detail.append(element('small', row.url));
      detail.append(element('p', 'Canonical · ' + (row.canonical.join(', ') || 'нет') +
        ' · Sitemap · ' + (row.sitemap ? 'есть' : 'нет') + ' · Noindex · ' + (row.noindex ? 'да' : 'нет')));
      detail.append(element('p', 'Входящие страницы · ' + (row.incoming.join(', ') || 'нет') +
        '. Из кнопок и списков на индексируемых страницах · ' + (row.contextual.join(', ') || 'нет') + '.'));
      if (row.enabled) detail.append(element('small', row.reachable ? 'Доступна с главной' : 'Нет пути с главной'));
      for (const entry of checks) {
        const info = element('article', undefined, 'link-entry');
        const time = entry.date ? ' · ' + new Date(entry.date).toLocaleString('ru') : '';
        info.append(element('small', names[entry.kind] + ' · ' + entry.source + time),
          element('div', entry.message));
        if (entry.action) info.append(element('strong', entry.action));
        detail.append(info);
      }
      const edit = element('button', 'Открыть ' + row.page);
      edit.onclick = () => {
        if (state.project.id !== context.id || state.project.revision !== context.revision) {
          statusLine.textContent = 'Версия изменилась. Откройте диагностику заново.';
          return;
        }
        $('dialog').close();
        open(state.project, row.page === 'index.html' ? '' : row.page.slice(0, -5));
      };
      detail.append(edit);
      list.append(detail);
    }
    statusLine.textContent = 'Версия ' + report.revision + ' · Страниц показано ' +
      list.childElementCount + ' из ' + report.pages.length;
  }
  search.oninput = filter.onchange = update;
  update();
  dialog('Диагностика индексации', [
    element('small', 'Проверены файлы текущего экспорта и последние сохранённые ответы для точных URL. Новых сетевых запросов нет. Факт в отчёте сам по себе не устанавливает причину отсутствия страницы в поиске. Здесь проверяется синтаксис. В отчёт включены ошибки запуска из сохранённых замеров скорости этой версии.'),
    controls, statusLine, list
  ]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), {once: true});
}
