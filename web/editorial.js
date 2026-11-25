'use strict';

$('content-review').onclick = action(async () => {
  const result = await api('content-review', state.project);
  const areas = element('div', undefined, 'deployments');
  for (const warning of result.warnings) areas.append(element('p', warning.page + ' · ' + warning.message, 'warn'));
  for (const group of result.duplicates) {
    const item = element('details');
    item.append(element('summary', 'Повторяющийся текст между страницами'));
    const list = element('ul');
    group.forEach(entry => list.append(element('li', entry.page + ' · ' + (entry.block || 'Без заголовка'))));
    item.append(list);
    areas.append(item);
  }
  if (!result.warnings.length && !result.duplicates.length) areas.append(element('p', 'Проблем в этих проверках не найдено.'));
  dialog('Аудит текста', [element('small', `Проверено страниц: ${result.pages}. Сравниваются совпадающие тексты блоков на одном языке.`), areas]);
});

$('content-replace').onclick = action(async () => {
  await save();
  const context = { id: state.project.id, revision: state.project.revision, page: state.slug };
  const search = element('input');
  const replacement = element('input');
  const scope = element('select');
  scope.add(new Option('Все страницы', 'all'));
  scope.add(new Option('Текущая страница', 'page'));
  const matchCase = element('input');
  matchCase.type = 'checkbox';
  const preview = element('button', 'Предпросмотр замены');
  const submit = element('button', 'Применить замену', 'primary');
  const output = element('div', undefined, 'deployments');
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  let pending = null;
  let changeCount = 0;
  submit.disabled = true;

  function label(text, input) {
    const node = element('label', text);
    node.append(input);
    input.oninput = () => {
      changeCount++;
      pending = null;
      submit.disabled = true;
      output.replaceChildren();
      statusLine.textContent = '';
    };
    return node;
  }

  preview.onclick = async () => {
    preview.disabled = true;
    submit.disabled = true;
    pending = null;
    try {
      const criteria = { ...context, find: search.value, replacement: replacement.value, scope: scope.value, match_case: matchCase.checked };
      const generation = changeCount;
      const report = await api('content-replace', criteria);
      if (changeCount !== generation) return;
      output.replaceChildren(...report.changes.map(item => {
        const entry = element('details');
        entry.append(element('summary', item.page + ' · ' + item.field + ' · ' + item.count),
          element('p', 'Было: ' + item.before), element('p', 'Стало: ' + item.after));
        return entry;
      }));
      statusLine.textContent = 'Замен: ' + report.total;
      pending = report.total ? criteria : null;
      submit.disabled = !pending;
    } catch (error) { statusLine.textContent = error.message; }
    finally { preview.disabled = false; }
  };

  submit.onclick = async () => {
    if (!pending) return;
    submit.disabled = true;
    preview.disabled = true;
    try {
      const result = await api('content-replace', { ...pending, apply: true });
      $('dialog').close();
      if (result.project) open(result.project, context.page);
      status('✓ Заменено: ' + result.total);
    } catch (error) { statusLine.textContent = error.message; }
    finally { preview.disabled = false; }
  };
  dialog('Поиск и замена', [
    element('small', 'Ищет по тексту и SEO-полям. URL, адреса страниц и файлы сохраняются. Изменения можно откатить из истории проекта.'),
    label('Найти', search), label('Замена', replacement), label('Область', scope), label('Учитывать регистр', matchCase),
    preview, submit, statusLine, output
  ]);
});

