'use strict';

$('media-library').onclick = action(async () => {
  if (!state.project) return;
  const project = state.project;
  const selected = activePage().blocks.find((block) => block.id === state.selected);
  const query = element('input');
  query.type = 'search';
  query.placeholder = 'Название, источник или права';
  const scope = element('select');
  const file = element('input');
  file.type = 'file';
  file.accept = 'image/jpeg,image/png,image/webp,image/svg+xml,video/mp4';
  const search = element('button', 'Найти');
  const upload = element('button', 'Импортировать файл');
  const results = element('div', undefined, 'media-grid');
  const navigation = element('div', undefined, 'segments');
  const info = element('p');
  info.setAttribute('role', 'status');
  let offset = 0;
  for (const [key, name] of Object.entries({all: 'Все', project: 'Этот проект', image: 'Изображения', video: 'Видео'})) {
    scope.add(new Option(name, key));
  }
  function labelled(title, control) {
    const label = element('label', title);
    label.append(control);
    return label;
  }

  function card(item) {
    const panel = element('div', undefined, 'media-card');
    if (item.size !== null && item.kind === 'image') {
      const img = element('img');
      img.src = '/assets/' + item.filename;
      img.loading = 'lazy';
      img.alt = item.title;
      panel.append(img);
    } else {
      panel.append(element('p', item.size === null ? 'Файл отсутствует' : 'Видео MP4'));
    }
    panel.append(element('strong', item.title || item.filename));
    if (item.size !== null) panel.append(element('small', Math.ceil(item.size / 1024) + ' КБ'));
    const details = element('details');
    details.append(element('summary', 'Источник и данные о правах'));
    const inputs = {};
    for (const [key, title, max] of [['title', 'Название', 180], ['source', 'Источник', 500], ['rights', 'Права использования', 500]]) {
      const control = element('input');
      control.value = item[key];
      control.maxLength = max;
      inputs[key] = control;
      details.append(labelled(title, control));
    }
    const saveMetadata = element('button', 'Сохранить сведения');
    saveMetadata.disabled = item.size === null;
    saveMetadata.onclick = async () => {
      try {
        await api('media-library/metadata', { filename: item.filename, ...Object.fromEntries(
          Object.entries(inputs).map(([key, control]) => [key, control.value])) });
        await refresh();
      } catch (error) { info.textContent = error.message; }
    };
    details.append(saveMetadata);
    panel.append(details);
    const assign = element('button', 'В выбранный блок');
    const media = selected && (catalog.variants[selected.kind]?.media ||
      ({hero: 'image', image: 'image', text: 'image', video: 'video'}[selected.kind]));
    assign.disabled = item.size === null || comparisonFull(selected) || !(item.kind === media || (item.kind === 'image' && media === 'gallery'));
    assign.onclick = () => {
      if (state.project !== project || !activePage().blocks.includes(selected)) return;
      if (comparisonFull(selected)) return;
      if (media === 'gallery') {
        selected.body = [selected.body.trimEnd(), item.filename + '|'].filter(Boolean).join('\n');
      } else {
        selected.image = item.filename;
      }
      $('dialog').close();
      fields();
      changed();
    };
    panel.append(assign);
    return panel;
  }

  async function refresh() {
    const params = new URLSearchParams({ query: query.value, scope: scope.value, offset: String(offset) });
    const result = await api('media-library/' + project.id + '?' + params);
    results.replaceChildren(...result.items.map(card));
    info.textContent = result.total ? `Файлы ${offset + 1}–${offset + result.items.length} из ${result.total}` : 'Файлы не найдены.';
    navigation.replaceChildren();
    for (const [title, delta, disabled] of [['Назад', -24, !offset], ['Далее', 24, offset + 24 >= result.total]]) {
      const button = element('button', title);
      button.disabled = disabled;
      button.onclick = () => { offset += delta; refresh().catch((error) => { info.textContent = error.message; }); };
      navigation.append(button);
    }
  }
  search.onclick = () => { offset = 0; refresh().catch((error) => { info.textContent = error.message; }); };
  scope.onchange = search.onclick;
  upload.onclick = async () => {
    if (!file.files.length) { info.textContent = 'Выберите файл.'; return; }
    upload.disabled = true;
    try {
      const item = file.files[0];
      const saved = await api('media', item, true);
      if (!saved.existed) await api('media-library/metadata', {
        filename: saved.name, title: item.name.slice(0, 180), source: '', rights: ''
      });
      file.value = '';
      scope.value = 'all';
      query.value = saved.name;
      offset = 0;
      await refresh();
    } catch (error) { info.textContent = error.message; }
    finally { upload.disabled = false; }
  };
  const filters = element('div', undefined, 'geo-fields');
  filters.append(labelled('Поиск', query), labelled('Показать', scope), search);
  const uploader = element('div', undefined, 'geo-fields');
  uploader.append(labelled('Файл с компьютера', file), upload);
  dialog('Медиатека', [filters, uploader, info, results, navigation]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await refresh();
});
