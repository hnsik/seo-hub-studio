'use strict';

const $ = (id) => document.getElementById(id);
const state = { project: null, selected: null, slug: '', tab: 'content', dirty: false, saveTask: null, timer: null };
const edits = { current: null, undo: [], redo: [], group: null, recordedAt: 0 };
const preview = $('preview');
const previewMode = $('preview-edit-mode');
let previewSession = null;
let draggedBlock = null;
let blockClipboard = null;
let targetWidth = 1366;
let responsiveDevice = 'mobile';
let catalog;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function status(text, error = false) {
  $('status').textContent = text;
  $('status').classList.toggle('error', error);
}

async function api(path, data, raw = false) {
  const options = data === undefined ? {} : {
    method: 'POST',
    headers: { 'X-Studio': '1', 'Content-Type': raw ? 'application/octet-stream' : 'application/json' },
    body: raw ? data : JSON.stringify(data)
  };
  const response = await fetch('/api/' + path, options);
  const json = response.headers.get('content-type')?.includes('application/json');
  if (!response.ok) throw Error(json ? (await response.json()).error : `Ошибка ${response.status}`);
  return json ? response.json() : response.blob();
}

function loadThumbnail(image, filename) {
  const encoded = encodeURIComponent(filename);
  const original = '/assets/' + encoded;
  image.loading = 'lazy';
  if (Object.hasOwn(catalog.imageProcessing.formats, filename.split('.').at(-1))) {
    image.addEventListener('error', () => { image.src = original; }, {once: true});
    image.src = '/api/media-library/thumbnail/' + encoded;
  } else image.src = original;
}

function action(callback) {
  return async (...args) => {
    try { await callback(...args); } catch (error) { status(error.message, true); }
  };
}

function updatePreview() {
  const url = '/preview/' + state.project.id;
  const query = new URLSearchParams({ page: state.slug });
  $('preview-link').href = url + '?' + query;
  query.set('v', state.project.revision);
  const source = url + '?' + query;
  if (previewMode.getAttribute('aria-pressed') === 'false') {
    previewSession = null;
    if (preview.getAttribute('src') !== source) preview.src = source;
    return;
  }
  const samePage = previewSession?.project === state.project && previewSession.slug === state.slug;
  if (samePage && (previewSession.source === source || previewSession.draft)) return;
  const channel = crypto.randomUUID().replaceAll('-', '');
  previewSession = {
    source, channel, project: state.project, slug: state.slug,
    scroll: samePage ? previewSession.scroll : 0, ready: false, draft: false
  };
  query.set('edit', channel);
  preview.src = url + '?' + query;
}

function syncPreviewSelection(restoreScroll = false) {
  const session = previewSession;
  if (!session?.ready) return;
  preview.contentWindow.postMessage({
    channel: session.channel, selected: state.selected, scroll: restoreScroll ? session.scroll : undefined
  }, '*');
}

previewMode.onclick = () => {
  const editing = previewMode.getAttribute('aria-pressed') === 'false';
  previewMode.setAttribute('aria-pressed', String(editing));
  $('preview-edit-help').hidden = !editing;
  updatePreview();
};

window.addEventListener('message', ({source, origin, data}) => {
  const session = previewSession;
  if (!session || source !== preview.contentWindow || origin !== 'null' || data?.channel !== session.channel
      || session.project !== state.project || session.slug !== state.slug) return;
  if (data.type === 'ready') {
    session.ready = true;
    syncPreviewSelection(true);
    return;
  }
  if (data.type === 'scroll' && Number.isFinite(data.scroll)) {
    session.scroll = data.scroll;
    return;
  }
  if (data.type === 'draft' && typeof data.active === 'boolean') {
    session.draft = data.active;
    if (!session.draft) updatePreview();
    return;
  }
  const block = activePage().blocks.find((item) => item.id === data.block);
  if (!block) return;
  if (data.type === 'select') {
    if (state.selected === block.id && state.tab === 'content') return;
    state.selected = block.id;
    setTab('content');
    displayBlocks();
    rememberContext();
    return;
  }
  const limit = {title: 240, body: 12000, overline: 160, tagline: 160}[data.field];
  if (data.type !== 'apply' || !['title', 'body', 'overline', 'tagline'].includes(data.field)
      || (data.field === 'overline' && block.kind !== 'hero')
      || (data.field === 'tagline' && block.kind !== 'header')
      || typeof block[data.field] !== 'string' || typeof data.value !== 'string' || data.value.length > limit) return;
  if (block[data.field].replace(/\r\n?/g, '\n') !== data.before) {
    session.source = '';
    status('Поле изменилось в панели настроек. Повторите правку в предпросмотре.', true);
    return;
  }
  block[data.field] = data.value;
  state.selected = block.id;
  setTab('content');
  displayBlocks();
  changed();
});

function snapshot() {
  const {id, revision, ...content} = state.project;
  return {body: JSON.stringify(content), slug: state.slug, selected: state.selected};
}

function editButtons() {
  $('editor-undo').disabled = !edits.undo.length;
  $('editor-redo').disabled = !edits.redo.length;
  const blocks = state.project ? activePage().blocks : [];
  $('block-copy').disabled = !blocks.some((block) => block.id === state.selected);
  $('block-paste').disabled = !state.project || !blockClipboard || blocks.length >= 100;
}

function pushEdit(stack, entry) {
  stack.push(entry);
  let size = stack.reduce((sum, row) => sum + row.body.length, 0);
  while (stack.length > 1 && (stack.length > 40 || size > 8 * 1024 * 1024)) {
    size -= stack.shift().body.length;
  }
}

function rememberContext() {
  edits.group = null;
  if (edits.current) edits.current = {...edits.current, slug: state.slug, selected: state.selected};
  editButtons();
}

function rememberEdit(group = null) {
  const current = snapshot();
  if (edits.current && edits.current.body !== current.body) {
    const now = performance.now();
    if (!group || edits.group !== group || now - edits.recordedAt > 700) {
      pushEdit(edits.undo, edits.current);
    }
    edits.redo.length = 0;
    edits.group = group;
    edits.recordedAt = now;
  }
  edits.current = current;
  editButtons();
}

function scheduleSave() {
  state.dirty = true;
  status('Изменения ожидают сохранения');
  clearTimeout(state.timer);
  state.timer = setTimeout(action(save), 550);
}

function changed(group = null) {
  rememberEdit(group);
  scheduleSave();
}

function stepEdit(source, destination) {
  if (!state.project || !source.length) return;
  const next = source.pop();
  pushEdit(destination, snapshot());
  const project = state.project;
  for (const key of Object.keys(project)) {
    if (key !== 'id' && key !== 'revision') delete project[key];
  }
  Object.assign(project, JSON.parse(next.body));
  selectPage(next.slug, next.selected, false);
  edits.current = snapshot();
  rememberContext();
  scheduleSave();
}

async function save() {
  clearTimeout(state.timer);
  while (state.saveTask) await state.saveTask;
  if (!state.project || !state.dirty) return;
  state.dirty = false;
  const project = state.project;
  state.saveTask = api('save', project).then((saved) => {
    project.revision = saved.revision;
    $('name').textContent = project.name;
    const item = catalog.projects.find((row) => row.id === project.id);
    if (item && item.name !== saved.name) {
      item.name = saved.name;
      displayProjects();
    }
    displayPagePicker();
    if (!state.dirty) updatePreview();
    status(state.dirty ? 'Изменения ожидают сохранения' : '✓ Сохранено');
  }).catch((error) => {
    state.dirty = true;
    throw error;
  }).finally(() => { state.saveTask = null; });
  await state.saveTask;
}

function displayProjects() {
  const query = $('search').value.toLowerCase().trim();
  const buttons = catalog.projects.filter((row) => !row.archived && row.name.toLowerCase().includes(query)).map((row) => {
    const button = element('button', row.name);
    button.setAttribute('aria-current', String(row.id === state.project?.id));
    button.onclick = action(async () => {
      await save();
      open(await api('project/' + row.id));
    });
    return button;
  });
  $('projects').replaceChildren(...buttons);
}

function activePage() {
  return state.project.pages?.find((page) => page.slug === state.slug) ?? state.project;
}

function displayPagePicker() {
  const picker = $('pages');
  picker.replaceChildren(new Option('Главная', ''));
  for (const page of state.project.pages ?? []) picker.add(new Option(page.translation_of ? `${page.name} · ${page.lang}` : page.name, page.slug));
  picker.value = state.slug;
  $('page-remove').disabled = !state.slug;
}

function selectPage(slug, selected = null, showPreview = true) {
  state.slug = state.project.pages?.some((page) => page.slug === slug) ? slug : '';
  const page = activePage();
  state.selected = page.blocks.find((block) => block.id === selected)?.id
    ?? page.blocks.find((block) => (catalog.variants[block.kind]?.renderer ?? block.kind) === 'hero')?.id
    ?? page.blocks[0]?.id;
  displayPagePicker();
  if (showPreview) updatePreview();
  displayBlocks();
  fields();
}

function open(project, slug = '', record = false) {
  const sameProject = state.project?.id === project.id;
  state.project = project;
  state.dirty = false;
  $('name').textContent = project.name;
  displayProjects();
  selectPage(slug);
  if (sameProject && record) {
    rememberEdit();
  } else {
    const current = snapshot();
    if (!sameProject || edits.current?.body !== current.body) {
      edits.undo.length = 0;
      edits.redo.length = 0;
    }
    edits.current = current;
  }
  rememberContext();
  for (const id of ['duplicate', 'history', 'rank-tracker', 'analytics', 'search-intent', 'compliance', 'cannibalization', 'site-health', 'connection-diagnostics', 'domain-registration', 'dns-manager', 'site-migration', 'preview-edit-mode',
    'backlinks', 'serp-archive']) $(id).disabled = false;
  status('✓ Открыт');
}

function blockPath(block) {
  return block.containers ?? [];
}

function setBlockPath(block, path) {
  if (path.length) block.containers = path.slice();
  else delete block.containers;
}

function isGroupable(block) {
  return !catalog.fixedOrderTypes.includes(block.kind);
}

function blockCaption(block) {
  const label = catalog.types[block.kind];
  return label + (block.title && !['header', 'hero'].includes(block.kind) ? ' · ' + block.title : '');
}

function blockTree(blocks) {
  const root = [];
  const groups = new Map();
  blocks.forEach((block, index) => {
    let entries = root;
    for (const id of blockPath(block)) {
      let group = groups.get(id);
      if (!group) {
        const number = groups.size + 1;
        group = {id, number, from: index, children: [], caption: 'Контейнер ' + number};
        groups.set(id, group);
        entries.push(group);
      }
      group.to = index + 1;
      entries = group.children;
    }
    entries.push({block, from: index, to: index + 1, caption: blockCaption(block)});
  });
  return {root, groups};
}

function moveStructureEntry(blocks, entry, target) {
  const span = entry.to - entry.from;
  const moved = blocks.splice(entry.from, span);
  blocks.splice(target.from < entry.from ? target.from : target.to - span, 0, ...moved);
}

function structureChanged() {
  const page = activePage();
  if (page.container_layout) {
    const used = new Set(page.blocks.flatMap(blockPath));
    for (const id of Object.keys(page.container_layout)) {
      if (!used.has(id)) delete page.container_layout[id];
    }
    if (!Object.keys(page.container_layout).length) delete page.container_layout;
  }
  displayBlocks();
  fields();
  changed();
}

function editContainerLayout(page, entry) {
  const form = element('form', undefined, 'container-layout-form');
  const before = page.container_layout?.[entry.id] ?? {};
  const profiles = Object.entries({mobile: 'Смартфон', tablet: 'Планшет', desktop: 'Десктоп'}).map(([device, title]) => {
    const fields = element('details');
    fields.open = device === responsiveDevice;
    fields.append(element('summary', title));
    const settings = before[device] ?? {};
    function field(label, control) {
      const wrapper = element('label', label);
      wrapper.append(control);
      fields.append(wrapper);
      return control;
    }
    function choice(label, values, selected) {
      const control = field(label, element('select'));
      control.setAttribute('aria-label', label);
      Object.entries(values).forEach(([value, text]) => control.add(new Option(text, value)));
      control.value = selected;
      return control;
    }
    function number(label, value, min, max) {
      const control = field(label, element('input'));
      Object.assign(control, {type: 'number', min, max, value, required: true});
      return control;
    }
    const mode = choice('Раскладка', {flow: 'Обычная', flex: 'Flexbox', grid: 'Grid'}, settings.mode ?? 'flow');
    const gap = number('Расстояние между элементами, px', settings.gap ?? 12, 0, 64);
    const align = choice('Выравнивание элементов', {
      stretch: 'Растянуть', start: 'В начале', center: 'По центру', end: 'В конце'
    }, settings.align ?? 'stretch');
    const columns = number('Колонки', settings.columns ?? 2, 1, 4);
    const direction = choice('Направление Flexbox', {row: 'Строка с переносом', column: 'Столбец'},
      settings.direction ?? 'row');
    mode.onchange = () => {
      for (const [control, visible] of [[gap, mode.value !== 'flow'], [align, mode.value !== 'flow'],
        [columns, mode.value === 'grid'], [direction, mode.value === 'flex']]) {
        control.disabled = !visible;
        control.parentElement.hidden = !visible;
      }
    };
    mode.onchange();
    form.append(fields);
    return {device, mode, gap, align, columns, direction};
  });
  const submit = element('button', 'Применить раскладку', 'primary');
  submit.type = 'submit';
  form.append(submit);
  form.addEventListener('invalid', (event) => {
    event.target.closest('details').open = true;
  }, true);
  form.onsubmit = (event) => {
    event.preventDefault();
    if (activePage() !== page) return;
    const layouts = {};
    for (const {device, mode, gap, align, columns, direction} of profiles) {
      if (mode.value === 'flow') continue;
      const settings = {mode: mode.value, gap: gap.valueAsNumber, align: align.value};
      if (mode.value === 'grid') settings.columns = columns.valueAsNumber;
      else settings.direction = direction.value;
      layouts[device] = settings;
    }
    $('dialog').close();
    if (Object.keys(layouts).length) {
      page.container_layout ??= {};
      page.container_layout[entry.id] = layouts;
    } else if (page.container_layout) {
      delete page.container_layout[entry.id];
    }
    structureChanged();
  };
  dialog('Раскладка · ' + entry.caption, [form]);
}

function groupBlocks(blocks, entries, depth) {
  const options = element('div', undefined, 'container-options');
  const feedback = element('small');
  feedback.setAttribute('role', 'status');
  const apply = element('button', 'Создать контейнер', 'primary');
  apply.disabled = true;
  const choices = entries.map((entry) => {
    const control = element('input');
    control.type = 'checkbox';
    const members = blocks.slice(entry.from, entry.to);
    control.disabled = members.some((block) => !isGroupable(block) || blockPath(block).length >= catalog.maxContainerDepth);
    const label = element('label');
    label.append(control, document.createTextNode(entry.caption));
    options.append(label);
    return {entry, control};
  });
  const selected = () => choices.filter(({control}) => control.checked).map(({entry}) => entry);
  options.onchange = () => {
    const entries = selected();
    const consecutive = entries.every((entry, index) => index === 0 || entries[index - 1].to === entry.from);
    feedback.textContent = consecutive ? '' : 'Выберите соседние элементы.';
    apply.disabled = !entries.length || !consecutive;
  };
  apply.onclick = () => {
    const entries = selected();
    if (!entries.length || activePage().blocks !== blocks) return;
    const id = crypto.randomUUID().replaceAll('-', '');
    for (const entry of entries) {
      for (const block of blocks.slice(entry.from, entry.to)) {
        const path = blockPath(block);
        setBlockPath(block, [...path.slice(0, depth), id, ...path.slice(depth)]);
      }
    }
    $('dialog').close();
    structureChanged();
  };
  dialog('Группировка блоков', [
    element('p', 'Выберите соседние элементы, которые войдут в контейнер.'),
    options, feedback, apply
  ]);
}

