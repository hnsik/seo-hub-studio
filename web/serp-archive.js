'use strict';

$('serp-archive').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const fields = {};
  const metadata = element('div', undefined, 'geo-fields');
  const history = element('div', undefined, 'geo-fields');
  const resultFilters = element('div', undefined, 'segments');
  const detail = element('div', undefined, 'serp-detail');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const dates = new Date();
  const today = new Date(dates - dates.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const engines = {google: 'Google', yandex: 'Яндекс', bing: 'Bing'};
  const devices = {desktop: 'десктоп', mobile: 'смартфон', tablet: 'планшет'};
  const kinds = {organic: 'Органические', ad: 'Реклама', feature: 'Специальные блоки', other: 'Прочие'};
  let offset = 0;
  let listingRequest = 0;
  let detailRequest = 0;

  function label(title, control) {
    control.setAttribute('aria-label', title);
    const field = element('label', title);
    field.append(control);
    return field;
  }

  for (const [key, title, hint, limit, options] of [
    ['engine', 'Поисковая система', '', 12, engines],
    ['query', 'Поисковый запрос', '', 500],
    ['geo', 'Регион поиска', 'BR · São Paulo', 120],
    ['language', 'Код языка', 'pt-BR', 24],
    ['device', 'Устройство', '', 10, devices],
    ['day', 'Дата снимка', '', 10],
    ['source', 'Источник снимка', 'Ручной снимок', 180]
  ]) {
    const input = element(options ? 'select' : 'input');
    if (options) input.replaceChildren(...Object.entries(options).map(([key, text]) => new Option(text, key)));
    else {
      input.type = key === 'day' ? 'date' : 'text';
      input.placeholder = hint;
      input.maxLength = limit;
    }
    input.required = true;
    fields[key] = input;
    metadata.append(label(title, input));
  }
  fields.day.value = today;
  fields.language.value = project.lang;
  fields.source.value = 'Ручной снимок';

  const positions = element('textarea');
  positions.rows = 4;
  positions.maxLength = 132000;
  positions.placeholder = '1 | https://example.org/guide.html | organic | Guide';
  const screenshot = element('input');
  screenshot.type = 'file';
  screenshot.accept = 'image/png,image/jpeg,image/webp';
  const submit = element('button', 'Сохранить снимок выдачи', 'primary');
  const add = element('details');
  add.append(element('summary', 'Добавить наблюдение'), metadata,
    label('Таблица результатов (до 50 строк)', positions),
    element('small', 'Позиция | URL | тип | заголовок. Типы: organic, ad, feature, other.'),
    label('Изображение снимка', screenshot), submit);
  add.open = true;

  const search = element('input');
  search.type = 'search';
  search.maxLength = 500;
  const apply = element('button', 'Найти в архиве');
  const picker = element('select');
  history.append(label('Поиск по запросу', search), apply, label('Сохранённый снимок', picker));
  function showError(error) { feedback.textContent = error.message; }

  function render(record) {
    detail.replaceChildren(element('h3', record.query),
      element('p', [engines[record.engine], record.geo, record.language, devices[record.device],
        record.day, record.source].join(' · ')));
    if (record.image_type) {
      const url = '/api/serp-archive/image/' + record.id + '?id=' + encodeURIComponent(project.id);
      const image = element('img');
      image.alt = 'Снимок выдачи по запросу «' + record.query + '»';
      image.src = url;
      const download = element('a', 'Скачать изображение');
      download.href = url;
      download.download = 'serp-' + record.day + '.' + record.image_type;
      detail.append(image, download);
    }
    if (!record.results.length) return;
    detail.append(element('p', Object.entries(record.types).map(([kind, count]) => kinds[kind] + ' ' + count).join(' · ')));
    const domains = Object.entries(record.organic_domains);
    if (domains.length) detail.append(element('p', 'Органические домены: ' +
      domains.map(([domain, count]) => domain + ' (' + count + ')').join(', ')));
    const grid = element('table');
    const head = grid.createTHead().insertRow();
    for (const title of ['Позиция', 'Тип', 'Адрес', 'Заголовок']) {
      const cell = element('th', title);
      cell.scope = 'col';
      head.append(cell);
    }
    const body = grid.createTBody();
    for (const row of record.results) {
      const line = body.insertRow();
      for (const value of [row.position, kinds[row.kind], row.url, row.title || '—']) {
        line.insertCell().textContent = value;
      }
    }
    const table = element('div', undefined, 'rank-results');
    table.append(grid);
    detail.append(table);
    if (record.comparison) {
      const comparison = element('details');
      comparison.append(element('summary', 'Изменения органических URL с ' + record.comparison.day));
      const list = element('ul');
      for (const row of record.comparison.changes) {
        list.append(element('li', `${row.url} · ${row.before ?? 'нет в списке'} → ${row.after ?? 'нет в списке'}`));
      }
      comparison.append(list.childElementCount ? list : element('p', 'Наблюдаемые позиции совпадают.'));
      detail.append(comparison);
    }
    const period = element('details', undefined, 'study-options');
    const start = element('input');
    start.type = 'date';
    start.max = record.day;
    const run = element('button', 'Построить отчёт');
    const bar = element('div', undefined, 'geo-fields');
    bar.append(label('Начало периода', start), run);
    const output = element('div');
    period.append(element('summary', 'Динамика доменов до ' + record.day), bar,
      element('small', 'Одинаковые запрос, поисковик, регион, язык, устройство и источник. Для домена берётся лучшая органическая позиция в каждой таблице. Прочерк означает отсутствие в выборке.'), output);
    run.onclick = async () => {
      run.disabled = true;
      try {
        const report = await api('serp-archive/period', {id: project.id, snapshot: record.id, start: start.value});
        const grid = element('table');
        const head = grid.createTHead().insertRow();
        const columns = [['domain', 'Домен'], ['before', 'Начало'], ['after', 'Конец'], ['delta', 'Рост'],
          ['best', 'Лучшая'], ['appearances', 'Снимков'], ['top10', 'В топ-10'], ['first_seen', 'Впервые'],
          ['last_seen', 'Последний раз'], ['leader', 'Лидер в конце периода']];
        const scope = [record.query, record.engine, record.geo, record.language, record.device, record.source,
          report.start, report.end, report.count];
        const csv = [['Запрос','Система','Регион','Язык','Устройство','Источник','С','По','Наблюдений',
          ...columns.map(([,title]) => title)]];
        for (const [,title] of columns) head.append(element('th', title));
        const body = grid.createTBody();
        for (const item of report.rows) {
          const row = body.insertRow();
          const values = columns.map(([key]) => item[key] ?? '');
          for (const value of values) row.insertCell().textContent = value === '' ? '—' : value;
          csv.push([...scope, ...values]);
        }
        const scroll = element('div', undefined, 'geo-table');
        scroll.append(grid);
        output.replaceChildren(element('p', report.start + ' — ' + report.end + ' · снимков ' + report.count +
          ' · дней ' + report.days + ' · доменов ' + report.rows.length),
          element('p', Object.entries(report.types).map(([kind, count]) => kinds[kind] + ' ' + count).join(' · ')),
          studyCSV('Скачать динамику CSV', 'serp-domains.csv', csv), scroll);
      } catch (error) { output.textContent = error.message; }
      finally { run.disabled = false; }
    };
    detail.append(period);
    if (domains.length) {
      const queue = element('button', 'Подготовить исследование URL');
      queue.onclick = async () => {
        const closed = new Promise(resolve => $('dialog').addEventListener('close', resolve, {once: true}));
        $('dialog').close();
        await closed;
        try { await competitorPanel(record); } catch (error) { status(error.message, true); }
      };
      detail.append(queue, element('small', 'В список попадут только органические результаты этого снимка. Адреса можно убрать до отправки запросов.'));
    }
  }

  async function showDetail() {
    const request = ++detailRequest;
    detail.replaceChildren();
    if (!picker.value) return;
    const record = await api('serp-archive/detail', {id: project.id, snapshot: picker.value});
    if (request === detailRequest) render(record);
  }

  async function refresh(position = 0, selected = '') {
    const request = ++listingRequest;
    detailRequest++;
    offset = position;
    const result = await api('serp-archive/list', {id: project.id, query: search.value.trim(), offset});
    if (request !== listingRequest) return;
    picker.replaceChildren(...result.items.map((row) => new Option(
      [row.day, row.query, engines[row.engine], row.geo, devices[row.device], row.source].join(' · '), row.id)));
    if (!result.items.length) picker.add(new Option('Снимков нет', ''));
    if (selected) {
      if (!result.items.some(row => row.id === selected.id)) {
        picker.add(new Option([selected.day, selected.query, engines[selected.engine], selected.geo,
          devices[selected.device], selected.source].join(' · '), selected.id), 0);
      }
      picker.value = selected.id;
    }
    picker.disabled = !result.items.length;
    resultFilters.replaceChildren();
    if (result.total > 20) {
      for (const [title, delta, disabled] of [['Назад', -20, !offset], ['Далее', 20, offset + 20 >= result.total]]) {
        const button = element('button', title);
        button.disabled = disabled;
        button.onclick = () => refresh(offset + delta).catch(showError);
        resultFilters.append(button);
      }
    }
    if (!result.total) detail.replaceChildren();
    else await showDetail();
  }

  function encode(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',', 2)[1]);
      reader.onerror = () => reject(Error('Не удалось прочитать снимок.'));
      reader.readAsDataURL(file);
    });
  }

  submit.onclick = async () => {
    if (!Object.values(fields).every((input) => input.reportValidity())) return;
    submit.disabled = true;
    try {
      const data = Object.fromEntries(Object.entries(fields).map(([key, input]) => [key, input.value.trim()]));
      const file = screenshot.files[0];
      let image = '';
      if (file) {
        if (file.size > 8 * 1024 * 1024) throw Error('Снимок не должен превышать 8 МиБ.');
        const bitmap = await createImageBitmap(file).catch(() => { throw Error('Не удалось открыть изображение.'); });
        const tooLarge = bitmap.width > 8192 || bitmap.height > 8192 || bitmap.width * bitmap.height > 32_000_000;
        bitmap.close();
        if (tooLarge) throw Error('Уменьшите изображение до 8192 px по каждой стороне и 32 мегапикселей.');
        image = await encode(file);
      }
      const saved = await api('serp-archive/add', {id: project.id, ...data, results: positions.value, image});
      screenshot.value = positions.value = search.value = '';
      add.open = false;
      await refresh(0, saved);
      feedback.textContent = 'Снимок сохранён.';
    } catch (error) { showError(error); }
    finally { submit.disabled = false; }
  };
  picker.onchange = () => showDetail().catch(showError);
  apply.onclick = () => refresh().catch(showError);
  search.onkeydown = (event) => { if (event.key === 'Enter') apply.click(); };
  dialog('Снимки выдачи', [add, feedback, history, resultFilters, detail]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    listingRequest++;
    detailRequest++;
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
  await refresh();
});
