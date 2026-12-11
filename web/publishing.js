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
  const mode = element('select');
  mode.add(new Option('Preview (проверка сайта)', 'preview'));
  mode.add(new Option('Production (основные домены)', 'production'));
  const confirmation = element('input');
  confirmation.placeholder = 'example.com';
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const latest = element('div', undefined, 'deployments');
  const release = element('button', 'Отправить в Vercel Preview', 'primary');
  const automatic = automaticDeploymentCheckOption();
  const settings = () => ({target: target.value.trim(), team: team.value.trim(), mode: mode.value,
    confirmation: confirmation.value, check_after_publish: automatic.input.checked});
  const schedules = scheduledPublicationPanel(studio, 'vercel', settings, () => token.value.trim(),
    [target, team, mode, confirmation, automatic.input]);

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
    latest.replaceChildren(element('h3', 'История деплоев'), rollbackHistory(studio, token));
    if (!rows.length) latest.append(element('p', 'У проекта пока нет деплоев.'));
    for (const row of rows) {
      const line = element('div', undefined, 'deployment');
      const information = element('div');
      information.append(element('strong', `${row.mode === 'production' ? 'Production' : 'Preview'} · Версия ${row.revision} · ${stateNames[row.status] || row.status}`),
        element('small', `${new Date(row.created).toLocaleString('ru')} · ${row.id}`));
      if (row.status === 'READY' && (row.url || row.domain)) information.append(deploymentCheckPanel('vercel', row));
      if (row.mode === 'production' && row.status === 'READY' && row.domain) information.append(rollbackPanel(row, token));
      line.append(information);
      if (row.status === 'READY' && row.url) {
        const link = element('a', 'Открыть деплой ↗');
        link.href = row.mode === 'production' && row.domain ? 'https://' + row.domain : row.url;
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
    const check = automatic.input.checked;
    statusLine.textContent = 'Отправляем сохранённую страницу…';
    try {
      const row = await api('publish', {
        id: studio.id, revision: studio.revision, ...settings(), token: token.value.trim()
      });
      const readyPending = ['QUEUED', 'INITIALIZING', 'BUILDING', 'UNKNOWN'].includes(row.status);
      const verification = check && readyPending ? ' Проверка доступности ждёт готовности деплоя.' : '';
      statusLine.textContent = `Деплой принят. ${stateNames[row.status] || row.status}.${verification}`;
      await history();
    } catch (error) {
      statusLine.textContent = error.message;
    } finally {
      release.disabled = false;
    }
  };
  const confirmationLabel = fieldLabel('Подтвердить домен Production', confirmation);
  const notice = element('small');
  mode.onchange = () => {
    const production = mode.value === 'production';
    confirmationLabel.style.display = production ? '' : 'none';
    release.textContent = production ? 'Опубликовать в Production' : 'Отправить в Vercel Preview';
    notice.textContent = production
      ? 'Публикация может заменить сайт на доменах Production выбранного проекта Vercel. Проверьте домен перед отправкой.'
      : 'Доступ к Preview зависит от настроек Vercel. Токен действует только в этом окне.';
  };
  mode.onchange();
  dialog('Публикация Vercel', [
    element('p', `${studio.name} · версия ${studio.revision}`),
    fieldLabel('Среда', mode), notice, confirmationLabel,
    fieldLabel('Project ID существующего проекта', target),
    fieldLabel('Team ID (если проект в команде)', team),
    fieldLabel('Vercel Access Token', token), automatic.label, release, statusLine, schedules, latest
  ]);
  $('dialog').addEventListener('close', () => { token.value = ''; }, { once: true });
  await history();
});
