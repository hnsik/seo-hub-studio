'use strict';

const searchProviders = { google: 'Google Search Console', yandex: 'Яндекс Вебмастер' };
const trafficProviders = { ga4: 'Google Analytics 4', metrica: 'Яндекс Метрика' };
const analyticsProviders = {...searchProviders, ...trafficProviders};
const searchMetrics = { clicks: 'Клики', impressions: 'Показы', ctr: 'CTR, %', position: 'Средняя позиция' };
const trafficMetrics = { organic_sessions: 'Органические визиты', outbound_clicks: 'Переходы по внешним ссылкам' };
const yandexDevices = { ALL: 'Все устройства', DESKTOP: 'Компьютеры', MOBILE: 'Телефоны',
  TABLET: 'Планшеты', MOBILE_AND_TABLET: 'Телефоны и планшеты' };

$('analytics').onclick = action(async () => {
  if (!state.project) return;
  const projectId = state.project.id;
  const selector = element('select');
  for (const [value, name] of Object.entries(analyticsProviders)) selector.add(new Option(name, value));
  const target = element('input');
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const dimension = element('select');
  const labels = { query: 'Запрос', query_page: 'Запрос и страница', page: 'Страница', date: 'Дата', country: 'Страна', device: 'Устройство' };
  const device = element('select');
  for (const [value, name] of Object.entries(yandexDevices)) {
    device.add(new Option(name, value));
  }
  const start = element('input');
  start.type = 'date';
  start.value = dateBefore(28);
  const end = element('input');
  end.type = 'date';
  end.value = dateBefore(3);
  const info = element('p');
  info.setAttribute('role', 'status');
  const output = element('div', undefined, 'geo-table');
  const form = element('div', undefined, 'geo-fields');
  const submit = element('button', 'Загрузить отчёт', 'primary');
  const download = element('button', 'Скачать CSV');
  const controls = element('div', undefined, 'segments');
  const reports = new Map();
  let busy = false;

  function dateBefore(days) {
    const value = new Date();
    value.setDate(value.getDate() - days);
    return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`;
  }

  function fieldLabel(title, input) {
    const wrapper = element('label', title);
    wrapper.append(input);
    return wrapper;
  }

  function showReport() {
    const report = reports.get(selector.value);
    download.disabled = !report || busy;
    output.replaceChildren();
    if (!report) {
      info.textContent = 'Сохранённого отчёта пока нет.';
      return;
    }
    const scope = report.device ? ' · ' + yandexDevices[report.device] : '';
    info.textContent = `${report.target}${scope} · ${report.start} — ${report.end} · ${report.rows.length} строк (до ${report.limit})`;
    if (!report.rows.length) {
      output.append(element('p', 'Источник вернул пустой результат.'));
      return;
    }
    const withPages = report.dimension === 'query_page';
    const metrics = {
      ga4: Object.entries(trafficMetrics),
      metrica: [['organic_sessions', trafficMetrics.organic_sessions]],
    }[report.provider] ?? Object.entries(searchMetrics);
    if (withPages) {
      const overlap = element('details');
      overlap.append(element('summary', 'Запросы с показами по нескольким страницам'));
      const list = element('ul');
      for (const entry of report.overlaps ?? []) {
        list.append(element('li', `${entry.query} · страниц: ${entry.pages}, показов: ${entry.impressions}`));
      }
      if (!list.childElementCount) list.append(element('li', 'В полученной выборке совпадений нет.'));
      overlap.append(list, element('small', 'Совпадение — повод проверить страницы, а не подтверждение каннибализации.'));
      output.append(overlap);
    }
    const table = element('table');
    const headers = table.createTHead().insertRow();
    for (const title of [...(withPages ? ['Запрос', 'Страница'] : [labels[report.dimension]]), ...metrics.map(([, title]) => title)]) {
      const th = element('th', title);
      th.scope = 'col';
      headers.append(th);
    }
    const body = table.createTBody();
    for (const row of report.rows) {
      const line = body.insertRow();
      for (const value of [row.key, ...(withPages ? [row.page] : []), ...metrics.map(([key]) => row[key])]) {
        line.insertCell().textContent = value === null ? '—' : typeof value === 'number'
          ? value.toLocaleString('ru', { maximumFractionDigits: 2 }) : value;
      }
    }
    output.append(table);
  }

  const dimensionField = fieldLabel('Группировка отчёта', dimension);
  const deviceField = fieldLabel('Устройства Яндекс', device);

  function selectProvider() {
    const provider = selector.value;
    const report = reports.get(provider);
    const placeholders = {google: 'https://example.com/ или sc-domain:example.com', yandex: 'https:example.com:443',
      ga4: 'Числовой ID ресурса GA4', metrica: 'Номер счётчика Метрики'};
    target.placeholder = placeholders[provider];
    target.value = report?.target ?? '';
    token.value = '';
    const choices = provider === 'google' ? Object.keys(labels) : provider === 'yandex' ? ['query', 'date'] : ['date'];
    dimension.replaceChildren(...choices.map((value) => new Option(labels[value], value)));
    if (choices.includes(report?.dimension)) dimension.value = report.dimension;
    device.value = report?.device ?? 'ALL';
    dimensionField.style.display = choices.length === 1 ? 'none' : '';
    deviceField.style.display = provider === 'yandex' ? '' : 'none';
    showReport();
  }

  selector.onchange = selectProvider;
  submit.onclick = async () => {
    busy = true;
    selector.disabled = submit.disabled = download.disabled = true;
    info.textContent = 'Запрашиваем данные…';
    try {
      const report = await api('analytics/load', {
        id: projectId, provider: selector.value, target: target.value, token: token.value,
        start: start.value, end: end.value, dimension: dimension.value, device: device.value
      });
      reports.set(report.provider, report);
      busy = false;
      showReport();
    } catch (error) {
      info.textContent = error.message;
    } finally {
      busy = false;
      token.value = '';
      selector.disabled = submit.disabled = false;
      download.disabled = !reports.has(selector.value);
    }
  };
  download.onclick = async () => {
    try {
      const blob = await api('analytics/export', { id: projectId, provider: selector.value });
      const objectUrl = URL.createObjectURL(blob);
      const link = element('a');
      link.href = objectUrl;
      const type = selector.value in searchProviders ? 'search' : 'traffic';
      link.download = `${selector.value}-${type}-analytics.csv`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 30000);
    } catch (error) {
      info.textContent = error.message;
    }
  };

  form.append(fieldLabel('Провайдер', selector), fieldLabel('Ресурс', target),
    fieldLabel('OAuth Access Token', token), fieldLabel('Начало', start), fieldLabel('Конец', end),
    dimensionField, deviceField);
  const groups = element('button', 'Источники, просмотры и UTM');
  groups.onclick = () => {
    if (busy) return;
    token.value = '';
    trafficSegments(projectId, start.value, end.value);
  };
  controls.append(submit, download, groups);
  dialog('Аналитика сайта', [element('small', 'До 366 строк для дневного отчёта и до 250 для остальных. Токен используется только для запроса.'), form, controls, info, output]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => { token.value = ''; $('dialog').classList.remove('geo-dialog'); }, { once: true });
  selectProvider();
  const inputs = [...form.querySelectorAll('input,select'), submit];
  for (const input of inputs) input.disabled = true;
  info.textContent = 'Загружаем сохранённые отчёты…';
  try {
    for (const row of await api('analytics/' + projectId)) reports.set(row.provider, row);
    selectProvider();
  } catch (error) {
    info.textContent = 'Не удалось открыть сохранённые отчёты. ' + error.message;
  } finally {
    for (const input of inputs) input.disabled = false;
  }
});

$('cannibalization').onclick = action(async () => {
  await save();
  if (!state.project) return;
  const id = state.project.id;
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  const label = element('label', 'Отчёт Google «Запрос и страница» в CSV');
  label.append(file);
  const load = element('button', 'Импортировать CSV');
  const message = element('p');
  message.setAttribute('role', 'status');
  const results = element('div', undefined, 'deployments');
  function show(report) {
    results.replaceChildren();
    if (!report) {
      message.textContent = 'Загрузите отчёт Google с группировкой «Запрос и страница» в аналитике сайта или выберите CSV.';
      return;
    }
    message.textContent = report.target + ' · ' + report.start + ' — ' + report.end + ' · ' +
      (report.source === 'csv' ? 'CSV' : 'Search Console API') + ' · строк: ' + report.rows +
      ' · пар страниц: ' + report.total + ' · ревизия проекта: ' + report.revision;
    if (!report.total) results.append(element('p', 'В выбранном отчёте нет пересечений между страницами.'));
    for (const pair of report.pairs) {
      const panel = element('details');
      panel.append(element('summary', pair.pages[0].query + ' · ' +
        (pair.match === 'exact' ? 'совпадающий запрос' : 'близкие запросы')));
      for (const item of pair.pages) {
        panel.append(element('p', item.query + ' · ' + item.url + ' · показы: ' + item.impressions +
          ' · средняя позиция: ' + (item.position ?? '—')));
        if (item.local) {
          panel.append(element('p', item.local.title + ' · canonical: ' + (item.local.canonical || '—') +
            ' · входящие со страниц: ' + (item.local.incoming.join(', ') || 'нет')));
        } else panel.append(element('p', 'Для этого адреса нет совпадения в локальном экспорте.'));
      }
      if (pair.shared_percent !== null) panel.append(element('p', 'Совпадение слов контента: ' + pair.shared_percent + '%'));
      panel.append(element('p', 'Совпадающих сочетаний запросов: ' + pair.combinations));
      for (const tip of pair.recommendations) panel.append(element('p', tip));
      results.append(panel);
    }
    if (report.total > report.pairs.length) results.append(element('p', 'Показаны первые ' + report.pairs.length + ' пар.'));
  }
  load.onclick = async () => {
    if (!file.files[0]) { message.textContent = 'Выберите файл CSV.'; return; }
    load.disabled = true;
    try { show(await api('cannibalization/import?id=' + encodeURIComponent(id), file.files[0], true)); }
    catch (error) { message.textContent = error.message; }
    finally { load.disabled = false; }
  };
  const format = element('details');
  format.append(element('summary', 'Формат CSV и метод сравнения'),
    element('p', 'До 250 строк UTF-8 с заголовком provider,property,dimension,start,end,key,page,impressions,position. Для provider укажите google, для dimension укажите query_page. Даты вводятся в формате ГГГГ-ММ-ДД. Можно открыть CSV из аналитики Studio.'),
    element('p', 'Учитываются строки с показами. Для близких запросов нужны как минимум два общих слова и совпадение 75% слов. Позиции относятся к выбранному периоду. Содержание, canonical и входящие ссылки проверяются по текущему проекту. Подтвердите вывод на опубликованном сайте.'));
  dialog('Конкурирующие страницы', [label, load, format, message, results]);
  load.disabled = true;
  try { show(await api('cannibalization', {id})); }
  catch (error) { message.textContent = error.message; }
  finally { load.disabled = false; }
});