function displayBlocks() {
  const page = activePage();
  const {blocks} = page;
  const {root} = blockTree(blocks);
  function blockRow(block) {
    const row = element('li');
    const button = element('button', '⋮⋮  ' + blockCaption(block));
    button.setAttribute('aria-current', String(block.id === state.selected));
    button.onclick = () => {
      state.selected = block.id;
      setTab('content');
      displayBlocks();
      rememberContext();
    };
    button.draggable = true;
    button.ondragstart = (event) => {
      draggedBlock = block.id;
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', block.id);
      button.classList.add('dragging');
    };
    button.ondragend = () => {
      draggedBlock = null;
      button.classList.remove('dragging');
      document.querySelectorAll('#blocks .drop-target').forEach((item) => item.classList.remove('drop-target'));
    };
    row.ondragover = (event) => {
      if (!draggedBlock || draggedBlock === block.id) return;
      const moving = blocks.find((item) => item.id === draggedBlock);
      if (!moving || (blockPath(block).length && !isGroupable(moving))) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      row.classList.add('drop-target');
    };
    row.ondragleave = () => row.classList.remove('drop-target');
    row.ondrop = (event) => {
      if (!draggedBlock || event.dataTransfer.getData('text/plain') !== draggedBlock) return;
      const from = blocks.findIndex((item) => item.id === draggedBlock);
      const to = blocks.indexOf(block);
      if (from === -1 || to === -1 || from === to) return;
      const path = blockPath(block);
      if (path.length && !isGroupable(blocks[from])) return;
      event.preventDefault();
      const [moved] = blocks.splice(from, 1);
      setBlockPath(moved, path);
      blocks.splice(to, 0, moved);
      draggedBlock = null;
      state.selected = moved.id;
      structureChanged();
    };
    row.append(button);
    return row;
  }
  function rows(entries, depth) {
    return entries.map((entry, index) => {
      if (entry.block) return blockRow(entry.block);
      const row = element('li', undefined, 'container-tree');
      const heading = element('strong', entry.caption);
      const actions = element('div', undefined, 'container-actions');
      for (const [text, delta] of [['↑', -1], ['↓', 1]]) {
        const move = element('button', text);
        const target = entries[index + delta];
        move.setAttribute('aria-label', (delta < 0 ? 'Поднять ' : 'Опустить ') + entry.caption.toLowerCase());
        move.disabled = !target;
        move.onclick = () => {
          moveStructureEntry(blocks, entry, target);
          structureChanged();
        };
        actions.append(move);
      }
      const nest = element('button', 'Вложить');
      nest.setAttribute('aria-label', 'Вложить блоки в ' + entry.caption.toLowerCase());
      nest.disabled = depth + 1 >= catalog.maxContainerDepth ||
        !blocks.slice(entry.from, entry.to).some((block) => blockPath(block).length < catalog.maxContainerDepth);
      nest.onclick = () => groupBlocks(blocks, entry.children, depth + 1);
      const layout = element('button', 'Раскладка');
      layout.setAttribute('aria-label', 'Раскладка контейнера ' + entry.number);
      layout.onclick = () => editContainerLayout(page, entry);
      const ungroup = element('button', 'Разгруппировать');
      ungroup.setAttribute('aria-label', 'Разгруппировать ' + entry.caption.toLowerCase());
      ungroup.onclick = () => {
        for (const block of blocks.slice(entry.from, entry.to)) {
          setBlockPath(block, blockPath(block).filter((id) => id !== entry.id));
        }
        structureChanged();
      };
      actions.append(nest, layout, ungroup);
      const children = element('ol', undefined, 'container-children');
      children.replaceChildren(...rows(entry.children, depth + 1));
      row.append(heading, actions, children);
      return row;
    });
  }
  $('blocks').replaceChildren(...rows(root, 0));
  $('group-blocks').disabled = !root.some((entry) =>
    blocks.slice(entry.from, entry.to).every((block) => isGroupable(block) && blockPath(block).length < catalog.maxContainerDepth));
  $('group-blocks').onclick = () => groupBlocks(blocks, root, 0);
  syncPreviewSelection();
}

function insertBlockCopy(source, page, after) {
  if (page.blocks.length >= 100) return;
  const copy = structuredClone(source);
  const oldId = copy.id;
  copy.id = crypto.randomUUID().replaceAll('-', '');
  if (copy.url === '#block-' + oldId && ['text', 'rich_text'].includes(copy.kind)) {
    copy.url = '#block-' + copy.id;
  }
  const anchorPath = after < 0 ? [] : blockPath(page.blocks[after]);
  const path = isGroupable(copy) ? anchorPath : [];
  if (!path.length && anchorPath.length) {
    after = blockTree(page.blocks).groups.get(anchorPath[0]).to - 1;
  }
  setBlockPath(copy, path);
  page.blocks.splice(after + 1, 0, copy);
  state.selected = copy.id;
  setTab('content');
  displayBlocks();
  changed();
}

function copySelection() {
  if (!state.project) return;
  const chosen = activePage().blocks.find((block) => block.id === state.selected);
  if (!chosen) return;
  blockClipboard = structuredClone(chosen);
  editButtons();
  status('Блок скопирован.');
}

function pasteSelection() {
  if (!state.project || !blockClipboard) return;
  const page = activePage();
  const index = page.blocks.findIndex((block) => block.id === state.selected);
  insertBlockCopy(blockClipboard, page, index === -1 ? page.blocks.length - 1 : index);
}

function field(label, data, key, options = {}) {
  const wrapper = element('label', label);
  const control = element(options.multiline ? 'textarea' : 'input');
  if (!options.multiline) control.type = options.type || 'text';
  if (options.limit) control.maxLength = options.limit;
  if (options.placeholder) control.placeholder = options.placeholder;
  if (control.type === 'checkbox') control.checked = data[key];
  else control.value = data[key] ?? '';
  control.oninput = () => {
    data[key] = control.type === 'checkbox' ? control.checked : control.value;
    changed(control.type === 'checkbox' ? null : control);
  };
  wrapper.append(control);
  return wrapper;
}

function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll('[data-tab]').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.tab === tab)));
  fields();
}

const fontFamilies = {system: 'Системное', serif: 'С засечками', mono: 'Моноширинное'};

function colorOverride(label, value, fallback, update) {
  const field = element('label', label);
  const input = element('input');
  Object.assign(input, {type: 'color', value: value || fallback});
  field.append(input);
  const reset = element('button', 'Сбросить');
  reset.type = 'button';
  reset.setAttribute('aria-label', 'Сбросить ' + label.toLowerCase());
  reset.disabled = !value;
  input.oninput = () => { update(input.value); reset.disabled = false; };
  reset.onclick = () => { update(''); input.value = fallback; reset.disabled = true; };
  const row = element('div', undefined, 'appearance-color');
  row.append(field, reset);
  return row;
}

function globalStyles(project) {
  const box = element('div');
  const styles = project.theme_style ?? {};
  function update(key, value) {
    if (value) {
      project.theme_style ??= {};
      project.theme_style[key] = value;
    } else if (project.theme_style) {
      delete project.theme_style[key];
      if (!Object.keys(project.theme_style).length) delete project.theme_style;
    }
    changed();
  }
  const fontLabel = element('label', 'Шрифт сайта');
  const font = element('select');
  font.setAttribute('aria-label', 'Шрифт сайта');
  Object.entries({'': 'По теме', ...fontFamilies}).forEach(([value, text]) => font.add(new Option(text, value)));
  font.value = styles.font ?? '';
  font.onchange = () => update('font', font.value);
  fontLabel.append(font);
  box.append(fontLabel);
  for (const [key, label, fallback] of [
    ['text_color', 'Цвет текста сайта', '#faf8ff'],
    ['paragraph_color', 'Цвет абзацев сайта', styles.text_color || '#dedaf0'],
    ['link_hover_color', 'Цвет ссылок сайта при наведении', project.accent],
    ['link_focus_color', 'Цвет фокуса ссылок сайта', project.accent]
  ]) {
    box.append(colorOverride(label, styles[key], fallback, (value) => update(key, value)));
  }
  const details = element('details');
  details.append(element('summary', 'Цвета для смартфона и планшета'));
  const device = element('select');
  device.setAttribute('aria-label', 'Профиль цветов сайта');
  device.add(new Option('Смартфон', 'mobile'));
  device.add(new Option('Планшет', 'tablet'));
  const controls = element('div');
  function showPalette() {
    const palettes = project.theme_style?.device_colors ?? {};
    const palette = palettes[device.value] ?? {};
    controls.replaceChildren();
    for (const [key, title, fallback] of [
      ['background_color', 'Фон страницы', project.background],
      ['text_color', 'Основной текст страницы', project.theme_style?.text_color || '#faf8ff'],
      ['paragraph_color', 'Абзацы страницы', project.theme_style?.paragraph_color || '#dedaf0']
    ]) {
      controls.append(colorOverride(title, palette[key], fallback, value => {
        const profiles = structuredClone(project.theme_style?.device_colors ?? {});
        const colors = profiles[device.value] ?? {};
        if (value) colors[key] = value;
        else delete colors[key];
        if (Object.keys(colors).length) profiles[device.value] = colors;
        else delete profiles[device.value];
        update('device_colors', Object.keys(profiles).length ? profiles : null);
      }));
    }
  }
  device.onchange = showPalette;
  details.append(device, controls);
  showPalette();
  box.append(details);
  return box;
}

function editFonts(project) {
  const settings = structuredClone(project.custom_fonts ?? {fallback: 'system', faces: []});
  const panel = element('div', undefined, 'font-options');
  function wrap(text, control) {
    const label = element('label', text);
    label.append(control);
    return label;
  }
  function select(label, items, value) {
    const control = element('select');
    control.setAttribute('aria-label', label);
    for (const [key, caption] of items) control.add(new Option(caption, key));
    control.value = value;
    return control;
  }
  const fallback = select('Резервное семейство', Object.entries(fontFamilies), settings.fallback);
  const list = select('Начертание проекта', [], '');
  const remove = element('button', 'Убрать начертание');
  const compress = element('button', 'Создать копию WOFF2');
  const upload = element('input');
  upload.type = 'file';
  upload.accept = '.woff,.woff2,.ttf,.otf';
  const weight = select('Вес шрифта', Array.from({length: 9}, (_, index) => {
    const value = String((index + 1) * 100);
    return [value, value];
  }), '400');
  const style = select('Стиль шрифта', [['normal', 'Обычный'], ['italic', 'Курсив']], 'normal');
  const google = catalog.googleFonts;
  const family = select('Семейство Google Fonts', [['', 'Выберите шрифт'], ...Object.entries(google.families)], '');
  const download = element('button', 'Загрузить из Google Fonts');
  const license = element('input');
  license.maxLength = 500;
  const licenseDetails = element('details');
  const licenseSource = element('a', 'Источник Google Fonts');
  licenseSource.target = '_blank';
  licenseSource.rel = 'noopener noreferrer';
  const licenseText = element('pre');
  licenseText.style.whiteSpace = 'pre-wrap';
  licenseDetails.append(element('summary', 'Полный текст лицензии'), licenseSource, licenseText);
  const approved = element('input');
  approved.type = 'checkbox';
  const add = element('button', 'Добавить или заменить начертание');
  const info = element('p');
  info.setAttribute('role', 'status');
  const sample = element('textarea');
  sample.maxLength = 480;
  sample.value = 'Aa Bb Аа Бб Ёё 0123456789';
  const result = element('p', sample.value, 'font-sample');
  const coverage = element('p');
  coverage.setAttribute('role', 'status');
  const check = element('button', 'Проверить символы и показать шрифт');
  const apply = element('button', 'Применить шрифты', 'primary');
  let pending;
  let loading = false;
  let previewFace;
  const dialogBox = $('dialog');
  const active = () => state.project === project && dialogBox.open && panel.isConnected;
  function refresh() {
    const selected = list.value;
    list.replaceChildren(...settings.faces.map((face, index) =>
      new Option(`${face.family || face.file} · ${face.weight} · ${face.style === 'italic' ? 'курсив' : 'обычный'}`, index)));
    if (selected) list.value = selected;
    if (list.selectedIndex < 0 && settings.faces.length) list.selectedIndex = 0;
    remove.disabled = !settings.faces.length;
    compress.disabled = loading || Boolean(pending) || !/\.(ttf|otf)$/.test(settings.faces[list.selectedIndex]?.file || '');
    add.disabled = !(pending && license.value.trim() && approved.checked);
    check.disabled = !pending && !settings.faces.length;
    download.disabled = loading || !family.value || !google.weights.includes(Number(weight.value));
    upload.disabled = family.disabled = weight.disabled = style.disabled = loading;
    license.readOnly = Boolean(pending?.source);
    const current = pending || settings.faces[list.selectedIndex];
    licenseDetails.hidden = !current?.license_text;
    licenseSource.href = current?.source ?? '';
    licenseText.textContent = current?.license_text ?? '';
  }
  async function loadFont(request) {
    pending = null;
    license.value = '';
    approved.checked = false;
    loading = true;
    info.textContent = 'Загружается шрифт…';
    refresh();
    try {
      const file = await request();
      if (!active()) return;
      pending = file;
      license.value = file.license ?? '';
      info.textContent = `${file.family} · ${file.extension.toUpperCase()} · ${file.glyphs} символов`;
    } catch (error) {
      info.textContent = error.message;
      upload.value = '';
    } finally {
      loading = false;
      if (active()) refresh();
    }
  }
  upload.onchange = () => {
    if (upload.files.length) loadFont(() => api('fonts/upload', upload.files[0], true));
  };
  download.onclick = () => {
    upload.value = '';
    loadFont(() => api('fonts/google', {family: family.value, weight: Number(weight.value), style: style.value}));
  };
  family.onchange = weight.onchange = style.onchange = () => {
    if (pending?.source && (pending.weight !== Number(weight.value) || pending.style !== style.value ||
        pending.family !== google.families[family.value])) {
      pending = null;
      license.value = '';
      approved.checked = false;
      info.textContent = 'Загрузите выбранное начертание.';
    } else if (family.value && !google.weights.includes(Number(weight.value))) {
      info.textContent = `В каталоге Google Fonts доступны веса ${google.weights.join(' и ')}.`;
    }
    refresh();
  };
  license.oninput = approved.onchange = refresh;
  add.onclick = () => {
    const face = {file: pending.file, family: pending.family, weight: Number(weight.value), style: style.value,
      license: license.value.trim(), approved: true};
    if (pending.source) Object.assign(face, {source: pending.source, license_text: pending.license_text});
    const slot = settings.faces.findIndex((item) => item.weight === face.weight && item.style === face.style);
    if (slot >= 0) settings.faces[slot] = face;
    else settings.faces.push(face);
    pending = null;
    upload.value = '';
    license.value = '';
    approved.checked = false;
    refresh();
    list.value = String(slot >= 0 ? slot : settings.faces.length - 1);
    list.onchange();
  };
  list.onchange = () => {
    info.textContent = settings.faces[list.selectedIndex]?.license ?? '';
    refresh();
  };
  remove.onclick = () => {
    settings.faces.splice(Number(list.value), 1);
    refresh();
    list.onchange();
  };
  compress.onclick = async () => {
    const face = settings.faces[list.selectedIndex];
    const source = face.file;
    loading = true;
    info.textContent = 'Сжимаем начертание…';
    refresh();
    try {
      const result = await api('fonts/woff2', {file: source});
      if (!active() || !settings.faces.includes(face) || face.file !== source) return;
      face.file = result.file;
      const kib = bytes => (bytes / 1024).toLocaleString('ru', {maximumFractionDigits: 1});
      info.textContent = `WOFF2 · ${kib(result.original_bytes)} → ${kib(result.bytes)} КиБ. Примените шрифты, чтобы сохранить копию в проекте.`;
    } catch (error) {
      if (active()) info.textContent = error.message;
    } finally {
      loading = false;
      if (active()) refresh();
    }
  };
  check.onclick = async () => {
    const font = pending || settings.faces[Number(list.value)];
    const text = sample.value;
    check.disabled = true;
    try {
      const analysis = await api('fonts/check', {file: font.file, text});
      if (!active()) return;
      coverage.textContent = analysis.missing.length
        ? 'Символы для резервного шрифта: ' + analysis.missing.join(' ')
        : `Шрифт содержит все ${analysis.checked} проверенных символов.`;
      const face = new FontFace('Studio Editor Preview', 'url("/assets/' + font.file + '")');
      await face.load();
      if (!active()) return;
      if (previewFace) document.fonts.delete(previewFace);
      previewFace = face;
      document.fonts.add(face);
      result.textContent = text;
      result.style.fontFamily = '"Studio Editor Preview",' + {
        system: 'system-ui,sans-serif', serif: 'Georgia,serif', mono: 'monospace'
      }[fallback.value];
    } catch (error) { coverage.textContent = error.message; }
    finally { refresh(); }
  };
  apply.onclick = () => {
    if (!active()) return;
    if (settings.faces.length) project.custom_fonts = {...settings, fallback: fallback.value};
    else delete project.custom_fonts;
    dialogBox.close();
    changed();
  };
  dialogBox.addEventListener('close', () => {
    if (previewFace) document.fonts.delete(previewFace);
  }, {once: true});
  panel.append(wrap('Резервное семейство', fallback), wrap('Начертание проекта', list), remove, compress,
    wrap('Загрузить файл шрифта', upload), wrap('Семейство Google Fonts', family),
    wrap('Вес шрифта', weight), wrap('Стиль шрифта', style), download,
    wrap('Лицензия шрифта', license), licenseDetails, wrap('Разрешено распространять на сайте', approved), add,
    info, wrap('Текст проверки шрифта', sample), check, result, coverage, apply);
  refresh();
  list.onchange();
  dialog('Локальные шрифты', [panel]);
}

