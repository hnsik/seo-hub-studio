'use strict';

const dashboardMetrics = {clicks: 'Клики', impressions: 'Показы', ctr: 'CTR, %', position: 'Средняя позиция'};
const renderDashboardNumber = (value) => value === null || value === undefined ? 'Нет данных'
  : value.toLocaleString('ru', {maximumFractionDigits: 2});

function demandChart(series, field, begin, end) {
  const canvas = element('canvas', undefined, 'dashboard-chart');
  canvas.width = 1000;
  canvas.height = 250;
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', `${dashboardMetrics[field]} по дням · ${series.target}`);
  const context = canvas.getContext('2d');
  const measurements = series.rows.map((row) => row[field]).filter((value) => value !== null);
  const max = Math.max(1, ...measurements);
  const inset = {left: 92, right: 42, top: 16, bottom: 42};
  const width = canvas.width - inset.left - inset.right;
  const height = canvas.height - inset.top - inset.bottom;
  const startDay = Date.parse(begin);
  const lastDay = Date.parse(end);
  const scaleX = (day) => inset.left + (day - startDay) * width / (lastDay - startDay);
  const scaleY = (value) => inset.top + height * (field === 'position' ? value / max : 1 - value / max);
  context.font = '15px system-ui';
  context.textAlign = 'right';
  context.textBaseline = 'middle';
  for (let step = 0; step <= 4; step++) {
    const y = inset.top + height * step / 4;
    const value = max * (field === 'position' ? step / 4 : 1 - step / 4);
    context.strokeStyle = '#273149';
    context.beginPath();
    context.moveTo(inset.left, y);
    context.lineTo(inset.left + width, y);
    context.stroke();
    context.fillStyle = '#cad5ee';
    context.fillText(renderDashboardNumber(value), inset.left - 12, y);
  }
  context.textAlign = 'center';
  context.fillText(begin, inset.left, canvas.height - 16);
  context.fillText(end, inset.left + width, canvas.height - 16);
  let previous = null;
  for (const row of series.rows) {
    const value = row[field];
    if (value === null) { previous = null; continue; }
    const day = Date.parse(row.day);
    const x = scaleX(day);
    const y = scaleY(value);
    if (previous && day - previous.day === 86400000) {
      context.strokeStyle = '#a68bff';
      context.lineWidth = 2.5;
      context.beginPath();
      context.moveTo(previous.x, previous.y);
      context.lineTo(x, y);
      context.stroke();
    }
    context.fillStyle = '#c7b5ff';
    context.beginPath();
    context.arc(x, y, 3.5, 0, Math.PI * 2);
    context.fill();
    previous = {day, x, y};
  }
  return canvas;
}

