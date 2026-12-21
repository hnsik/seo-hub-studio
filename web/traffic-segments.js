'use strict';

function trafficSegments(id, from, until) {
  const groups = {
    source: 'Источник и канал', country: 'Страна', device: 'Устройство',
    campaign: 'Кампания сеанса', outbound: 'Исходящие клики по UTM'
  };
  const labels = {
    sessionSource: 'Источник', sessionMedium: 'Канал', sessionCampaignName: 'Кампания',
    country: 'Страна', deviceCategory: 'Устройство', sessions: 'Сеансы',
    organic_sessions: 'Органические сеансы', views: 'Просмотры', outbound_clicks: 'Исходящие клики',
    links: 'Ссылки проекта', pages: 'Страницы'
  };
  const form = element('div', undefined, 'geo-fields');
  const source = element('select');
  source.add(new Option('Файл CSV', 'csv'));
  source.add(new Option('Google Analytics 4', 'ga4'));
  const group = element('select');
  for (const [key, title] of Object.entries(groups)) group.add(new Option(title, key));
  const start = element('input');
  const end = element('input');
  start.type = end.type = 'date';
  start.value = from;
  end.value = until;
  const target = element('input');
  target.inputMode = 'numeric';
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  function field(title, input) {
    const label = element('label', title);
    label.append(input);
    return label;
  }
  const fileField = field('Агрегированные данные CSV', file);
  const targetField = field('ID ресурса GA4', target);
  const tokenField = field('OAuth Access Token', token);
  form.append(field('Источник данных', source), field('Группировка трафика', group),
    field('Начало', start), field('Конец', end), fileField, targetField, tokenField);
  const help = element('small');
  const status = element('p');
  status.setAttribute('role', 'status');
  const actions = element('div', undefined, 'segments');
  const load = element('button', 'Импортировать CSV', 'primary');
  const sample = element('button', 'Скачать образец');
  const back = element('button', 'К дневным отчётам');
  actions.append(load, sample, back);
  const history = element('select');
  const historyField = field('Сохранённые отчёты', history);
  const heading = element('h3');
  const totals = element('div', undefined, 'traffic-totals');
  const note = element('small');
  const controls = element('div', undefined, 'segments');
  const search = element('input');
  search.type = 'search';
  search.placeholder = 'Поиск в отчёте';
  search.setAttribute('aria-label', search.placeholder);
  const download = element('button', 'Скачать отчёт CSV');
  const remove = element('button', 'Удалить отчёт');
  controls.append(search, download, remove);
  const output = element('div', undefined, 'geo-table');
  const result = element('section', undefined, 'traffic-result');
  result.append(heading, totals, note, controls, output);
  result.hidden = true;
  const panel = element('section', undefined, 'traffic-panel');
  panel.append(form, help, actions, status, historyField, result);
  let current = null;
  let busy = false;
  function sync() {
    const csv = source.value === 'csv';
    fileField.hidden = sample.hidden = !csv;
    tokenField.hidden = targetField.hidden = csv;
    load.textContent = csv ? 'Импортировать CSV' : 'Загрузить из GA4';
    help.textContent = (csv
      ? 'Выберите CSV в UTF-8 с запятыми по образцу. Замените пример своими итогами за выбранный период. Пустая ячейка означает отсутствие данных.'
      : 'Нужна область analytics.readonly. Для исходящих кликов включите их сбор в GA4. Токен используется только для этого запроса.') +
      ' До 250 групп. Укажите только агрегированные данные без контактов и идентификаторов посетителей.';
    if (group.value === 'outbound') help.textContent += ' Переходы объединяются по пяти UTM. Остальные параметры адресов отбрасываются.';
  }
  function request(action, data = {}) {
    return api('analytics/segments/' + action, {id, ...data});
  }
  async function run(task) {
    if (busy) return;
    busy = true;
    status.textContent = 'Загрузка…';
    const inputs = panel.querySelectorAll('input,select,button');
    for (const input of inputs) input.disabled = true;
    try {
      status.textContent = await task() || '';
    } catch (error) {
      status.textContent = error.message;
      if (current) history.value = current.id;
    } finally {
      for (const input of inputs) input.disabled = false;
      history.disabled = !history.options.length;
      busy = false;
    }
  }
  function name(report) {
    const provider = report.provider === 'ga4' ? 'GA4 · ' + report.target : 'CSV';
    return groups[report.group] + ' · ' + provider + ' · ' + report.start + ' — ' + report.end;
  }
  function saveFile(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = element('a');
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  function valueText(value) {
    if (Array.isArray(value)) return value.join(', ') || '—';
    if (typeof value === 'number') return value.toLocaleString('ru');
    return value || '—';
  }
  function displayRows() {
    const needle = search.value.trim().toLocaleLowerCase();
    const rows = current.rows.filter(row => Object.values(row).some(value =>
      valueText(value).toLocaleLowerCase().includes(needle)));
    if (!rows.length) {
      output.replaceChildren(element('p', needle ? 'Совпадений нет.' : 'Источник вернул пустой результат.'));
      return;
    }
    const table = element('table');
    table.setAttribute('aria-label', 'Группы трафика');
    const header = table.createTHead().insertRow();
    const keys = Object.keys(rows[0]);
    for (const key of keys) {
      const cell = element('th', labels[key] ?? key);
      cell.scope = 'col';
      header.append(cell);
    }
    const body = table.createTBody();
    for (const row of rows) {
      const line = body.insertRow();
      for (const key of keys) line.insertCell().textContent = valueText(row[key]);
    }
    output.replaceChildren(table);
    output.scrollTop = 0;
  }
  function show(report) {
    current = report;
    result.hidden = !current;
    if (!current) return;
    heading.textContent = name(report);
    history.value = report.id;
    totals.replaceChildren();
    for (const [key, value] of Object.entries(report.totals)) {
      const item = element('div');
      item.append(element('small', labels[key]), element('strong', valueText(value)));
      totals.append(item);
    }
    note.textContent = 'Итоги и CSV включают весь отчёт. Прочерк в итогах означает неполные данные.';
    if (report.group === 'outbound') {
      note.textContent += ' Сверка с сохранённой версией ' + report.revision +
        '. Мест с UTM без группы в отчёте · ' + report.unmatched + '. Пропущено адресов · ' + report.skipped +
        '. Совпадение меток не позволяет отнести клик к конкретной кнопке. Строка без меток не сопоставляется.';
    }
    search.value = '';
    displayRows();
  }
  async function refresh(rows, selected) {
    history.replaceChildren(...rows.map(row =>
      new Option(name(row) + ' · ' + new Date(row.fetched).toLocaleString('ru'), row.id)));
    historyField.hidden = !rows.length;
    if (selected) show(selected);
    else show(rows.length ? await request('open', {report: rows[0].id}) : null);
  }
  group.onchange = source.onchange = () => { token.value = ''; file.value = ''; sync(); };
  search.oninput = displayRows;
  history.onchange = () => run(async () => show(await request('open', {report: history.value})));
  back.onclick = () => { token.value = ''; $('analytics').click(); };
  sample.onclick = () => run(async () => saveFile(await request('sample', {group: group.value}),
    'sample-' + group.value + '.csv'));
  download.onclick = () => run(async () => saveFile(await request('export',
    {report: current.id, revision: current.revision}), 'traffic-' + current.group + '.csv'));
  remove.onclick = () => {
    if (!confirm('Удалить выбранный отчёт из этого проекта?')) return;
    run(async () => {
      const rows = await request('delete', {report: current.id, confirmed: true});
      show(null);
      await refresh(rows);
      return 'Отчёт удалён.';
    });
  };
  load.onclick = () => run(async () => {
    const options = {provider: source.value, group: group.value, start: start.value, end: end.value};
    if (source.value === 'csv') {
      const selected = file.files[0];
      if (!selected || selected.size > 512 * 1024) throw Error('Выберите CSV до 512 КиБ.');
      try { options.content = new TextDecoder('utf-8', {fatal: true}).decode(await selected.arrayBuffer()); }
      catch { throw Error('Не удалось прочитать CSV в UTF-8.'); }
    } else {
      options.target = target.value;
      options.token = token.value;
      token.value = '';
    }
    const report = await request('load', options);
    await refresh(await request('history'), report);
    file.value = '';
    return 'Сохранено групп · ' + report.rows.length;
  });
  sync();
  dialog('Источники, просмотры и UTM', [panel]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    token.value = '';
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
  run(async () => {
    await refresh(await request('history'));
    return current ? 'Доступно до 30 последних отчётов проекта.' : 'У проекта пока нет групповых отчётов.';
  });
}
