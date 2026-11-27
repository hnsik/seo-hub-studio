'use strict';

async function openBulkUpdates(repairs, initialSelection = null) {
  await save();
  const {projects} = await api('library');
  const selection = element('fieldset', undefined, 'duplicate-projects');
  selection.append(element('legend', 'Проекты для обновления'));
  const checks = projects.map((project) => {
    const option = element('label');
    const checkbox = element('input');
    checkbox.type = 'checkbox';
    checkbox.checked = initialSelection ? initialSelection.has(project.id) : state.project?.id === project.id;
    option.append(checkbox, element('span', project.name));
    selection.append(option);
    return {checkbox, id: project.id, revision: project.revision};
  });
  const styles = element('fieldset');
  styles.append(element('legend', 'Параметры оформления'));
  const styling = element('div', undefined, 'geo-fields');
  const titles = {background: 'Цвет фона', accent: 'Цвет акцента', motion: 'Анимация'};
  const fields = Object.entries(titles).map(([key, title]) => {
    const line = element('div');
    const toggle = element('input');
    toggle.type = 'checkbox';
    const label = element('label');
    label.append(toggle, element('span', 'Обновить: ' + title));
    const input = element(key === 'motion' ? 'select' : 'input');
    input.setAttribute('aria-label', title);
    if (key === 'motion') {
      input.append(new Option('Включена', 'on'), new Option('Выключена', 'off'));
      input.value = state.project?.motion ? 'on' : 'off';
    } else {
      input.type = 'color';
      input.value = state.project?.[key] || '#000000';
    }
    input.disabled = true;
    toggle.onchange = () => { input.disabled = !toggle.checked; };
    line.append(label, input);
    styling.append(line);
    return {key, toggle, input};
  });
  styles.append(styling);
  const projectSelection = () => checks.filter((entry) => entry.checkbox.checked).map(({id, revision}) => ({id, revision}));
  const endpoint = repairs ? 'bulk-updates' : 'bulk-styles';
  const repairControls = repairs ? await bulkRepairControls(projectSelection, invalidate) : null;
  const preview = element('button', 'Предпросмотр обновления');
  const apply = element('button', 'Создать копии и применить', 'primary');
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const output = element('div', undefined, 'deployments');
  const backups = element('details');
  const archive = element('div', undefined, 'deployments');
  const navigation = element('div', undefined, 'segments');
  backups.append(element('summary', 'Резервные копии обновлений'), archive, navigation);
  let ready = null;
  let generation = 0;
  apply.disabled = true;

  function backupLink(row) {
    const link = element('a', `${row.name} · до изменений версии ${row.revision} · скачать ZIP`);
    link.href = '/api/style-backup/' + row.id;
    link.download = 'style-update-backup.zip';
    return link;
  }
  async function showBackups(offset = 0) {
    const result = await api('bulk-styles/backups', {offset});
    archive.replaceChildren(...result.backups.map(backupLink));
    if (!result.total) archive.append(element('p', 'Резервных копий пока нет.'));
    navigation.replaceChildren();
    if (result.total > 20) {
      for (const [title, delta, disabled] of [['Назад', -20, !offset], ['Далее', 20, offset + 20 >= result.total]]) {
        const button = element('button', title);
        button.disabled = disabled;
        button.onclick = () => showBackups(offset + delta).catch(showError);
        navigation.append(button);
      }
    }
  }
  backups.ontoggle = () => { if (backups.open) showBackups().catch(showError); };
  function showError(error) { statusLine.textContent = error.message; }
  function invalidate() {
    generation++;
    ready = null;
    apply.disabled = true;
    output.replaceChildren();
    statusLine.textContent = '';
  }
  selection.oninput = () => {
    repairControls?.resetBlocks();
    invalidate();
  };
  styles.oninput = invalidate;
  const format = (value) => typeof value === 'boolean' ? (value ? 'включена' : 'выключена') : value;

  preview.onclick = async () => {
    invalidate();
    preview.disabled = true;
    const request = generation;
    const changes = repairs ? repairControls.values() : {styles: Object.fromEntries(
      fields.filter((field) => field.toggle.checked).map(
        ({key, input}) => [key, key === 'motion' ? input.value === 'on' : input.value]))};
    const payload = {projects: projectSelection(), ...changes};
    try {
      const result = await api(endpoint + '/preview', payload);
      if (request !== generation) return;
      output.replaceChildren(...result.projects.map((project) => {
        const panel = element('section');
        panel.append(element('h3', project.name));
        if (repairs) {
          for (const item of project.changes) {
            panel.append(element('p', `${item.page} · ${item.label} · ${item.before || '—'} → ${item.after || '—'}`));
          }
          if (project.count > project.changes.length) {
            panel.append(element('small', 'Показано изменений: ' + project.changes.length + ' из ' + project.count));
          }
        } else {
          for (const [key, pair] of Object.entries(project.changes)) {
            panel.append(element('p', `${titles[key]} · ${format(pair.before)} → ${format(pair.after)}`));
          }
        }
        return panel;
      }));
      ready = result.projects.length ? payload : null;
      statusLine.textContent = ready ? 'Проектов с изменениями: ' + result.projects.length : 'По выбранным параметрам изменений нет.';
      apply.disabled = !ready;
    } catch (error) { if (request === generation) showError(error); }
    finally { preview.disabled = false; }
  };

  apply.onclick = async () => {
    if (!ready) return;
    const payload = ready;
    ready = null;
    apply.disabled = preview.disabled = selection.disabled = (repairControls?.panel || styles).disabled = true;
    try {
      const result = await api(endpoint + '/apply', payload);
      if (!statusLine.isConnected || !$('dialog').open) return;
      const slug = state.slug;
      const current = state.project?.id;
      catalog = await api('library');
      if (!statusLine.isConnected || !$('dialog').open) return;
      for (const entry of checks) {
        entry.revision = catalog.projects.find((project) => project.id === entry.id)?.revision;
      }
      if (current && payload.projects.some((project) => project.id === current)) {
        const saved = await api('project/' + current);
        if (!statusLine.isConnected || !$('dialog').open) return;
        open(saved, slug);
      } else displayProjects();
      output.replaceChildren(...result.backups.map(backupLink));
      statusLine.textContent = 'Обновлено проектов: ' + result.backups.length;
      if (backups.open) await showBackups();
    } catch (error) { showError(error); }
    finally { preview.disabled = selection.disabled = (repairControls?.panel || styles).disabled = false; }
  };

  const actions = element('div', undefined, 'segments');
  actions.append(preview, apply);
  dialog(repairs ? 'Массовые исправления' : 'Массовое оформление',
    [selection, repairControls?.panel || styles, actions, statusLine, output, backups]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    generation++;
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
}


async function bulkRepairControls(projectSelection, invalidate) {
  const components = await api('components?single=1');
  const panel = element('fieldset');
  panel.append(element('legend', 'Вид обновления'));
  function label(text, input) {
    const node = element('label', text);
    input.setAttribute('aria-label', text);
    node.append(input);
    return node;
  }
  const mode = element('select');
  mode.append(new Option('Технические исправления', 'technical'), new Option('Замена компонентом', 'component'));
  const technical = element('div');
  const rules = [['metadata', 'Заполнить пустые SEO-поля и H1'], ['links', 'Сделать ссылки на страницы этого сайта относительными']]
    .map(([key, text]) => {
      const input = element('input');
      input.type = 'checkbox';
      input.checked = true;
      technical.append(label(text, input));
      return {key, input};
    });
  const componentPanel = element('div');
  componentPanel.hidden = true;
  const picker = element('select');
  picker.replaceChildren(...components.map((item) => new Option(item.name, item.id)));
  if (!components.length) picker.add(new Option('Сохраните компонент в редакторе', ''));
  const query = element('input');
  query.type = 'search';
  query.maxLength = 300;
  const listButton = element('button', 'Найти блоки для замены');
  listButton.disabled = !components.length;
  const count = element('p');
  const results = element('fieldset', undefined, 'duplicate-projects');
  const nav = element('div', undefined, 'segments');
  const selected = new Map();
  let request = 0;

  function resetBlocks() {
    request++;
    selected.clear();
    results.replaceChildren();
    nav.replaceChildren();
    count.textContent = '';
  }
  async function list(offset = 0) {
    const sequence = ++request;
    try {
      const report = await api('bulk-updates/blocks', {
        projects: projectSelection(), component: picker.value, query: query.value.trim(), offset
      });
      if (sequence !== request) return;
      count.textContent = `Подходящих блоков: ${report.total} · выбрано: ${selected.size}`;
      results.replaceChildren(...report.items.map((row) => {
        const key = row.project + ':' + row.block;
        const check = element('input');
        check.type = 'checkbox';
        check.checked = selected.has(key);
        check.onchange = () => {
          if (check.checked && selected.size >= 100) {
            check.checked = false;
            count.textContent = 'Можно выбрать до 100 блоков.';
            return;
          }
          if (check.checked) selected.set(key, {project: row.project, block: row.block});
          else selected.delete(key);
          count.textContent = `Подходящих блоков: ${report.total} · выбрано: ${selected.size}`;
          invalidate();
        };
        return label(`${row.name} · ${row.page} · ${row.title}`, check);
      }));
      nav.replaceChildren();
      if (report.total > 40) {
        for (const [title, delta, disabled] of [['Назад', -40, !offset], ['Далее', 40, offset + 40 >= report.total]]) {
          const button = element('button', title);
          button.disabled = disabled;
          button.onclick = () => list(offset + delta);
          nav.append(button);
        }
      }
    } catch (error) { if (sequence === request) count.textContent = error.message; }
  }
  listButton.onclick = () => list();
  picker.onchange = () => { resetBlocks(); invalidate(); };
  mode.onchange = () => {
    technical.hidden = mode.value !== 'technical';
    componentPanel.hidden = mode.value !== 'component';
    resetBlocks();
    invalidate();
  };
  for (const {input} of rules) input.onchange = invalidate;
  const row = element('div', undefined, 'geo-fields');
  row.append(label('Сохранённый компонент', picker), label('Фильтр блоков', query), listButton);
  componentPanel.append(row, count, results, nav);
  panel.append(label('Действие', mode), technical, componentPanel);
  return {
    panel, resetBlocks,
    values() {
      return mode.value === 'technical'
        ? {mode: 'technical', rules: rules.filter(({input}) => input.checked).map(({key}) => key)}
        : {mode: 'component', component: picker.value, blocks: [...selected.values()]};
    }
  };
}

$('bulk-styles').onclick = action(() => openBulkUpdates(false));
$('bulk-fixes').onclick = action(() => openBulkUpdates(true));
