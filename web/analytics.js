'use strict';

const searchProviders = { google: 'Google Search Console', yandex: 'Яндекс Вебмастер' };
const yandexDevices = { ALL: 'Все устройства', DESKTOP: 'Компьютеры', MOBILE: 'Телефоны',
  TABLET: 'Планшеты', MOBILE_AND_TABLET: 'Телефоны и планшеты' };

$('analytics').onclick = action(async () => {
  if (!state.project) return;
  const projectId = state.project.id;
  const selector = element('select');
  for (const [value, name] of Object.entries(searchProviders)) selector.add(new Option(name, value));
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
  const reports = new Map((await api('analytics/' + projectId)).map((item) => [item.provider, item]));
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
    for (const title of [...(withPages ? ['Запрос', 'Страница'] : [labels[report.dimension]]), 'Клики', 'Показы', 'CTR, %', 'Средняя позиция']) {
      const th = element('th', title);
      th.scope = 'col';
      headers.append(th);
    }
    const body = table.createTBody();
    for (const row of report.rows) {
      const line = body.insertRow();
      for (const value of [row.key, ...(withPages ? [row.page] : []), row.clicks, row.impressions, row.ctr, row.position]) {
        line.insertCell().textContent = value === null ? '—' : typeof value === 'number'
          ? value.toLocaleString('ru', { maximumFractionDigits: 2 }) : value;
      }
    }
    output.append(table);
  }

  const dimensionField = fieldLabel('Группировка отчёта', dimension);
  const deviceField = fieldLabel('Устройства Яндекс', device);

  function selectProvider() {
    const google = selector.value === 'google';
    const report = reports.get(selector.value);
    target.placeholder = google ? 'https://example.com/ или sc-domain:example.com' : 'https:example.com:443';
    target.value = report?.target ?? '';
    token.value = '';
    const choices = google ? Object.keys(labels) : ['query', 'date'];
    dimension.replaceChildren(...choices.map((value) => new Option(labels[value], value)));
    if (choices.includes(report?.dimension)) dimension.value = report.dimension;
    device.value = report?.device ?? 'ALL';
    deviceField.style.display = google ? 'none' : '';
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
      link.download = selector.value + '-search-analytics.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 30000);
    } catch (error) {
      info.textContent = error.message;
    }
  };

  form.append(fieldLabel('Провайдер', selector), fieldLabel('Ресурс', target),
    fieldLabel('OAuth Access Token', token), fieldLabel('Начало', start), fieldLabel('Конец', end),
    dimensionField, deviceField);
  controls.append(submit, download);
  dialog('Поисковая аналитика', [element('small', 'До 366 строк для дневного отчёта и до 250 для остальных. Токен используется только для запроса.'), form, controls, info, output]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => { token.value = ''; $('dialog').classList.remove('geo-dialog'); }, { once: true });
  selectProvider();
});
