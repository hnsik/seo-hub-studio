'use strict';

$('cluster-plans').onclick = action(async () => {
  const datasets = await api('research');
  const picker = element('select');
  picker.setAttribute('aria-label', 'Набор запросов');
  picker.replaceChildren(...datasets.map((dataset) => new Option(dataset.name, dataset.id)));
  const query = element('input');
  query.type = 'search';
  query.maxLength = 500;
  const search = element('button', 'Найти кластер');
  const download = element('button', 'Скачать план CSV');
  const projectName = element('input');
  projectName.maxLength = 140;
  projectName.required = true;
  const createDraft = element('button', 'Создать черновик сайта');
  createDraft.disabled = true;
  const messages = element('p');
  messages.setAttribute('role', 'status');
  const entries = element('div', undefined, 'deployments');
  const navigation = element('div', undefined, 'segments');
  const kinds = {comparative: 'Сравнительное', informational: 'Информационное', navigational: 'Навигационное',
    commercial: 'Коммерческое', mixed: 'Смешанное', unknown: 'Без сигнала'};
  let offset = 0;
  let filter = '';
  let sequence = 0;
  let saving = false;

  function label(title, control) {
    const result = element('label', title);
    result.append(control);
    return result;
  }
  function showError(error) {
    messages.textContent = error.message;
  }

  async function saveEdit(dataset, revision, group, updates, button) {
    if (saving || dataset !== picker.value) return;
    saving = true;
    picker.disabled = search.disabled = button.disabled = true;
    try {
      await api('research/cluster-plan/edit', {id: dataset, revision, group, ...updates});
      await refresh(offset, group);
      messages.textContent += ' · изменения сохранены';
    } catch (error) { showError(error); }
    finally {
      picker.disabled = search.disabled = button.disabled = false;
      saving = false;
    }
  }

  function clusterPanel(group, destinations, dataset, revision) {
    const panel = element('details');
    const summary = [group.label, group.language, kinds[group.kind], group.queries.length];
    if (group.page) summary.push(group.page === 'index' ? 'index.html' : group.page + '.html');
    panel.append(element('summary', summary.join(' · ')));

    const properties = element('div', undefined, 'geo-fields');
    const name = element('input');
    name.value = group.label;
    name.maxLength = 500;
    name.required = true;
    const page = element('input');
    page.value = group.page;
    page.maxLength = 64;
    page.pattern = '[a-z0-9]+(?:-[a-z0-9]+)*';
    page.placeholder = 'guide';
    const apply = element('button', 'Сохранить кластер');
    apply.onclick = () => {
      if (name.reportValidity() && page.reportValidity()) {
        return saveEdit(dataset, revision, group.id, {action: 'details', label: name.value, page: page.value}, apply);
      }
    };
    properties.append(label('Название кластера', name), label('Адрес будущей страницы', page), apply);

    const words = element('fieldset', undefined, 'cluster-queries');
    words.append(element('legend', 'Запросы для переноса'));
    const checks = group.queries.map((row) => {
      const check = element('input');
      check.type = 'checkbox';
      check.value = row.query;
      const text = [row.query, row.geo.join(', '), row.sources.join(', ')].filter(Boolean).join(' · ');
      const item = element('label');
      item.append(check, element('span', text));
      words.append(item);
      return check;
    });
    const moveFields = element('div', undefined, 'geo-fields');
    const destination = element('select');
    destination.setAttribute('aria-label', 'Куда перенести');
    destination.add(new Option('Новый кластер', 'new'));
    for (const candidate of destinations) {
      if (candidate.id !== group.id && candidate.language.toLowerCase() === group.language.toLowerCase()
          && candidate.kind === group.kind) {
        const text = candidate.page ? candidate.label + ' · ' + candidate.page : candidate.label;
        destination.add(new Option(text, candidate.id));
      }
    }
    const newName = element('input');
    newName.maxLength = 500;
    newName.required = true;
    const newLabel = label('Название нового кластера', newName);
    destination.onchange = () => { newLabel.hidden = destination.value !== 'new'; };
    const move = element('button', 'Перенести выбранные запросы');
    move.onclick = () => {
      const queries = checks.filter((check) => check.checked).map((check) => check.value);
      if (!queries.length) {
        messages.textContent = 'Отметьте запросы в этом кластере.';
        return;
      }
      const toNew = destination.value === 'new';
      if (toNew && !newName.reportValidity()) return;
      return saveEdit(dataset, revision, group.id, {action: 'move', queries, destination: toNew ? null : Number(destination.value),
        label: newName.value}, move);
    };
    moveFields.append(label('Куда перенести', destination), newLabel, move);
    panel.append(properties, words, moveFields);
    return panel;
  }

  async function refresh(position = 0, expanded = null) {
    if (!picker.value) return;
    const request = ++sequence;
    const dataset = picker.value;
    const data = await api('research/cluster-plan', {id: dataset, offset: position, query: filter});
    if (request !== sequence) return;
    if (position && position >= data.total) return refresh(0);
    offset = position;
    messages.textContent = `Кластеров: ${data.total}`;
    createDraft.disabled = !data.destinations.some((group) => group.page);
    createDraft.onclick = async () => {
      if (saving || picker.value !== dataset || !projectName.reportValidity()) return;
      saving = createDraft.disabled = picker.disabled = search.disabled = true;
      try {
        await create('research/cluster-plan/project', {id: dataset, revision: data.revision, name: projectName.value});
        $('dialog').close();
      } catch (error) { showError(error); }
      finally { saving = createDraft.disabled = picker.disabled = search.disabled = false; }
    };
    entries.replaceChildren(...data.groups.map((group) => {
      const panel = clusterPanel(group, data.destinations, dataset, data.revision);
      panel.open = group.id === expanded;
      return panel;
    }));
    navigation.replaceChildren();
    if (!data.total) entries.append(element('p', 'По этому фильтру кластеров нет.'));
    if (data.total > 15) {
      for (const [title, delta, disabled] of [['Назад', -15, !offset], ['Далее', 15, offset + 15 >= data.total]]) {
        const button = element('button', title);
        button.disabled = disabled;
        button.onclick = () => { if (!saving) return refresh(offset + delta).catch(showError); };
        navigation.append(button);
      }
    }
  }

  picker.onchange = () => {
    createDraft.disabled = true;
    entries.replaceChildren();
    navigation.replaceChildren();
    search.click();
  };
  search.onclick = () => {
    filter = query.value.trim();
    refresh().catch(showError);
  };
  query.onkeydown = (event) => { if (event.key === 'Enter') search.click(); };
  download.onclick = async () => {
    try {
      const blob = await api('research/cluster-plan/export', {id: picker.value});
      const url = URL.createObjectURL(blob);
      const link = element('a');
      link.href = url;
      link.download = 'keyword-cluster-plan.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) { showError(error); }
  };
  if (!datasets.length) {
    picker.disabled = query.disabled = search.disabled = download.disabled = true;
    messages.textContent = 'Загрузите набор запросов через GEO Research.';
  }
  const filters = element('div', undefined, 'geo-fields');
  filters.append(label('Набор запросов', picker), label('Поиск по плану', query), search, download);
  const draft = element('div', undefined, 'geo-fields');
  draft.append(label('Название черновика', projectName), createDraft);
  dialog('План кластеров', [filters, messages, entries, navigation, draft]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    sequence++;
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
  await refresh();
});
