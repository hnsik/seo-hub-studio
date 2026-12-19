'use strict';

$('internal-links').onclick = action(async () => {
  await save();
  const project = state.project;
  const slug = state.slug;
  if (!project) return;
  const context = { id: project.id, page: slug, revision: project.revision };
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
  for (const candidate of candidates) {
    const row = element('label');
    const checkbox = element('input');
    checkbox.type = 'checkbox';
    checkbox.onchange = () => { apply.disabled = !selected().length; };
    checks.set(candidate.slug, checkbox);
    row.append(element('strong', candidate.name), element('small', candidate.common.join(', ')), checkbox);
    list.append(row);
  }
  if (!candidates.length) list.append(element('p', 'Подходящих страниц пока нет. Добавьте страницы на том же языке с общей тематикой.'));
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
    element('small', 'Кандидаты подобраны по общим словам в контенте. Отметьте подходящие страницы для блока «Читайте также».'),
    list, apply, statusLine
  ]);
});
