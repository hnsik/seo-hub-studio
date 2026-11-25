'use strict';

$('bulk-styles').onclick = action(async () => {
  await save();
  const {projects} = await api('library');
  const selection = element('fieldset', undefined, 'duplicate-projects');
  selection.append(element('legend', 'Проекты для обновления'));
  const checks = projects.map((project) => {
    const option = element('label');
    const checkbox = element('input');
    checkbox.type = 'checkbox';
    checkbox.checked = state.project?.id === project.id;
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
  selection.oninput = styles.oninput = invalidate;
  const format = (value) => typeof value === 'boolean' ? (value ? 'включена' : 'выключена') : value;

  preview.onclick = async () => {
    invalidate();
    preview.disabled = true;
    const request = generation;
    const payload = {
      projects: checks.filter((entry) => entry.checkbox.checked).map(({id, revision}) => ({id, revision})),
      styles: Object.fromEntries(fields.filter((field) => field.toggle.checked).map(
        ({key, input}) => [key, key === 'motion' ? input.value === 'on' : input.value]))
    };
    try {
      const result = await api('bulk-styles/preview', payload);
      if (request !== generation) return;
      output.replaceChildren(...result.projects.map((project) => {
        const panel = element('section');
        panel.append(element('h3', project.name));
        for (const [key, pair] of Object.entries(project.changes)) {
          panel.append(element('p', `${titles[key]} · ${format(pair.before)} → ${format(pair.after)}`));
        }
        return panel;
      }));
      ready = result.projects.length ? payload : null;
      statusLine.textContent = ready ? 'Проектов с изменениями: ' + result.projects.length : 'Значения уже совпадают.';
      apply.disabled = !ready;
    } catch (error) { if (request === generation) showError(error); }
    finally { preview.disabled = false; }
  };

  apply.onclick = async () => {
    if (!ready) return;
    const payload = ready;
    ready = null;
    apply.disabled = preview.disabled = selection.disabled = styles.disabled = true;
    try {
      const result = await api('bulk-styles/apply', payload);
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
    finally { preview.disabled = selection.disabled = styles.disabled = false; }
  };

  const actions = element('div', undefined, 'segments');
  actions.append(preview, apply);
  dialog('Массовое оформление', [selection, styles, actions, statusLine, output, backups]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    generation++;
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
});
