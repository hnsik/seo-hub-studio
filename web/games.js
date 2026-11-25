'use strict';

$('game-database').onclick = action(async () => {
  await save();
  const fields = {
    name: 'Название', aliases: 'Другие названия', developer: 'Разработчик', category: 'Категория',
    description: 'Описание', mechanics: 'Механика', rules: 'Правила', source: 'Официальный источник',
    verified_on: 'Дата проверки', rtp: 'RTP, %', multiplier: 'Максимальный множитель',
    demo: 'Ссылка на демо', languages: 'Языки', geo: 'Ограничения GEO',
    media: 'Ссылка на разрешённые материалы', notes: 'Внутренние заметки'
  };
  const search = element('input');
  search.type = 'search';
  search.placeholder = 'Название, разработчик или категория';
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');
  const navigation = element('div', undefined, 'segments');
  const editor = element('div');
  const template = element('select');
  catalog.templates.forEach((name, index) => template.add(new Option(name, index)));
  const newGame = element('button', 'Новая карточка');
  const find = element('button', 'Найти');
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  const importButton = element('button', 'Импорт CSV');
  const exportButton = element('a', 'Скачать CSV');
  exportButton.href = '/api/games/export';
  const buttons = element('div', undefined, 'geo-fields');
  buttons.append(labelled('Поиск', search), find, newGame, labelled('CSV UTF-8', file), importButton, exportButton);
  let offset = 0;

  function labelled(title, control) {
    const label = element('label', title);
    label.append(control);
    return label;
  }

  function showForm(record) {
    const form = element('div', undefined, 'geo-fields game-fields');
    const values = {};
    for (const [key, title] of Object.entries(fields)) {
      const large = ['description', 'mechanics', 'rules', 'notes'].includes(key);
      const input = element(large ? 'textarea' : 'input');
      if (key === 'verified_on') input.type = 'date';
      input.value = record[key] || '';
      values[key] = input;
      form.append(labelled(title, input));
    }
    const saveCard = element('button', 'Сохранить карточку', 'primary');
    const build = element('button', 'Создать проект по карточке');
    build.disabled = !record.id;
    const controls = element('div', undefined, 'geo-fields');
    controls.append(saveCard, labelled('Палитра проекта', template), build);
    const notice = element('small', 'Для RTP и максимального множителя нужны официальный источник и дата проверки.');
    editor.replaceChildren(element('h3', record.name || 'Новая карточка'), notice, form, controls);

    saveCard.onclick = async () => {
      saveCard.disabled = true;
      try {
        const data = Object.fromEntries(Object.entries(values).map(([key, input]) => [key, input.value]));
        const saved = await api('games/save', { ...data, id: record.id, revision: record.revision });
        showForm(saved);
        await refresh();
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
    const params = new URLSearchParams({ query: search.value.trim(), offset: String(offset) });
    const result = await api('games?' + params);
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
  newGame.onclick = () => showForm({});
  find.onclick = () => { offset = 0; refresh().catch((error) => { statusLine.textContent = error.message; }); };
  search.onkeydown = (event) => { if (event.key === 'Enter') find.click(); };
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
  dialog('Каталог игр', [buttons, statusLine, list, navigation, editor]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await refresh();
});
