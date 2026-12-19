'use strict';

$('media-library').onclick = action(async () => {
  if (!state.project) return;
  const project = state.project;
  const selected = activePage().blocks.find((block) => block.id === state.selected);
  const processing = catalog.imageProcessing;
  const marked = new Set();
  const query = element('input');
  query.type = 'search';
  query.placeholder = 'Название, источник или права';
  const scope = element('select');
  const file = element('input');
  file.type = 'file';
  file.accept = 'image/jpeg,image/png,image/webp,image/avif,image/svg+xml,video/mp4';
  const search = element('button', 'Найти');
  const upload = element('button', 'Импортировать файл');
  const results = element('div', undefined, 'media-grid');
  const navigation = element('div', undefined, 'segments');
  const info = element('p');
  info.setAttribute('role', 'status');
  const batch = element('details');
  const batchTitle = element('summary');
  const controls = element('div', undefined, 'geo-fields');
  const transform = element('button', 'Сохранить обработанные копии');
  const clear = element('button', 'Очистить выбор');
  const batchStatus = element('p');
  batchStatus.setAttribute('role', 'status');
  let offset = 0;
  let busy = false;
  let listed = [];
  let requestId = 0;
  const active = () => state.project === project && $('dialog').open && results.isConnected;
  for (const [key, name] of Object.entries({all: 'Все', project: 'Этот проект', image: 'Изображения',
    video: 'Видео', missing: 'Отсутствуют в проекте', exclusive: 'Только в этом проекте',
    shared: 'Общие с другими проектами', unused: 'Вне сохранённых проектов'})) {
    scope.add(new Option(name, key));
  }
  function labelled(title, control) {
    const label = element('label', title);
    label.append(control);
    return label;
  }
  function select(options) {
    const control = element('select');
    for (const [key, label] of Object.entries(options)) control.add(new Option(label, key));
    return control;
  }
  function number(min, max, value) {
    const control = element('input');
    Object.assign(control, {type: 'number', min, max, value, required: true});
    return control;
  }
  const format = select(processing.formats);
  const ratio = select({original: 'Без обрезки', square: '1 × 1', landscape: '16 × 9', portrait: '4 × 5'});
  const anchor = select({center: 'Центр', top: 'Верх', bottom: 'Низ', left: 'Слева', right: 'Справа'});
  const longEdge = number(1, 4096, 1200);
  const quality = number(1, 100, 80);

  function updateBatch() {
    batchTitle.textContent = `Обработка изображений · ${marked.size} из ${processing.batchLimit}`;
    transform.disabled = busy || !marked.size;
    clear.disabled = busy || !marked.size;
    format.disabled = ratio.disabled = longEdge.disabled = busy;
    anchor.disabled = busy || ratio.value === 'original';
    quality.disabled = busy || format.value === 'png';
    for (const checkbox of results.querySelectorAll('[data-media-selection]')) {
      checkbox.checked = marked.has(checkbox.dataset.mediaSelection);
      checkbox.disabled = busy;
    }
  }
  format.onchange = ratio.onchange = updateBatch;
  clear.onclick = () => { marked.clear(); updateBatch(); };

  function usagePanel(item) {
    const panel = element('div', undefined, 'media-usage');
    const inspect = element('button', 'Где используется');
    const list = element('div');
    list.setAttribute('aria-live', 'polite');
    async function load(start, button) {
      button.disabled = true;
      try {
        const params = new URLSearchParams({file: item.filename, offset: String(start)});
        const data = await api('media-library/usage?' + params);
        if (!active() || !panel.isConnected || !button.isConnected) return;
        if (!start) {
          list.replaceChildren(element('strong', data.total
            ? 'Сохранённых проектов — ' + data.total : 'В сохранённых проектах не найдено.'));
          inspect.textContent = 'Скрыть список';
        } else button.remove();
        for (const entry of data.items) {
          const label = entry.name + ' · версия ' + entry.revision
            + (entry.id === project.id ? ' · текущий' : '') + (entry.archived ? ' · архив' : '');
          list.append(element('p', label), element('small', entry.places.join(' / ')
            + (entry.total > entry.places.length ? ' и ещё ' + (entry.total - entry.places.length) : '')));
        }
        if (data.next_offset !== null) {
          const more = element('button', 'Ещё проекты');
          more.onclick = () => load(data.next_offset, more);
          list.append(more);
        }
      } catch (error) {
        info.textContent = error.message;
      } finally { button.disabled = false; }
    }
    inspect.onclick = () => {
      if (list.childElementCount) {
        list.replaceChildren();
        inspect.textContent = 'Где используется';
      } else load(0, inspect);
    };
    panel.append(inspect, list);
    return panel;
  }

  function card(item) {
    const panel = element('div', undefined, 'media-card');
    if (item.size !== null && item.kind === 'image') {
      const img = element('img');
      img.alt = item.title;
      loadThumbnail(img, item.filename);
      const view = element('a');
      view.href = '/assets/' + encodeURIComponent(item.filename);
      view.target = '_blank';
      view.rel = 'noopener noreferrer';
      view.setAttribute('aria-label', 'Открыть оригинал');
      view.append(img);
      panel.append(view);
    } else {
      panel.append(element('p', item.size === null ? 'Файл отсутствует' : 'Видео MP4'));
    }
    panel.append(element('strong', item.title || item.filename));
    if (item.original) {
      const size = bytes => (bytes / 1024).toLocaleString('ru', {maximumFractionDigits: 1});
      panel.append(element('small', `${item.width} × ${item.height} px · ${size(item.original_size)} → ${size(item.size)} КиБ`));
    } else if (item.size !== null) {
      panel.append(element('small', Math.ceil(item.size / 1024) + ' КБ'));
    }
    if (item.size !== null && Object.hasOwn(processing.formats, item.filename.split('.').at(-1))) {
      const choice = element('input');
      choice.type = 'checkbox';
      choice.dataset.mediaSelection = item.filename;
      choice.onchange = () => {
        batchStatus.textContent = '';
        if (!choice.checked) marked.delete(item.filename);
        else if (marked.size < processing.batchLimit) marked.add(item.filename);
        else batchStatus.textContent = `Выберите до ${processing.batchLimit} изображений.`;
        updateBatch();
      };
      panel.append(labelled('Выбрать для обработки', choice));
    }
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
        Object.assign(item, Object.fromEntries(Object.entries(inputs).map(([key, control]) => [key, control.value.trim()])));
        if (listed.some(row => row.original)) show(listed);
        else await refresh();
      } catch (error) { info.textContent = error.message; }
    };
    details.append(saveMetadata);
    panel.append(details, usagePanel(item));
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
        setBlockMedia(selected, item.filename);
      }
      $('dialog').close();
      fields();
      changed();
    };
    panel.append(assign);
    return panel;
  }

  function show(items) {
    listed = items;
    results.replaceChildren(...items.map(card));
    updateBatch();
  }
  async function refresh() {
    const token = ++requestId;
    const params = new URLSearchParams({ query: query.value, scope: scope.value, offset: String(offset) });
    const result = await api('media-library/' + project.id + '?' + params);
    if (!active() || token !== requestId) return;
    show(result.items);
    info.textContent = result.total ? `Файлы ${offset + 1}–${offset + result.items.length} из ${result.total}` : 'Файлы не найдены.';
    if (scope.value === 'unused') info.textContent += ' Файлы могут понадобиться для истории и черновиков.';
    navigation.replaceChildren();
    for (const [title, delta, disabled] of [['Назад', -24, !offset], ['Далее', 24, offset + 24 >= result.total]]) {
      const button = element('button', title);
      button.disabled = disabled;
      button.onclick = () => { offset += delta; refresh().catch((error) => { info.textContent = error.message; }); };
      navigation.append(button);
    }
  }
  transform.onclick = async () => {
    if (!longEdge.reportValidity() || !quality.reportValidity()) return;
    const options = {id: project.id, files: [...marked], format: format.value, ratio: ratio.value,
      anchor: anchor.value, long_edge: longEdge.valueAsNumber, quality: quality.valueAsNumber};
    busy = true;
    batchStatus.textContent = 'Обрабатываются изображения…';
    updateBatch();
    try {
      const result = await api('media-library/transform', options);
      if (!active()) return;
      ++requestId;
      marked.clear();
      navigation.replaceChildren();
      show(result.items);
      info.textContent = `Обработано изображений — ${result.items.length}.`;
      batchStatus.textContent = '';
    } catch (error) { batchStatus.textContent = error.message; }
    finally { busy = false; if (active()) updateBatch(); }
  };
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
      if (saved.existed && active()) info.textContent = 'Такой файл уже есть в медиатеке. Показана существующая запись.';
    } catch (error) { info.textContent = error.message; }
    finally { upload.disabled = false; }
  };
  const filters = element('div', undefined, 'geo-fields');
  const csv = element('a', 'Файлы проекта и права · CSV');
  csv.href = '/api/media-library/' + project.id + '?export=csv';
  csv.download = 'project-media.csv';
  filters.append(labelled('Поиск', query), labelled('Показать', scope), search, csv);
  const uploader = element('div', undefined, 'geo-fields');
  uploader.append(labelled('Файл с компьютера', file), upload);
  controls.append(labelled('Формат копии', format), labelled('Пропорции обрезки', ratio),
    labelled('Фокус обрезки', anchor), labelled('Длинная сторона, px', longEdge), labelled('Качество', quality), transform, clear);
  batch.append(batchTitle, controls, batchStatus);
  updateBatch();
  const composition = aiImageComposer(project, {useImage: async (filename) => {
    scope.value = 'all';
    query.value = filename;
    offset = 0;
    await refresh();
  }});
  const hint = element('small', 'Поиск использования и CSV учитывают последние сохранённые версии, включая архивные проекты. Сведения об источнике и правах общие для всех проектов.');
  dialog('Медиатека', [filters, hint, uploader, composition, batch, info, results, navigation]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await refresh();
});
