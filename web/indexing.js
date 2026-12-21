'use strict';

$('indexing').onclick = action(async () => {
  await save();
  const project = state.project;
  if (!project) return;
  const target = element('input');
  target.placeholder = 'https://example.com/ или sc-domain:example.com';
  target.value = project.base ? project.base.replace(/\/+$/, '') + '/' : '';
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
      if (fields.sitemaps?.length) card.append(element('p', 'Sitemap · ' + fields.sitemaps.join(', ')));
      return card;
    }));
    if (!records.length) list.append(element('p', 'Запросов к индексу пока нет.'));
  }
  const section = element('section', undefined, 'index-monitor');
  const batch = element('button', 'Проверить выбранные');
  const stop = element('button', 'Остановить после текущего URL');
  const choices = element('div', undefined, 'deployments');
  const all = element('button', 'Выбрать доступные');
  const clear = element('button', 'Снять выбор');
  const cost = element('p');
  const filters = element('div', undefined, 'segments');
  const stats = element('small');
  const context = {id: project.id, revision: project.revision};
  const changes = {new: 'Новая проблема', observed: 'Обнаружено', resolved: 'Устранено',
    changed: 'Изменилось', ongoing: 'Сохраняется', unknown: 'Нет новых данных'};
  let rows = [];
  let busy = false;
  let stopped = false;
  let generation = 0;
  const selected = () => rows.filter(item => item.check.checked);
  const when = value => new Date(value).toLocaleString('ru');
  function updateBatch() {
    const count = selected().length;
    cost.textContent = 'Выбрано страниц — ' + count + '. Запросов к URL Inspection API — до ' + count + '.';
    batch.disabled = busy || !count;
    stop.hidden = !busy;
    for (const control of [target, token, url, submit, all, clear, diagnostics]) control.disabled = busy;
    for (const {check, row} of rows) check.disabled = busy || !row.eligible;
  }
  for (const control of [all, clear]) control.onclick = () => {
    for (const {check, row} of rows) check.checked = control === all && row.eligible;
    updateBatch();
  };
  filters.append(all, clear, batch, stop);
  section.append(element('h3', 'Монитор индекса'), stats,
    element('small', 'Сравниваются два последних ответа для того же URL и ресурса. Сведения старше семи дней помечаются как устаревшие. Страницы с noindex пропускаются.'),
    choices, cost, filters);

  async function refreshMonitor() {
    const stamp = ++generation;
    rows = [];
    choices.replaceChildren();
    updateBatch();
    const result = await api('indexing/monitor', {...context, property: target.value});
    if (stamp !== generation) return;
    if (!target.value.trim()) target.value = result.property;
    rows = result.pages.map(row => {
      const card = element('article', undefined, 'link-entry');
      const check = element('input');
      check.type = 'checkbox';
      check.onchange = updateBatch;
      const heading = element('label', undefined, 'index-selection');
      heading.append(check, element('strong', row.page));
      card.append(heading, element('small', row.url || 'Сохраните публичный адрес в настройках проекта.'));
      if (!row.enabled) card.append(element('small', 'Исключена из индекса'));
      else if (row.url && !row.eligible) card.append(element('small', 'Проверьте ресурс Search Console для этой страницы.'));
      if (row.failure) card.append(element('strong', row.failure.message + ' · ' + when(row.failure.created)));
      if (row.created) {
        const info = [row.verdict, row.coverage].filter(Boolean).join(' · ') || 'Нет оценки Google';
        card.append(element('div', (row.failure ? 'Последний ответ · ' : '') + info),
          element('small', (row.stale ? 'Устарело · ' : '') +
            (row.previous ? when(row.previous) + ' → ' : '') + when(row.created)));
        for (const issue of row.issues) {
          const detail = [issue.before, issue.after].filter(Boolean);
          if (detail.length === 2 && detail[0] === detail[1]) detail.pop();
          card.append(element('div', changes[issue.state] + ' · ' + issue.label + ' · ' + detail.join(' → ')));
        }
      } else card.append(element('small', 'Нет сохранённого результата'));
      choices.append(card);
      return {row, check};
    });
    const active = result.pages.filter(row => row.eligible);
    stats.textContent = 'Доступно для проверки — ' + active.length + '. Свежих ответов — ' +
      active.filter(row => row.created && !row.stale && !row.failure).length + '.';
    updateBatch();
  }
  target.oninput = () => {
    generation++;
    rows = [];
    choices.replaceChildren();
    stats.textContent = 'Завершите ввод ресурса для обновления списка.';
    updateBatch();
  };
  target.onchange = () => refreshMonitor().catch(error => { statusLine.textContent = error.message; });
  stop.onclick = () => { stopped = true; stop.disabled = true; };

  async function requestInspections(items) {
    if (busy || !items.length) return;
    if (!token.value.trim()) {
      statusLine.textContent = 'Введите OAuth-токен Google.';
      token.focus();
      return;
    }
    const scope = target.value;
    if (items[0].page && !confirm('Проверить выбранные страницы? Максимум запросов к Google — ' +
      items.length + '. При первой ошибке проверка остановится.')) return;
    busy = true;
    stopped = false;
    stop.disabled = false;
    updateBatch();
    let done = 0;
    try {
      for (const item of items) {
        if (stopped || !$('dialog').open || !section.isConnected) break;
        statusLine.textContent = 'Проверяем ' + item.url + ' · ' + (done + 1) + ' из ' + items.length;
        await api('indexing/inspect', {...context, ...item, property: scope, token: token.value});
        done++;
      }
      statusLine.textContent = (done < items.length ? 'Остановлено. ' : '') +
        'Сохранено результатов — ' + done + ' из ' + items.length + '.';
    } catch (error) {
      statusLine.textContent = error.message + ' Сохранено результатов — ' + done + ' из ' + items.length + '.';
    } finally {
      token.value = '';
      try {
        if (section.isConnected && $('dialog').open) await Promise.all([refresh(), refreshMonitor()]);
      } catch (error) { statusLine.textContent += ' ' + error.message; }
      busy = false;
      updateBatch();
    }
  }
  submit.onclick = () => requestInspections([{url: url.value}]);
  batch.onclick = () => requestInspections(selected().map(({row}) => ({url: row.url, page: row.page})));
  const diagnostics = element('button', 'Диагностика индексации');
  diagnostics.onclick = action(async () => {
    token.value = '';
    await openIndexDiagnostics();
  });
  dialog('Индекс Google', [
    diagnostics,
    element('small', 'Google возвращает сведения о версии страницы в своём индексе. Для текущего состояния сайта запустите проверку опубликованного URL.'),
    label('Ресурс Search Console', target), label('Проверяемый URL', url),
    label('OAuth Access Token', token), submit, statusLine, section, element('h3', 'История запросов'), list
  ]);
  $('dialog').addEventListener('close', () => { stopped = true; token.value = ''; }, { once: true });
  await Promise.all([refresh(), refreshMonitor()]);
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
