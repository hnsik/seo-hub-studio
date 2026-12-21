'use strict';

const gameCatalogButton = $('game-database');
const gameBadge = element('span');
gameBadge.setAttribute('aria-live', 'polite');
gameCatalogButton.setAttribute('aria-label', 'Каталог игр');
gameCatalogButton.append(gameBadge);

let unreadTrends = 0;
function showGameBadge(count, trends = unreadTrends) {
  unreadTrends = trends;
  const text = (count ? ` · Новых записей: ${count}` : '') + (trends ? ` · Изменения интереса: ${trends}` : '');
  if (gameBadge.textContent !== text) gameBadge.textContent = text;
}

async function readGameBadge() {
  if (!document.hidden) {
    try { const badge = await api('games/unread'); showGameBadge(badge.new, badge.trends); }
    catch { /* The next refresh can run after a local server restart. */ }
  }
}

readGameBadge();
setInterval(readGameBadge, 60000);

$('game-database').onclick = action(async () => {
  await save();
  const fields = {
    name: 'Название', aliases: 'Другие названия', developer: 'Разработчик', category: 'Категория',
    description: 'Описание', mechanics: 'Механика', rules: 'Правила', source: 'Официальный источник',
    verified_on: 'Дата проверки', released_on: 'Дата выпуска', rtp: 'RTP, %', multiplier: 'Максимальный множитель',
    demo: 'Ссылка на демо', languages: 'Языки', geo: 'Ограничения GEO',
    media: 'Ссылка на разрешённые материалы', notes: 'Внутренние заметки'
  };
  const search = element('input');
  search.type = 'search';
  search.placeholder = 'Название, разработчик или категория';
  const developer = element('input');
  const category = element('input');
  const scope = element('select');
  for (const [value, title] of [['', 'Все игры'], ['watched', 'Список наблюдения'], ['favorite', 'Избранное']]) {
    scope.add(new Option(title, value));
  }
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');
  const navigation = element('div', undefined, 'segments');
  const editor = element('div');
  const template = element('select');
  catalog.templates.forEach((name, index) => template.add(new Option(name, index)));
  const newGame = element('button', 'Новая карточка');
  const find = element('button', 'Найти');
  const discovery = element('button', 'Новые релизы');
  const alerts = element('button', 'Изменения интереса');
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  const importButton = element('button', 'Импорт CSV');
  const exportButton = element('a', 'Скачать CSV');
  exportButton.href = '/api/games/export';
  const buttons = element('div', undefined, 'geo-fields');
  buttons.append(labelled('Поиск', search), labelled('Фильтр по разработчику', developer),
    labelled('Фильтр по жанру', category), labelled('Список', scope), find, newGame, discovery, alerts,
    labelled('CSV UTF-8', file), importButton, exportButton);
  const catalogView = element('div');
  catalogView.append(buttons, list, navigation, editor);
  const detailView = element('div');
  detailView.hidden = true;
  let offset = 0;
  let request = 0;

  function labelled(title, control) {
    const label = element('label', title);
    if (control.tagName === 'SELECT') control.setAttribute('aria-label', title);
    label.append(control);
    return label;
  }

  function showForm(record) {
    const form = element('div', undefined, 'geo-fields game-fields');
    const values = {};
    for (const [key, title] of Object.entries(fields)) {
      const large = ['description', 'mechanics', 'rules', 'notes'].includes(key);
      const input = element(large ? 'textarea' : 'input');
      if (key === 'verified_on' || key === 'released_on') input.type = 'date';
      input.value = record[key] || '';
      values[key] = input;
      form.append(labelled(title, input));
    }
    const flags = {};
    for (const [key, title] of [['watched', 'Следить за игрой'], ['favorite', 'В избранное']]) {
      const input = element('input');
      input.type = 'checkbox';
      input.checked = Boolean(record[key]);
      flags[key] = input;
      form.append(labelled(title, input));
    }
    const saveCard = element('button', 'Сохранить карточку', 'primary');
    const build = element('button', 'Создать проект по карточке');
    build.disabled = !record.id;
    const trends = element('button', 'История интереса');
    trends.disabled = !record.id || !record.watched;
    trends.onclick = () => openDetail((body) => gameMonitorView(body, record, labelled, run));
    const controls = element('div', undefined, 'geo-fields');
    controls.append(saveCard, trends, labelled('Палитра проекта', template), build);
    const notice = element('small', 'Для даты выпуска, RTP и максимального множителя нужны официальный источник и дата проверки.');
    editor.replaceChildren(element('h3', record.name || 'Новая карточка'), notice, form, controls);

    saveCard.onclick = async () => {
      saveCard.disabled = true;
      try {
        const data = Object.fromEntries(Object.entries(values).map(([key, input]) => [key, input.value]));
        const marks = Object.fromEntries(Object.entries(flags).map(([key, input]) => [key, input.checked]));
        const saved = await api('games/save', { ...data, ...marks, id: record.id, revision: record.revision,
          discovery: record.discovery });
        showForm(saved);
        await refresh();
        if (record.discovery) await refreshNewCount();
        statusLine.textContent = 'Карточка сохранена.';
      } catch (error) { statusLine.textContent = error.message; }
      finally { saveCard.disabled = false; }
    };
    build.onclick = async () => {
      build.disabled = true;
      try {
        await create('games/project', { game: record.id, template: Number(template.value) });
        $('dialog').close();
      } catch (error) { statusLine.textContent = error.message; }
      finally { build.disabled = false; }
    };
  }

  async function refresh() {
    const sequence = ++request;
    const params = new URLSearchParams({ query: search.value.trim(), developer: developer.value.trim(),
      category: category.value.trim(), scope: scope.value, offset: String(offset) });
    const result = await api('games?' + params);
    if (sequence !== request) return;
    list.replaceChildren(...result.items.map((record) => {
      const button = element('button', [record.name, record.developer, record.category].filter(Boolean).join(' · '));
      button.onclick = () => showForm(record);
      return button;
    }));
    navigation.replaceChildren();
    for (const [name, delta, blocked] of [['Назад', -40, !offset], ['Далее', 40, offset + 40 >= result.total]]) {
      const button = element('button', name);
      button.disabled = blocked;
      button.onclick = () => { offset += delta; refresh().catch((error) => { statusLine.textContent = error.message; }); };
      navigation.append(button);
    }
    statusLine.textContent = result.total ? `Найдено записей: ${result.total}` : 'Карточек пока нет.';
  }
  async function run(work) {
    try { await work(); }
    catch (error) { statusLine.textContent = error.message; }
  }
  function openCatalog() {
    catalogView.hidden = false;
    detailView.hidden = true;
    detailView.replaceChildren();
  }
  function openDetail(build) {
    const back = element('button', 'К каталогу игр');
    back.onclick = () => { openCatalog(); run(refresh); };
    const body = element('div');
    detailView.replaceChildren(back, body);
    catalogView.hidden = true;
    detailView.hidden = false;
    run(() => build(body));
  }
  function showNewCount(count) {
    discovery.textContent = count ? `Новые релизы (${count})` : 'Новые релизы';
    showGameBadge(count);
  }
  async function refreshNewCount() {
    const data = await api('games/unread');
    unreadTrends = data.trends;
    alerts.textContent = data.trends ? `Изменения интереса (${data.trends})` : 'Изменения интереса';
    showNewCount(data.new);
  }
  alerts.onclick = () => openDetail(async (body) => {
    async function showAlerts() {
      const report = await api('games/trend-alerts');
      body.replaceChildren(element('h3', 'Изменения интереса'));
      if (!report.total) body.append(element('p', 'Новых изменений пока нет.'));
      for (const row of report.items) {
        const entry = element('article');
        const details = Object.values(row.dimensions).filter(Boolean).join(' · ');
        entry.append(element('h4', row.name + ' · ' + row.query), element('p', details),
          element('p', (row.metric === 'volume' ? 'Частотность' : 'Индекс интереса') +
            ` · ${row.previous}: ${row.before} → ${row.latest}: ${row.after}`));
        const review = element('button', 'Отметить прочитанным');
        review.onclick = () => run(async () => {
          await api('games/trend-alerts/review', {watch: row.watch, scope: row.scope,
            previous: row.previous, latest: row.latest, before: row.before, after: row.after});
          await showAlerts();
          await refreshNewCount();
        });
        entry.append(review);
        body.append(entry);
      }
    }
    await showAlerts();
  });
  discovery.onclick = () => openDetail((body) => gameDiscoveryView(body, labelled, run, showNewCount, (entry) => {
    openCatalog();
    showForm({name: entry.name, developer: entry.developer, category: entry.category, description: entry.description,
      source: entry.source, media: entry.media, discovery: entry.id});
    statusLine.textContent = 'Проверьте поля и сохраните карточку.';
  }));
  newGame.onclick = () => showForm({});
  find.onclick = () => { offset = 0; refresh().catch((error) => { statusLine.textContent = error.message; }); };
  for (const input of [search, developer, category]) input.onkeydown = (event) => {
    if (event.key === 'Enter') find.click();
  };
  scope.onchange = () => find.click();
  importButton.onclick = async () => {
    if (!file.files.length) { statusLine.textContent = 'Выберите CSV с колонкой name.'; return; }
    importButton.disabled = true;
    try {
      const report = await api('games/import', file.files[0], true);
      file.value = '';
      offset = 0;
      await refresh();
      statusLine.textContent = `Добавлено: ${report.imported}, пропущено повторов: ${report.skipped}.`;
    } catch (error) { statusLine.textContent = error.message; }
    finally { importButton.disabled = false; }
  };
  dialog('Каталог игр', [statusLine, catalogView, detailView]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await Promise.all([refresh(), refreshNewCount()]);
});