function editLogo(project) {
  const form = element('form', undefined, 'logo-form');
  const settings = {...project.logo};
  function addField(label, control) {
    const wrapper = element('label', label);
    wrapper.append(control);
    form.append(wrapper);
  }
  const image = element('img', undefined, 'logo-image-preview');
  image.alt = '';
  const clearImage = element('button', 'Убрать изображение логотипа');
  clearImage.type = 'button';
  function redrawImage() {
    image.hidden = !settings.asset;
    clearImage.disabled = !settings.asset;
    if (settings.asset) image.src = '/assets/' + settings.asset;
    else image.removeAttribute('src');
  }
  clearImage.onclick = () => { delete settings.asset; redrawImage(); };
  const upload = element('input');
  upload.type = 'file';
  upload.accept = 'image/png,image/jpeg,image/webp,image/avif,image/svg+xml';
  upload.onchange = action(async () => {
    if (!upload.files.length) return;
    apply.disabled = true;
    try {
      const result = await api('media', upload.files[0], true);
      if (!form.isConnected || !$('dialog').open || state.project !== project) return;
      if (!/\.(webp|jpg|png|avif|svg)$/.test(result.name)) throw Error('Выберите изображение PNG, JPEG, WebP, AVIF или SVG.');
      settings.asset = result.name;
      redrawImage();
    } finally {
      apply.disabled = false;
    }
  });
  addField('Изображение логотипа', upload);
  form.append(image, clearImage);
  const composition = aiImageComposer(project, {logo: true, useImage: (filename) => {
    settings.asset = filename;
    redrawImage();
  }});
  redrawImage();
  const text = element('input');
  Object.assign(text, {maxLength: 100, value: settings.text ?? ''});
  addField('Текст логотипа', text);
  const alt = element('input');
  Object.assign(alt, {maxLength: 160, value: settings.alt ?? '', placeholder: project.name});
  addField('Описание графического логотипа', alt);
  const symbol = element('select');
  symbol.setAttribute('aria-label', 'Значок логотипа');
  symbol.add(new Option('Без значка', ''));
  for (const [value, label] of Object.entries(catalog.icons)) symbol.add(new Option(label, value));
  symbol.value = settings.symbol ?? '';
  addField('Значок логотипа', symbol);
  const height = element('input');
  Object.assign(height, {type: 'number', min: 16, max: 96, required: true, value: settings.height ?? 40});
  addField('Высота логотипа, px', height);
  form.append(colorOverride('Цвет логотипа', settings.color, project.theme_style?.text_color || '#faf8ff',
    (value) => { settings.color = value; }));
  const apply = element('button', 'Применить логотип', 'primary');
  apply.type = 'submit';
  const reset = element('button', 'Вернуть заголовок шапки');
  reset.type = 'button';
  reset.disabled = !project.logo;
  reset.onclick = () => {
    delete project.logo;
    $('dialog').close();
    changed();
  };
  form.append(apply, reset);
  form.onsubmit = (event) => {
    event.preventDefault();
    if (state.project !== project) return;
    const logo = {...settings, text: text.value.trim(), alt: alt.value.trim(), symbol: symbol.value,
      height: height.valueAsNumber};
    if (logo.text || logo.asset || logo.symbol) project.logo = logo;
    else delete project.logo;
    $('dialog').close();
    changed();
  };
  dialog('Логотип сайта', [composition, form]);
}

function responsiveFields(box, page) {
  const block = page.blocks.find((item) => item.id === state.selected);
  if (!block) {
    box.append(element('small', 'Выберите блок для настройки.'));
    return;
  }
  const devices = { mobile: 'Смартфон', tablet: 'Планшет', desktop: 'Десктоп' };
  const choices = element('select');
  choices.setAttribute('aria-label', 'Устройство');
  Object.entries(devices).forEach(([key, caption]) => choices.add(new Option(caption, key)));
  choices.value = responsiveDevice;
  choices.onchange = () => {
    responsiveDevice = choices.value;
    setViewport({ mobile: 390, tablet: 768, desktop: 1366 }[responsiveDevice]);
    fields();
  };
  const layout = block.layout?.[responsiveDevice] ?? {};
  const hidden = element('input');
  hidden.type = 'checkbox';
  hidden.checked = layout.hidden ?? false;
  const kind = catalog.variants[block.kind]?.renderer ?? block.kind;
  const media = catalog.variants[block.kind]?.media ?? ({hero: 'image', image: 'image', text: 'image', video: 'video'}[kind]);
  const sticky = kind === 'mobile_cta' && responsiveDevice === 'mobile';
  const contentSize = isGroupable(block) && kind !== 'divider';
  const frame = kind === 'header' || kind === 'hero';
  const numbers = [
    ['order', 'Позиция в порядке чтения', 1, 100, isGroupable(block)],
    ['padding', 'Вертикальный отступ, px', 0, 128, kind !== 'mobile_cta'],
    ['padding_inline', 'Горизонтальный внутренний отступ, px', 0, 64, contentSize || frame],
    ['margin_block', 'Внешний вертикальный отступ, px', 0, 128, contentSize],
    ['width', 'Ширина блока, %', 20, 100, contentSize],
    ['min_width', 'Минимальная ширина блока, px', 0, 1600, contentSize],
    ['max_width', 'Максимальная ширина блока, px', 160, 1600, contentSize || frame],
    ['height', 'Высота блока, px', 80, 1600, contentSize],
    ['min_height', 'Минимальная высота блока, px', 0, 800, contentSize || frame],
    ['max_height', 'Максимальная высота блока, px', 80, 1600, contentSize],
    ['border_radius', 'Радиус углов, px', 0, 64, contentSize || kind === 'hero'],
    ['text_size', 'Размер текста, px', 14, 40, true],
    ['heading_size', 'Размер заголовков, px', 18, 96, true],
    ['line_height', 'Межстрочный интервал, %', 100, 240, true],
    ['button_height', 'Минимальная высота кнопок, px', 44, 80, true],
    ['columns', 'Количество колонок', 1, 4, ['features', 'article_grid', 'gallery'].includes(kind) && !['carousel', 'image_comparison'].includes(block.kind)],
    ['bar_padding', 'Отступы закреплённой панели, px', 4, 20, sticky],
    ['bar_opacity', 'Непрозрачность закреплённой панели, %', 85, 100, sticky],
    ['bar_max_width', 'Показывать кнопку до ширины, px', 320, 599, sticky],
    ['bar_scroll', 'Показывать после прокрутки, px', 0, 4000, sticky],
    ['video_width', 'Ширина видео, %', 25, 100, kind !== 'background_video' && (media === 'video' || block.image?.endsWith('.mp4'))],
  ];
  function wrap(text, control) {
    const label = element('label', text);
    label.append(control);
    return label;
  }
  function update(key, value) {
    block.layout ??= {};
    block.layout[responsiveDevice] ??= {};
    block.layout[responsiveDevice][key] = value;
    changed();
  }
  function selection(key, label, options) {
    const control = element('select');
    Object.entries({'': 'По теме', ...options}).forEach(([value, text]) => control.add(new Option(text, value)));
    control.value = layout[key] ?? '';
    control.onchange = () => update(key, control.value);
    return wrap(label, control);
  }
  function number(key, label, min, max) {
    const input = element('input');
    Object.assign(input, {type: 'number', min, max, placeholder: 'По теме', value: layout[key] ?? ''});
    input.oninput = () => {
      if (!input.validity.valid) { status(`Укажите целое число от ${min} до ${max}.`, true); return; }
      const value = input.value === '' ? null : input.valueAsNumber;
      const paired = /^(min|max)_(width|height)$/.exec(key);
      if (paired && value !== null) {
        const [, kind, axis] = paired;
        const other = block.layout?.[responsiveDevice]?.[`${kind === 'min' ? 'max' : 'min'}_${axis}`];
        if (typeof other === 'number' && (kind === 'min' ? value > other : value < other)) {
          status('Минимальный размер должен быть меньше максимального или равен ему.', true);
          return;
        }
      }
      update(key, value);
    };
    return wrap(label, input);
  }
  function color(key, label, fallback) {
    return colorOverride(label, layout[key], fallback, (value) => update(key, value));
  }
  hidden.onchange = () => update('hidden', hidden.checked);
  const calm = element('input');
  calm.type = 'checkbox';
  calm.checked = layout.calm ?? false;
  calm.onchange = () => update('calm', calm.checked);
  box.append(wrap('Устройство', choices), wrap('Скрыть блок', hidden),
    selection('align', 'Выравнивание текста', {left: 'Слева', center: 'По центру', right: 'Справа'}));
  for (const [key, label, min, max, supported] of numbers) {
    if (supported) box.append(number(key, label, min, max));
  }
  if (responsiveDevice === 'mobile') {
    for (const [key, caption, available] of [
      ['fit_media', 'Сохранять пропорции медиа', ['image', 'video'].includes(media) || kind === 'hero'],
      ['nav_stack', 'Вертикальное меню', kind === 'navigation'],
    ]) {
      if (!available) continue;
      const input = element('input');
      input.type = 'checkbox';
      input.checked = layout[key] ?? false;
      input.onchange = () => update(key, input.checked);
      box.append(wrap(caption, input));
    }
    if (kind === 'data_table' || importedTable(block)) box.append(selection('table_phone', 'Таблица на смартфоне', {
      fit: 'Вписать в блок', scroll: 'Прокрутка внутри таблицы'
    }));
  }
  if (isGroupable(block)) {
    box.append(element('small', `Текущая позиция ${page.blocks.indexOf(block) + 1}. Сортировка действует между соседними блоками на одном уровне. Контейнеры и закреплённые части страницы разделяют порядок. При равных позициях действует исходная последовательность.`));
  }
  box.append(wrap('Выключить анимацию блока', calm));
  const theme = state.project.theme_style ?? {};
  const appearance = element('details');
  appearance.append(element('summary', 'Оформление блока'),
    selection('font', 'Семейство шрифтов', fontFamilies),
    selection('weight', 'Насыщенность шрифта', {400: 'Обычная', 500: 'Средняя', 600: 'Полужирная', 700: 'Жирная'}),
    number('letter_spacing', 'Межбуквенный интервал, px', -2, 6),
    color('text_color', 'Цвет текста', theme.text_color || '#faf8ff'));
  if (block.title && kind !== 'header') {
    const title = element('details');
    title.append(element('summary', 'Оформление заголовка'),
      color('heading_color', 'Цвет заголовка', layout.text_color || theme.text_color || '#faf8ff'),
      selection('heading_font', 'Шрифт заголовка', fontFamilies),
      selection('heading_align', 'Выравнивание заголовка', {left: 'Слева', center: 'По центру', right: 'Справа'}),
      selection('heading_weight', 'Насыщенность заголовка', {400: 'Обычная', 500: 'Средняя', 600: 'Полужирная',
        700: 'Жирная', 800: 'Очень жирная', 900: 'Максимальная'}),
      number('heading_spacing', 'Интервал букв заголовка, px', -4, 6),
      number('heading_line_height', 'Высота строки заголовка, %', 85, 240));
    appearance.append(title);
  }
  function toggleSetting(key, label) {
    const control = element('input');
    control.type = 'checkbox';
    control.checked = layout[key] ?? false;
    control.onchange = () => update(key, control.checked);
    return wrap(label, control);
  }
  if (block.kind === 'header') {
    const brand = element('details');
    const weights = {400: 'Обычная', 500: 'Средняя', 600: 'Полужирная', 700: 'Жирная', 800: 'Очень жирная', 900: 'Максимальная'};
    brand.append(element('summary', 'Название и подпись в шапке'),
      number('brand_size', 'Размер названия, px', 12, 64),
      selection('brand_weight', 'Насыщенность названия', weights),
      color('brand_color', 'Цвет названия', layout.text_color || theme.text_color || '#faf8ff'),
      number('tagline_size', 'Размер подписи, px', 10, 36),
      selection('tagline_weight', 'Насыщенность подписи', weights),
      color('tagline_color', 'Цвет подписи', layout.text_color || theme.text_color || '#faf8ff'),
      number('tagline_gap', 'Отступ над подписью, px', 0, 32),
      toggleSetting('tagline_inline', 'Подпись в строке с названием'),
      toggleSetting('tagline_hidden', 'Скрыть подпись'),
      toggleSetting('auto_nav_hidden', 'Скрыть автоматическое меню одностраничного сайта'));
    appearance.append(brand);
  }
  if (block.kind === 'hero') {
    const details = element('details');
    details.append(element('summary', 'Надзаголовок и кнопка'),
      toggleSetting('overline_hidden', 'Скрыть надзаголовок'),
      color('overline_color', 'Цвет надзаголовка', layout.text_color || theme.text_color || '#faf8ff'),
      number('overline_size', 'Размер надзаголовка, px', 10, 36),
      number('overline_spacing', 'Интервал букв надзаголовка, px', -2, 8),
      selection('overline_align', 'Выравнивание надзаголовка', {left: 'Слева', center: 'По центру', right: 'Справа'}),
      toggleSetting('button_hidden', 'Скрыть кнопку баннера'),
      color('button_color', 'Фон кнопки баннера', state.project.accent),
      color('button_text_color', 'Цвет текста кнопки баннера', '#ffffff'),
      number('button_radius', 'Радиус углов кнопки, px', 0, 64),
      number('button_size', 'Размер текста кнопки, px', 12, 32),
      number('button_gap', 'Расстояние до кнопки, px', 0, 128),
      number('button_width', 'Ширина кнопки, px', 44, 640),
      toggleSetting('button_wide', 'На всю ширину текста'),
      number('copy_width', 'Ширина колонки текста, %', 30, 100),
      number('copy_inset', 'Положение колонки от левого края, %', 0, 70),
      element('small', 'Положение ограничено шириной баннера. При включённой цветной области размер колонки определяется её границами.'));
    appearance.append(details);
    const panel = element('details');
    panel.append(element('summary', 'Цветная область баннера'),
      selection('panel_edge', 'Положение области', {left: 'Слева', right: 'Справа', top: 'Сверху', bottom: 'Снизу'}),
      number('panel_width', 'Ширина слева или справа, %', 15, 75),
      number('panel_height', 'Высота сверху или снизу, px', 60, 800),
      color('panel_from', 'Начальный цвет области', state.project.accent),
      color('panel_to', 'Конечный цвет области', layout.panel_from || state.project.accent),
      number('panel_angle', 'Угол градиента области, °', 0, 360));
    appearance.append(panel);
  }
  if (contentSize || kind === 'header') {
    appearance.append(color('background_color', 'Цвет фона блока', state.project.background));
  }
  if (contentSize) {
    appearance.append(number('border_width', 'Толщина границы, px', 0, 8),
      color('border_color', 'Цвет границы', '#faf8ff'),
      selection('shadow', 'Тень блока', {none: 'Без тени', soft: 'Мягкая', strong: 'Выраженная'}),
      number('opacity', 'Непрозрачность блока, %', 10, 100));
    const gradient = element('input');
    gradient.type = 'checkbox';
    gradient.checked = layout.gradient ?? false;
    const gradientOptions = element('div', undefined, 'style-options');
    gradientOptions.hidden = !gradient.checked;
    gradientOptions.append(color('gradient_from', 'Начальный цвет градиента', state.project.background),
      color('gradient_to', 'Конечный цвет градиента', state.project.accent),
      number('gradient_angle', 'Угол градиента, °', 0, 360));
    gradient.onchange = () => {
      gradientOptions.hidden = !gradient.checked;
      update('gradient', gradient.checked);
    };
    appearance.append(wrap('Линейный градиент', gradient), gradientOptions);

    const position = selection('position', 'Позиционирование блока',
      {relative: 'Относительное', sticky: 'При прокрутке'});
    const mode = position.querySelector('select');
    const relative = number('relative_offset', 'Вертикальное смещение блока, px', -128, 128);
    const stuck = number('sticky_offset', 'Отступ при закреплении, px', 0, 256);
    const syncPosition = () => {
      relative.hidden = mode.value !== 'relative';
      stuck.hidden = mode.value !== 'sticky';
    };
    relative.className = stuck.className = 'style-options';
    mode.addEventListener('change', syncPosition);
    syncPosition();
    appearance.append(position, relative, stuck);
  }
  box.append(appearance);
  const links = element('details');
  const underline = element('input');
  underline.type = 'checkbox';
  underline.checked = layout.link_hover_underline ?? false;
  underline.onchange = () => update('link_hover_underline', underline.checked);
  links.append(element('summary', 'Состояния ссылок'),
    color('link_hover_color', 'Цвет при наведении', theme.link_hover_color || state.project.accent),
    wrap('Подчёркивать при наведении', underline),
    color('link_focus_color', 'Цвет индикатора фокуса', theme.link_focus_color || state.project.accent));
  box.append(links);
  if (sticky || ['header', 'navigation', 'contents', 'language_selector'].includes(kind)) {
    box.append(selection('placement', sticky ? 'Расположение закреплённой кнопки' : 'Расположение навигации',
      {left: 'В начале', center: 'По центру', right: 'В конце'}));
  }
  if (sticky) {
    const color = element('input');
    color.type = 'color';
    color.value = layout.button_color || state.project.accent;
    color.oninput = () => update('button_color', color.value);
    const reset = element('button', 'Цвет кнопки по теме');
    reset.onclick = () => { update('button_color', ''); fields(); };
    box.append(wrap('Цвет закреплённой кнопки', color), reset);
  }
  if (media === 'image' && !block.image?.endsWith('.mp4')) {
    const device = responsiveDevice;
    const project = state.project;
    const input = element('input');
    input.type = 'file';
    input.accept = 'image/png,image/jpeg,image/webp,image/avif,image/svg+xml';
    input.onchange = action(async () => {
      if (!input.files.length) return;
      const result = await api('media', input.files[0], true);
      if (project !== state.project || !page.blocks.includes(block)) return;
      if (result.name.endsWith('.mp4')) throw Error('Выберите PNG, JPEG, WebP, AVIF или SVG.');
      block.layout ??= {};
      block.layout[device] ??= {};
      block.layout[device].image = result.name;
      changed();
      if (device === responsiveDevice && block.id === state.selected && state.tab === 'responsive') fields();
    });
    box.append(wrap('Изображение для устройства', input),
      selection('crop_ratio', 'Пропорции кадра', {square: 'Квадрат · 1:1', landscape: 'Горизонтальный · 16:9',
        portrait: 'Портрет · 4:5', vertical: 'Вертикальный · 9:16'}),
      selection('crop', 'Фокус кадрирования', {center:'По центру', top:'Сверху', bottom:'Снизу', left:'Слева', right:'Справа'}));
    if (device === 'mobile' && (layout.image || block.image)) {
      const optimize = element('button', 'Создать облегчённую WebP-копию');
      optimize.onclick = () => mobileImageDialog(block, page, project);
      box.append(optimize);
    }
    if (layout.image) {
      const remove = element('button', 'Убрать изображение устройства');
      remove.onclick = () => { update('image', ''); fields(); };
      box.append(remove);
    }
  }
  if (responsiveDevice === 'mobile' && media === 'video' && block.image?.endsWith('.mp4')) {
    box.append(...mobileVideoFields(block, page, state.project));
  }
  box.append(element('small', 'Смартфон до 599 px, планшет 600–1023 px, десктоп от 1024 px.'));

}

