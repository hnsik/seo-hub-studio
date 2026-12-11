'use strict';

$('compliance').onclick = action(async () => {
  await save();
  if (!state.project) return;
  const id = state.project.id;
  const names = new Intl.DisplayNames('ru', {type: 'region'});
  const country = element('select');
  country.add(new Option('Выберите страну', ''));
  for (const code of researchCountryCodes) country.add(new Option(names.of(code) + ' · ' + code, code));
  const category = element('select');
  const status = element('select');
  const source = element('input');
  source.type = 'url';
  source.maxLength = 1500;
  const note = element('textarea');
  note.maxLength = 1500;
  const checked = element('input');
  checked.type = 'date';
  const material = element('input');
  material.type = 'checkbox';
  const resolved = element('input');
  resolved.type = 'checkbox';
  const release = field('Повторная проверка позволяет снять блокировку', resolved);
  const signal = element('p');
  const links = element('ul');
  const saved = element('p');
  const sourceMessage = element('p');
  const check = element('button', 'Сверить текст источника');
  const apply = element('button', 'Сохранить вывод', 'primary');
  const history = element('button', 'История проверок');
  const past = element('ol');
  const holds = element('p');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const form = element('fieldset');
  form.hidden = true;
  let data;

  function field(caption, input) {
    const label = element('label', caption);
    label.append(input);
    return label;
  }
  function showHolds(rows) {
    holds.textContent = rows.length ? 'Публикация по расписанию и массовая отправка заблокированы. Страны: ' +
      [...new Set(rows.map(row => names.of(row.country)))].join(', ') : 'Существенных ограничений в журнале проекта нет.';
  }
  function showSource(row) {
    sourceMessage.textContent = row ? (row.changed ? 'Текст источника изменился с первой сверки.' : 'Текст совпадает с первой сверкой.') +
      ' ' + new Date(row.observed).toLocaleString() : '';
  }
  function draw() {
    const item = data.categories.find(row => row.key === category.value);
    const review = item.review;
    signal.textContent = item.observation || '';
    saved.textContent = review ? 'Проверено ' + review.checked + ' · ревизия проекта ' + review.project_revision +
      (review.project_revision !== data.project_revision ? ' · после проверки проект изменён' : '') : 'Вывод по этой области ещё не записан.';
    status.value = review?.status || 'unknown';
    source.value = review?.source || '';
    note.value = review?.note || '';
    const now = new Date();
    checked.value = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    material.checked = Boolean(review?.hold && status.value === 'restricted');
    material.disabled = status.value !== 'restricted';
    resolved.checked = false;
    release.hidden = !review?.hold;
    check.disabled = !review?.source;
    history.disabled = !review;
    showSource(review?.source_check);
    past.replaceChildren();
    links.replaceChildren();
    for (const [title, url] of item.references) {
      const link = element('a', title);
      Object.assign(link, {href: url, target: '_blank', rel: 'noopener noreferrer'});
      const li = element('li');
      li.append(link);
      links.append(li);
    }
  }
  async function run(operation) {
    country.disabled = form.disabled = true;
    feedback.textContent = '';
    try { await operation(); } catch (error) { feedback.textContent = error.message; }
    finally { country.disabled = form.disabled = false; }
  }
  async function openCountry() {
    form.hidden = true;
    if (!country.value) return;
    data = await api('compliance', {id, country: country.value});
    category.replaceChildren(...data.categories.map(row => new Option(row.title, row.key)));
    status.replaceChildren(...Object.entries(data.statuses).map(([key, title]) => new Option(title, key)));
    showHolds(data.holds);
    draw();
    form.hidden = false;
  }
  country.onchange = () => run(openCountry);
  category.onchange = () => { feedback.textContent = ''; draw(); };
  status.onchange = () => {
    material.disabled = status.value !== 'restricted';
    if (material.disabled) material.checked = false;
  };
  resolved.onchange = () => { if (resolved.checked) material.checked = false; };
  material.onchange = () => { if (material.checked) resolved.checked = false; };
  function selection() {
    const row = data.categories.find(r => r.key === category.value);
    return {id, country: country.value, category: row.key, version: row.review?.version || 0};
  }
  apply.onclick = () => run(async () => {
    data = await api('compliance/save', {...selection(), project_revision: data.project_revision, status: status.value,
      source: source.value.trim(), note: note.value.trim(), checked: checked.value, material: material.checked,
      resolved: resolved.checked});
    showHolds(data.holds);
    draw();
    feedback.textContent = 'Вывод сохранён.';
  });
  check.onclick = () => run(async () => {
    const record = selection();
    const row = data.categories.find(item => item.key === record.category).review;
    if (source.value.trim() !== row.source) throw Error('Сохраните новый адрес перед сверкой.');
    row.source_check = await api('compliance/source', record);
    showSource(row.source_check);
  });
  history.onclick = () => run(async () => {
    const rows = await api('compliance/history', selection());
    past.replaceChildren(...rows.map(row => element('li', row.checked + ' · ' + data.statuses[row.status] +
      ' · ' + row.note + (row.source ? ' · ' + row.source : '') + (row.hold ? ' · действует блокировка' : ''))));
  });
  form.append(field('Область проверки', category), signal, links, saved, field('Вывод проверки', status),
    field('Дата проверки', checked), field('Адрес источника', source), field('Основание вывода', note),
    field('Существенное ограничение для публикации', material), release, apply, check, history, sourceMessage, past);
  dialog('Ограничения по странам', [field('Целевая страна', country), holds, form, feedback,
    element('small', 'Записывайте выводы по применимым официальным источникам. Studio показывает признаки в проекте и изменения текста источника. Юридическую оценку проводит специалист.')]);
  await run(async () => {
    const initial = await api('compliance/index', {id});
    showHolds(initial.holds);
    if (initial.countries.length) { country.value = initial.countries[0]; await openCountry(); }
  });
});
