'use strict';

const researchFactors = {
  demand: 'Спрос', trend: 'Тренд', competition: 'Органическая конкуренция',
  content: 'Качество контента', gap: 'Контентный пробел', difficulty: 'Сложность создания'
};

$('research').onclick = action(async () => {
  const picker = element('select');
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  const name = element('input');
  name.maxLength = 140;
  const report = element('p');
  report.setAttribute('role', 'status');
  const results = element('div', undefined, 'geo-table');
  const pages = element('div', undefined, 'segments');
  const filters = {};
  const weights = {};
  let offset = 0;
  let generation = 0;

  function label(text, control) {
    const node = element('label', text);
    node.append(control);
    return node;
  }

  function payload() {
    if (!picker.value) throw Error('Сначала загрузите или выберите исследование.');
    return {
      id: picker.value, offset,
      filters: Object.fromEntries(Object.entries(filters).map(([key, input]) => [key, input.value.trim()])),
      weights: Object.fromEntries(Object.entries(weights).map(([key, input]) => [key, Number(input.value)]))
    };
  }

  function showError(error) {
    report.textContent = error.message;
  }

  function table(rows) {
    const columns = [
      ['country', 'GEO'], ['language', 'Язык'], ['engine', 'Поиск'], ['query', 'Запрос'],
      ['volume', 'Частотность'], ['trend', 'Тренд'], ['competition', 'Орг. конкуренция'],
      ['competitors', 'Конкуренты'], ['score', 'Opportunity'], ['coverage', 'Полнота %'],
      ['legal', 'Правовой статус из CSV'], ['date', 'Дата'], ['source', 'Источник'],
      ['region', 'Регион'], ['city', 'Город'], ['device', 'Устройство']
    ];
    const view = element('table');
    const header = view.createTHead().insertRow();
    for (const [, title] of columns) {
      const cell = element('th', title);
      cell.scope = 'col';
      header.append(cell);
    }
    const body = view.createTBody();
    for (const row of rows) {
      const tr = body.insertRow();
      for (const [key] of columns) {
        const cell = tr.insertCell();
        cell.textContent = row[key] === '' || row[key] === null ? '—' : String(row[key]);
      }
    }
    return view;
  }

  function pageButton(text, skip, disabled) {
    const button = element('button', text);
    button.disabled = disabled;
    button.onclick = () => { offset += skip; refresh().catch(showError); };
    return button;
  }

  async function refresh() {
    const sequence = ++generation;
    results.replaceChildren();
    pages.replaceChildren();
    if (!picker.value) {
      report.textContent = 'Загрузите CSV, чтобы увидеть показатели.';
      return;
    }
    report.textContent = 'Фильтруем данные…';
    const result = await api('research/query', payload());
    if (sequence !== generation) return;
    if (!result.rows.length) {
      report.textContent = 'По этим фильтрам строк нет.';
      return;
    }
    report.textContent = `Строки ${offset + 1}–${offset + result.rows.length} из ${result.total}`;
    results.append(table(result.rows));
    pages.append(pageButton('Назад', -50, offset === 0),
      pageButton('Далее', 50, offset + 50 >= result.total));
  }

  async function reload(selected) {
    const datasets = await api('research');
    picker.replaceChildren(new Option('Выберите исследование', ''));
    for (const entry of datasets) picker.add(new Option(entry.name, entry.id));
    if (selected || datasets.length) picker.value = selected || datasets[0].id;
    offset = 0;
    await refresh();
  }

  const csvHint = element('small', 'UTF-8 CSV с колонками country, language, engine, query, source, date. Частотность и оценки добавляются отдельными колонками. Формат описан в README.');
  const upload = element('button', 'Загрузить CSV');
  upload.onclick = async () => {
    upload.disabled = true;
    try {
      if (!file.files.length) throw Error('Выберите CSV-файл.');
      const datasetName = name.value.trim() || file.files[0].name.replace(/\.csv$/i, '').slice(0, 140);
      const data = await api('research/import?name=' + encodeURIComponent(datasetName), file.files[0], true);
      await reload(data.id);
    } catch (error) {
      showError(error);
    } finally {
      upload.disabled = false;
    }
  };

  const uploadFields = element('div', undefined, 'geo-fields');
  uploadFields.append(label('Название исследования', name), label('CSV-файл', file), upload);
  const filterFields = element('div', undefined, 'geo-fields');
  for (const [key, text, type, placeholder] of [
    ['country', 'GEO', 'text', 'BR, MX, ID'], ['language', 'Язык', 'text', 'pt-BR'],
    ['engine', 'Поиск', 'text', 'google / yandex'], ['query', 'Запрос содержит', 'search', 'Ключевое слово'],
    ['region', 'Регион', 'text', ''], ['city', 'Город', 'text', ''],
    ['device', 'Устройство', 'text', 'mobile'], ['after', 'Дата от', 'date'], ['before', 'Дата до', 'date']
  ]) {
    const input = element('input');
    input.type = type;
    input.placeholder = placeholder || '';
    filters[key] = input;
    filterFields.append(label(text, input));
  }
  const weightsBox = element('details');
  weightsBox.append(element('summary', 'Веса и методика Opportunity Score'));
  const weightFields = element('div', undefined, 'geo-fields');
  for (const [key, text] of Object.entries(researchFactors)) {
    const input = element('input');
    input.type = 'number';
    input.min = 0;
    input.max = 100;
    input.value = 1;
    weights[key] = input;
    weightFields.append(label(text, input));
  }
  weightsBox.append(weightFields,
    element('small', 'Оценка — взвешенное среднее от 0 до 100. Для спроса: min(100, 20 × log₁₀(1 + частотность)). Тренд −100…100 переводится в 0…100. Конкуренция и сложность вычитаются из 100. Качество контента и пробел берутся из CSV. При неполных данных оценка остаётся пустой. Правовой статус показывается отдельно.'));
  const controls = element('div', undefined, 'segments');
  const apply = element('button', 'Сравнить GEO');
  apply.onclick = () => { offset = 0; refresh().catch(showError); };
  picker.onchange = apply.onclick;
  const exportButton = element('button', 'Скачать CSV');
  exportButton.onclick = async () => {
    try {
      const blob = await api('research/export', payload());
      const url = URL.createObjectURL(blob);
      const anchor = element('a');
      anchor.href = url;
      anchor.download = 'geo-research.csv';
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) {
      showError(error);
    }
  };
  const clusterButton = element('button', 'Кластеры запросов');
  let clusterPage = 0;
  const kinds = { comparative: 'Сравнительное', informational: 'Информационное',
    navigational: 'Навигационное', commercial: 'Коммерческое', mixed: 'Смешанное', unknown: 'Без сигнала' };
  async function showClusters(reset = false) {
    if (reset) clusterPage = 0;
    const request = { ...payload(), offset: clusterPage };
    const sequence = ++generation;
    const clusterResult = await api('research/clusters', request);
    if (sequence !== generation) return;
    results.replaceChildren();
    pages.replaceChildren();
    report.textContent = `Кластеры: ${clusterResult.total}. Сравниваются слова на одном языке. Намерение определяется по признакам запроса.`;
    for (const group of clusterResult.groups) {
      const panel = element('details');
      panel.append(element('summary', `${group.label} · ${group.language} · ${kinds[group.kind]} · ${group.queries.length}`));
      const list = element('ul');
      for (const row of group.queries) {
        list.append(element('li', `${row.query} · ${row.geo.join(', ')}${row.evidence.length ? ' · ' + row.evidence.join(', ') : ''}`));
      }
      panel.append(list);
      results.append(panel);
    }
    for (const [label, delta, blocked] of [
      ['Предыдущие кластеры', -25, clusterPage < 25], ['Следующие кластеры', 25, clusterPage + 25 >= clusterResult.total]
    ]) {
      const button = element('button', label);
      button.disabled = blocked;
      button.onclick = () => { clusterPage += delta; showClusters().catch(showError); };
      pages.append(button);
    }
    const saveClusters = element('button', 'Скачать кластеры CSV');
    saveClusters.disabled = !clusterResult.total;
    saveClusters.onclick = async () => {
      try {
        const blob = await api('research/clusters/export', request);
        const url = URL.createObjectURL(blob);
        const anchor = element('a');
        anchor.href = url;
        anchor.download = 'keyword-clusters.csv';
        anchor.click();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
      } catch (error) { showError(error); }
    };
    pages.append(saveClusters);
  }
  clusterButton.onclick = () => showClusters(true).catch(showError);
  const trendButton = element('button', 'Динамика спроса');
  trendButton.onclick = () => {
    const view = ++generation;
    const controlsBox = element('div', undefined, 'geo-fields');
    const period = element('select');
    period.setAttribute('aria-label', 'Период сравнения');
    period.add(new Option('Два последних замера', ''));
    for (const days of [7, 30, 90, 180, 365]) period.add(new Option(days + ' дней', days));
    const metric = element('select');
    metric.setAttribute('aria-label', 'Показатель');
    metric.add(new Option('Абсолютная частотность', 'volume'));
    metric.add(new Option('Относительный индекс интереса', 'interest'));
    const end = element('input');
    end.type = 'date';
    const apply = element('button', 'Сравнить периоды', 'primary');
    const chart = element('div', undefined, 'deployments');
    const navigation = element('div', undefined, 'segments');
    let request = 0;
    let selected;
    controlsBox.append(label('Период сравнения', period), label('Показатель', metric),
      label('Период по дату включительно', end), apply);

    async function showTrends(offset = 0) {
      const sequence = ++request;
      const data = await api('research/trends', {...selected, offset});
      if (sequence !== request || view !== generation) return;
      chart.replaceChildren();
      navigation.replaceChildren();
      if (data.windows) {
        const [previousStart, previousEnd, start, end] = data.windows;
        const kind = selected.metric === 'interest' ? 'Индекс интереса' : 'Частотность';
        report.textContent = `${kind} · ${previousStart} — ${previousEnd} → ${start} — ${end} · рядов: ${data.total} · неполных рядов: ${data.excluded}`;
      } else {
        report.textContent = data.total ? `Рядов: ${data.total} · последние два датированных наблюдения`
          : 'Нет сопоставимых наблюдений.';
      }
      for (const entry of data.items) {
        const row = element('details');
        row.append(element('summary', [entry.query, entry.country, entry.language, entry.engine,
          entry.region, entry.city, entry.device, entry.source, entry.scale].filter(Boolean).join(' · ')));
        const percentage = entry.percent === null || selected.metric === 'interest' ? '' : ` (${entry.percent}%)`;
        if (data.windows) {
          const change = {up: 'Рост', down: 'Снижение', flat: 'Стабильно'}[entry.direction];
          row.append(element('p', `Среднее: ${entry.before} → ${entry.after} · ${change}: ${entry.delta}${percentage}`),
            element('p', `Наблюдений: ${entry.previous_count} → ${entry.recent_count}. Дат с противоречиями: ${entry.ambiguous}.`));
          if (entry.spike) {
            row.append(element('p', `Всплеск ${entry.spike.date}: ${entry.spike.value} при соседнем среднем ${entry.spike.baseline}`));
          }
          if (entry.peak_months.length) {
            const names = entry.peak_months.map((month) =>
              new Date(2000, month - 1, 1).toLocaleDateString('ru', {month: 'long'}));
            row.append(element('p', 'Повторяющиеся пики за два календарных года: ' + names.join(', ')));
          }
        } else {
          row.append(element('p', `${entry.previous}: ${entry.before} → ${entry.latest}: ${entry.after}`),
            element('p', `Изменение: ${entry.delta}${percentage}`));
        }
        chart.append(row);
      }
      if (data.related_count) {
        const related = element('details');
        related.append(element('summary', `Впервые в наборе за этот период · связанных запросов: ${data.related_count}`));
        for (const row of data.related) {
          related.append(element('p', `${row.seed_query} → ${row.query} · ${row.country} · ${row.date} · ${row.source}`));
        }
        if (data.related_count > data.related.length) related.append(element('small', 'Показаны первые 30 запросов.'));
        chart.append(related);
      }
      if (data.total > 30) {
        for (const [title, delta, disabled] of [['Назад', -30, !offset], ['Далее', 30, offset + 30 >= data.total]]) {
          const button = element('button', title);
          button.disabled = disabled;
          button.onclick = () => showTrends(offset + delta).catch(showError);
          navigation.append(button);
        }
      }
    }
    function updatePeriodControls() {
      end.disabled = metric.disabled = !period.value;
    }
    period.onchange = updatePeriodControls;
    apply.onclick = async () => {
      apply.disabled = true;
      try {
        selected = payload();
        if (period.value) Object.assign(selected, {period: Number(period.value), metric: metric.value, as_of: end.value});
        await showTrends();
      } catch (error) { showError(error); }
      finally { apply.disabled = false; }
    };
    pages.replaceChildren();
    results.replaceChildren(controlsBox, element('small',
      'Периоды сравниваются по среднему наблюдений каждого источника. Пропуски не считаются нулём. Для индекса интереса сопоставляются ряды одной шкалы.'),
      chart, navigation);
    updatePeriodControls();
    apply.click();
  };

  const keywordButton = element('button', 'Исследование запросов');
  const competitionButton = element('button', 'Низкая конкуренция');
  const competitionFactors = {
    serp_quality: 'Качество страниц', serp_intent: 'Соответствие намерению', serp_strength: 'Сила состава выдачи',
    serp_links: 'Данные о ссылках', serp_coverage: 'Полнота контента', serp_technical: 'Техническое состояние'
  };
  const relationships = {direct: 'Исходный запрос', suggestion: 'Подсказка', related: 'Связанный запрос'};

  function openKeywordResearch(forCompetition) {
    const view = ++generation;
    const controlsBox = element('div', undefined, 'geo-fields');
    const fields = {};
    const content = element('div', undefined, 'deployments');
    const navigation = element('div', undefined, 'segments');
    const run = element('button', 'Показать результаты', 'primary');
    const endpoint = forCompetition ? 'research/competition' : 'research/keywords';
    let applied;
    let requestNumber = 0;
    if (forCompetition) {
      for (const [key, title, value, maximum, step] of [
        ['max_competition', 'Конкуренция до', 35, 100, 'any'],
        ['min_volume', 'Частотность от', 0, 999999999999, 1]
      ]) {
        const input = element('input');
        Object.assign(input, {type: 'number', min: 0, max: maximum, step, value, required: true});
        fields[key] = input;
        controlsBox.append(label(title, input));
      }
    } else {
      const type = element('select');
      type.setAttribute('aria-label', 'Тип запроса');
      for (const [value, title] of Object.entries({
        all: 'Все запросы', suggestion: 'Подсказки', related: 'Связанные', long_tail: 'Длинные фразы', question: 'Вопросы'
      })) type.add(new Option(title, value));
      const seed = element('input');
      seed.maxLength = 500;
      fields.keyword_type = type;
      fields.seed = seed;
      controlsBox.append(label('Тип запроса', type), label('Исходная фраза из CSV', seed));
    }
    controlsBox.append(run);

    async function refreshResults(position = 0) {
      const sequence = ++requestNumber;
      const data = {...applied, offset: position};
      const result = await api(endpoint, data);
      if (sequence !== requestNumber || view !== generation || !controlsBox.isConnected) return;
      content.replaceChildren();
      navigation.replaceChildren();
      let summary = `Результатов: ${result.total}`;
      if (forCompetition) summary += ` · неполных наблюдений: ${result.incomplete} · противоречивых: ${result.ambiguous}`;
      report.textContent = summary;
      for (const row of result.rows) {
        const entry = element('details');
        const context = [row.country, row.region, row.city, row.language, row.engine, row.device].filter(Boolean).join(' · ');
        entry.append(element('summary', forCompetition ? `${row.query} · ${row.organic_score}/100` : row.query),
          element('p', `${context} · ${row.date} · ${row.source}`),
          element('p', `Частотность: ${row.volume ?? '—'} · ${kinds[row.kind]}${row.evidence.length ? ' · ' + row.evidence.join(', ') : ''}`));
        if (forCompetition) {
          for (const [key, title] of Object.entries(competitionFactors)) {
            entry.append(element('p', `${title}: ${row.factors[key]}`));
          }
        } else {
          const tags = [relationships[row.relation], row.long_tail ? 'длинная фраза' : '', row.question ? 'вопрос' : ''];
          entry.append(element('p', tags.filter(Boolean).join(' · ') + (row.seed_query ? ' · ' + row.seed_query : '')));
          if (row.ambiguous) entry.append(element('p', 'В источнике несколько значений за эту дату.'));
        }
        content.append(entry);
      }
      if (!result.rows.length) content.append(element('p', 'По выбранным фильтрам строк нет.'));
      if (result.total > 30) {
        for (const [title, delta, disabled] of [['Назад', -30, !position], ['Далее', 30, position + 30 >= result.total]]) {
          const button = element('button', title);
          button.disabled = disabled;
          button.onclick = () => refreshResults(position + delta).catch(showError);
          navigation.append(button);
        }
      }
      if (result.total) {
        const save = element('button', 'Скачать результаты CSV');
        save.onclick = async () => {
          try {
            const blob = await api(endpoint + '/export', data);
            const link = element('a');
            const url = URL.createObjectURL(blob);
            link.href = url;
            link.download = forCompetition ? 'low-competition.csv' : 'keyword-research.csv';
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 30000);
          } catch (error) { showError(error); }
        };
        navigation.append(save);
      }
    }

    run.onclick = async () => {
      if (!Object.values(fields).every((input) => input.reportValidity())) return;
      run.disabled = true;
      try {
        applied = {...payload(), ...Object.fromEntries(Object.entries(fields).map(
          ([key, input]) => [key, forCompetition ? Number(input.value) : input.value.trim()]))};
        await refreshResults();
      } catch (error) { showError(error); }
      finally { run.disabled = false; }
    };

    pages.replaceChildren();
    report.textContent = '';
    results.replaceChildren(controlsBox, element('small', forCompetition
      ? 'Оценка — среднее шести оценок из CSV. Чем выше балл, тем сильнее органическая конкуренция в наблюдении.'
      : 'Четыре слова и более считаются длинной фразой. Поисковые подсказки и связи берутся из импортированного CSV.'),
      content, navigation);
    run.click();
  }
  keywordButton.onclick = () => openKeywordResearch(false);
  competitionButton.onclick = () => openKeywordResearch(true);

  const forecastButton = element('button', 'Сценарии трафика');
  forecastButton.onclick = () => {
    generation++;
    const box = element('div');
    const volume = element('input');
    volume.type = 'number';
    volume.min = 0;
    const exposure = element('input');
    Object.assign(exposure, {type: 'number', min: 0, max: 100, value: 100, step: 'any'});
    const labels = ['Консервативный', 'Базовый', 'Оптимистичный'];
    const rates = labels.map(() => {
      const input = element('input');
      input.type = 'number';
      input.min = 0;
      input.max = 100;
      input.step = 'any';
      return input;
    });
    const calculate = element('button', 'Рассчитать');
    const output = element('p');
    box.append(element('small', 'Оценка кликов = частотность × доля поисков с показом × CTR. Все доли и CTR задаются пользователем.'),
      label('Частотность за период', volume), label('Доля поисков с показом, %', exposure));
    rates.forEach((input, index) => box.append(label(labels[index] + ' CTR, %', input)));
    calculate.onclick = async () => {
      try {
        if ([volume, exposure, ...rates].some(input => input.value === '' || !input.validity.valid)) throw Error('Заполните все поля допустимыми числами.');
        const clicks = await api('research/forecast', {volume: Number(volume.value), exposure: Number(exposure.value),
          ctrs: rates.map(input => Number(input.value))});
        output.textContent = clicks.map((value, index) => labels[index] + ' · ' + value).join(' | ') + ' расчётных кликов за период';
      } catch (error) { output.textContent = error.message; }
    };
    box.append(calculate, output);
    results.replaceChildren(box);
    pages.replaceChildren();
    report.textContent = 'Сценарный расчёт по заданным допущениям';
  };
  controls.append(apply, keywordButton, competitionButton, clusterButton, trendButton, forecastButton, exportButton);
  dialog('GEO Research', [uploadFields, csvHint, label('Сохранённые исследования', picker),
    filterFields, weightsBox, controls, report, results, pages]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await reload();
});
