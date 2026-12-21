'use strict';

// ISO 3166-1 alpha-2. Region names come from the browser locale.
const researchCountryCodes = (
  'AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB ' +
  'BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY ' +
  'BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX ' +
  'CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK ' +
  'FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS ' +
  'GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR ' +
  'IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA ' +
  'LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ' +
  'ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE ' +
  'NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM ' +
  'PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG ' +
  'SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF ' +
  'TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY ' +
  'UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW'
).split(' ');
const queryIntentLabels = { comparative: 'Сравнительное', informational: 'Информационное',
    navigational: 'Навигационное', commercial: 'Коммерческое', mixed: 'Смешанное', unknown: 'Без сигнала' };
const researchRegions = {
  'Азия': 'IN, PH, ID, VN, TH, MY, SG, BD, PK, JP, KR',
  'Латинская Америка': 'BR, MX, AR, CO, CL, PE, VE',
  'Европа': 'PL, DE, FR, IT, ES, PT, GB, RO, CZ, HU, LT, LV',
  'СНГ и Центральная Азия': 'KZ, UZ, KG, BY, RU',
  'Африка': 'NG, KE, ZA, EG, MA',
  'Северная Америка': 'US, CA',
  'Океания': 'AU, NZ'
};

const researchFactors = {
  demand: 'Спрос', trend: 'Тренд', competition: 'Органическая конкуренция',
  content: 'Качество контента', gap: 'Контентный пробел', difficulty: 'Сложность создания'
};

