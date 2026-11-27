'use strict';

$('site-center').onclick = action(async () => {
  await save();
  const filters = element('div', undefined, 'geo-fields');
  const inputs = {};
  const states = {draft: 'Черновик', published: 'Опубликован', preview: 'Предпросмотр',
    pending: 'В работе', issue: 'Ошибка публикации'};
  const labels = {name: 'Название', updated: 'Дата обновления', language: 'Язык', domain: 'Домен', status: 'Статус'};
  const google = {PASS: 'URL в индексе', FAIL: 'Требует проверки', NEUTRAL: 'Индексация не подтверждена'};
  const totals = element('div', undefined, 'site-summary');
  const tablePanel = element('div', undefined, 'geo-table');
  const nav = element('div', undefined, 'segments');
  const edit = element('div');
  const output = element('div', undefined, 'deployments');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const selectionStatus = element('span');
  selectionStatus.setAttribute('aria-live', 'polite');
  const audit = element('button', 'Проверить выбранные сайты');
  const exportSites = element('button', 'Собрать выбранные сайты');
  const publishSites = element('button', 'Опубликовать выбранные сайты');
  const publishHistory = element('button', 'Пакеты публикации');
  const clear = element('button', 'Снять выбор');
  const updateDesign = element('button', 'Оформление выбранных сайтов');
  const selected = new Map();
  const linkChecks = linkCheckControls(() => [...selected.values()], output, feedback, 'Проверить ссылки выбранных сайтов');
  let generation = 0;

  function label(caption, input) {
    input.setAttribute('aria-label', caption);
    const row = element('label', caption);
    row.append(input);
    return row;
  }
  for (const [key, caption, options] of [
    ['query', 'Поиск по названию, домену и тегам'],
    ['folder', 'Фильтр по папке'], ['group', 'Фильтр по группе'],
    ['geo', 'Фильтр GEO'], ['language', 'Фильтр по языку'],
    ['visibility', 'Показывать', {active: 'Активные', favorites: 'Избранные', archived: 'Архив', all: 'Все проекты'}],
    ['status', 'Статус публикации', {'': 'Все статусы', ...states}],
    ['host', 'Хостинг', {'': 'Все площадки', Vercel: 'Vercel', 'Cloudflare Pages': 'Cloudflare Pages', 'GitHub Pages': 'GitHub Pages', 'SFTP / VPS': 'SFTP / VPS'}],
    ['sort', 'Сортировка', {updated: 'Недавно обновлённые', ...Object.fromEntries(Object.entries(labels).filter(([key]) => key !== 'updated'))}],
    ['month', 'Месяц расходов и доходов']
  ]) {
    const input = element(options ? 'select' : 'input');
    if (options) input.replaceChildren(...Object.entries(options).map(([value, title]) => new Option(title, value)));
    else if (key === 'month') input.type = 'month';
    else input.maxLength = 300;
    inputs[key] = input;
    filters.append(label(caption, input));
  }
  const update = element('button', 'Показать сайты');
  filters.append(update);

  function showError(error) { feedback.textContent = error.message; }
  function selection() {
    selectionStatus.textContent = 'Выбрано: ' + selected.size;
    audit.disabled = exportSites.disabled = publishSites.disabled = clear.disabled = updateDesign.disabled = selected.size === 0;
    linkChecks.sync();
  }
  function metrics(rows, key) {
    return rows.length ? rows.map((row) => row.currency + ' ' +
      (row[key] / 100).toLocaleString('ru', {minimumFractionDigits: 2, maximumFractionDigits: 2})).join(' · ') : 'Нет данных';
  }
  function thumbnail(row) {
    if (!row.thumbnail) return element('span', '—');
    const image = element('img', undefined, 'site-thumb');
    image.alt = '';
    loadThumbnail(image, row.thumbnail);
    return image;
  }
  function showEditor(row) {
    const panel = element('fieldset');
    const org = row.organization;
    panel.append(element('legend', row.name));
    const grid = element('div', undefined, 'geo-fields');
    const values = {};
    for (const [key, caption, limit] of [
      ['folder', 'Папка', 80], ['group', 'Группа', 80], ['topic', 'Тематика', 120],
      ['geo', 'GEO проекта', 2], ['tags', 'Теги через запятую', 400],
      ['favorite', 'Избранное'], ['archived', 'В архиве']
    ]) {
      const input = element('input');
      if (limit) {
        input.maxLength = limit;
        input.value = key === 'tags' ? (org.tags || []).join(', ') : org[key] || '';
      } else {
        input.type = 'checkbox';
        input.checked = Boolean(org[key]);
      }
      values[key] = input;
      grid.append(label(caption, input));
    }
    const saveDetails = element('button', 'Сохранить параметры', 'primary');
    const cancel = element('button', 'Закрыть параметры');
    cancel.onclick = () => edit.replaceChildren();
    saveDetails.onclick = async () => {
      saveDetails.disabled = true;
      try {
        const organization = Object.fromEntries(Object.entries(values).map(([key, input]) =>
          [key, input.type === 'checkbox' ? input.checked : input.value.trim()]));
        organization.tags = organization.tags.split(',').map((tag) => tag.trim()).filter(Boolean);
        const saved = await api('site-center/organize', {id: row.id, revision: row.revision, organization});
        if (!edit.isConnected || !$('dialog').open) return;
        catalog = await api('library');
        if (!edit.isConnected || !$('dialog').open) return;
        if (state.project?.id === saved.id) open(saved, state.slug);
        else displayProjects();
        if (selected.has(saved.id)) selected.set(saved.id, {...selected.get(saved.id), revision: saved.revision});
        edit.replaceChildren();
        await refresh();
        feedback.textContent = 'Параметры сохранены.';
      } catch (error) { showError(error); }
      finally { saveDetails.disabled = false; }
    };
    panel.append(grid, saveDetails, cancel);
    edit.replaceChildren(panel);
    edit.scrollIntoView({block: 'nearest'});
  }

  function renderRows(rows) {
    if (!rows.length) return element('p', 'Проекты по этим фильтрам не найдены.');
    const grid = element('table', undefined, 'site-center-table');
    const head = grid.createTHead().insertRow();
    for (const title of ['Выбор', 'Проект', 'Миниатюра', 'Группа и теги', 'GEO и язык', 'Домен и хостинг',
      'Публикация', 'Google', 'Клики Google', 'Расходы', 'Доходы', 'Обновление', 'Диагностика', 'Действия']) {
      const th = element('th', title);
      th.scope = 'col';
      head.append(th);
    }
    const body = grid.createTBody();
    for (const row of rows) {
      const line = body.insertRow();
      const check = element('input');
      check.type = 'checkbox';
      check.setAttribute('aria-label', 'Выбрать сайт ' + row.name);
      check.checked = selected.has(row.id);
      if (check.checked) selected.set(row.id, {id: row.id, revision: row.revision});
      check.onchange = () => {
        if (check.checked && selected.size >= 10) {
          check.checked = false;
          feedback.textContent = 'Можно выбрать до 10 сайтов.';
        } else if (check.checked) {
          selected.set(row.id, {id: row.id, revision: row.revision, name: row.name, domain: row.domain});
        }
        else selected.delete(row.id);
        selection();
      };
      line.insertCell().append(check);
      const openSite = element('button', row.name);
      openSite.onclick = action(async () => {
        const project = await api('project/' + row.id);
        $('dialog').close();
        open(project);
      });
      line.insertCell().append(openSite);
      line.insertCell().append(thumbnail(row));
      const org = row.organization;
      for (const text of [
        [org.folder, org.group, org.topic, ...(org.tags || [])].filter(Boolean).join(' · ') || '—',
        [org.geo, row.language].filter(Boolean).join(' · '),
        [row.domain, row.hosting].filter(Boolean).join(' · ') || 'Нет данных',
        states[row.status], google[row.google] || row.google || 'Нет данных',
        row.search ? `${row.search.clicks} · ${row.search.days} дн. (${row.search.start} — ${row.search.end})` : 'Нет данных',
        metrics(row.finance, 'costs'), metrics(row.finance, 'revenue'),
        new Date(row.updated).toLocaleDateString('ru'),
        row.issues === null ? 'Нет данных' : String(row.issues)
      ]) line.insertCell().textContent = text;
      const editButton = element('button', 'Параметры');
      editButton.setAttribute('aria-label', 'Параметры сайта ' + row.name);
      editButton.onclick = () => showEditor(row);
      line.insertCell().append(editButton);
    }
    return grid;
  }

  async function refresh(offset = 0) {
    const request = ++generation;
    const payload = {...Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value.trim()])), offset};
    const data = await api('site-center/list', payload);
    if (request !== generation) return;
    if (offset && offset >= data.total) return refresh();
    inputs.month.value = data.month;
    const summary = {projects: 'Проекты', published: 'Опубликовано', drafts: 'Черновики', domains: 'Домены',
      attention: 'Требуют внимания'};
    totals.replaceChildren(...Object.entries(summary).map(([key, caption]) =>
      element('p', `${caption} · ${data.summary[key]}`)));
    tablePanel.replaceChildren(renderRows(data.projects));
    nav.replaceChildren();
    if (data.total > 25) {
      for (const [title, delta, disabled] of [['Назад', -25, !offset], ['Далее', 25, offset + 25 >= data.total]]) {
        const button = element('button', title);
        button.disabled = disabled;
        button.onclick = () => refresh(offset + delta).catch(showError);
        nav.append(button);
      }
    }
  }
  update.onclick = () => { edit.replaceChildren(); feedback.textContent = ''; refresh().catch(showError); };
  inputs.query.onkeydown = (event) => { if (event.key === 'Enter') update.click(); };
  clear.onclick = () => {
    selected.clear();
    for (const check of tablePanel.querySelectorAll('input[type="checkbox"]')) check.checked = false;
    selection();
  };
  audit.onclick = async () => {
    audit.disabled = true;
    try {
      const entries = await api('site-center/audit', {projects: [...selected.values()]});
      output.replaceChildren(...entries.map((row) => {
        const group = element('details');
        group.append(element('summary', `${row.name} · страниц: ${row.pages} · замечаний: ${row.total}`),
          element('p', `Проверки SEO: ${row.seo.passed}/${row.seo.total} · мобильные: ${row.mobile.passed}/${row.mobile.total}`));
        for (const issue of row.findings) group.append(element('p', `${issue.page} · ${issue.message}`));
        if (row.total > row.findings.length) group.append(element('small', 'Показаны первые 30 замечаний.'));
        return group;
      }));
      feedback.textContent = 'Проверено сайтов: ' + entries.length;
    } catch (error) { showError(error); }
    finally { selection(); }
  };
  exportSites.onclick = async () => {
    exportSites.disabled = true;
    try {
      const blob = await api('site-center/export', {projects: [...selected.values()]});
      const url = URL.createObjectURL(blob);
      const download = element('a');
      download.href = url;
      download.download = 'selected-sites.zip';
      download.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) { showError(error); }
    finally { selection(); }
  };
  updateDesign.onclick = action(async () => {
    const ids = new Set(selected.keys());
    $('dialog').close();
    await openBulkUpdates(false, ids);
  });
  async function showPublication(projects) {
    const root = $('dialog');
    const closed = new Promise((resolve) => root.addEventListener('close', resolve, {once: true}));
    root.close();
    await closed;
    openBatchPublish(projects);
  }
  publishSites.onclick = action(() => showPublication([...selected.values()]));
  publishHistory.onclick = action(() => showPublication([]));
  const actions = element('div', undefined, 'segments');
  actions.append(selectionStatus, audit, ...linkChecks.elements, exportSites, publishSites, publishHistory,
    updateDesign, clear);
  selection();
  dialog('Центр сайтов', [filters, totals, tablePanel, nav, actions, feedback, edit, output]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    generation++;
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
  await refresh().catch(showError);
});
