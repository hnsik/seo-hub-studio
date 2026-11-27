'use strict';

$('cloudflare').onclick = action(async () => {
  await save();
  const project = state.project;
  if (!project) return;
  const account = element('input');
  account.maxLength = 32;
  const target = element('input');
  target.maxLength = 58;
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');
  const publish = element('button', 'Создать Preview', 'primary');
  const automatic = automaticDeploymentCheckOption();
  const settings = () => ({account: account.value.trim(), project: target.value.trim(), check_after_publish: automatic.input.checked});
  const schedules = scheduledPublicationPanel(project, 'cloudflare', settings, () => token.value.trim(),
    [account, target, automatic.input]);
  const states = { SUCCESS: 'Готов', FAILURE: 'Ошибка', CANCELED: 'Отменён',
    SKIPPED: 'Пропущен', ACTIVE: 'Выполняется', IDLE: 'Ожидает', UNKNOWN: 'Статус неизвестен' };

  function fieldLabel(title, control) {
    const label = element('label', title);
    label.append(control);
    return label;
  }

  async function history() {
    const entries = await api('cloudflare/history/' + project.id);
    list.replaceChildren(element('h3', 'История Cloudflare Pages'));
    if (!entries.length) list.append(element('p', 'Деплоев пока нет.'));
    for (const entry of entries) {
      const card = element('div', undefined, 'deployment');
      const info = element('div');
      info.append(element('strong', `${entry.project} · версия ${entry.revision} · ${states[entry.status] || entry.status}`),
        element('small', entry.branch));
      if (entry.status === 'SUCCESS' && entry.url) info.append(deploymentCheckPanel('cloudflare', entry));
      card.append(info);
      if (entry.status === 'SUCCESS' && entry.url) {
        const link = element('a', 'Открыть Preview ↗');
        link.href = entry.url;
        link.target = '_blank';
        link.rel = 'noopener';
        card.append(link);
      } else if (!['SUCCESS', 'FAILURE', 'CANCELED', 'SKIPPED'].includes(entry.status)) {
        const check = element('button', 'Проверить статус');
        check.onclick = async () => {
          check.disabled = true;
          try {
            await api('cloudflare/status', { id: project.id, deployment: entry.id, token: token.value.trim() });
            await history();
          } catch (error) { statusLine.textContent = error.message; }
          finally { check.disabled = false; }
        };
        card.append(check);
      }
      list.append(card);
    }
  }

  publish.onclick = async () => {
    publish.disabled = true;
    const check = automatic.input.checked;
    statusLine.textContent = 'Загружаем файлы в Cloudflare Pages…';
    try {
      const saved = await api('cloudflare/deploy', {id: project.id, revision: project.revision, ...settings(), token: token.value.trim()});
      const readyPending = !['SUCCESS', 'FAILURE', 'CANCELED', 'SKIPPED'].includes(saved.status);
      const verification = check && readyPending ? ' Проверка доступности ждёт готовности деплоя.' : '';
      statusLine.textContent = 'Деплой принят Cloudflare.' + verification;
      await history();
    } catch (error) { statusLine.textContent = error.message; }
    finally { publish.disabled = false; }
  };
  dialog('Cloudflare Pages', [
    element('small', 'Выберите существующий проект Direct Upload. Сайт будет отправлен в отдельную ветку Preview. Индексация отключена.'),
    fieldLabel('Account ID', account), fieldLabel('Имя проекта Pages', target),
    fieldLabel('API Token с правом Pages Write', token), automatic.label, publish, statusLine, schedules, list
  ]);
  $('dialog').addEventListener('close', () => { token.value = ''; }, { once: true });
  await history();
});