$('content-duplicates').onclick = action(async () => {
  await save();
  const options = element('fieldset');
  options.className = 'duplicate-projects';
  options.append(element('legend', 'Проекты для сравнения'));
  const choices = catalog.projects.map((project) => {
    const label = element('label');
    const check = element('input');
    check.type = 'checkbox';
    check.value = project.id;
    check.checked = project.id === state.project?.id;
    label.append(check, document.createTextNode(project.name));
    options.append(label);
    return check;
  });
  const run = element('button', 'Найти совпадения', 'primary');
  const results = element('div', undefined, 'deployments');
  const message = element('p');
  message.setAttribute('role', 'status');
  const caption = (location) => `${location.project} · ${location.page} (${location.language})`;
  function destination(location) {
    const button = element('button', caption(location));
    button.onclick = action(async () => {
      await save();
      const project = await api('project/' + location.project_id);
      $('dialog').close();
      open(project, location.slug);
    });
    return button;
  }

  run.onclick = async () => {
    run.disabled = options.disabled = true;
    results.replaceChildren();
    message.textContent = 'Сравнение текста…';
    try {
      const projects = choices.filter((choice) => choice.checked).map((choice) => choice.value);
      const report = await api('content-duplicates', {projects});
      message.textContent = `Проверено страниц: ${report.pages} · похожих пар: ${report.match_count} · повторяющихся фрагментов: ${report.paragraph_count}`;
      for (const match of report.matches) {
        const row = element('details');
        row.append(element('summary', (match.exact ? 'Совпадает основной текст' : `Сходство текста ≈ ${match.similarity}%`) +
          ` · ${match.left.page} ↔ ${match.right.page}`));
        const links = element('div', undefined, 'segments');
        links.append(destination(match.left), destination(match.right));
        row.append(links, element('p', match.recommendation));
        results.append(row);
      }
      for (const group of report.paragraphs) {
        const row = element('details');
        row.append(element('summary', 'Повторяющийся фрагмент'), element('p', group[0].excerpt));
        const list = element('ul');
        for (const location of group) {
          const item = element('li', location.block + ' · ');
          item.append(destination(location));
          list.append(item);
        }
        row.append(list);
        results.append(row);
      }
      if (report.match_count > report.matches.length || report.paragraph_count > report.paragraphs.length) {
        results.append(element('p', 'Показаны первые 80 результатов каждого типа.'));
      }
    } catch (error) { message.textContent = error.message; }
    finally { run.disabled = options.disabled = false; }
  };

  dialog('Дубли контента', [options, run, message, results]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), {once: true});
});

$('content-refresh').onclick = action(async () => {
  await save();
  const project = state.project;
  const age = element('input');
  Object.assign(age, {type: 'number', min: 30, max: 730, value: 180, required: true});
  const label = element('label', 'Дней с последнего обновления');
  label.append(age);
  const run = element('button', 'Проверить контент', 'primary');
  const output = element('div', undefined, 'deployments');
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const captions = {clicks: 'Клики', impressions: 'Показы'};

  run.onclick = async () => {
    if (!age.reportValidity()) return;
    run.disabled = true;
    output.replaceChildren();
    statusLine.textContent = 'Проверка…';
    try {
      const report = await api('content-refresh', {id: project.id, max_age: Number(age.value)});
      statusLine.textContent = `Рекомендаций по страницам: ${report.total}`;
      if (report.search) {
        const trend = report.search;
        output.append(element('h3', 'Search Console · ' + trend.property), element('small',
          `${trend.previous_start} — ${trend.previous_end} → ${trend.recent_start} — ${trend.recent_end}`));
        for (const row of trend.metrics) {
          const change = row.change === null ? 'без базы сравнения' : `${row.change > 0 ? '+' : ''}${row.change}%`;
          output.append(element('p', `${captions[row.field]}: ${row.previous} → ${row.recent} · ${change}`));
        }
        if (trend.metrics.some((row) => row.change < 0)) {
          output.append(element('p', 'Разберите отчёты по страницам и запросам, чтобы найти источник падения.'));
        }
      } else {
        output.append(element('p', 'Для сравнения показателей сохраните отчёт Search Console по 28 последовательным датам.'));
      }
      for (const item of report.findings) {
        const row = element('details');
        row.append(element('summary', `${item.page} · ${item.evidence}`), element('p', item.action));
        output.append(row);
      }
      if (report.total > report.findings.length) output.append(element('small', 'Показаны первые 100 рекомендаций.'));
    } catch (error) { statusLine.textContent = error.message; }
    finally { run.disabled = false; }
  };
  dialog('Обновление контента', [label, run, statusLine, output]);
});
