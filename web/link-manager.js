'use strict';

$('link-manager').onclick = action(async () => {
  await save();
  if (!state.project) return;
  let project = state.project;
  const slug = state.slug;
  const query = element('input');
  query.type = 'search';
  query.maxLength = 300;
  query.setAttribute('aria-label', 'Поиск по названию и адресу ссылки');
  const search = element('button', 'Найти');
  const selected = new Map();
  const replacement = element('input');
  replacement.maxLength = 2000;
  const replacementLabel = element('label', 'Новый адрес выбранных ссылок');
  replacementLabel.append(replacement);
  const replace = element('button', 'Заменить выбранные');
  const clear = element('button', 'Снять выбор');
  const selection = element('p');
  const bulk = element('details');
  bulk.append(element('summary', 'Массовая замена'), replacementLabel, replace, clear, selection);
  const message = element('p');
  message.setAttribute('role', 'status');
  const results = element('div', undefined, 'deployments');
  const nav = element('div', undefined, 'segments');
  const reportPanel = element('div', undefined, 'deployments');
  const reportControls = element('div', undefined, 'segments');
  const checks = linkCheckControls(() => [{id: project.id, revision: project.revision}], reportPanel, message,
    'Проверить ссылки проекта');
  const checkHistory = element('button', 'История проверок ссылок');
  let offset = 0;
  let generation = 0;
  let replacing = false;

  function failure(error) { message.textContent = error.message; }
  checkHistory.onclick = async () => {
    checkHistory.disabled = true;
    try {
      const reports = await api('link-checks/history', {id: project.id});
      reportPanel.replaceChildren(...reports.map((report) => renderLinkCheck(report)));
      message.textContent = reports.length ? `Проверок в истории ${reports.length}` : 'История проверок пока пуста.';
    } catch (error) { failure(error); }
    finally { checkHistory.disabled = false; }
  };
  reportControls.append(...checks.elements, checkHistory);
  function showSelection() {
    replace.disabled = clear.disabled = replacing || !selected.size;
    selection.textContent = 'Выбрано: ' + selected.size;
  }
  clear.onclick = () => {
    selected.clear();
    showSelection();
    for (const checkbox of results.querySelectorAll('input[type="checkbox"]')) checkbox.checked = false;
  };
  replace.onclick = async () => {
    if (replacing || !selected.size) return;
    const links = [...selected.values()];
    replacing = true;
    showSelection();
    try {
      const updated = await api('links/replace-selected', {id: project.id, revision: project.revision,
        url: replacement.value.trim(), selected: links});
      selected.clear();
      project = updated;
      if (state.project?.id !== updated.id) return;
      open(updated, slug);
      await refresh();
      message.textContent = 'Адресов обновлено: ' + links.length;
    } catch (error) { failure(error); }
    finally { replacing = false; showSelection(); }
  };
  async function refresh() {
    checks.sync();
    const current = ++generation;
    const data = await api('links/list', {id: project.id, query: query.value, offset});
    if (current !== generation) return;
    results.replaceChildren();
    nav.replaceChildren();
    message.textContent = data.total ? 'Найдено ссылок: ' + data.total : 'Ссылок не найдено.';
    for (const row of data.items) {
      const details = element('details');
      details.append(element('summary', row.page + ' · ' + row.caption));
      const input = element('input');
      input.value = row.url;
      input.maxLength = 2000;
      const label = element('label', 'Адрес ссылки');
      label.append(input);
      const apply = element('button', 'Обновить адрес');
      apply.onclick = async () => {
        apply.disabled = true;
        try {
          project = await api('links/update', {id: project.id, revision: project.revision, slug: row.slug,
            block: row.block, line: row.line, previous: row.url, url: input.value.trim()});
          if (state.project.id !== project.id) return;
          open(project, slug);
          selected.clear();
          showSelection();
          await refresh();
          message.textContent = 'Адрес обновлён.';
        } catch (error) { failure(error); }
        finally { apply.disabled = false; }
      };
      const item = element('div', undefined, 'link-selection');
      const checkbox = element('input');
      const key = JSON.stringify([row.slug, row.block, row.line]);
      checkbox.type = 'checkbox';
      checkbox.checked = selected.has(key);
      checkbox.setAttribute('aria-label', 'Выбрать ссылку ' + row.page + ' · ' + row.caption);
      checkbox.onchange = () => {
        if (replacing) { checkbox.checked = selected.has(key); return; }
        if (checkbox.checked && selected.size >= 100) {
          checkbox.checked = false;
          message.textContent = 'Можно выбрать до 100 ссылок.';
          return;
        }
        if (checkbox.checked) {
          selected.set(key, {slug: row.slug, block: row.block, line: row.line, previous: row.url});
          bulk.open = true;
        } else selected.delete(key);
        showSelection();
      };
      details.append(label, apply);
      item.append(checkbox, details);
      results.append(item);
    }
    for (const [caption, delta, disabled] of [['Назад', -40, !offset], ['Далее', 40, offset + 40 >= data.total]]) {
      const button = element('button', caption);
      button.disabled = disabled;
      button.onclick = () => { offset += delta; refresh().catch(failure); };
      nav.append(button);
    }
  }

  search.onclick = () => { offset = 0; refresh().catch(failure); };
  query.onkeydown = (event) => { if (event.key === 'Enter') search.click(); };
  showSelection();
  dialog('Менеджер ссылок', [query, search, bulk, reportControls, message, reportPanel, results, nav]);
  await refresh();
});
