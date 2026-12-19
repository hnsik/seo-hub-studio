'use strict';

const rollbackStates = {checking: 'Проверка перед отправкой', submitting: 'Отправка начата',
  accepted: 'Запрос отправлен', pending: 'Откат выполняется', unknown: 'Результат отправки неизвестен',
  succeeded: 'Откат подтверждён', failed: 'Откат завершился ошибкой', skipped: 'Vercel пропустил откат',
  blocked: 'Откат остановлен до отправки', rejected: 'Vercel отклонил запрос'};

function renderRollback(record, token, open = true) {
  const panel = element('details');
  panel.open = open;
  panel.append(element('summary', `${record.domain} · версия ${record.revision} · ${rollbackStates[record.stage]}`),
    element('p', `${new Date(record.created).toLocaleString('ru')} · ${record.target} · ${record.previous} → ${record.deployment}`));
  if (record.active) panel.append(element('p', 'Активный деплой по данным Vercel · ' + record.active));
  if (record.message) panel.append(element('p', record.message));
  if (['submitting', 'accepted', 'pending', 'unknown'].includes(record.stage)) {
    const status = element('button', 'Проверить статус отката');
    const feedback = element('p');
    feedback.setAttribute('aria-live', 'polite');
    status.onclick = async () => {
      status.disabled = true;
      try {
        const updated = await api('publish/rollback/status', {operation: record.id, token: token.value.trim()});
        panel.replaceWith(renderRollback(updated, token));
      } catch (error) { feedback.textContent = error.message; }
      finally { status.disabled = false; }
    };
    panel.append(status, feedback);
  }
  return panel;
}

function rollbackPanel(deployment, token) {
  const panel = element('details');
  const prepare = element('button', 'Подготовить откат');
  const feedback = element('p');
  feedback.setAttribute('aria-live', 'polite');
  const output = element('div');
  panel.append(element('summary', 'Откат Production'), prepare, feedback, output);
  prepare.onclick = async () => {
    prepare.disabled = true;
    feedback.textContent = 'Сверяем деплои и домен с Vercel…';
    output.replaceChildren();
    try {
      const plan = await api('publish/rollback/prepare', {id: deployment.studio_id, deployment: deployment.id,
        token: token.value.trim()});
      const domain = element('input');
      domain.autocomplete = 'off';
      domain.placeholder = plan.domain;
      const label = element('label', 'Введите домен Production для отката');
      label.append(domain);
      const confirmed = element('input');
      confirmed.type = 'checkbox';
      const approval = element('label', undefined, 'link-selection');
      approval.append(confirmed, element('span', 'Подтверждаю переключение Production'));
      const submit = element('button', 'Отправить подтверждённый откат', 'primary');
      let busy = false;
      const sync = () => { submit.disabled = busy || !confirmed.checked || domain.value.trim().toLowerCase() !== plan.domain; };
      confirmed.onchange = domain.oninput = sync;
      submit.onclick = async () => {
        if (submit.disabled) return;
        busy = prepare.disabled = true;
        sync();
        feedback.textContent = 'Отправляем подтверждённый откат…';
        try {
          const result = await api('publish/rollback/run', {operation: plan.id, token: token.value.trim(),
            confirmation: domain.value.trim(), confirmed: confirmed.checked});
          output.replaceChildren(renderRollback(result, token));
          feedback.textContent = rollbackStates[result.stage];
        } catch (error) { feedback.textContent = error.message; }
        finally { busy = prepare.disabled = false; sync(); }
      };
      sync();
      feedback.textContent = 'Сверьте назначения перед откатом.';
      output.append(element('p', `Проект Vercel ${plan.target} · домен ${plan.domain}`),
        element('p', `Сейчас ${plan.previous} · откат к ${plan.deployment} · версия ${plan.revision}`),
        element('p', 'Vercel переключит все Production-домены этого проекта и отключит их автоматическое назначение новым деплоям.'),
        label, approval, submit);
    } catch (error) { feedback.textContent = error.message; }
    finally { prepare.disabled = false; }
  };
  return panel;
}

function rollbackHistory(studio, token) {
  const panel = element('details');
  panel.append(element('summary', 'История откатов Production'));
  const refresh = element('button', 'Показать сохранённые откаты');
  const output = element('div');
  refresh.onclick = async () => {
    refresh.disabled = true;
    try {
      const rows = await api('publish/rollback/history', {id: studio.id});
      output.replaceChildren(...(rows.length ? rows.map((row) => renderRollback(row, token, false))
        : [element('p', 'История откатов пока пуста.')]));
    } catch (error) { output.replaceChildren(element('p', error.message)); }
    finally { refresh.disabled = false; }
  };
  panel.append(refresh, output);
  return panel;
}