$('site-dashboard').onclick = action(async () => {
  await save();
  const library = await api('library');
  const filters = element('div', undefined, 'geo-fields');
  const totals = element('div', undefined, 'site-summary');
  const searchSection = element('section', undefined, 'dashboard-section');
  const financeSection = element('section', undefined, 'dashboard-section');
  const activitySection = element('section', undefined, 'dashboard-section');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const fields = {};
  const source = element('select');
  const metric = element('select');
  const chart = element('div');
  const numbers = element('div', undefined, 'site-summary');
  let generation = 0;
  let report;
  let sources = [];

  function label(text, input) {
    input.setAttribute('aria-label', text);
    const row = element('label', text);
    row.append(input);
    return row;
  }
  const projects = [['', 'Все активные проекты'], ...library.projects.filter((row) => !row.archived)
    .map((row) => [row.id, row.name])];
  for (const [key, caption, options] of [
    ['project', 'Проект сводки', projects],
    ['geo', 'GEO'], ['language', 'Язык'], ['topic', 'Тематика'],
    ['search_provider', 'Поисковая система', [['', 'Все системы'], ...Object.entries(searchProviders)]],
    ['host', 'Хостинг', [['', 'Все площадки'], ['Vercel', 'Vercel'], ['Cloudflare Pages', 'Cloudflare Pages']]],
    ['status', 'Статус публикации', [['', 'Все статусы'], ['published', 'Опубликован'], ['draft', 'Черновик'],
      ['preview', 'Предпросмотр'], ['pending', 'В работе'], ['issue', 'Ошибка']]],
    ['period', 'Период сводки', [7, 14, 30, 90, 180, 365].map((days) => [days, days + ' дней'])],
    ['end', 'Дата окончания периода']
  ]) {
    const input = element(options ? 'select' : 'input');
    if (options) input.replaceChildren(...options.map(([value, text]) => new Option(text, value)));
    else if (key === 'end') input.type = 'date';
    else input.maxLength = 120;
    fields[key] = input;
    filters.append(label(caption, input));
  }
  fields.period.value = '30';

  const apply = element('button', 'Обновить сводку', 'primary');
  filters.append(apply);
  metric.replaceChildren(...Object.entries(dashboardMetrics).map(([value, text]) => new Option(text, value)));
  const graphFilters = element('div', undefined, 'geo-fields');
  graphFilters.append(label('Источник поисковых данных', source), label('Показатель графика', metric));
  searchSection.append(element('h3', 'Дневные данные поиска'), graphFilters, numbers, chart);
  const summaries = {projects: 'Проекты', published: 'Опубликовано', drafts: 'Черновики',
    domains: 'Домены', attention: 'Требуют внимания'};

  function valuesTable(rows) {
    const result = element('details');
    result.append(element('summary', 'Дневные значения'));
    const wrap = element('div', undefined, 'geo-table');
    const table = element('table');
    const header = table.createTHead().insertRow();
    for (const name of ['Дата', ...Object.values(dashboardMetrics)]) {
      const th = element('th', name);
      th.scope = 'col';
      header.append(th);
    }
    const body = table.createTBody();
    for (const row of rows) {
      const line = body.insertRow();
      for (const value of [row.day, ...Object.keys(dashboardMetrics).map((key) => renderDashboardNumber(row[key]))]) {
        line.insertCell().textContent = value;
      }
    }
    wrap.append(table);
    result.append(wrap);
    return result;
  }

  function drawSeries() {
    const series = report?.series;
    numbers.replaceChildren();
    chart.replaceChildren();
    if (!series) {
      chart.append(element('p', 'Нет данных. Сохраните дневной отчёт в поисковой аналитике.'));
      return;
    }
    if (!series.rows.length) {
      chart.append(element('p', 'Нет данных за выбранный период. Последнее наблюдение: ' + series.last));
      return;
    }
    numbers.replaceChildren(...Object.entries(dashboardMetrics).map(([key, text]) =>
      element('p', text + ' · ' + renderDashboardNumber(series.summary[key]))));
    chart.append(element('p', 'Дней с наблюдениями: ' + series.rows.length));
    if (series.rows.some((row) => row[metric.value] !== null)) {
      chart.append(demandChart(series, metric.value, report.start, report.end));
    } else chart.append(element('p', 'Нет данных для выбранного показателя.'));
    chart.append(valuesTable(series.rows));
  }

  async function refresh() {
    const request = ++generation;
    const chosen = sources[Number(source.value)];
    const payload = Object.fromEntries(Object.entries(fields).map(([key, input]) => [key, input.value.trim()]));
    payload.period = Number(payload.period);
    if (chosen) Object.assign(payload, {series_project: chosen.project, series_provider: chosen.provider,
      series_target: chosen.target, series_device: chosen.device});
    const data = await api('site-dashboard', payload);
    if (request !== generation) return;
    report = data;
    sources = data.sources;
    source.replaceChildren(...sources.map((item, index) => {
      const scope = item.device ? ' · ' + yandexDevices[item.device] : '';
      return new Option(`${item.name} · ${searchProviders[item.provider]} · ${item.target}${scope}`, index);
    }));
    if (report.series) source.value = String(sources.findIndex((row) =>
      row.project === data.series.project && row.provider === data.series.provider
      && row.target === data.series.target && row.device === data.series.device));
    source.disabled = metric.disabled = !sources.length;
    feedback.textContent = data.start + ' — ' + data.end;
    totals.replaceChildren(...Object.entries(summaries).map(([key, text]) => element('p', text + ' · ' + data.summary[key])));
    const index = data.indexed ? `${data.indexed.passed}/${data.indexed.checked}` : 'Нет данных';
    const errors = data.health ? `${data.health.errors}/${data.health.checked}` : 'Нет данных';
    totals.append(element('p', 'Проверенные URL в индексе Google · ' + index),
      element('p', 'URL с ошибками последней проверки · ' + errors));
    drawSeries();
    financeSection.replaceChildren(element('h3', 'Фактические расходы и доходы'));
    if (!data.finance.length) financeSection.append(element('p', 'Нет данных'));
    for (const row of data.finance) {
      financeSection.append(element('p', `${row.currency} · расходы ${renderDashboardNumber(row.costs / 100)} · доходы ${renderDashboardNumber(row.revenue / 100)} · ROI ${renderDashboardNumber(row.roi)}${row.roi === null ? '' : '%'}`));
    }
    activitySection.replaceChildren(element('h3', 'Последние изменения'), ...data.events.map((row) =>
      element('p', `${row.name} · версия ${row.revision} · ${projectActionNames[row.action] || 'Изменение проекта'} · ${new Date(row.occurred).toLocaleString('ru')}`)));
    if (!data.events.length) activitySection.append(element('p', 'Нет данных'));
  }
  function showError(error) { feedback.textContent = error.message; }
  source.onchange = apply.onclick = () => refresh().catch(showError);
  metric.onchange = drawSeries;
  dialog('Сводка проектов', [filters, feedback, totals, searchSection, financeSection, activitySection]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    generation++;
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
  await refresh();
});
