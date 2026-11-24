'use strict';

$('publish').onclick = action(async () => {
  await save();
  if (!state.project) return;
  const studio = state.project;
  const target = element('input');
  target.placeholder = 'prj_…';
  const team = element('input');
  team.placeholder = 'team_…';
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const latest = element('div', undefined, 'deployments');
  const release = element('button', 'Отправить в Vercel Preview', 'primary');

  function fieldLabel(title, input) {
    const wrapper = element('label', title);
    wrapper.append(input);
    return wrapper;
  }

  const stateNames = {
    QUEUED: 'В очереди', INITIALIZING: 'Подготовка', BUILDING: 'Сборка',
    READY: 'Готов', ERROR: 'Ошибка сборки', CANCELED: 'Отменён',
    DELETED: 'Удалён', UNKNOWN: 'Статус пока неизвестен'
  };

  async function history() {
    const rows = await api('publications/' + studio.id);
    latest.replaceChildren(element('h3', 'История деплоев'));
    if (!rows.length) latest.append(element('p', 'У проекта пока нет деплоев.'));
    for (const row of rows) {
      const line = element('div', undefined, 'deployment');
      const information = element('div');
      information.append(element('strong', `Версия ${row.revision} · ${stateNames[row.status] || row.status}`),
        element('small', `${new Date(row.created).toLocaleString('ru')} · ${row.id}`));
      line.append(information);
      if (row.status === 'READY' && row.url) {
        const link = element('a', 'Открыть Preview ↗');
        link.href = row.url;
        link.target = '_blank';
        link.rel = 'noopener';
        line.append(link);
      } else if (['QUEUED', 'INITIALIZING', 'BUILDING', 'UNKNOWN'].includes(row.status)) {
        const check = element('button', 'Проверить статус');
        check.onclick = async () => {
          check.disabled = true;
          try {
            await api('publish/status', { id: studio.id, deployment: row.id, token: token.value.trim() });
            await history();
          } catch (error) {
            statusLine.textContent = error.message;
          } finally {
            check.disabled = false;
          }
        };
        line.append(check);
      }
      latest.append(line);
    }
  }

  release.onclick = async () => {
    release.disabled = true;
    statusLine.textContent = 'Отправляем сохранённую страницу…';
    try {
      const row = await api('publish', {
        id: studio.id, revision: studio.revision,
        target: target.value.trim(), team: team.value.trim(), token: token.value.trim()
      });
      statusLine.textContent = `Деплой принят. ${stateNames[row.status] || row.status}.`;
      await history();
    } catch (error) {
      statusLine.textContent = error.message;
    } finally {
      release.disabled = false;
    }
  };
  dialog('Vercel Preview', [
    element('p', `${studio.name} · версия ${studio.revision}`),
    element('small', 'Страница будет отправлена в выбранный проект Vercel как Preview. Доступ к ссылке определяется настройками Vercel. Токен действует только в этом окне.'),
    fieldLabel('Project ID существующего проекта', target),
    fieldLabel('Team ID (если проект в команде)', team),
    fieldLabel('Vercel Access Token', token), release, statusLine, latest
  ]);
  $('dialog').addEventListener('close', () => { token.value = ''; }, { once: true });
  await history();
});