function mobileImageDialog(block, page, project) {
  const original = block.image;
  const mobile = block.layout?.mobile?.image;
  const matches = () => state.project === project && page.blocks.includes(block) &&
    block.image === original && block.layout?.mobile?.image === mobile;
  const panel = $('dialog');
  const sourceUrl = '/assets/' + (mobile || original);

  function numberField(label, min, max, value) {
    const wrapper = element('label', label);
    const input = element('input');
    Object.assign(input, {type: 'number', min, max, value, required: true});
    wrapper.append(input);
    return [wrapper, input];
  }

  const [widthField, width] = numberField('Длинная сторона, px', 320, 1600, 960);
  const [qualityField, quality] = numberField('Качество WebP, %', 40, 95, 78);
  const profileField = element('label', 'Профиль изображения');
  const profile = element('select');
  const imageProfiles = {standard: [960, 78], light: [640, 65], compact: [480, 55]};
  for (const [key, text] of [['standard', 'Стандартный · 960 px'], ['light', 'Лёгкий · 640 px'],
    ['compact', 'Экономный · 480 px'], ['custom', 'Свои параметры']]) {
    const option = element('option', text);
    option.value = key;
    profile.append(option);
  }
  profileField.append(profile);
  const generate = element('button', 'Сравнить изображения');
  const apply = element('button', 'Применить WebP для смартфона', 'primary');
  apply.disabled = true;
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const originals = element('img');
  originals.src = sourceUrl;
  originals.alt = 'Исходное изображение';
  const copy = element('img');
  copy.alt = 'Мобильная WebP-копия';
  const sizes = element('p');
  const comparison = element('div', undefined, 'webp-comparison');
  comparison.append(originals, copy);
  comparison.hidden = true;

  let previewUrl = '';
  let candidate;
  let source;
  let closed = false;
  function clearPreview() {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = '';
    candidate = undefined;
    comparison.hidden = true;
    copy.removeAttribute('src');
    sizes.textContent = '';
    apply.disabled = true;
  }
  panel.addEventListener('close', () => { closed = true; clearPreview(); }, {once: true});
  profile.onchange = () => {
    const values = imageProfiles[profile.value];
    if (values) [width.value, quality.value] = values;
    clearPreview();
  };
  width.oninput = quality.oninput = () => {
    profile.value = 'custom';
    clearPreview();
  };
  generate.onclick = async () => {
    if (!width.reportValidity() || !quality.reportValidity()) return;
    clearPreview();
    generate.disabled = profile.disabled = width.disabled = quality.disabled = true;
    feedback.textContent = 'Создаём копию…';
    try {
      if (!source) {
        const response = await fetch(sourceUrl);
        if (!response.ok) throw Error('Исходное изображение недоступно.');
        source = await response.blob();
      }
      const bitmap = await createImageBitmap(source);
      const canvas = element('canvas');
      const originalDimensions = `${bitmap.width} × ${bitmap.height} px`;
      let optimized;
      try {
        const scale = Math.min(1, width.valueAsNumber / Math.max(bitmap.width, bitmap.height));
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        optimized = await new Promise(resolve => canvas.toBlob(resolve, 'image/webp', quality.valueAsNumber / 100));
      } finally {
        bitmap.close();
      }
      if (closed) return;
      if (!optimized || optimized.type !== 'image/webp') throw Error('WebP-копию создать не удалось.');
      const format = bytes => new Intl.NumberFormat('ru', {maximumFractionDigits: 1}).format(bytes / 1024);
      sizes.textContent = `${format(source.size)} → ${format(optimized.size)} КиБ · ${originalDimensions} → ${canvas.width} × ${canvas.height} px`;
      previewUrl = URL.createObjectURL(optimized);
      copy.src = previewUrl;
      comparison.hidden = false;
      if (optimized.size < source.size) {
        candidate = optimized;
        apply.disabled = false;
        feedback.textContent = '';
      } else feedback.textContent = 'Копия не меньше исходника. Попробуйте уменьшить размер или качество.';
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      generate.disabled = profile.disabled = width.disabled = quality.disabled = false;
    }
  };
  apply.onclick = async () => {
    if (!candidate || !matches()) {
      clearPreview();
      feedback.textContent = 'Исходное изображение изменилось. Откройте настройки блока заново.';
      return;
    }
    apply.disabled = generate.disabled = profile.disabled = width.disabled = quality.disabled = true;
    try {
      const uploaded = await api('media', candidate, true);
      if (closed) return;
      if (!matches()) throw Error('Исходное изображение изменилось. Откройте настройки блока заново.');
      block.layout ??= {};
      block.layout.mobile ??= {};
      block.layout.mobile.image = uploaded.name;
      changed();
      panel.close();
      if (block.id === state.selected && state.tab === 'responsive') fields();
      await save();
      if (state.project === project) status('✓ Мобильная копия сохранена.');
    } catch (error) {
      if (closed) status(error.message, true);
      else feedback.textContent = error.message;
    } finally {
      apply.disabled = !candidate;
      generate.disabled = profile.disabled = width.disabled = quality.disabled = false;
    }
  };
  dialog('Мобильная WebP-копия', [profileField, widthField, qualityField, generate, comparison, sizes,
    element('small', 'Копия статическая. Исходник сохраняется в проекте.'), apply, feedback]);
}

const faviconJobs = new WeakMap();

async function generateFavicons(source, project, vector, isCurrent = () => true) {
  if (source.size > 15 * 1024 * 1024) throw Error('Файл превышает 15 МБ.');
  const job = {};
  faviconJobs.set(project, job);
  const url = vector ? URL.createObjectURL(source) : '';
  const picture = vector ? new Image() : await createImageBitmap(source);
  const sizes = [16, 32, 48, 64, 180];
  try {
    if (url) {
      picture.src = url;
      await picture.decode();
    }
    const side = Math.min(picture.width, picture.height);
    const icons = await Promise.all(sizes.map(async (size) => {
      const canvas = element('canvas');
      canvas.width = canvas.height = size;
      canvas.getContext('2d').drawImage(picture, (picture.width - side) / 2, (picture.height - side) / 2,
        side, side, 0, 0, size, size);
      const png = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
      if (!png) throw Error('Не удалось создать PNG.');
      return [size, (await api('media', png, true)).name];
    }));
    if (state.project !== project || faviconJobs.get(project) !== job || !isCurrent()) return false;
    const files = Object.fromEntries(icons);
    project.favicon = files[64];
    delete files[64];
    project.favicon_sizes = files;
    if (vector) project.favicon_vector = vector;
    else delete project.favicon_vector;
    changed();
    fields();
    return true;
  } finally {
    if (url) URL.revokeObjectURL(url);
    else picture.close();
  }
}

