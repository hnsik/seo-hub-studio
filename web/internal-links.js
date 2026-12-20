'use strict';

$('internal-links').onclick = action(async () => {
  await save();
  const project = state.project;
  const slug = state.slug;
  if (!project) return;
  const context = { id: project.id, page: slug, revision: project.revision, manual: true };
  const candidates = await api('internal-links', context);
  const checks = new Map();
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');
  const apply = element('button', 'Добавить выбранные ссылки', 'primary');
  apply.disabled = true;
  function selected() {
    return [...checks].filter(([, checkbox]) => checkbox.checked).map(([page]) => page);
  }
  const other = element('details');
  const more = element('summary');
  other.append(more);
  function updateSelection() {
    const count = selected().length;
    statusLine.textContent = count ? 'Выбрано ' + count + ' из 20 возможных' : '';
    apply.disabled = !count;
    for (const box of checks.values()) box.disabled = !box.checked && count >= 20;
  }
  for (const candidate of candidates) {
    const row = element('label');
    const checkbox = element('input');
    checkbox.type = 'checkbox';
    checkbox.onchange = updateSelection;
    checks.set(candidate.slug, checkbox);
    const evidence = candidate.incoming.length
      ? 'Ссылаются · ' + candidate.incoming.join(', ') : 'Нет входящих ссылок в кнопках и списках';
    checkbox.setAttribute('aria-label', candidate.name);
    row.append(element('strong', candidate.name + ' · ' + candidate.url),
      element('small', candidate.common.join(', ') || 'Нет общих слов. Проверьте связь по смыслу.'), element('small', evidence), checkbox);
    if (candidate.matches && list.childElementCount < 20) list.append(row);
    else other.append(row);
  }
  if (other.childElementCount > 1) {
    more.textContent = 'Выбрать вручную из остальных страниц · ' + (other.childElementCount - 1);
    list.append(other);
  }
  if (!candidates.length) list.append(element('p', 'Нет новых адресов для ссылки. Проверьте язык, настройки индексации и уже добавленные адреса.'));
  apply.onclick = async () => {
    apply.disabled = true;
    try {
      const saved = await api('internal-links/apply', { ...context, targets: selected() });
      $('dialog').close();
      open(saved, slug);
      status('✓ Внутренние ссылки добавлены');
    } catch (error) {
      statusLine.textContent = error.message;
      apply.disabled = !selected().length;
    }
  };
  dialog('Внутренние ссылки', [
    element('small', 'Первыми показаны совпадения по словам. Другие страницы на том же языке можно выбрать вручную. Страницы с запретом индексации исключены. Учтены кнопки и списки на открытых для индексации страницах. Автоматическое меню не учитывается. Отметьте страницы для блока «Читайте также».'),
    list, apply, statusLine
  ]);
});
