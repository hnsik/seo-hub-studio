'use strict';

function gamePageNavigation(navigation, offset, total, load) {
  navigation.replaceChildren();
  for (const [title, delta, disabled] of [['Назад', -30, !offset], ['Далее', 30, offset + 30 >= total]]) {
    const button = element('button', title);
    button.disabled = disabled;
    button.onclick = () => load(offset + delta);
    navigation.append(button);
  }
}

async function gameDiscoveryView(view, label, run, showCount, draft) {
  const developer = element('input');
  developer.maxLength = 160;
  const url = element('input');
  url.type = 'url';
  url.maxLength = 500;
  const add = element('button', 'Добавить источник');
  const feed = element('select');
  const scope = element('select');
  scope.add(new Option('Новые', 'new'));
  scope.add(new Option('Все записи лент', 'all'));
  const scan = element('button', 'Проверить ленту');
  scan.disabled = true;
  const interval = element('select');
  for (const [hours, title] of [[0, 'Вручную'], [6, 'Раз в 6 часов'], [24, 'Раз в сутки'], [168, 'Раз в неделю']]) {
    interval.add(new Option(title, hours));
  }
  const schedule = element('button', 'Сохранить расписание');
  interval.disabled = schedule.disabled = true;
  const file = element('input');
  file.type = 'file';
  file.accept = '.rss,.atom,.xml,.json,application/rss+xml,application/atom+xml,application/xml,application/feed+json,application/json';
  const upload = element('button', 'Импортировать ленту');
  file.disabled = upload.disabled = true;
  const info = element('p');
  const status = element('p');
  status.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');
  const navigation = element('div', undefined, 'segments');
  const controls = element('div', undefined, 'geo-fields');
  controls.append(label('Разработчик ленты', developer), label('Публичная лента RSS, Atom или JSON Feed', url), add,
    label('Источник релизов', feed), label('Записи лент', scope), scan,
    label('Проверять ленту при запущенной Studio', interval), schedule, label('Файл ленты UTF-8', file), upload);
  view.append(element('h3', 'Новые релизы'),
    element('p', 'Добавьте публичную HTTPS-ленту разработчика, которую разрешено использовать.'),
    controls, status, info, list, navigation);

  let request = 0;
  let pending = false;
  function runWrite(work) {
    if (pending) return;
    pending = true;
    add.disabled = scan.disabled = feed.disabled = scope.disabled = interval.disabled = schedule.disabled = true;
    file.disabled = upload.disabled = true;
    status.textContent = '';
    run(async () => {
      try { await work(); }
      finally {
        pending = false;
        add.disabled = feed.disabled = scope.disabled = false;
        scan.disabled = interval.disabled = schedule.disabled = !feed.value;
        file.disabled = upload.disabled = !feed.value;
      }
    });
  }

  async function refresh(offset = 0, selected = feed.value) {
    const sequence = ++request;
    const params = new URLSearchParams({ scope: scope.value, feed: selected, offset: String(offset) });
    const data = await api('games/discover?' + params);
    if (sequence !== request || !view.isConnected) return;
    if (offset && !data.items.length) return refresh(0, selected);
    showCount(data.new);
    feed.replaceChildren(new Option('Все источники', ''), ...data.feeds.map((source) =>
      new Option(`${source.developer} · ${source.url}`, source.id)));
    feed.value = selected;
    scan.disabled = interval.disabled = schedule.disabled = pending || !selected;
    file.disabled = upload.disabled = pending || !selected;
    const source = data.feeds.find((candidate) => candidate.id === selected);
    interval.value = source?.hours || 0;
    const lines = [];
    if (source?.checked) lines.push(`Последняя проверка: ${new Date(source.checked).toLocaleString('ru')}`);
    if (source?.due) lines.push(`Следующая проверка: ${new Date(source.due * 1000).toLocaleString('ru')}`);
    if (source?.error) lines.push(`Ошибка последней проверки: ${source.error}`);
    info.textContent = lines.join(' · ');
    list.replaceChildren();
    if (!data.items.length) list.append(element('p', 'Записей по выбранному фильтру пока нет.'));
    for (const entry of data.items) {
      const item = element('details');
      item.append(element('summary', [entry.name, entry.developer, entry.category].filter(Boolean).join(' · ')));
      if (entry.published) item.append(element('p', `Дата публикации в ленте: ${entry.published}`));
      if (entry.description) item.append(element('p', entry.description));
      const actions = element('div', undefined, 'geo-fields');
      for (const [title, href] of [['Запись у источника', entry.source], ['Материалы у источника', entry.media]]) {
        if (!href) continue;
        const link = element('a', title);
        link.href = href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        actions.append(link);
      }
      if (entry.reviewed) {
        actions.append(element('span', entry.game ? 'Карточка создана' : 'Просмотрено'));
      } else {
        const create = element('button', 'Подготовить карточку');
        create.onclick = () => { if (!pending) draft(entry); };
        const review = element('button', 'Отметить просмотренным');
        review.onclick = () => runWrite(async () => {
          await api('games/review', { discovery: entry.id });
          await refresh(offset);
        });
        actions.append(create, review);
      }
      item.append(actions);
      list.append(item);
    }
    gamePageNavigation(navigation, offset, data.total, (page) => { if (!pending) run(() => refresh(page)); });
  }

  add.onclick = () => runWrite(async () => {
    const saved = await api('games/feed', { developer: developer.value, url: url.value });
    developer.value = url.value = '';
    await refresh(0, saved.id);
    status.textContent = 'Источник добавлен.';
  });
  scan.onclick = () => runWrite(async () => {
    const report = await api('games/scan', { feed: feed.value });
    await refresh();
    status.textContent = `Новых записей: ${report.added}. Прочитано из ленты: ${report.observed}.`;
  });
  schedule.onclick = () => runWrite(async () => {
    await api('games/schedule', { feed: feed.value, hours: Number(interval.value) });
    await refresh();
    status.textContent = 'Расписание сохранено.';
  });
  upload.onclick = () => runWrite(async () => {
    if (!file.files.length) throw Error('Выберите файл ленты RSS, Atom или JSON Feed в UTF-8.');
    const params = new URLSearchParams({ feed: feed.value });
    const report = await api('games/import-feed?' + params, file.files[0], true);
    file.value = '';
    await refresh();
    status.textContent = `Новых записей: ${report.added}. Прочитано из файла: ${report.observed}.`;
  });
  feed.onchange = scope.onchange = () => run(() => refresh());
  await refresh();
}

