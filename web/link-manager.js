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
  const message = element('p');
  message.setAttribute('role', 'status');
  const results = element('div', undefined, 'deployments');
  const nav = element('div', undefined, 'segments');
  let offset = 0;
  let generation = 0;

  function failure(error) { message.textContent = error.message; }
  async function refresh() {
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
          await refresh();
          message.textContent = 'Адрес обновлён.';
        } catch (error) { failure(error); }
        finally { apply.disabled = false; }
      };
      details.append(label, apply);
      results.append(details);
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
  dialog('Менеджер ссылок', [query, search, message, results, nav]);
  await refresh();
});
