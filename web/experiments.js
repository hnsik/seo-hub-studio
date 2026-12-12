'use strict';

$('experiments').onclick = action(async () => {
  await save();
  const library = await api('library');
  const project = library.projects.find(item => item.id === state.project?.id);
  if (!project) return;
  const variants = library.projects.filter(item => item.id !== project.id && !item.archived);
  const history = await api('experiments/history', {id: project.id});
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
  form.append(fields, fileLabel, submit);
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  file.onchange = async () => {
    const source = file.files[0];
    if (!source) return;
    file.value = '';
    clearCounts();
    const params = new URLSearchParams({metric: metric.value, start: start.value, end: end.value});
    const controls = [...form.elements, archive];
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
    const download = element('button', 'Скачать отчёт A/B в CSV');
    download.onclick = () => {
      const lines = ['variant,project_id,revision,dimension,metric,start,end,planned_percent,minimum,visitors,events,rate,low95,high95,delta_b_a,delta_low95,delta_high95,status'];
      for (const key of ['a', 'b']) {
        const sample = report[key];
        lines.push([key.toUpperCase(), sample.id, sample.revision, report.dimension, report.metric,
          report.start, report.end, key === 'a' ? report.split : 100 - report.split, report.minimum,
          sample.visitors, sample.events, sample.rate, sample.low, sample.high,
          report.delta, report.low, report.high, report.status].join(','));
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
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const other = variants.find(item => item.id === variant.value);
    const sample = (item, controls) => ({id: item.id, revision: item.revision,
      visitors: controls.visitors.valueAsNumber, events: controls.events.valueAsNumber});
    file.disabled = submit.disabled = archive.disabled = true;
    statusLine.textContent = 'Расчёт…';
    output.replaceChildren();
    try {
      const report = await api('experiments/record', {a: sample(project, samples[0]), b: sample(other, samples[1]),
        dimension: dimension.value, metric: metric.value, start: start.value, end: end.value,
        split: split.valueAsNumber, minimum: minimum.valueAsNumber});
      const fresh = await api('experiments/history', {id: project.id});
      history.splice(0, history.length, ...fresh);
      listHistory();
      show(report);
    } catch (error) {
      statusLine.textContent = error.message;
    } finally {
      file.disabled = submit.disabled = archive.disabled = false;
    }
  };
  listHistory();
  const hint = variants.length
    ? 'Введите итоги независимых групп из аналитики. Учитывайте каждого посетителя и достижение цели один раз. Доля A задаёт план для проверки фактических данных.'
    : 'Создайте копию проекта для варианта B.';
  dialog('A/B-тесты', [element('h3', 'Вариант A — ' + caption(project)), element('p', hint),
    form, archive, statusLine, output]);
});