function faviconControls(project) {
  const panel = element('div', undefined, 'favicon-controls');
  const source = element('input');
  source.type = 'file';
  source.accept = 'image/png,image/jpeg,image/webp';
  source.onchange = action(async () => {
    if (!source.files.length) return;
    source.disabled = true;
    try { await generateFavicons(source.files[0], project); }
    finally { source.disabled = false; }
  });
  const input = element('label', 'Создать favicon для сайта из изображения');
  input.append(source);
  const vectorButton = element('button', 'Создать favicon из значка');
  vectorButton.onclick = () => {
    const symbol = element('select');
    symbol.setAttribute('aria-label', 'Значок favicon');
    for (const [key, name] of Object.entries(catalog.icons)) symbol.add(new Option(name, key));
    symbol.value = project.favicon_vector?.symbol || project.logo?.symbol || 'star';
    const color = element('input');
    color.type = 'color';
    color.value = project.favicon_vector?.color || project.logo?.color || project.accent;
    const label = element('label', 'Цвет значка favicon');
    label.append(color);
    const apply = element('button', 'Создать набор значков', 'primary');
    const feedback = element('p');
    feedback.setAttribute('role', 'status');
    apply.onclick = async () => {
      apply.disabled = true;
      try {
        const vector = {symbol: symbol.value, color: color.value};
        const blob = await api('favicon-vector', vector);
        if (!$('dialog').open || !apply.isConnected || state.project !== project) return;
        if (await generateFavicons(blob, project, vector, () => $('dialog').open && apply.isConnected)) $('dialog').close();
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        apply.disabled = false;
      }
    };
    dialog('Значок favicon', [symbol, label, apply, feedback]);
  };
  panel.append(input, vectorButton);
  if (project.favicon) {
    const icon = element('img');
    icon.width = icon.height = 32;
    icon.alt = 'Favicon сайта';
    icon.src = '/assets/' + project.favicon;
    const remove = element('button', 'Убрать favicon');
    remove.onclick = () => {
      faviconJobs.delete(project);
      delete project.favicon;
      delete project.favicon_sizes;
      delete project.favicon_vector;
      changed();
      fields();
    };
    panel.append(icon, remove);
  }
  return panel;
}

let socialPreviewPlatform = 'telegram';

function socialSettings(page, project) {
  const card = element('div', undefined, 'social-card');
  const platform = element('select');
  platform.setAttribute('aria-label', 'Платформа предпросмотра карточки');
  for (const [key, name] of [['telegram', 'Telegram'], ['facebook', 'Facebook'], ['x', 'X']]) {
    platform.add(new Option(name, key));
  }
  platform.value = socialPreviewPlatform;
  const platformLabel = element('label', 'Платформа предпросмотра карточки');
  platformLabel.append(platform);
  const image = element('img');
  const text = element('div', undefined, 'social-card-text');
  const domain = element('small');
  const title = element('strong');
  const description = element('p');
  text.append(domain, title, description);
  card.append(image, text);

  const cardType = element('select');
  cardType.setAttribute('aria-label', 'Формат карточки X');
  for (const [key, name] of [['', 'Автоматически'], ['summary', 'Сводка'], ['summary_large_image', 'Большое изображение']]) {
    cardType.add(new Option(name, key));
  }
  cardType.value = page.twitter_card ?? '';
  const typeLabel = element('label', 'Формат карточки X');
  typeLabel.append(cardType);

  function redraw() {
    card.dataset.platform = platform.value;
    card.dataset.card = page.social_image ? (page.twitter_card || 'summary_large_image') : 'summary';
    try { domain.textContent = new URL(project.base).hostname; }
    catch { domain.textContent = ''; }
    domain.hidden = !domain.textContent;
    title.textContent = page.social_title || page.title;
    description.textContent = page.social_description || page.description;
    image.hidden = !page.social_image;
    if (page.social_image) image.src = '/assets/' + page.social_image;
    else image.removeAttribute('src');
    image.alt = page.social_alt || '';
  }
  platform.onchange = () => { socialPreviewPlatform = platform.value; redraw(); };
  cardType.onchange = () => { page.twitter_card = cardType.value; redraw(); changed(); };

  function inputField(text, key, limit, multiline = false) {
    const control = field(text, page, key, { limit, multiline });
    control.addEventListener('input', redraw);
    return control;
  }

  function upload() {
    const wrapper = element('label', 'Изображение карточки');
    const input = element('input');
    input.type = 'file';
    input.accept = 'image/png,image/jpeg,image/webp';
    input.onchange = action(async () => {
      if (!input.files.length) return;
      const chosen = input.files[0];
      if (chosen.size > 15 * 1024 * 1024) throw Error('Файл превышает 15 МБ.');
      const uploaded = await api('media', chosen, true);
      if (state.project !== project) return;
      if (!/\.(png|jpg|webp)$/.test(uploaded.name)) throw Error('Выберите PNG, JPEG или WebP для карточки.');
      page.social_image = uploaded.name;
      changed();
      fields();
    });
    wrapper.append(input);
    return wrapper;
  }

  redraw();
  const group = element('details');
  group.append(element('summary', 'Соцсети и favicon'), platformLabel, card, typeLabel,
    inputField('Заголовок карточки', 'social_title', 240),
    inputField('Описание карточки', 'social_description', 700, true),
    inputField('Alt изображения карточки', 'social_alt', 240),
    upload());
  if (page.social_image) {
    const remove = element('button', 'Убрать изображение карточки');
    remove.onclick = () => { delete page.social_image; changed(); fields(); };
    group.append(remove);
  }
  group.append(faviconControls(project));
  group.open = Boolean(page.social_title || page.social_description || page.social_image || project.favicon);
  group.append(element('small', 'Предпросмотр приблизительный. Картинка карточки получает публичный адрес при экспорте сайта с заданным доменом.'));
  return group;
}

async function editPalettes(project) {
  const picker = element('select');
  picker.setAttribute('aria-label', 'Палитра');
  const name = element('input');
  name.maxLength = 120;
  const label = element('label', 'Название новой палитры');
  label.append(name);
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const apply = element('button', 'Применить палитру', 'primary');
  const keep = element('button', 'Сохранить текущие цвета');
  const palettes = await api('palettes');
  if (state.project !== project) return;
  function append(palette) {
    picker.add(new Option(palette.name, palette.id));
  }
  palettes.forEach(append);
  keep.onclick = async () => {
    keep.disabled = true;
    try {
      const palette = await api('palettes/save', { name: name.value, background: project.background, accent: project.accent });
      palettes.push(palette);
      append(palette);
      picker.value = palette.id;
      feedback.textContent = 'Палитра сохранена.';
    } catch (error) { feedback.textContent = error.message; }
    finally { keep.disabled = false; }
  };
  apply.onclick = () => {
    const palette = palettes.find(item => item.id === picker.value);
    if (!palette || state.project !== project) return;
    project.background = palette.background;
    project.accent = palette.accent;
    $('dialog').close();
    fields();
    changed();
  };
  dialog('Палитры сайта', [picker, apply, label, keep, feedback]);
}

function animationFields(box, project, page) {
  const block = page.blocks.find((item) => item.id === state.selected);
  if (!block) {
    box.append(element('small', 'Выберите блок для настройки анимации.'));
    return;
  }
  const device = responsiveDevice;
  const layout = block.layout?.[device] ?? {};
  const saved = layout.animation ?? {};
  const {effects, triggers, directions, easings, bounds} = catalog.animations;
  const form = element('form', undefined, 'animation-form');
  function append(label, control) {
    const wrapper = element('label', label);
    wrapper.append(control);
    form.append(wrapper);
    return control;
  }
  function choice(label, options, value) {
    const control = append(label, element('select'));
    control.setAttribute('aria-label', label);
    Object.entries(options).forEach(([key, text]) => control.add(new Option(text, key)));
    control.value = value;
    return control;
  }
  const scope = choice('Устройство анимации', {mobile: 'Смартфон', tablet: 'Планшет', desktop: 'Десктоп'}, device);
  scope.onchange = () => {
    responsiveDevice = scope.value;
    setViewport({mobile: 390, tablet: 768, desktop: 1366}[responsiveDevice]);
    fields();
  };
  const off = append('Отключить эффекты на устройстве', element('input'));
  off.type = 'checkbox';
  off.checked = layout.calm ?? false;
  const names = Object.fromEntries(Object.entries(effects).map(([key, effect]) => [key, effect.label]));
  const effect = choice('Эффект анимации', {'': 'По теме', ...names}, saved.effect ?? '');
  const controls = {
    trigger: choice('Запуск анимации', triggers, saved.trigger ?? 'load'),
    direction: choice('Направление анимации', directions, saved.direction ?? 'up'),
    easing: choice('Плавность анимации', easings, saved.easing ?? 'ease-out')
  };
  const numbers = [
    ['duration', 'Продолжительность, мс', 600], ['delay', 'Задержка, мс', 0],
    ['strength', 'Интенсивность, %', 60], ['amplitude', 'Амплитуда, px или °', 20],
    ['repeat', 'Повторения', 1]
  ];
  for (const [key, label, fallback] of numbers) {
    const input = append(label, element('input'));
    const [min, max] = bounds[key];
    Object.assign(input, {type: 'number', min, max, value: saved[key] ?? fallback, required: true});
    controls[key] = input;
  }
  function toggleControls() {
    for (const control of Object.values(controls)) {
      control.disabled = !effect.value;
      control.parentElement.hidden = !effect.value;
    }
  }
  effect.onchange = () => {
    if (effect.value) controls.duration.value = effects[effect.value].duration;
    toggleControls();
  };
  toggleControls();
  function draft() {
    if (!effect.value) return null;
    return {effect: effect.value, ...Object.fromEntries(Object.entries(controls)
      .map(([key, control]) => [key, control.type === 'number' ? control.valueAsNumber : control.value]))};
  }
  function store(profile) {
    block.layout ??= {};
    block.layout[device] ??= {};
    const entry = block.layout[device];
    if (profile) entry.animation = profile;
    else delete entry.animation;
    if (off.checked) entry.calm = true;
    else delete entry.calm;
    changed();
  }
  const apply = element('button', 'Применить анимацию', 'primary');
  apply.type = 'submit';
  form.append(apply);
  form.onsubmit = (event) => { event.preventDefault(); store(draft()); };
  const replay = element('button', 'Повторить предпросмотр');
  replay.onclick = action(async () => {
    if (previewSession?.draft) throw Error('Завершите правку текста в предпросмотре.');
    await save();
    if (!form.isConnected) return;
    preview.src = preview.src;
  });
  const libraryButton = element('button', 'Мои пресеты анимации');
  libraryButton.onclick = action(async () => {
    if (!form.reportValidity()) return;
    const settings = draft();
    const presets = await api('animations');
    if (!form.isConnected) return;
    const picker = element('select');
    picker.setAttribute('aria-label', 'Сохранённая анимация');
    const name = element('input');
    name.maxLength = 120;
    const label = element('label', 'Название пресета анимации');
    label.append(name);
    const keep = element('button', 'Сохранить как пресет');
    keep.disabled = !settings;
    const use = element('button', 'Применить пресет');
    use.disabled = !presets.length;
    const feedback = element('p');
    feedback.setAttribute('role', 'status');
    function add(preset) { picker.add(new Option(preset.name, preset.id)); }
    presets.forEach(add);
    keep.onclick = async () => {
      keep.disabled = true;
      try {
        const preset = await api('animations/save', {name: name.value, animation: settings});
        presets.push(preset);
        add(preset);
        picker.value = preset.id;
        use.disabled = false;
        feedback.textContent = 'Пресет сохранён.';
      } catch (error) { feedback.textContent = error.message; }
      finally { keep.disabled = false; }
    };
    use.onclick = () => {
      const preset = presets.find((item) => item.id === picker.value);
      if (!preset || !form.isConnected) return;
      $('dialog').close();
      store(preset.animation);
      fields();
    };
    dialog('Пресеты анимации', [picker, use, label, keep, feedback]);
  });
  box.append(field('Включить анимации сайта', project, 'motion', {type: 'checkbox'}), form, replay, libraryButton);
}

function backgroundFields(box, project, page) {
  const block = page.blocks.find((item) => item.id === state.selected);
  const kind = block && (catalog.variants[block.kind]?.renderer ?? block.kind);
  if (!block || (!isGroupable(block) && kind !== 'hero') || ['divider', 'spacer'].includes(kind)) {
    box.append(element('small', 'Выберите баннер или контентный блок.'));
    return;
  }
  const device = responsiveDevice;
  const layers = structuredClone(block.layout?.[device]?.background ?? []);
  const config = catalog.backgrounds;
  const stack = element('div', undefined, 'background-stack');
  function wrap(text, control) {
    const label = element('label', text);
    label.append(control);
    return label;
  }
  function choice(label, choices, current, callback) {
    const control = element('select');
    control.setAttribute('aria-label', label);
    for (const [key, caption] of Object.entries(choices)) control.add(new Option(caption, key));
    control.value = current;
    control.onchange = () => callback(control.value);
    return wrap(label, control);
  }
  function commit() {
    block.layout ??= {};
    block.layout[device] ??= {};
    const entry = block.layout[device];
    if (layers.length) entry.background = structuredClone(layers);
    else delete entry.background;
    changed();
  }
  const add = element('button', 'Добавить слой');
  add.onclick = () => {
    if (layers.length >= config.limit) return;
    layers.push({kind: 'solid', opacity: layers.length ? 55 : 100});
    commit();
    renderLayers(layers.length - 1);
  };
  function renderLayers(active) {
    const rows = layers.map((layer, index) => {
      const row = element('details');
      row.open = index === active;
      row.append(element('summary', `Слой ${index + 1} · ${config.kinds[layer.kind]}`));
      function update(key, value, redraw = false) {
        layer[key] = value;
        commit();
        if (redraw) renderLayers(index);
      }
      function number(key, label) {
        const [min, max, fallback] = config.bounds[key];
        const control = element('input');
        Object.assign(control, {type: 'number', min, max, required: true, value: layer[key] ?? fallback});
        control.oninput = () => {
          if (control.validity.valid) update(key, control.valueAsNumber);
          else status(`Укажите целое число от ${min} до ${max}.`, true);
        };
        return wrap(label, control);
      }
      function color(label, key, fallback) {
        const control = element('input');
        Object.assign(control, {type: 'color', value: layer[key] ?? fallback});
        control.oninput = () => update(key, control.value);
        return wrap(label, control);
      }
      row.append(choice('Тип слоя', config.kinds, layer.kind, (value) => {
        delete layer.asset;
        delete layer.repeat;
        delete layer.middle;
        delete layer.middle_position;
        update('kind', value, true);
      }));
      if (['image', 'video'].includes(layer.kind)) {
        const video = layer.kind === 'video';
        const input = element('input');
        input.type = 'file';
        input.accept = video ? 'video/mp4' : 'image/webp,image/jpeg,image/png,image/avif,image/svg+xml';
        input.onchange = action(async () => {
          if (!input.files.length) return;
          const kind = layer.kind;
          const file = await api('media', input.files[0], true);
          if (!stack.isConnected || !layers.includes(layer) || layer.kind !== kind) return;
          if (video ? !file.name.endsWith('.mp4') : !/\.(webp|jpg|png|avif|svg)$/.test(file.name)) {
            throw Error(video ? 'Выберите видео MP4.' : 'Выберите изображение PNG, JPEG, WebP, AVIF или SVG.');
          }
          update('asset', file.name, true);
        });
        const repeat = element('input');
        repeat.type = 'checkbox';
        repeat.checked = layer.repeat ?? false;
        repeat.onchange = () => update('repeat', repeat.checked);
        row.append(wrap(video ? 'Видео слоя' : 'Изображение слоя', input));
        if (!video) {
          const generate = element('button', 'Сгенерировать фоновое изображение');
          generate.onclick = () => {
            const composition = aiImageComposer(project, {initialPurpose: 'background', useImage: (filename) => {
              if (!stack.isConnected || !layers.includes(layer) || layer.kind !== 'image') return;
              update('asset', filename, true);
              $('dialog').close();
            }});
            composition.open = true;
            dialog('Фоновое изображение', [composition]);
          };
          row.append(generate);
        }
        if (layer.asset) {
          const remove = element('button', video ? 'Убрать видео слоя' : 'Убрать изображение слоя');
          remove.onclick = () => update('asset', '', true);
          row.append(element('small', layer.asset), remove);
          if (video && device === 'mobile' && catalog.videoProcessing.available) {
            const optimize = element('button', 'Подготовить лёгкий видеофон');
            optimize.onclick = () => {
              const source = layer.asset;
              mobileVideoDialog(source, true,
                () => row.isConnected && layers.includes(layer) && layer.asset === source,
                async name => { update('asset', name, true); await save(); });
            };
            row.append(optimize);
          }
        }
        if (!video) row.append(wrap('Повторять изображение', repeat));
        row.append(choice('Обрезка слоя', config.fit, layer.fit ?? 'cover', (value) => update('fit', value)),
          number('brightness', 'Яркость слоя, %'),
          number('contrast', 'Контраст слоя, %'), number('saturation', 'Насыщенность слоя, %'));
      } else {
        row.append(color('Цвет слоя', 'color', '#201735'));
      }
      if (layer.kind === 'gradient') {
        const middle = element('input');
        middle.type = 'checkbox';
        middle.checked = !!layer.middle;
        middle.onchange = () => {
          if (middle.checked) layer.middle = '#675b8d';
          else {
            delete layer.middle;
            delete layer.middle_position;
          }
          update('angle', layer.angle ?? 135, true);
        };
        row.append(color('Конечный цвет слоя', 'end', '#7353aa'), number('angle', 'Угол слоя, °'),
          wrap('Промежуточный цвет', middle));
        if (layer.middle) row.append(color('Цвет в середине', 'middle', '#675b8d'),
          number('middle_position', 'Позиция промежуточного цвета, %'));
      }
      if (['image', 'video', 'glow'].includes(layer.kind)) {
        row.append(choice('Положение слоя', config.positions, layer.position ?? 'center',
          (value) => update('position', value)));
      }
      row.append(number('opacity', 'Непрозрачность слоя, %'), number('scale', 'Масштаб слоя, %'),
        number('blur', 'Размытие слоя, px'),
        choice('Движение слоя', config.movement, layer.movement ?? 'still', (value) => update('movement', value, true)));
      if (layer.movement && layer.movement !== 'still') row.append(number('depth', 'Амплитуда слоя, px'));
      if (layer.movement === 'drift') row.append(number('duration', 'Цикл движения слоя, мс'));
      const actions = element('div', undefined, 'segments');
      for (const [text, delta] of [['Назад', -1], ['Вперёд', 1]]) {
        const move = element('button', text);
        move.setAttribute('aria-label', `${text} · Слой ${index + 1}`);
        move.disabled = !layers[index + delta];
        move.onclick = () => {
          [layers[index], layers[index + delta]] = [layers[index + delta], layers[index]];
          commit();
          renderLayers(index + delta);
        };
        actions.append(move);
      }
      const remove = element('button', 'Убрать слой');
      remove.onclick = () => { layers.splice(index, 1); commit(); renderLayers(Math.max(0, index - 1)); };
      actions.append(remove);
      row.append(actions);
      return row;
    });
    stack.replaceChildren(...rows);
    add.disabled = layers.length >= config.limit;
  }
  const presets = element('select');
  presets.setAttribute('aria-label', 'Фоновый пресет');
  Object.keys(config.presets).forEach((name) => presets.add(new Option(name, name)));
  const apply = element('button', 'Заменить слои пресетом');
  apply.onclick = () => {
    layers.splice(0, layers.length, ...structuredClone(config.presets[presets.value]));
    commit();
    renderLayers(0);
  };
  box.append(choice('Устройство фона', {mobile: 'Смартфон', tablet: 'Планшет', desktop: 'Десктоп'}, device, (value) => {
    responsiveDevice = value;
    setViewport({mobile: 390, tablet: 768, desktop: 1366}[value]);
    fields();
  }), wrap('Фоновый пресет', presets), apply, stack, add);
  renderLayers(0);
}

