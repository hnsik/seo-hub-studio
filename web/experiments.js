'use strict';

$('experiments').onclick = action(async () => {
  await save();
  const library = await api('library');
  const project = library.projects.find(item => item.id === state.project?.id);
  if (!project) return;
  const variants = library.projects.filter(item => item.id !== project.id && !item.archived);
  const [history, current] = await Promise.all([
    api('experiments/history', {id: project.id}), api('experiments/status', {})
  ]);
  const dimensions = {colors: 'Цвета', layout: 'Расположение блоков', fonts: 'Типографика',
    navigation: 'Навигация', images: 'Изображения', mobile: 'Мобильный интерфейс', speed: 'Скорость загрузки'};
  const metrics = {conversion: 'Конверсия в целевое действие', click: 'Доля посетителей с кликом',
    fast: 'Доля первых загрузок до 2,5 с включительно'};
  const messages = {small: 'Недостаточная выборка хотя бы в одной группе.',
    active: 'Период наблюдения ещё не завершён по UTC.',
    imbalance: 'Распределение существенно отклоняется от плана. Проверьте назначение групп.',
    uncertain: 'Интервал включает ноль. Различие не подтверждено.',
    a: 'Выше показатель варианта A.', b: 'Выше показатель варианта B.'};
  const fields = element('div', undefined, 'geo-fields');
  function field(title, control) {
    const wrapper = element('label', title);
    wrapper.append(control);
    fields.append(wrapper);
    return control;
  }
  function select(title, entries) {
    const control = field(title, element('select'));
    for (const [value, name] of Object.entries(entries)) control.add(new Option(name, value));
    return control;
  }
  function number(title, min, max, value = '') {
    return field(title, Object.assign(element('input'), {type: 'number', min, max, value, required: true}));
  }
  function day(title, daysAgo) {
    const value = new Date(Date.now() - daysAgo * 86400000).toISOString().slice(0, 10);
    return field(title, Object.assign(element('input'), {type: 'date', value, required: true}));
  }
  const caption = item => item.name + ' · версия ' + item.revision;
  const variant = select('Вариант B', Object.fromEntries(variants.map(item => [item.id, caption(item)])));
  const dimension = select('Изменение', dimensions);
  const metric = select('Метрика', metrics);
  const start = day('Начало по UTC', 14);
  const end = day('Конец по UTC включительно', 1);
  const split = number('Плановая доля A, %', 1, 99, 50);
  const minimum = number('Минимум на вариант', 30, 1000000000, 100);
  const samples = ['A', 'B'].map(name => ({
    visitors: number('Посетители ' + name, 1, 1000000000),
    events: number('Достигли цели ' + name, 0, 1000000000)
  }));
  const submit = element('button', 'Рассчитать и сохранить', 'primary');
  submit.disabled = !variants.length;
  const form = element('form');
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  const fileLabel = element('label', 'Наблюдения CSV');
  const format = element('small');
  function describeFile() {
    const column = metric.value === 'fast' ? 'load_ms' : metric.value;
    format.textContent = 'Заголовки CSV — date,visitor,variant,' + column +
      '. Одна строка на посетителя. Группа A или B. ' +
      (metric.value === 'fast' ? 'Время в миллисекундах.' : 'Результат 0 или 1.');
  }
  function clearCounts() {
    for (const sample of samples) {
      sample.visitors.value = '';
      sample.events.value = '';
    }
    output.replaceChildren();
    statusLine.textContent = '';
  }
  for (const control of [variant, start, end, metric]) control.onchange = () => {
    describeFile();
    clearCounts();
  };
  describeFile();
  fileLabel.append(file, format);
  const manual = element('div', undefined, 'geo-fields');
  for (const sample of samples) manual.append(sample.visitors.parentNode, sample.events.parentNode);
  form.append(manual, fileLabel, submit);
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  file.onchange = async () => {
    const source = file.files[0];
    if (!source) return;
    file.value = '';
    clearCounts();
    const params = new URLSearchParams({metric: metric.value, start: start.value, end: end.value});
    const controls = [...form.elements, ...fields.querySelectorAll("input,select"), archive];
    const disabled = controls.map(control => control.disabled);
    controls.forEach(control => { control.disabled = true; });
    output.replaceChildren();
    statusLine.textContent = 'Чтение наблюдений…';
    try {
      const counts = await api('experiments/observations?' + params, source, true);
      for (const [index, key] of ['a', 'b'].entries()) {
        samples[index].visitors.value = counts[key].visitors;
        samples[index].events.value = counts[key].events;
      }
      statusLine.textContent = 'Счётчики заполнены. Проверьте варианты и сохраните расчёт.';
    } catch (error) {
      statusLine.textContent = error.message;
    } finally {
      controls.forEach((control, index) => { control.disabled = disabled[index]; });
    }
  };
  const output = element('div', undefined, 'geo-table');
  const archive = element('select');
  archive.setAttribute('aria-label', 'История A/B-тестов');
  const percent = value => (100 * value).toLocaleString('ru', {maximumFractionDigits: 4});
  function listHistory() {
    archive.replaceChildren(new Option('Сохранённые расчёты', ''));
    history.forEach((item, index) => archive.add(new Option(
      new Date(item.created).toLocaleString('ru') + ' · ' + item.b.name + ' · ' + metrics[item.metric], index)));
  }
  function show(report) {
    const table = element('table');
    const header = table.createTHead().insertRow();
    for (const title of ['Вариант', 'Посетители', 'Цели', 'Доля', '95% интервал']) header.append(element('th', title));
    const body = table.createTBody();
    for (const key of ['a', 'b']) {
      const data = report[key];
      const row = body.insertRow();
      const values = [key.toUpperCase() + ' · ' + caption(data), data.visitors, data.events,
        percent(data.rate) + '%', percent(data.low) + '…' + percent(data.high) + '%'];
      for (const value of values) row.insertCell().textContent = value;
    }
    const context = dimensions[report.dimension] + ' · ' + metrics[report.metric] + ' · ' + report.start + ' — ' + report.end;
    const allocation = 'Доля A по плану ' + report.split + '%, по данным ' + percent(report.actual) +
      '%. Минимум на вариант — ' + report.minimum + '.';
    const difference = 'Разница B − A равна ' + percent(report.delta) + ' п. п. 95% интервал от ' +
      percent(report.low) + ' до ' + percent(report.high) + ' п. п.';
    output.replaceChildren(element('h3', context), element('p', allocation), table, element('p', difference));
    if (report.trial) output.append(element('p', 'Пакет ' + report.trial + ' · Итоги на ' +
      new Date(report.observed).toLocaleString('ru')));
    const download = element('button', 'Скачать отчёт A/B в CSV');
    download.onclick = () => {
      const lines = ['variant,project_id,revision,dimension,metric,start,end,planned_percent,minimum,visitors,events,rate,low95,high95,delta_b_a,delta_low95,delta_high95,status,trial,observed_utc'];
      for (const key of ['a', 'b']) {
        const sample = report[key];
        lines.push([key.toUpperCase(), sample.id, sample.revision, report.dimension, report.metric,
          report.start, report.end, key === 'a' ? report.split : 100 - report.split, report.minimum,
          sample.visitors, sample.events, sample.rate, sample.low, sample.high,
          report.delta, report.low, report.high, report.status, report.trial || '', report.observed || ''].join(','));
      }
      const link = element('a');
      link.href = URL.createObjectURL(new Blob([lines.join('\r\n')], {type: 'text/csv;charset=utf-8'}));
      link.download = 'ab-report.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
    output.append(download);
    statusLine.textContent = messages[report.status];
  }
  archive.onchange = () => {
    if (archive.value) show(history[Number(archive.value)]);
    else {
      output.replaceChildren();
      statusLine.textContent = '';
    }
  };
  function plan() {
    const other = variants.find(item => item.id === variant.value);
    if (!other) throw Error('Выберите второй проект.');
    for (const control of [start, end, split, minimum]) {
      if (!control.reportValidity()) throw Error('Проверьте настройки теста.');
    }
    const reference = item => ({id: item.id, revision: item.revision});
    return {a: reference(project), b: reference(other), dimension: dimension.value,
      metric: metric.value, start: start.value, end: end.value,
      split: split.valueAsNumber, minimum: minimum.valueAsNumber};
  }

  const actions = element('div', undefined, 'segments');
  const launch = element('button', 'Запустить локально');
  const prepare = element('button', 'Скачать A/B-сайт ZIP');
  const dates = element('button', '14 дней с сегодняшнего дня');
  const preview = element('div');
  const resultFile = element('input');
  resultFile.type = 'file';
  resultFile.accept = '.json,application/json';
  const importLabel = element('label', 'Итоги A/B-сайта (results.json)');
  importLabel.append(resultFile);
  actions.append(dates, launch, prepare);
  prepare.disabled = !variants.length;
  dates.onclick = () => {
    start.value = new Date().toISOString().slice(0, 10);
    end.value = new Date(Date.now() + 13 * 86400000).toISOString().slice(0, 10);
    clearCounts();
  };
  let busy = false;
  async function run(operation) {
    if (busy || file.disabled) return;
    busy = true;
    const controls = [...$('dialog-body').querySelectorAll('input, select, button')].filter(item => !item.disabled);
    controls.forEach(item => { item.disabled = true; });
    statusLine.textContent = 'Обработка…';
    try {
      await operation();
    } catch (error) {
      statusLine.textContent = error.message;
    } finally {
      controls.forEach(item => { item.disabled = false; });
      busy = false;
    }
  }

  function displayPreview(session) {
    preview.replaceChildren();
    launch.hidden = Boolean(session);
    launch.disabled = !variants.length;
    if (!session) return;
    const {plan: source, results} = session;
    const open = element('a', 'Открыть пробный сайт');
    open.href = session.url;
    open.target = '_blank';
    open.rel = 'noopener noreferrer';
    const update = element('button', 'Обновить счётчики');
    const stop = element('button', 'Остановить и очистить пробу');
    update.onclick = () => previewAction('status');
    stop.onclick = () => previewAction('stop', {trial: source.trial});
    const summary = element('p', 'Проба до конца дня UTC · ' + metrics[source.metric] +
      ' · Доля A по плану ' + source.split + '%.');
    preview.append(summary);
    for (const key of ['a', 'b']) {
      preview.append(element('p', key.toUpperCase() + ' · ' + caption(source[key]) +
        ' · посетителей ' + results[key].visitors + ' · целей ' + results[key].events));
    }
    const tools = element('div', undefined, 'segments');
    tools.append(open, update, stop);
    preview.append(tools);
  }

  function previewAction(method, data) {
    return run(async () => {
      const session = await api('experiments/' + method, method === 'start' ? plan() : data || {});
      displayPreview(session);
      statusLine.textContent = session ? 'Пробные визиты учитываются отдельно.' : 'Пробный сайт остановлен.';
    });
  }
  launch.onclick = () => previewAction('start');
  displayPreview(current);
  prepare.onclick = () => run(async () => {
    const blob = await api('experiments/package', plan());
    const link = element('a');
    link.download = 'ab-site.zip';
    link.href = URL.createObjectURL(blob);
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    statusLine.textContent = 'Пакет подготовлен. Инструкции по запуску и сбору итогов находятся в README.txt.';
  });

  async function saveReport(endpoint, data) {
    output.replaceChildren();
    const report = await api('experiments/' + endpoint, data);
    const fresh = await api('experiments/history', {id: project.id});
    history.splice(0, history.length, ...fresh);
    listHistory();
    show(report);
  }
  resultFile.onchange = () => {
    const source = resultFile.files[0];
    resultFile.value = '';
    if (!source) return;
    run(async () => {
      if (source.size > 16384) throw Error('Выберите файл итогов до 16 КиБ.');
      let result;
      try { result = JSON.parse(await source.text()); }
      catch { throw Error('Не удалось прочитать results.json.'); }
      await saveReport('results', {id: project.id, result});
    });
  };
  form.onsubmit = event => {
    event.preventDefault();
    if (submit.disabled) return;
    run(async () => {
      const data = plan();
      for (const [index, key] of ['a', 'b'].entries()) {
        data[key].visitors = samples[index].visitors.valueAsNumber;
        data[key].events = samples[index].events.valueAsNumber;
      }
      await saveReport('record', data);
    });
  };
  listHistory();
  const hint = variants.length
    ? 'Для пробы откройте сайт в разных профилях браузера. Для размещения нужен сервер Python с WSGI. Конверсия — клик по целевой кнопке сайта.'
    : 'Создайте копию проекта для варианта B.';
  dialog('A/B-тесты', [element('h3', 'Вариант A — ' + caption(project)), fields, actions, preview,
    element('small', hint), importLabel, element('h3', 'Данные из аналитики'), form, archive, statusLine, output]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), {once: true});
});