async function gameMonitorView(view, game, label, run) {
  const dataset = element('select');
  const query = element('input');
  query.maxLength = 240;
  const metric = element('select');
  metric.add(new Option('Абсолютная частотность', 'volume'));
  metric.add(new Option('Относительный индекс интереса', 'interest'));
  const period = element('select');
  for (const days of [7, 30, 90, 180, 365]) period.add(new Option(`${days} дней`, days));
  const follow = element('input');
  follow.type = 'checkbox';
  const apply = element('button', 'Сохранить и сравнить', 'primary');
  const controls = element('div', undefined, 'geo-fields');
  controls.append(label('Исследование GEO', dataset), label('Поисковый запрос игры', query),
    label('Показатель интереса', metric), label('Период', period),
    label('Отслеживать следующие импорты', follow), apply);
  const status = element('p');
  status.setAttribute('role', 'status');
  const output = element('div', undefined, 'deployments');
  const navigation = element('div', undefined, 'segments');
  view.append(element('h3', `История интереса · ${game.name}`), controls, element('small', 'Наблюдение учитывает новые импорты с тем же названием и источником. Сравниваются дневные значения отдельно по стране, региону, языку, поисковику, устройству и шкале.'), status, output, navigation);
  const endpoint = 'games/trends';
  const dimensions = (row) => [row.country, row.region, row.city, row.language, row.engine,
    row.device, row.source, row.scale || row.interest_scale].filter(Boolean).join(' · ');
  let pending = false;

  function show(data, offset = 0) {
    if (!view.isConnected) return;
    const report = data.report;
    output.replaceChildren();
    navigation.replaceChildren();
    if (!report) {
      status.textContent = data.datasets.length ? 'Выберите исследование и точный поисковый запрос.' : 'Добавьте данные в GEO Research.';
      return;
    }
    status.textContent = report.history_total ? `Наблюдений: ${report.history_total} · сопоставимых рядов: ${report.series_total}`
      : 'Для выбранного запроса и показателя наблюдений нет.';
    if (report.ambiguous) output.append(element('p', 'Дат с противоречивыми значениями: ' + report.ambiguous));
    if (report.changes.length) {
      const changes = element('details');
      changes.open = true;
      changes.append(element('summary', 'Изменения между периодами'));
      const [from, until, start, end] = report.windows;
      changes.append(element('p', `${from} — ${until} → ${start} — ${end}`));
      for (const row of report.changes) {
        const change = row.direction === 'up' ? 'Рост' : 'Снижение';
        changes.append(element('p', `${change} · ${dimensions(row)} · ${row.before} → ${row.after}`));
      }
      if (report.changes.length === 30) changes.append(element('p', 'Показаны первые 30 изменений.'));
      output.append(changes);
    }
    if (report.history.length) {
      const history = element('details');
      history.open = true;
      history.append(element('summary', `История наблюдений · ${report.history_total}`));
      for (const row of report.history) {
        const when = row.period_start ? `${row.period_start} — ${row.date}` : row.date;
        history.append(element('p', `${when} · ${dimensions(row)} · ${row.value}`));
      }
      output.append(history);
    }
    if (report.related.length) {
      const related = element('details');
      related.append(element('summary', `Связанные запросы · ${report.related_total}`));
      for (const row of report.related) related.append(element('p', `${row.query} · ${dimensions(row)} · ${row.date}`));
      if (report.related_total > report.related.length) related.append(element('p', 'Показаны первые 30 запросов.'));
      output.append(related);
    }
    if (report.history_total > 30) gamePageNavigation(navigation, offset, report.history_total, (page) => {
      if (!pending) run(async () => show(await read(page), page));
    });
  }

  function read(offset = 0) {
    return api(endpoint + '?' + new URLSearchParams({ game: game.id, offset: String(offset) }));
  }
  apply.disabled = true;
  const current = await read();
  dataset.add(new Option('Выберите исследование', ''));
  for (const option of current.datasets) dataset.add(new Option(option.name, option.id));
  const saved = current.settings;
  dataset.value = saved?.dataset || '';
  follow.checked = Boolean(saved?.follow_imports);
  query.value = saved?.query || game.name;
  metric.value = saved?.metric || 'volume';
  period.value = saved?.period || 30;
  apply.disabled = !dataset.value;
  dataset.onchange = () => { apply.disabled = pending || !dataset.value; };
  apply.onclick = () => run(async () => {
    apply.disabled = pending = true;
    try {
      const data = await api(endpoint, { game: game.id, dataset: dataset.value, query: query.value,
        metric: metric.value, period: Number(period.value), follow_imports: follow.checked });
      show(data);
    } finally {
      pending = false;
      apply.disabled = !dataset.value;
    }
  });
  show(current);
}