function importedTable(block) {
  if (block.kind !== 'custom_html' || block.code) return null;
  const source = block.body.trim();
  if (!source.startsWith('<table>') || /<(!|\?)/.test(source)) return null;
  const table = new DOMParser().parseFromString(source, 'application/xml').documentElement;
  const hasText = node => [...node.childNodes].some(child => child.nodeType === 3 && child.textContent.trim());
  if (table.tagName !== 'table' || !table.children.length || hasText(table)) return null;
  for (const row of table.children) {
    if (row.tagName !== 'tr' || row.attributes.length || !row.children.length || hasText(row)) return null;
    for (const cell of row.children) {
      if (!['th', 'td'].includes(cell.tagName) || cell.children.length) return null;
      for (const key of cell.getAttributeNames()) {
        if (!['colspan', 'rowspan'].includes(key) && !(key === 'scope' && cell.tagName === 'th')) return null;
      }
    }
  }
  return table;
}

function editTableCells(block, input) {
  const table = importedTable(block);
  if (!table) return;
  const area = element('div', undefined, 'geo-table');
  const grid = element('table');
  const rows = grid.createTBody();
  for (const [i, source] of [...table.children].entries()) {
    const row = rows.insertRow();
    for (const [j, cell] of [...source.children].entries()) {
      const box = element(cell.tagName);
      for (const key of ['colspan', 'rowspan', 'scope']) {
        const value = cell.getAttribute(key);
        if (key === 'scope' ? ['col', 'row', 'colgroup', 'rowgroup'].includes(value) : /^[1-9][0-9]{0,2}$/.test(value)) {
          box.setAttribute(key, value);
        }
      }
      const value = element('textarea');
      value.value = cell.textContent;
      value.rows = 2;
      value.maxLength = input.maxLength;
      value.setAttribute('aria-label', 'Строка ' + (i + 1) + ', ячейка ' + (j + 1));
      value.oninput = () => { cell.textContent = value.value; };
      box.append(value);
      row.append(box);
    }
  }
  area.append(grid);
  const apply = element('button', 'Применить изменения таблицы', 'primary');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  apply.onclick = () => {
    const markup = new XMLSerializer().serializeToString(table);
    if (markup.length > input.maxLength) {
      feedback.textContent = 'Содержимое таблицы превышает 12 000 символов.';
      return;
    }
    input.value = markup;
    input.dispatchEvent(new Event('input'));
    $('dialog').close();
  };
  dialog('Ячейки таблицы', [area, feedback, apply]);
}

function fields() {
  const project = state.project;
  const box = $('fields');
  box.replaceChildren();
  if (!project) return;
  const page = activePage();
  if (state.tab === 'responsive') { responsiveFields(box, page); return; }
  if (state.tab === 'animation') { animationFields(box, project, page); return; }
  if (state.tab === 'background') { backgroundFields(box, project, page); return; }
  if (state.tab === 'design') {
    const palettes = element('button', 'Палитры сайта');
    palettes.onclick = action(() => editPalettes(project));
    const logo = element('button', 'Логотип сайта');
    logo.onclick = () => editLogo(project);
    const fonts = element('button', 'Локальные шрифты');
    fonts.onclick = () => editFonts(project);
    box.append(palettes, logo, fonts, field('Цвет фона', project, 'background', { type: 'color' }),
      field('Цвет акцента', project, 'accent', { type: 'color' }),
      field('Анимация баннера', project, 'motion', { type: 'checkbox' }), globalStyles(project));
    return;
  }
  if (state.tab === 'seo') {
    box.append(field('SEO-заголовок', page, 'title', { limit: 240 }),
      field('Метаописание', page, 'description', { multiline: true, limit: 700 }),
      field('Код языка', page, 'lang', { limit: 24 }),
      field('Публичный адрес', project, 'base', { placeholder: 'https://example.com/', limit: 400 }),
      state.slug === '404' ? element('small', 'Страница 404 всегда исключена из индекса.')
        : field('Исключить эту страницу из индекса', page, 'noindex', { type: 'checkbox' }),
      element('small', 'Публичный адрес нужен для canonical, sitemap и разрешения индексации.'),
      socialSettings(page, project));
    return;
  }
  box.append(field(state.slug ? 'Название страницы' : 'Название проекта', page, 'name', { limit: 140 }));
  const block = page.blocks.find((row) => row.id === state.selected);
  if (!block) return;
  const variant = catalog.variants[block.kind];
  const kind = variant?.renderer ?? block.kind;
  const media = variant?.media || ({hero: 'image', image: 'image', video: 'video', text: 'image'}[block.kind]);
  const index = page.blocks.indexOf(block);
  const path = blockPath(block);
  const {root, groups} = blockTree(page.blocks);
  const parent = groups.get(path.at(-1));
  const entries = parent?.children ?? root;
  const position = entries.findIndex((entry) => entry.block === block);
  const controls = element('div', undefined, 'segments');
  for (const [text, delta] of [['↑', -1], ['↓', 1]]) {
    const button = element('button', text);
    button.setAttribute('aria-label', delta < 0 ? 'Переместить выше' : 'Переместить ниже');
    const target = entries[position + delta];
    button.disabled = !target;
    button.onclick = () => {
      moveStructureEntry(page.blocks, entries[position], target);
      structureChanged();
    };
    controls.append(button);
  }
  if (parent) {
    const unnest = element('button', 'Вынести из контейнера');
    unnest.onclick = () => {
      setBlockPath(block, path.slice(0, -1));
      page.blocks.splice(index, 1);
      page.blocks.splice(parent.to - 1, 0, block);
      structureChanged();
    };
    controls.append(unnest);
  }
  const duplicate = element('button', 'Дублировать блок');
  duplicate.disabled = page.blocks.length >= 100;
  duplicate.onclick = () => insertBlockCopy(block, page, index);
  const remove = element('button', 'Убрать блок');
  remove.onclick = () => {
    page.blocks.splice(index, 1);
    state.selected = page.blocks[Math.min(index, page.blocks.length - 1)]?.id;
    structureChanged();
  };
  controls.append(duplicate, remove);
  if (block.kind === 'header') {
    box.append(field('Подпись под названием', block, 'tagline', {limit: 160, placeholder: 'Например, Журнал о путешествиях'}));
  }
  if (block.kind === 'hero') {
    box.append(field('Текст над заголовком', block, 'overline', {limit: 160, placeholder: 'Например, Новинка'}));
  }
  if (!['divider', 'mobile_cta', 'spacer'].includes(kind)) box.append(field('Заголовок блока', block, 'title', { limit: 240 }));
  if (!['divider', 'header', 'mobile_cta', 'spacer', 'contents', 'language_selector', 'button'].includes(kind)) {
    const hint = { facts: 'Одна строка — Параметр|Значение', faq: 'Одна строка — Вопрос|Ответ',
      features: 'Одна строка — Особенность|Описание', links: 'Одна строка — Название|URL',
      steps: 'Каждый шаг с новой строки', checklist: 'Каждый пункт с новой строки',
      glossary: 'Одна строка — Термин|Определение', timeline: 'Одна строка — Дата|Событие',
      gallery: 'Одна строка — имя файла из медиатеки|альтернативный текст',
      navigation: 'Одна строка — Название|URL', article_grid: 'Одна строка — Название статьи|URL',
      tabs: 'Одна строка — Вкладка|Текст', pros_cons: 'Одна строка — Плюс или минус|Описание',
      date: 'Формат даты — ГГГГ-ММ-ДД',
      rich_text: 'Разделяйте абзацы пустой строкой. Выделите текст для оформления.',
      custom_html: 'Поддерживаются текстовые теги, списки и таблицы. Для ячеек поддерживаются colspan, rowspan и scope у заголовков. Скрипты и внешние ресурсы исключаются.',
      data_table: 'Одна строка на ряд, столбцы через |. Значения с | заключайте в двойные кавычки.',
      comparison: 'Одна строка — Критерий|Вариант A|Вариант B', quote: 'Заголовок используется как подпись к цитате' }[kind];
    const body = field(kind === 'custom_html' ? 'HTML-фрагмент' : 'Текст', block, 'body', { multiline: true, limit: 12000 });
    if (kind === 'rich_text') {
      const formats = element('div', undefined, 'segments');
      const input = body.querySelector('textarea');
      for (const [label, marker] of [['Полужирный', '**'], ['Курсив', '*'], ['Код', '`']]) {
        const button = element('button', label);
        button.onclick = () => {
          const start = input.selectionStart;
          const end = input.selectionEnd;
          if (input.value.length + marker.length * 2 > input.maxLength) return;
          input.setRangeText(marker + input.value.slice(start, end) + marker, start, end);
          input.setSelectionRange(start + marker.length, end + marker.length);
          input.focus();
          input.dispatchEvent(new Event('input'));
        };
        formats.append(button);
      }
      box.append(formats);
    }
    box.append(body);
    if (kind === 'demo') {
      const settings = element('button', 'Настроить интерактивное демо');
      settings.onclick = () => editDemo(page, block);
      box.append(settings);
    }
    if (kind === 'svg_icon') iconFields(box, block, project);
    if (kind === 'custom_html') {
      const input = body.querySelector('textarea');
      const cells = element('button', 'Редактировать ячейки');
      const updateCells = () => { cells.hidden = !importedTable(block); };
      updateCells();
      input.addEventListener('input', updateCells);
      cells.onclick = () => editTableCells(block, input);
      box.append(cells);
      const code = element('button', 'Редактор HTML, CSS и JS');
      code.onclick = action(() => openCodeEditor(project, page, block));
      box.append(code);
    }
    if (hint) box.append(element('small', block.kind === 'image_comparison'
      ? 'Две строки в порядке сравнения — имя файла|описание. Чтобы заменить файл, удалите его строку.'
      : hint));
  }
  if (media) {
    const label = element('label', 'Загрузить медиа');
    const input = element('input');
    input.type = 'file';
    input.accept = media === 'video' ? 'video/mp4' : 'image/webp,image/jpeg,image/png,image/avif,image/svg+xml';
    input.onchange = action(async () => {
      if (!input.files.length) return;
      if (comparisonFull(block)) throw Error('Удалите одну строку перед добавлением изображения.');
      const result = await api('media', input.files[0], true);
      if (state.project !== project || !page.blocks.includes(block)) return;
      if (comparisonFull(block)) return;
      if ((media === 'video') !== result.name.endsWith('.mp4')) {
        throw Error(media === 'video' ? 'Выберите MP4.' : 'Выберите PNG, JPEG, WebP, AVIF или SVG.');
      }
      if (media === 'gallery') {
        block.body = [block.body.trimEnd(), result.name + '|'].filter(Boolean).join('\n');
      } else {
        setBlockMedia(block, result.name);
      }
      fields();
      changed();
    });
    label.append(input);
    box.append(label);
    if (block.image) {
      const clear = element('button', 'Убрать медиа');
      clear.onclick = () => { setBlockMedia(block, ''); fields(); changed(); };
      box.append(clear);
    }
    if (media === 'image' && (block.image || Object.values(block.layout ?? {}).some((item) => item.image))) {
      box.append(field('Альтернативный текст', block, 'alt', { limit: 240 }));
    }
  }
  if (['header', 'hero', 'text', 'image', 'video', 'links', 'notice', 'footer', 'quote', 'contact', 'mobile_cta', 'button', 'demo', 'card', 'rich_text', 'background_video', 'animated_background', 'particle_layer'].includes(kind)) {
    box.append(field('Текст кнопки', block, 'button', { limit: 100 }),
      field('Ссылка кнопки', block, 'url', { placeholder: 'https://… или guide.html', limit: 2000 }));
  }
  if (kind === 'mobile_cta') box.append(element('small', 'На смартфоне показывается первая видимая кнопка с заполненной ссылкой.'));
  box.append(controls);
}

