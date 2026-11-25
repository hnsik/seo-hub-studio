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
