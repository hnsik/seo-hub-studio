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
  const controls = element('div', undefined, 'segments');
  controls.append(scan, history);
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
    const change = data.has_previous ? (data.changed.join(', ') || 'изменений не обнаружено') : 'первый снимок';
    summary.textContent = `${data.public.address} · ${new Date(data.created).toLocaleString()} · ${change}`;
  }

  async function request(endpoint, data) {
    scan.disabled = history.disabled = true;
    display.replaceChildren();
    summary.textContent = 'Обработка…';
    try {
      const result = await api(endpoint, {id: project.id, url: input.value.trim(), ...data});
      if (!Array.isArray(result)) report(result);
      else {
        display.replaceChildren(...result.map(item => {
          const button = element('button', new Date(item.created).toLocaleString());
          button.onclick = () => report(item);
          return button;
        }));
        summary.textContent = result.length ? 'Выберите сохранённый отчёт' : 'Снимков для URL пока нет.';
      }
    } catch (error) { summary.textContent = error.message; }
    finally { scan.disabled = history.disabled = false; }
  }

  scan.onclick = () => request('competitors/scan', {page: slug});
  history.onclick = () => request('competitors/history', {});
  dialog('Сравнение страниц и история', [
    element('small', 'Сравнивается статический HTML. Слова для проверки не являются оценкой позиций, спроса или рекомендацией к публикации.'),
    inputLabel, controls, summary, display
  ]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
});
