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
  const domain = element('input');
  try { domain.value = new URL(project.base).hostname; }
  catch (error) { domain.value = ''; }
  const prepare = element('button', 'Подготовить Production');
  const planPanel = element('div', undefined, 'dashboard-section');
  planPanel.hidden = true;
  const production = element('div', undefined, 'deployments');
  const automatic = automaticDeploymentCheckOption();
  const settings = () => ({account: account.value.trim(), project: target.value.trim(), check_after_publish: automatic.input.checked});
  const schedules = scheduledPublicationPanel(project, 'cloudflare', settings, () => token.value.trim(),
    [account, target, automatic.input]);
  const states = { SUCCESS: 'Готов', FAILURE: 'Ошибка', CANCELED: 'Отменён',
    SKIPPED: 'Пропущен', ACTIVE: 'Выполняется', IDLE: 'Ожидает', UNKNOWN: 'Статус неизвестен' };
  const stages = {planned: 'Ожидает подтверждения', checking: 'Проверка сборки', sending: 'Отправляется',
    accepted: 'Принято площадкой', unknown: 'Требуется сверка', active: 'Активная версия подтверждена',
    superseded: 'Активна другая версия', expired: 'Срок плана истёк', failed: 'Ошибка'};

  function fieldLabel(title, control) {
    const label = element('label', title);
    label.append(control);
    return label;
  }

  function request(operation, data) {
    return api('cloudflare/production/' + operation, {id: project.id, token: token.value.trim(), ...data});
  }

  function clearPlan() {
    planPanel.hidden = true;
    planPanel.replaceChildren();
  }

  for (const input of [domain, account, target]) input.addEventListener('input', clearPlan);

  function showPlan(plan) {
    const confirmation = element('input');
    const action = element('button', 'Подтвердить изменение Production', 'primary');
    action.disabled = true;
    confirmation.oninput = () => { action.disabled = confirmation.value.trim() !== plan.domain; };
    planPanel.replaceChildren(element('h3', plan.kind === 'rollback' ? 'План отката Cloudflare' : 'План публикации Cloudflare'),
      element('p', plan.project + ' · ' + plan.branch + ' · https://' + plan.domain),
      element('p', 'Ревизия · ' + (plan.revision ?? 'внешний деплой') + (plan.file_count ? ' · Файлов · ' + plan.file_count : '')),
      element('p', 'Предыдущий активный деплой · ' + (plan.previous || 'первое размещение')),
      fieldLabel('Подтвердите домен Cloudflare Production', confirmation), action);
    if (plan.deployment) planPanel.insertBefore(element('p', 'Целевой деплой · ' + plan.deployment), confirmation.parentNode);
    planPanel.hidden = false;
    action.onclick = async () => {
      action.disabled = confirmation.disabled = true;
      statusLine.textContent = 'Подтверждаем операцию Production…';
      try {
        const result = await request('apply', {operation: plan.id, confirm: confirmation.value.trim()});
        statusLine.textContent = result.message || stages[result.stage];
        clearPlan();
        await history();
      } catch (error) { statusLine.textContent = error.message; }
      finally { confirmation.disabled = false; confirmation.oninput(); }
    };
  }

  async function makePlan(data, button) {
    button.disabled = true;
    statusLine.textContent = 'Сверяем проект и активный деплой Cloudflare…';
    try {
      const plan = await request('prepare', data);
      showPlan(plan);
      statusLine.textContent = 'Сверьте адрес, ветку и ревизию Production.';
      await history();
    } catch (error) { statusLine.textContent = error.message; }
    finally { button.disabled = false; }
  }
  prepare.onclick = () => makePlan({revision: project.revision, ...settings(), domain: domain.value.trim().toLowerCase()}, prepare);

  async function history() {
    const [entries, operations] = await Promise.all([api('cloudflare/history/' + project.id),
      api('cloudflare/production/history/' + project.id)]);
    production.replaceChildren();
    if (operations.length) production.append(element('h3', 'Операции Cloudflare Production'));
    for (const plan of operations) {
      const row = element('div', undefined, 'deployment');
      const caption = plan.kind === 'rollback' ? 'Откат' : 'Публикация';
      row.append(element('strong', caption + ' · ' + plan.domain + ' · ' + stages[plan.stage]));
      if (plan.message) row.append(element('small', plan.message));
      if (plan.stage === 'planned') {
        const open = element('button', 'Показать план Production');
        open.onclick = () => showPlan(plan);
        row.append(open);
      } else if (['sending', 'unknown', 'accepted'].includes(plan.stage)) {
        const reconcile = element('button', 'Сверить Production');
        reconcile.onclick = async () => {
          reconcile.disabled = true;
          try {
            const result = await request('reconcile', {operation: plan.id});
            statusLine.textContent = result.message || stages[result.stage];
            await history();
          } catch (error) { statusLine.textContent = error.message; }
          finally { reconcile.disabled = false; }
        };
        row.append(reconcile);
      } else if (plan.stage === 'active' && plan.kind === 'publish' && plan.previous) {
        const restore = element('button', 'Вернуть предыдущую версию Cloudflare');
        restore.onclick = () => makePlan({restore_from: plan.id}, restore);
        row.append(restore);
      }
      production.append(row);
    }
    list.replaceChildren(element('h3', 'История Cloudflare Pages'));
    if (!entries.length) list.append(element('p', 'Деплоев пока нет.'));
    for (const entry of entries) {
      const isProduction = entry.mode === 'production';
      const card = element('div', undefined, 'deployment');
      const info = element('div');
      info.append(element('strong', `${entry.project} · версия ${entry.revision} · ${states[entry.status] || entry.status}`),
        element('small', (isProduction ? 'Production · ' : 'Preview · ') + entry.branch));
      const address = isProduction ? 'https://' + entry.domain : entry.url;
      if (entry.status === 'SUCCESS' && address) info.append(deploymentCheckPanel('cloudflare', entry));
      card.append(info);
      if (entry.status === 'SUCCESS' && address) {
        const link = element('a', isProduction ? 'Открыть Production ↗' : 'Открыть Preview ↗');
        link.href = address;
        link.target = '_blank';
        link.rel = 'noopener';
        card.append(link);
        if (isProduction) {
          const rollback = element('button', 'Подготовить откат Cloudflare');
          rollback.onclick = () => makePlan({deployment: entry.id}, rollback);
          card.append(rollback);
        }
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
      const log = element('section');
      const loadLog = element('button', 'Загрузить журнал сборки');
      loadLog.onclick = async () => {
        loadLog.disabled = true;
        try {
          const result = await api('cloudflare/logs', {id: project.id, deployment: entry.id, token: token.value.trim()});
          const content = result.lines.map((line) => [line.timestamp, line.text].filter(Boolean).join(' ')).join('\n');
          log.replaceChildren(element(content ? 'pre' : 'p', content || 'В журнале Cloudflare пока нет записей.'));
        } catch (error) { statusLine.textContent = error.message; }
        finally { loadLog.disabled = false; }
      };
      info.append(loadLog, log);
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
    element('small', 'Выберите существующий проект Direct Upload. Preview создаётся в отдельной ветке с запретом индексации.'),
    fieldLabel('Account ID', account), fieldLabel('Имя проекта Pages', target),
    fieldLabel('API Token с правом Pages Write', token), automatic.label, publish, statusLine, schedules,
    fieldLabel('Домен Cloudflare Production', domain), prepare, planPanel, production, list
  ]);
  $('dialog').addEventListener('close', () => { token.value = ''; }, { once: true });
  await history();
});
