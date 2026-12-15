'use strict';

const projectActionNames = {created: 'Создание проекта', saved: 'Сохранение версии', restored: 'Восстановление версии',
    page_changed: 'Изменение страниц', links_changed: 'Изменение ссылок', replaced: 'Поиск и замена',
    ai_applied: 'Применение черновика ИИ', mcp_applied: 'Применение предложения MCP',
    mcp_created: 'Создание по предложению MCP',
    styles_changed: 'Массовое обновление оформления', components_changed: 'Замена компонентов',
    mobile_layout_applied: 'Мобильная адаптация', design_applied: 'Изменение дизайна по команде',
    theme_applied: 'Применение темы', wizard_created: 'Создание в мастере',
    sync_pull: 'Версия из GitHub', sync_copy: 'Копия из GitHub',
    agent_created: 'Агент создал копию', agent_applied: 'Принят план агента',
    technical_fixed: 'Технические исправления', organization_changed: 'Организация проекта'};

function revisionNotes(project, revision) {
  const panel = element('details', undefined, 'revision-notes');
  const comments = element('div');
  const input = element('textarea');
  input.maxLength = 500;
  input.rows = 2;
  const label = element('label', 'Комментарий к версии ' + revision);
  label.append(input);
  const submit = element('button', 'Добавить комментарий');
  const feedback = element('small');
  feedback.setAttribute('role', 'status');
  const context = {id: project, revision};
  let loaded = false;
  let generation = 0;

  function draw(rows) {
    comments.replaceChildren(...rows.map((row) => {
      const item = element('p', undefined, 'revision-comment');
      item.append(element('small', new Date(row.occurred).toLocaleString('ru')), element('span', row.text));
      return item;
    }));
    if (!rows.length) comments.append(element('p', 'Комментариев пока нет.'));
  }
  panel.ontoggle = async () => {
    if (!panel.open || loaded) return;
    const request = ++generation;
    try {
      const rows = await api('history/comments', context);
      if (request !== generation) return;
      draw(rows);
      loaded = true;
    } catch (error) { feedback.textContent = error.message; }
  };
  submit.onclick = async () => {
    if (!input.value.trim()) return;
    generation++;
    submit.disabled = true;
    try {
      draw(await api('history/comment', {...context, text: input.value}));
      input.value = '';
      loaded = true;
      feedback.textContent = 'Комментарий добавлен.';
    } catch (error) { feedback.textContent = error.message; }
    finally { submit.disabled = false; }
  };
  panel.append(element('summary', 'Комментарии к версии ' + revision), comments, label, submit, feedback);
  return panel;
}

$('project-activity').onclick = action(async () => {
  await save();
  const filter = element('select');
  filter.setAttribute('aria-label', 'Проект журнала');
  filter.add(new Option('Все проекты', ''));
  for (const project of catalog.projects) filter.add(new Option(project.name, project.id));
  filter.value = state.project?.id || '';
  const output = element('div', undefined, 'deployments');
  const navigation = element('div', undefined, 'segments');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  let generation = 0;

  async function refresh(offset = 0) {
    const request = ++generation;
    const data = await api('activity', {id: filter.value, offset});
    if (request !== generation) return;
    feedback.textContent = 'Записей: ' + data.total;
    output.replaceChildren(...data.entries.map((entry) => element('p',
      `${entry.name} · версия ${entry.revision} · ${projectActionNames[entry.action] || 'Изменение проекта'} · ${new Date(entry.occurred).toLocaleString('ru')}`)));
    navigation.replaceChildren();
    if (data.total > 40) {
      for (const [title, delta, disabled] of [['Назад', -40, !offset], ['Далее', 40, offset + 40 >= data.total]]) {
        const button = element('button', title);
        button.disabled = disabled;
        button.onclick = () => refresh(offset + delta).catch(showError);
        navigation.append(button);
      }
    }
  }
  function showError(error) { feedback.textContent = error.message; }
  filter.onchange = () => refresh().catch(showError);
  dialog('Журнал изменений', [filter, feedback, output, navigation]);
  await refresh();
});
