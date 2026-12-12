'use strict';

$('competitors').onclick = action(async () => {
  await save();
  const project = state.project;
  const slug = state.slug;
  if (!project) return;
  const input = element('input');
  input.type = 'url';
  input.placeholder = 'https://example.com/article';
  const inputLabel = element('label', 'Публичный URL для сравнения');
  inputLabel.append(input);
  const scan = element('button', 'Сравнить', 'primary');
  const history = element('button', 'История URL');
  const file = element('input');
  file.type = 'file';
  file.accept = '.html,.htm,text/html';
  const fileLabel = element('label', 'Сохранённый HTML в UTF-8');
  fileLabel.append(file);
  const compareFile = element('button', 'Сравнить файл');
  const controls = element('div', undefined, 'segments');
  const references = element('button', 'Сводка референсов');
  controls.append(scan, compareFile, history, references);
  const summary = element('p');
  summary.setAttribute('role', 'status');
  const display = element('div', undefined, 'geo-table');

  function report(data) {
    display.replaceChildren();
    const table = element('table');
    const tr = table.createTHead().insertRow();
    for (const label of ['Параметр', 'Текущая страница', 'Публичная страница']) tr.append(element('th', label));
    const body = table.createTBody();
    for (const [key, label] of [
      ['title', 'Title'], ['description', 'Description'], ['canonical', 'Canonical'], ['robots', 'Robots'],
      ['headings_total', 'Заголовки'], ['words', 'Слова в распознанных блоках'], ['links', 'Ссылки'],
      ['images', 'Изображения'], ['missing_alt', 'Изображения без атрибута alt'], ['viewport', 'Viewport']
    ]) {
      const row = body.insertRow();
      for (const value of [label, data.local[key], data.public[key]]) {
        row.insertCell().textContent = typeof value === 'boolean' ? (value ? 'Есть' : 'Нет') : (String(value ?? '') || '—');
      }
    }
    display.append(table);
    for (const [name, values] of [['Заголовки публичной страницы', data.public.headings.map(row => row.level + ' · ' + row.text)],
      ['Повторяющиеся слова для ручной проверки', data.missing_terms.map(row => `${row.term} · ${row.count}`)]]) {
      const details = element('details');
      details.append(element('summary', name));
      const list = element('ul');
      for (const value of values) list.append(element('li', value));
      if (!values.length) list.append(element('li', 'Нет результатов.'));
      details.append(list);
      display.append(details);
    }
    if (data.coverage) {
      display.append(element('h3', 'Тематическое покрытие'));
      if (data.coverage.status === 'different_languages') {
        display.append(element('p', 'Языки страниц различаются. Сравнение тем требует общего языка.'));
      } else {
        const labels = {missing: 'Добавить раздел', brief: 'Расширить ответ', mentioned: 'Проверить упоминание', covered: 'Раздел есть'};
        const list = element('ul');
        for (const item of data.coverage.rows) {
          const match = item.local_heading ? ' · ' + item.local_heading : '';
          const words = item.local_words == null ? '' : ' · слов в разделе: ' + item.local_words;
          list.append(element('li', labels[item.state] + ' · ' + item.topic + match + words));
        }
        if (!list.childElementCount) list.append(element('li', 'В источнике нет заголовков или вопросов с распознаваемой темой.'));
        display.append(list);
        if (data.coverage.omitted) display.append(element('p', 'Тем за пределами отчёта: ' + data.coverage.omitted));
        if (data.coverage.rows.some(item => item.state !== 'covered')) {
          const plan = element('button', 'Скачать контент-план CSV');
          plan.onclick = action(async () => {
            const blob = await api('competitors/plan', {id: project.id, snapshot: data.snapshot});
            const link = element('a');
            link.href = URL.createObjectURL(blob);
            link.download = 'content-plan.csv';
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 30000);
          });
          display.append(plan);
        }
        display.append(element('small', 'Сопоставляются слова заголовков, вопросов и текста. Короткие ответы отмечаются по числу слов. Проверьте смысл перед редактированием.'));
      }
      display.append(element('p', data.page + ' · ревизия ' + data.revision + ' · ' +
        (data.input === 'html' ? 'HTML из файла' : 'Загружено по URL')));
    }
    const change = data.has_previous ? (data.changed.join(', ') || 'изменений не обнаружено') : 'первый снимок';
    summary.textContent = `${data.public.address} · ${new Date(data.created).toLocaleString()} · ${change}`;
  }

  function compareReferences(rows) {
    if (!rows.length) {
      summary.textContent = 'Сначала сравните публичную страницу или HTML-файл.';
      return;
    }
    const columns = [
      ['requested', 'Исходный URL'], ['source', 'Источник'], ['created', 'Дата UTC'], ['address', 'Конечный URL'],
      ['title', 'Title'], ['language', 'Язык'], ['alternates', 'Hreflang'], ['h1', 'H1'], ['h2', 'H2'],
      ['nav', 'Меню nav'], ['details', 'Секции details'], ['table', 'Таблицы'], ['paths', 'Другие пути сайта'],
      ['fragments', 'Якоря'], ['words', 'Слова в блоках'], ['images', 'Изображения'], ['missing_alt', 'Без alt'],
      ['viewport', 'Viewport'], ['description', 'Description'], ['canonical', 'Canonical'],
      ['structured', 'JSON-LD'], ['technology', 'Признаки технологий']
    ];
    const table = element('table');
    const header = table.createTHead().insertRow();
    for (const [, title] of columns) header.append(element('th', title));
    const body = table.createTBody();
    for (const item of rows) {
      const row = body.insertRow();
      for (const [field] of columns) {
        const value = item[field];
        row.insertCell().textContent = typeof value === 'boolean' ? (value ? 'Да' : 'Нет') : (String(value ?? '') || '—');
      }
    }
    const download = element('button', 'Скачать сводку CSV');
    download.onclick = () => {
      const quote = cell => {
        const value = cell.textContent;
        const safe = /^[=+@-]/.test(value.trimStart()) ? "'" + value : value;
        return '"' + safe.replaceAll('"', '""') + '"';
      };
      const lines = Array.from(table.rows, row => Array.from(row.cells, quote).join(','));
      const link = element('a');
      link.href = URL.createObjectURL(new Blob(['\uFEFF', lines.join('\r\n')], {type: 'text/csv;charset=utf-8'}));
      link.download = 'references.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
    summary.textContent = 'Последние снимки по каждому URL и типу источника: ' + rows.length +
      '. Прочерк означает отсутствие данных. Пути и якоря подсчитаны по ссылкам в HTML.';
    display.append(download, table);
  }

  async function request(endpoint, data, upload) {
    scan.disabled = compareFile.disabled = references.disabled = history.disabled = true;
    display.replaceChildren();
    summary.textContent = 'Обработка…';
    try {
      const params = {id: project.id, url: input.value.trim(), ...data};
      const result = upload ? await api(endpoint + '?' + new URLSearchParams(params), upload, true) : await api(endpoint, params);
      if (endpoint === 'competitors/references') compareReferences(result);
      else if (!Array.isArray(result)) report(result);
      else {
        display.replaceChildren(...result.map(item => {
          const button = element('button', new Date(item.created).toLocaleString());
          button.onclick = () => report(item);
          return button;
        }));
        summary.textContent = result.length ? 'Выберите сохранённый отчёт' : 'Снимков для URL пока нет.';
      }
    } catch (error) { summary.textContent = error.message; }
    finally { scan.disabled = compareFile.disabled = references.disabled = history.disabled = false; }
  }

  scan.onclick = () => request('competitors/scan', {page: slug});
  compareFile.onclick = () => {
    if (!file.files[0]) { summary.textContent = 'Выберите файл HTML.'; return; }
    request('competitors/file', {page: slug}, file.files[0]);
  };
  references.onclick = () => request('competitors/references', {});
  history.onclick = () => request('competitors/history', {});
  dialog('Сравнение страниц и история', [
    element('small', 'Сравнивается статический HTML. Слова для проверки не являются оценкой позиций, спроса или рекомендацией к публикации.'),
    inputLabel, fileLabel, controls, summary, display
  ]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
});