function editDemo(page, block) {
  const form = element('form', undefined, 'demo-settings');
  const settings = block.demo ?? {};
  function input(label, name, type, maxLength) {
    const field = element('label', label);
    const control = element('input');
    Object.assign(control, {type, maxLength, value: settings[name] ?? ''});
    field.append(control);
    form.append(field);
    return control;
  }
  const embed = input('HTTPS-адрес встраивания', 'embed', 'url', 2000);
  const source = input('HTTPS-ссылка на источник', 'source', 'url', 2000);
  const attribution = input('Подпись источника или лицензии', 'attribution', 'text', 300);
  const approval = element('label', 'Встраивание разрешено правообладателем');
  const approved = element('input');
  approved.type = 'checkbox';
  approved.checked = settings.approved === true;
  approval.append(approved);
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const saveDemo = element('button', 'Применить настройки демо', 'primary');
  saveDemo.type = 'submit';
  form.append(approval, feedback, saveDemo);
  const panel = $('dialog');
  form.onsubmit = async (event) => {
    event.preventDefault();
    saveDemo.disabled = true;
    try {
      const result = await api('demo-settings', {
        embed: embed.value, source: source.value, attribution: attribution.value, approved: approved.checked
      });
      if (!panel.open || !form.isConnected || activePage() !== page || !page.blocks.includes(block)) return;
      if (Object.keys(result).length) block.demo = result;
      else delete block.demo;
      panel.close();
      changed();
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      saveDemo.disabled = false;
    }
  };
  dialog('Интерактивное демо', [element('small', 'Адреса и подпись попадут в опубликованный сайт.'), form]);
}

function iconFields(box, block, project) {
  const settings = block.icon ?? {};
  function update(key, value) {
    block.icon ??= {};
    block.icon[key] = value;
    changed();
  }
  const picker = element('select');
  picker.setAttribute('aria-label', 'Символ значка');
  for (const [key, label] of Object.entries(catalog.icons)) picker.add(new Option(label, key));
  picker.value = settings.name ?? 'star';
  picker.onchange = () => update('name', picker.value);
  const label = element('label', 'Символ значка');
  label.append(picker);
  const size = element('input');
  Object.assign(size, {type: 'number', min: 16, max: 192, value: settings.size ?? 48, required: true});
  size.oninput = () => {
    if (size.validity.valid) update('size', size.valueAsNumber);
    else status('Укажите размер значка от 16 до 192 пикселей.', true);
  };
  const sizeLabel = element('label', 'Размер значка, px');
  sizeLabel.append(size);
  box.append(label, sizeLabel, colorOverride('Цвет значка', settings.color, project.accent, (value) => update('color', value)),
    field('Описание значка для чтения', block, 'alt', {limit: 240, placeholder: 'Пустое поле для декоративного значка'}));
}

function comparisonFull(block) {
  return block?.kind === 'image_comparison' && block.body.split(/\r?\n/)
    .filter((line) => /^(?:[a-f0-9]{64}|crash|avia|pickaxe)\.(?:webp|png|jpg|avif|svg)\s*\|/.test(line.trim())).length >= 2;
}

function dialog(title, items) {
  $('dialog-title').textContent = title;
  $('dialog-body').replaceChildren(...items);
  $('dialog').showModal();
}

async function create(endpoint, payload, raw = false) {
  await save();
  const project = await api(endpoint, payload, raw);
  catalog = await api('library');
  const {import_report: importReport, ...saved} = project;
  open(saved);
  return importReport;
}

$('search').oninput = displayProjects;
$('new').onclick = action(() => create('new', { index: Number($('templates').value) }));
function templatePreview(path, title) {
  const frame = element('iframe', undefined, 'template-preview');
  frame.title = title;
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.src = path;
  return frame;
}

$('preset-preview').onclick = () => {
  const selected = $('templates').selectedOptions[0];
  if (selected) dialog(selected.text, [templatePreview('/preset-preview/' + selected.value, selected.text)]);
};

$('user-templates').onclick = action(async () => {
  await save();
  const project = state.project;
  const name = element('input');
  name.maxLength = 120;
  name.value = (project?.name || '').slice(0, 120);
  const category = element('input');
  category.maxLength = 60;
  const tags = element('input');
  tags.maxLength = 400;
  const favorite = element('input');
  favorite.type = 'checkbox';
  const projectName = element('input');
  projectName.maxLength = 140;
  const picker = element('select');
  const search = element('input');
  search.type = 'search';
  const onlyFavorites = element('input');
  onlyFavorites.type = 'checkbox';
  const storeTemplate = element('button', 'Сохранить текущий проект как шаблон');
  const update = element('button', 'Сохранить свойства шаблона');
  const duplicate = element('button', 'Дублировать шаблон');
  const previewTemplate = element('button', 'Открыть предпросмотр');
  const previewPanel = element('div');
  const createProject = element('button', 'Создать проект', 'primary');
  const exportLibrary = element('a', 'Скачать ZIP библиотеки');
  exportLibrary.href = '/api/user-templates/export';
  exportLibrary.download = 'studio-template-library.zip';
  const upload = element('input');
  upload.type = 'file';
  upload.accept = '.zip,application/zip';
  const message = element('p');
  message.setAttribute('role', 'status');
  let rows = [];
  let busy = false;
  picker.setAttribute('aria-label', 'Сохранённый шаблон');

  function label(title, control) {
    const node = element('label', title);
    node.append(control);
    return node;
  }
  function displayRows(selected = picker.value) {
    const query = search.value.trim().toLocaleLowerCase();
    const visible = rows.filter((row) => (!onlyFavorites.checked || row.favorite) &&
      [row.name, row.category, ...row.tags].join(' ').toLocaleLowerCase().includes(query));
    picker.replaceChildren(...visible.map((row) => new Option(
      [row.favorite ? '★ ' : '', row.name, row.category ? ' · ' + row.category : ''].join(''), row.id)));
    if (!visible.length) picker.add(new Option('Шаблоны не найдены', ''));
    if (visible.some((row) => row.id === selected)) picker.value = selected;
    const row = visible.find((item) => item.id === picker.value);
    disableActions();
    name.value = row?.name || (project?.name || '').slice(0, 120);
    projectName.value = row?.name || '';
    category.value = row?.category || '';
    tags.value = row?.tags.join(', ') || '';
    favorite.checked = Boolean(row?.favorite);
    previewPanel.replaceChildren();
    exportLibrary.hidden = !rows.length;
  }
  function disableActions() {
    for (const button of [update, duplicate, previewTemplate, createProject]) button.disabled = busy || !picker.value;
    storeTemplate.disabled = busy || !project;
    upload.disabled = busy;
    picker.disabled = busy;
    search.disabled = busy;
    onlyFavorites.disabled = busy;
  }
  async function run(operation) {
    if (busy) return;
    busy = true;
    disableActions();
    try { await operation(); }
    catch (error) { message.textContent = error.message; }
    finally { busy = false; disableActions(); }
  }
  async function refresh(selected) {
    rows = await api('user-templates');
    displayRows(selected);
  }
  function properties() {
    return {name: name.value, category: category.value, favorite: favorite.checked,
      tags: tags.value.split(',').map((tag) => tag.trim()).filter(Boolean)};
  }
  function submit(button, operation) {
    button.onclick = () => run(operation);
  }
  search.oninput = onlyFavorites.onchange = () => displayRows();
  picker.onchange = () => displayRows();
  storeTemplate.disabled = !project;
  submit(storeTemplate, async () => {
    const saved = await api('user-templates/save',
      {id: project.id, revision: project.revision, ...properties()});
    search.value = '';
    onlyFavorites.checked = false;
    await refresh(saved.id);
    message.textContent = 'Шаблон сохранён.';
  });
  submit(update, async () => {
    const updated = await api('user-templates/update', {template: picker.value, ...properties()});
    search.value = '';
    onlyFavorites.checked = false;
    await refresh(updated.id);
    message.textContent = 'Свойства сохранены.';
  });
  submit(duplicate, async () => {
    const copied = await api('user-templates/duplicate',
      {template: picker.value, name: name.value.slice(0, 112) + ' — копия'});
    search.value = '';
    onlyFavorites.checked = false;
    await refresh(copied.id);
    message.textContent = 'Создана копия шаблона.';
  });
  previewTemplate.onclick = () => {
    const row = rows.find((item) => item.id === picker.value);
    if (row) previewPanel.replaceChildren(templatePreview('/template-preview/' + row.id, row.name));
  };
  submit(createProject, async () => {
    await create('user-templates/create', {template: picker.value, name: projectName.value});
    $('dialog').close();
  });
  upload.onchange = async () => {
    const file = upload.files[0];
    upload.value = '';
    if (!file) return;
    await run(async () => {
      const result = await api('user-templates/import', file, true);
      search.value = '';
      onlyFavorites.checked = false;
      await refresh();
      message.textContent = 'Импортировано шаблонов: ' + result.imported;
    });
  };
  await refresh();
  dialog('Мои шаблоны', [label('Поиск по названию, категории и тегам', search),
    label('Только избранное', onlyFavorites), label('Сохранённый шаблон', picker),
    label('Название шаблона', name), label('Категория', category), label('Теги через запятую', tags),
    label('Избранное', favorite), storeTemplate, update, duplicate, previewTemplate, previewPanel,
    label('Название нового проекта', projectName), createProject, exportLibrary,
    label('Импортировать ZIP библиотеки', upload), message]);
});

$('duplicate').onclick = action(() => create('duplicate', { id: state.project.id }));
$('save').onclick = action(save);
$('editor-undo').onclick = () => stepEdit(edits.undo, edits.redo);
$('editor-redo').onclick = () => stepEdit(edits.redo, edits.undo);
$('block-copy').onclick = copySelection;
$('block-paste').onclick = pasteSelection;
$('add').onclick = action(async () => {
  const project = state.project;
  const page = activePage();
  if (page.blocks.length >= 100) throw Error('Достигнут предел из 100 блоков.');
  const block = await api('block', { kind: $('types').value });
  if (state.project !== project || activePage() !== page) return;
  page.blocks.push(block);
  state.selected = block.id;
  displayBlocks();
  setTab('content');
  changed();
});
$('components').onclick = action(async () => {
  await save();
  const project = state.project;
  if (!project) return;
  const page = activePage();
  const slug = state.slug;
  const selected = page.blocks.find(block => block.id === state.selected);
  const name = element('input');
  name.maxLength = 120;
  name.value = (selected?.title || '').slice(0, 120);
  const picker = element('select');
  picker.setAttribute('aria-label', 'Сохранённый компонент');
  const storeBlock = element('button', 'Сохранить выбранный блок');
  const insert = element('button', 'Вставить компонент', 'primary');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  storeBlock.disabled = !selected;
  async function refresh() {
    const rows = await api('components');
    picker.replaceChildren(...rows.map(item => new Option(item.name, item.id)));
    insert.disabled = !rows.length;
    if (!rows.length) picker.add(new Option('Компонентов пока нет', ''));
  }
  storeBlock.onclick = async () => {
    storeBlock.disabled = true;
    try {
      const item = await api('components/save', {id: project.id, revision: project.revision,
        page: slug, block: selected.id, name: name.value});
      await refresh();
      picker.value = item.id;
      feedback.textContent = 'Компонент сохранён.';
    } catch (error) { feedback.textContent = error.message; }
    finally { storeBlock.disabled = false; }
  };
  insert.onclick = async () => {
    if (page.blocks.length >= 100) { feedback.textContent = 'Достигнут предел блоков.'; return; }
    insert.disabled = true;
    try {
      const inserted = await insertComponent('components/insert', {component: picker.value}, project, slug);
      if (!inserted) return;
      $('dialog').close();
    } catch (error) { feedback.textContent = error.message; }
    finally { insert.disabled = false; }
  };
  const label = element('label', 'Название компонента');
  label.append(name);
  dialog('Мои компоненты', [label, storeBlock, picker, insert, feedback]);
  await refresh();
});

async function insertComponent(endpoint, payload, project, slug) {
  await save();
  if (state.project !== project || state.slug !== slug) return false;
  const result = await api(endpoint, {...payload, id: project.id, page: slug, revision: project.revision});
  if (state.project !== project || state.slug !== slug) return false;
  open(result.project, slug, true);
  state.selected = result.first;
  displayBlocks();
  setTab('content');
  rememberContext();
  return true;
}

$('pages').onchange = action(async () => {
  const slug = $('pages').value;
  try { await save(); } catch (error) { displayPagePicker(); throw error; }
  selectPage(slug);
  rememberContext();
});