$('research').onclick = action(async () => {
  const picker = element('select');
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
  const name = element('input');
  name.maxLength = 140;
  const report = element('p');
  report.setAttribute('role', 'status');
  const results = element('div', undefined, 'geo-table');
  const pages = element('div', undefined, 'segments');
  const saved = element('select');
  const mergeSelection = element('select');
  mergeSelection.multiple = true;
  mergeSelection.size = 4;
  const countryNames = new Intl.DisplayNames('ru', {type: 'region'});
  const siteNumber = new Intl.NumberFormat('ru', {maximumFractionDigits: 2});
  const filters = {};
  const weights = {};
  let comparisons = [];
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

  const columns = [
    ['country', 'GEO'], ['language', 'Язык'], ['engine', 'Поиск'], ['query', 'Запрос'],
    ['volume', 'Частотность'], ['trend', 'Тренд'], ['competition', 'Орг. конкуренция'],
    ['competitors', 'Конкуренты'], ['score', 'Opportunity'], ['coverage', 'Полнота %'],
    ['legal', 'Правовой статус из CSV'], ['date', 'Дата'], ['source', 'Источник'],
    ['region', 'Регион'], ['city', 'Город'], ['device', 'Устройство']
  ];
  const siteColumns = [
    ['site_impressions', 'Показы сайта'], ['site_clicks', 'Клики сайта'], ['site_ctr', 'CTR сайта, %'],
    ['site_position', 'Средняя позиция сайта'], ['period_start', 'Начало периода']
  ];

  function table(rows, columns, request) {
    const view = element('table');
    const header = view.createTHead().insertRow();
    for (const [, title] of columns) {
      const cell = element('th', title);
      cell.scope = 'col';
      header.append(cell);
    }
    if (request) {
      const cell = element('th', 'Проект');
      cell.scope = 'col';
      header.append(cell);
    }
    const body = view.createTBody();
    for (const [index, row] of rows.entries()) {
      const tr = body.insertRow();
      for (const [key] of columns) {
        const cell = tr.insertCell();
        const value = row[key] ?? '';
        cell.textContent = value === '' ? '—' : key.startsWith('site_') ? siteNumber.format(value) : String(value);
      }
      if (request) {
        const draft = element('button', 'Создать черновик');
        draft.setAttribute('aria-label', 'Создать черновик · ' + row.query + ' · ' + row.country);
        draft.onclick = async () => {
          draft.disabled = true;
          try {
            await create('research/project', {...request, row: request.offset + index});
            if (draft.isConnected) $('dialog').close();
          } catch (error) {
            showError(error);
          } finally {
            draft.disabled = false;
          }
        };
        tr.insertCell().append(draft);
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
      sourcePanel.setSource(null);
      report.textContent = 'Загрузите CSV или отчёт поисковой системы.';
      return;
    }
    report.textContent = 'Фильтруем данные…';
    const request = payload();
    const result = await api('research/query', request);
    if (sequence !== generation) return;
    sourcePanel.setSource(result.source ? {...result.source, name: picker.selectedOptions[0].textContent} : null);
    if (result.source) {
      const {provider, target, start, end, region, limited} = result.source;
      results.append(element('p', [geoSourceNames[provider], target, region, `${start} — ${end}`,
        limited ? 'Достигнут предел объёма отчёта' : ''].filter(Boolean).join(' · ')));
    }
    if (!result.rows.length) {
      report.textContent = 'По этим фильтрам строк нет.';
      return;
    }
    report.textContent = `Строки ${offset + 1}–${offset + result.rows.length} из ${result.total}`;
    if (result.countries.length > 1) {
      const summary = element('details');
      const countries = result.countries.map(row => ({...row, label: countryNames.of(row.country) + ' (' + row.country + ')'}));
      summary.append(element('summary', 'Сводка по странам'), table(countries, [
        ['label', 'Страна'], ['rows', 'Наблюдения'], ['scored', 'С оценкой'], ['sources', 'Источники']
      ]));
      results.append(summary);
    }
    const resultColumns = columns.map(([key, title]) => [key,
      key === 'volume' && result.source?.provider === 'yandex' ? 'Спрос за день' : title]);
    if (result.source || result.rows.some(row => row.site_impressions != null || row.site_clicks != null
        || row.site_ctr != null || row.site_position != null)) resultColumns.push(...siteColumns);
    results.append(table(result.rows, resultColumns, request));
    pages.append(pageButton('Назад', -50, offset === 0),
      pageButton('Далее', 50, offset + 50 >= result.total));
  }

  async function reload(selected) {
    const datasets = await api('research');
    picker.replaceChildren(new Option('Выберите исследование', ''));
    mergeSelection.replaceChildren();
    for (const entry of datasets) {
      picker.add(new Option(entry.name, entry.id));
      mergeSelection.add(new Option(entry.name, entry.id));
    }
    combineButton.disabled = datasets.length < 2;
    if (selected || datasets.length) picker.value = selected || datasets[0].id;
    offset = 0;
    await Promise.all([loadComparisons(), refresh()]);
  }

  async function loadComparisons() {
    const dataset = picker.value;
    const list = dataset ? await api('research/comparisons', {id: dataset}) : [];
    if (picker.value !== dataset) return;
    comparisons = list;
    saved.replaceChildren(new Option('Выберите сравнение', ''));
    for (const item of list) saved.add(new Option(item.name, item.id));
    saved.disabled = !list.length;
  }

  async function showNewDataset(id) {
    for (const input of Object.values(filters)) input.value = '';
    await reload(id);
  }

  const sourcePanel = researchSourcePanel(showNewDataset);
  const combinePanel = element('details');
  const combineName = element('input');
  combineName.maxLength = 140;
  combineName.required = true;
  const combineFields = element('div', undefined, 'geo-fields');
  const combineStatus = element('p');
  combineStatus.setAttribute('role', 'status');
  const combineButton = element('button', 'Создать объединённое исследование');
  combineButton.disabled = true;
  combineButton.onclick = async () => {
    if (!combineName.reportValidity()) return;
    combineButton.disabled = true;
    try {
      const result = await api('research/combine', {name: combineName.value,
        datasets: [...mergeSelection.selectedOptions].map(option => option.value)});
      await showNewDataset(result.id);
      combineName.value = '';
      combineStatus.textContent = 'Объединённое исследование сохранено.';
    } catch (error) {
      combineStatus.textContent = error.message;
    } finally {
      combineButton.disabled = mergeSelection.options.length < 2;
    }
  };
  combineFields.append(label('Наборы для объединения', mergeSelection),
    label('Название объединённого исследования', combineName), combineButton);
  combinePanel.append(element('summary', 'Объединить наборы'), combineFields, combineStatus);

  const csvHint = element('small', 'CSV в UTF-8 или книга XLSX с колонками country, language, engine, query, source, date. Частотность и оценки добавляются отдельными колонками. Формат описан в README.');
  const upload = element('button', 'Загрузить CSV или Excel');
  upload.onclick = async () => {
    upload.disabled = true;
    try {
      if (!file.files.length) throw Error('Выберите файл CSV или XLSX.');
      const datasetName = name.value.trim() || file.files[0].name.replace(/\.(csv|xlsx)$/i, '').slice(0, 140);
      const endpoint = /\.xlsx$/i.test(file.files[0].name) ? 'research/import-xlsx' : 'research/import';
      const data = await api(endpoint + '?name=' + encodeURIComponent(datasetName), file.files[0], true);
      await reload(data.id);
    } catch (error) {
      showError(error);
    } finally {
      upload.disabled = false;
    }
  };

  const uploadFields = element('div', undefined, 'geo-fields');
  uploadFields.append(label('Название исследования', name), label('Файл CSV или Excel', file), upload);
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
    if (key === 'country') input.maxLength = 1000;
    filters[key] = input;
    filterFields.append(label(text, input));
  }
  const countryList = element('select');
  countryList.add(new Option('Выберите страну', ''));
  const localizedCountries = researchCountryCodes.map(code => [countryNames.of(code), code]);
  localizedCountries.sort(([left], [right]) => left.localeCompare(right, 'ru'));
  for (const [title, code] of localizedCountries) countryList.add(new Option(`${title} (${code})`, code));
  countryList.onchange = () => {
    const choice = countryList.value;
    if (!choice) return;
    const selected = filters.country.value.toUpperCase().split(',').map(code => code.trim()).filter(Boolean);
    filters.country.value = [...new Set([...selected, choice])].join(', ');
    countryList.value = '';
  };
  const preset = element('select');
  preset.add(new Option('Выберите региональный пресет', ''));
  for (const region of Object.keys(researchRegions)) preset.add(new Option(region, region));
  preset.onchange = () => {
    if (preset.value) filters.country.value = researchRegions[preset.value];
    preset.value = '';
  };
  filterFields.prepend(label('Добавить страну', countryList), label('Региональный пресет', preset));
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
  picker.onchange = () => {
    sourcePanel.setSource(null);
    apply.onclick();
    loadComparisons().catch(showError);
  };
  const comparisonBox = element('details');
  const comparisonFields = element('div', undefined, 'geo-fields');
  const comparisonName = element('input');
  comparisonName.maxLength = 140;
  comparisonName.required = true;
  const saveComparison = element('button', 'Сохранить сравнение');
  const comparisonStatus = element('p');
  comparisonStatus.setAttribute('role', 'status');
  saveComparison.onclick = async () => {
    if (!comparisonName.reportValidity()) return;
    saveComparison.disabled = true;
    try {
      const request = payload();
      const item = await api('research/comparisons/save', {...request, name: comparisonName.value});
      if (picker.value === request.id) {
        await loadComparisons();
        saved.value = item.id;
        comparisonName.value = '';
        comparisonStatus.textContent = 'Сравнение сохранено.';
      }
    } catch (error) {
      comparisonStatus.textContent = error.message;
    } finally {
      saveComparison.disabled = false;
    }
  };
  saved.onchange = () => {
    const item = comparisons.find(entry => entry.id === saved.value);
    if (!item) return;
    for (const [key, input] of Object.entries(filters)) input.value = item.filters[key] || '';
    for (const [key, input] of Object.entries(weights)) input.value = item.weights[key];
    comparisonStatus.textContent = 'Параметры сравнения загружены.';
    apply.onclick();
  };
  comparisonFields.append(label('Сохранённое сравнение', saved), label('Название сравнения', comparisonName), saveComparison);
  comparisonBox.append(element('summary', 'Сохранённые сравнения'), comparisonFields, comparisonStatus);
  const exportButton = element('button', 'Скачать CSV');
  const excelButton = element('button', 'Скачать Excel');
  async function downloadResearch(endpoint, filename, options = payload()) {
    try {
      const blob = await api(endpoint, options);
      const url = URL.createObjectURL(blob);
      const anchor = element('a');
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) {
      showError(error);
    }
  }
  exportButton.onclick = () => downloadResearch('research/export', 'geo-research.csv');
  excelButton.onclick = () => downloadResearch('research/export-xlsx', 'geo-research.xlsx');
  const clusterButton = element('button', 'Кластеры запросов');
  let clusterPage = 0;
  const kinds = queryIntentLabels;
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
        const name = forCompetition ? 'low-competition' : 'keyword-research';
        for (const [title, route, extension] of [['CSV', 'export', 'csv'], ['Excel', 'excel', 'xlsx']]) {
          const save = element('button', 'Скачать результаты ' + title);
          save.onclick = () => downloadResearch(endpoint + '/' + route, name + '.' + extension, data);
          navigation.append(save);
        }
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
  controls.append(apply, keywordButton, competitionButton, clusterButton, trendButton, forecastButton, exportButton, excelButton);
  dialog('GEO Research', [uploadFields, csvHint, sourcePanel.panel, combinePanel, label('Сохранённые исследования', picker),
    filterFields, weightsBox, comparisonBox, controls, report, results, pages]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await reload();
});

$('search-intent').onclick = action(async () => {
  if (!state.project) return;
  const id = state.project.id;
  const country = element('select');
  country.add(new Option('Выберите страну', ''));
  const countryNames = new Intl.DisplayNames('ru', {type: 'region'});
  for (const code of researchCountryCodes) country.add(new Option(countryNames.of(code) + ' · ' + code, code));
  const topic = element('select');
  for (const [value, title] of [['unknown', 'Не проверена'], ['allowed', 'Разрешена'], ['restricted', 'Ограничена']]) {
    topic.add(new Option(title, value));
  }
  country.onchange = () => { topic.value = 'unknown'; };
  const queries = element('textarea');
  queries.rows = 6;
  const submit = element('button', 'Проанализировать и сохранить', 'primary');
  const info = element('p');
  info.setAttribute('role', 'status');
  const results = element('div', undefined, 'deployments');
  let revision = 0;
  function field(text, input) {
    const label = element('label', text);
    label.append(input);
    return label;
  }
  function display(data) {
    revision = data.revision;
    country.value = data.country;
    topic.value = data.topic;
    queries.value = data.rows.map(row => row.query).join('\n');
    results.replaceChildren();
    info.textContent = 'Сохранено запросов: ' + data.rows.length + ' · ' + new Date(data.saved).toLocaleString();
    for (const row of data.rows) {
      const panel = element('details');
      panel.append(element('summary', row.query + ' · ' + queryIntentLabels[row.kind]));
      for (const [kind, evidence] of Object.entries(row.signals)) {
        panel.append(element('p', queryIntentLabels[kind] + ' · признаки: ' + evidence.join(', ')));
      }
      if (!Object.keys(row.signals).length) panel.append(element('p', 'Словарных признаков в запросе не найдено.'));
      if (row.commercial_held) panel.append(element('p', 'Для коммерческой классификации требуется разрешённая тематика в выбранной стране.'));
      results.append(panel);
    }
  }
  function busy(value) {
    for (const control of [country, topic, queries, submit]) control.disabled = value;
  }
  submit.onclick = async () => {
    busy(true);
    try {
      display(await api('research/intent/save', {id, revision, country: country.value, topic: topic.value,
        queries: queries.value.split(/\r?\n/).map(q => q.trim()).filter(Boolean)}));
    } catch (error) { info.textContent = error.message; }
    finally { busy(false); }
  };
  dialog('Намерения запросов', [field('Страна исследования', country), field('Допустимость тематики по вашей проверке', topic),
    field('Запросы по одному на строку', queries), submit, info, results]);
  busy(true);
  try {
    const saved = await api('research/intent', {id});
    if (saved) display(saved);
  } catch (error) { info.textContent = error.message; }
  finally { busy(false); }
});