function pageForm(copy, localized = false) {
  const previous = state.slug;
  const name = element('input');
  name.maxLength = 140;
  const slug = element('input');
  slug.maxLength = 64;
  slug.placeholder = 'guide';
  if (copy) {
    name.value = (activePage().name + ' — копия').slice(0, 140);
    slug.value = previous ? (previous.slice(0, 58).replace(/-+$/, '') + '-copy') : 'home-copy';
  }
  const language = element('input');
  language.maxLength = 24;
  language.placeholder = 'pt-BR';
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const submit = element('button', localized ? 'Создать языковую версию' : copy ? 'Копировать' : 'Создать', 'primary');
  function label(title, control) {
    const item = element('label', title);
    item.append(control);
    return item;
  }
  submit.onclick = async () => {
    submit.disabled = true;
    try {
      await save();
      const requested = slug.value.trim();
      const result = await api('page', {
        id: state.project.id, revision: state.project.revision, action: localized ? 'localize' : copy ? 'duplicate' : 'create',
        name: name.value, slug: requested, from: previous, language: language.value.trim()
      });
      $('dialog').close();
      open(result, requested, true);
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  };
  const inputs = [label('Название в меню', name), label('Адрес без .html', slug)];
  if (localized) {
    slug.value = '';
    name.value = '';
    inputs.push(label('Код языка', language), element('small', 'Содержимое копируется из выбранной страницы. Переведите нужные блоки и SEO-поля. Языковые ссылки будут связаны с оригиналом.'));
  }
  dialog(localized ? 'Языковая версия' : copy ? 'Копирование страницы' : 'Новая страница',
    [...inputs, submit, feedback]);
}

$('page-new').onclick = () => { if (state.project) pageForm(false); };
$('page-code').onclick = action(async () => { if (state.project) await openCodeEditor(state.project, activePage()); });
$('page-copy').onclick = () => { if (state.project) pageForm(true); };
$('page-localize').onclick = () => { if (state.project) pageForm(true, true); };
$('page-remove').onclick = action(async () => {
  if (!state.slug || !window.confirm('Убрать страницу «' + activePage().name + '»? Её можно вернуть из истории.')) return;
  await save();
  const result = await api('page', { action: 'remove', id: state.project.id, revision: state.project.revision, slug: state.slug });
  open(result, '', true);
});

$('audit').onclick = action(async () => {
  const checks = await api('audit', {...state.project, audit_page: state.slug});
  const items = checks.map(([label, ok]) => element('p', (ok ? '✓ ' : '△ ') + label, ok ? 'pass' : 'warn'));
  dialog('Локальный SEO-аудит', items);
});
$('audit-site').onclick = action(async () => {
  const report = await api('audit-site', state.project);
  const summary = element('p', `Страниц: ${report.pages}. Замечаний: ${report.total}.`);
  const list = element('div', undefined, 'deployments');
  for (const finding of report.findings) {
    list.append(element('p', `${finding.page} · ${finding.message}`, finding.level === 'error' ? 'error-text' : 'warn'));
  }
  if (report.total > report.findings.length) list.append(element('small', 'Показаны первые 300 замечаний.'));
  const indexing = element('p', report.indexing.public_address
    ? (report.indexing.excluded.length ? 'Исключены из индекса: ' + report.indexing.excluded.join(', ')
      : 'Все страницы сайта разрешены к индексации.')
    : 'Индексация отключена до указания публичного адреса.');
  const fixes = element('button', 'Открыть безопасные исправления');
  fixes.onclick = action(async () => {
    $('dialog').close();
    await openBulkUpdates(true);
  });
  const diagnostics = element('button', 'Диагностика индексации');
  diagnostics.onclick = action(openIndexDiagnostics);
  const perf = element('button', 'Скорость и Core Web Vitals');
  perf.onclick = action(openPerformanceAudit);
  const full = element('button', 'Сводный отчёт SEO и CSV', 'primary');
  full.onclick = action(openSeoReport);
  dialog('SEO-аудит всего сайта', [summary, indexing, full, diagnostics, perf, fixes, list]);
});
async function download(endpoint, suffix) {
  await save();
  const blob = await api(endpoint, state.project);
  const url = URL.createObjectURL(blob);
  const anchor = element('a');
  anchor.href = url;
  anchor.download = state.project.name.replace(/[<>:"/\\|?*]/g, '_') + suffix + '.zip';
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

$('export').onclick = action(() => download('export', ''));
$('backup').onclick = action(() => download('backup', '-backup'));
$('restore-backup').onclick = () => $('backup-file').click();
$('backup-file').onchange = action(async () => {
  const file = $('backup-file').files[0];
  $('backup-file').value = '';
  if (!file) return;
  await save();
  const project = await api('restore-backup', file, true);
  catalog = await api('library');
  open(project);
});

$('import').onclick = () => {
  const input = element('input');
  input.type = 'url';
  input.placeholder = 'https://example.com/';
  const label = element('label', 'Адрес публичной страницы');
  label.append(input);
  const note = element('small', 'Заголовки, текст и метаданные станут редактируемыми блоками. Поддерживаемые встроенные стили и варианты главного изображения можно изменить после импорта.');
  const mediaOption = element('label', 'Изображения с разрешением на использование');
  const media = element('select');
  media.add(new Option('Пропустить изображения', 'none'));
  media.add(new Option('Только главное изображение', 'hero'));
  media.add(new Option('Главное изображение и до трёх в галерею', 'gallery'));
  mediaOption.append(media);
  const faviconOption = element('label', 'Загрузить PNG-значок сайта');
  const favicon = element('input');
  favicon.type = 'checkbox';
  faviconOption.append(favicon);
  const captureOption = element('label', 'Измерить оформление в браузере');
  const capture = element('input');
  capture.type = 'checkbox';
  captureOption.append(capture);
  const dynamicOption = element('label', 'Выполнить скрипты в изолированном браузере');
  const dynamic = element('input');
  dynamic.type = 'checkbox';
  dynamicOption.append(dynamic);
  const mode = comparisonSelect('Что импортировать', [['Новый проект', 'page'], ['Отдельная секция', 'section']]);
  mode.input.onchange = () => { capture.disabled = mode.input.value === 'section'; };
  const importController = new AbortController();
  $('dialog').addEventListener('close', () => importController.abort(), {once: true});

  const fileLabel = element('label', 'Локальный HTML-файл');
  const file = element('input');
  file.type = 'file';
  file.accept = '.html,.htm,text/html';
  fileLabel.append(file);

  const progress = element('p', '');
  progress.setAttribute('role', 'status');
  const button = element('button', 'Импортировать URL');
  const fileButton = element('button', 'Импортировать файл');
  const submit = async (endpoint, payload, raw = false) => {
    button.disabled = fileButton.disabled = true;
    progress.textContent = raw ? 'Читаем HTML-файл…' : 'Загружаем страницу…';
    try {
      let source;
      const component = mode.input.value === 'section';
      if (component || capture.checked || dynamic.checked) {
        if (component && !raw) payload.block_import = true;
        if (dynamic.checked) progress.textContent = 'Выполняем разрешённые скрипты без доступа к сети…';
        source = await measureSourcePage(payload, importController.signal, raw, dynamic.checked);
        importController.signal.throwIfAborted();
        if (component) {
          await chooseImportedComponent(source, state.project, state.slug, importController.signal);
          return;
        }
        progress.textContent = 'Преобразуем стили трёх размеров экрана…';
      }
      const report = await (source ? create('import-capture/finish', source) : create(endpoint, payload, raw));
      if (importController.signal.aborted || !button.isConnected) return;
      const summary = element('p', `Блоков: ${report.blocks} · Ссылок: ${report.links} · Изображений: ${report.images}`);
      const adapted = [report.responsive_images ? `Адаптивных версий изображения: ${report.responsive_images}` : '',
        report.dynamic_scripts ? `Обработано скриптов: ${report.dynamic_scripts}` : '',
        report.styled_blocks ? `Блоков с перенесённым оформлением: ${report.styled_blocks}` : '',
        report.containers ? `Контейнеров с раскладкой: ${report.containers}` : '',
        report.captured_profiles ? `Измерено размеров экрана: ${report.captured_profiles}` : ''].filter(Boolean);
      const design = adapted.length ? element('p', adapted.join(' · ')) : null;
      const icon = report.favicon ? element('p', 'Значок сайта перенесён.') : null;
      const warnings = element('ul');
      for (const warning of report.warnings) warnings.append(element('li', warning));
      const adapt = element('button', 'Предложения по мобильной адаптации');
      adapt.onclick = action(switchToAutoResponsive);
      const imported = state.project;
      const template = element('button', 'Сохранить импорт как шаблон');
      const feedback = element('p');
      feedback.setAttribute('role', 'status');
      template.onclick = async () => {
        template.disabled = true;
        try {
          await api('user-templates/save', {id: imported.id, revision: imported.revision, name: imported.name.slice(0, 120)});
          feedback.textContent = 'Шаблон сохранён в разделе «Мои шаблоны».';
        } catch (error) {
          feedback.textContent = error.message;
          template.disabled = false;
        }
      };
      let compare;
      if (source) {
        compare = element('button', 'Сравнить с исходным макетом');
        compare.onclick = () => {
          $('dialog').close();
          compareCapturedImport(source.token, imported);
        };
      }
      $('dialog-title').textContent = 'Результат импорта';
      $('dialog-body').replaceChildren(summary,
        ...[design, icon, report.warnings.length ? warnings : null, compare].filter(Boolean), adapt, template, feedback);
      $('close').focus();
    } catch (error) {
      if (!importController.signal.aborted) progress.textContent = error.message;
    } finally {
      button.disabled = fileButton.disabled = false;
    }
  };
  button.onclick = () => {
    if (!input.value || !input.reportValidity()) return;
    submit('import-url', {
      url: input.value, include_image: media.value === 'hero', include_gallery: media.value === 'gallery',
      include_favicon: favicon.checked, render_dynamic: dynamic.checked
    });
  };
  fileButton.onclick = () => {
    if (!file.files.length) {
      progress.textContent = 'Выберите HTML-файл.';
      return;
    }
    submit('import-file', file.files[0], true);
  };
  input.onkeydown = (event) => { if (event.key === 'Enter') button.click(); };
  const reconstruct = element('button', 'Реконструкция с AI');
  reconstruct.onclick = () => {
    importController.abort();
    openDesignReconstruction(input.value);
  };
  dialog('Импорт HTML', [mode.field, label, mediaOption, faviconOption, captureOption, dynamicOption, button, fileLabel, fileButton,
    reconstruct, note, progress]);
  input.focus();
};
$('history').onclick = action(async () => {
  await save();
  const project = state.project;
  const entries = await api('history/' + project.id);
  if (state.project !== project) return;
  const rows = entries.map((entry) => {
    const row = element('div', undefined, 'history-entry');
    const compare = element('button', 'Сравнить');
    compare.setAttribute('aria-label', `Сравнить версию ${entry.revision}`);
    compare.onclick = action(async () => {
      await save();
      if (state.project !== project) return;
      const pages = await api(`history/${project.id}?version=${entry.revision}`);
      if (state.project !== project || !$('dialog').open) return;
      $('dialog').close();
      compareVersions(project, entry.revision, pages);
    });
    const restore = element('button', 'Восстановить');
    restore.setAttribute('aria-label', `Восстановить версию ${entry.revision}`);
    restore.onclick = action(async () => {
      const restored = await api('restore', { id: project.id, revision: project.revision, version: entry.revision });
      $('dialog').close();
      open(restored, state.slug, true);
    });
    row.append(element('span', `Версия ${entry.revision} · ${new Date(entry.updated).toLocaleString('ru')}`),
      compare, restore, revisionNotes(project.id, entry.revision));
    return row;
  });
  dialog('История сохранений', [revisionNotes(project.id, project.revision), ...rows]);
});
$('close').onclick = () => $('dialog').close();
document.querySelectorAll('[data-tab]').forEach((button) => { button.onclick = () => setTab(button.dataset.tab); });
const widthPicker = $('viewport');
const deviceHeights = new Map([[320, 568], [360, 800], [375, 812], [390, 844], [414, 896], [430, 932],
  [599, 900], [1600, 900], [768, 1024], [1024, 768], [1366, 768], [1440, 900], [1920, 1080]]);
const deviceLabels = {320: 'Смартфон', 360: 'Android', 375: 'iPhone', 390: 'iPhone', 414: 'iPhone', 430: 'iPhone',
  768: 'Планшет', 1024: 'Планшет', 1366: 'Ноутбук', 1440: 'Десктоп', 1920: 'Десктоп'};
[320, 360, 375, 390, 414, 430, 599, 768, 1024, 1366, 1440, 1600, 1920]
  .forEach((width) => {
    const profile = deviceLabels[width];
    const label = profile ? `${profile} · ${width} × ${deviceHeights.get(width)}` : `${width} px`;
    widthPicker.add(new Option(label, width));
  });
widthPicker.add(new Option('Пользовательский размер', 'custom'));
const customViewport = $('custom-viewport');
const customViewportHeight = $('custom-viewport-height');
widthPicker.title = 'Эмуляция размеров в браузере. Для приёмки проверьте реальные устройства.';

const rotatePreview = $('rotate-preview');
const previewStage = $('preview-stage');
let landscape = false;
let customHeight;

function viewportHeight() {
  if (customViewport.hidden) return deviceHeights.get(targetWidth);
  return customHeight;
}

function fitViewport() {
  const area = previewStage.parentElement.clientWidth - 12;
  if (area <= 0) return;
  const portraitHeight = viewportHeight();
  const width = landscape && portraitHeight ? portraitHeight : targetWidth;
  const height = landscape && portraitHeight ? targetWidth : portraitHeight || 600;
  const scale = Math.min(1, area / width);
  $('viewport-size').textContent = `${width} × ${height} px`;
  preview.style.width = width + 'px';
  preview.style.height = height + 'px';
  preview.style.transform = `scale(${scale})`;
  previewStage.style.width = width * scale + 'px';
  previewStage.style.height = height * scale + 'px';
}

function setViewport(width, custom = false, rotated = false) {
  targetWidth = width;
  landscape = rotated;
  widthPicker.value = custom ? 'custom' : String(width);
  customViewport.hidden = customViewportHeight.hidden = !custom;
  rotatePreview.disabled = !viewportHeight();
  rotatePreview.setAttribute('aria-pressed', String(landscape));
  document.querySelectorAll('[data-size]').forEach((button) => {
    button.setAttribute('aria-pressed', String(!custom && Number(button.dataset.size) === width));
  });
  fitViewport();
}

rotatePreview.onclick = () => {
  landscape = !landscape;
  rotatePreview.setAttribute('aria-pressed', String(landscape));
  fitViewport();
};

widthPicker.onchange = () => {
  if (widthPicker.value === 'custom') {
    customHeight = customViewportHeight.value && customViewportHeight.validity.valid ? customViewportHeight.valueAsNumber : undefined;
    customViewport.value = targetWidth;
    setViewport(targetWidth, true);
    customViewport.focus();
  } else setViewport(Number(widthPicker.value));
};
function applyCustomViewport() {
  if (!customViewport.validity.valid || !customViewportHeight.validity.valid) return;
  customHeight = customViewportHeight.value ? customViewportHeight.valueAsNumber : undefined;
  setViewport(customViewport.valueAsNumber, true, Boolean(customHeight) && landscape);
}
customViewport.oninput = applyCustomViewport;
customViewportHeight.oninput = applyCustomViewport;
document.querySelectorAll('[data-size]').forEach((button) => {
  button.onclick = () => setViewport(Number(button.dataset.size));
});
new ResizeObserver(fitViewport).observe(previewStage.parentElement);
setViewport(1366);
window.addEventListener('beforeunload', (event) => { if (state.dirty || state.saveTask) event.preventDefault(); });
document.addEventListener('keydown', (event) => {
  if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
  const shortcuts = ['s', 'z', 'y', 'c', 'v'];
  const logicalKey = event.key.toLowerCase();
  const key = shortcuts.includes(logicalKey) ? logicalKey : event.code.replace(/^Key/, '').toLowerCase();
  if (key === 's') {
    event.preventDefault();
    action(save)();
    return;
  }
  if (event.target.closest?.('input, textarea, select, [contenteditable]') || document.querySelector('dialog[open]')) return;
  const button = {
    z: event.shiftKey ? $('editor-redo') : $('editor-undo'),
    y: $('editor-redo'), c: $('block-copy'), v: $('block-paste'),
  }[key];
  if (!button || button.disabled || (key === 'c' && window.getSelection()?.isCollapsed === false)) return;
  event.preventDefault();
  button.click();
});

async function loadWorkspace() {
  const library = await api('library');
  const active = library.projects.filter((p) => !p.archived);
  const first = active.find((p) => p.name === 'Aviamasters') ?? active[0] ?? library.projects[0];
  return {library, project: await api('project/' + first.id)};
}

action(async () => {
  let workspace;
  try { workspace = await loadWorkspace(); }
  catch {
    status('Повторно открываем редактор…');
    workspace = await loadWorkspace();
  }
  catalog = workspace.library;
  Object.entries(catalog.types).forEach(([kind, text]) => $('types').add(new Option(text, kind)));
  catalog.templates.forEach((name, index) => $('templates').add(new Option(name, index)));
  open(workspace.project);
})();
