'use strict';

function openBatchPublish(projects) {
  const root = $('dialog');
  const field = (title, input) => {
    const label = element('label', title);
    label.append(input);
    return label;
  };
  const mode = element('select');
  mode.add(new Option('Preview', 'preview'));
  mode.add(new Option('Production', 'production'));
  const team = element('input');
  team.placeholder = 'team_…';
  const automatic = automaticDeploymentCheckOption();
  const options = element('div', undefined, 'geo-fields');
  options.append(field('Среда пакетной публикации', mode), field('Team ID пакета (необязательно)', team));
  const rows = projects.map((project) => {
    const target = element('input');
    target.placeholder = 'prj_…';
    const domain = element('input');
    domain.placeholder = project.domain || 'example.com';
    const form = element('fieldset');
    const domainLabel = field(`Подтвердите домен ${project.name}`, domain);
    form.append(element('legend', `${project.name} · версия ${project.revision}`),
      field(`Project ID Vercel для ${project.name}`, target), domainLabel);
    return {project, target, domain, domainLabel, form};
  });
  const notice = element('p');
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const approval = element('input');
  approval.type = 'checkbox';
  const approvalLabel = element('label', undefined, 'link-selection');
  approvalLabel.append(approval, element('span', 'Подтверждаю публикацию указанных ревизий'));
  const commands = element('div', undefined, 'segments');
  const prepare = element('button', 'Составить план публикации');
  const run = element('button', 'Подтвердить и отправить пакет', 'primary');
  const progress = element('button', 'Проверить сохранённый статус');
  const history = element('button', 'История пакетной публикации');
  const report = element('div', undefined, 'deployments');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  let batch = null;
  let busy = false;

  const statusNames = {planned: 'План готов', checking: 'Проверяются проекты Vercel',
    running: 'Отправка в Vercel', finished: 'Отправка пакета завершена', blocked: 'Пакет остановлен до отправки'};
  const stageOrder = {planned: 0, checking: 1, running: 2, finished: 3, blocked: 3};
  const rowNames = {waiting: 'Ожидает отправки', sending: 'Отправка начата',
    restricted: 'Остановлено из-за ограничения', submitted: 'Принят Vercel', rejected: 'Отклонён Vercel', unknown: 'Результат отправки неизвестен'};
  const finalStates = new Set(['READY', 'ERROR', 'CANCELED', 'DELETED']);

  function renderBatch(entry, expanded = true) {
    const panel = element('details');
    panel.open = expanded;
    const time = new Date(entry.created).toLocaleString('ru');
    const environment = entry.mode === 'production' ? 'Production' : 'Preview';
    panel.append(element('summary', `${environment} · ${time} · ${statusNames[entry.stage]}`));
    if (entry.team) panel.append(element('p', `Команда ${entry.team}`));
    if (entry.check_after_publish) panel.append(element('p', 'Включена автоматическая проверка доступности.'));
    if (entry.message) panel.append(element('p', entry.message));
    if (['checking', 'running'].includes(entry.stage)) {
      panel.append(element('p', 'При прерванной отправке проверьте Deployments в Vercel перед созданием нового пакета.'));
    }
    const list = element('ul');
    for (const row of entry.projects) {
      const location = [row.target, row.domain].filter(Boolean).join(' · ');
      const item = element('li', `${row.name} · версия ${row.revision} · ${location} · ${rowNames[row.result]}`);
      const deployment = row.deployment;
      const checks = row.checks;
      const details = element('details');
      details.append(element('summary', 'Проверки проекта ' + row.name),
        element('p', `Страниц ${checks.pages} · GEO ${row.geo || 'не указан'} · замечаний SEO ${checks.total}`),
        element('p', `Мобильные проверки ${checks.mobile.passed}/${checks.mobile.total}`));
      for (const issue of [...checks.findings, ...checks.content]) {
        details.append(element('p', `${issue.page} · ${issue.message}`));
      }
      item.append(details);
      if (row.error) item.append(element('p', row.error));
      if (deployment) {
        item.append(element('p', `${deployment.status} · ${deployment.id}`));
        if (deployment.status === 'READY' && (deployment.url || deployment.domain)) {
          item.append(deploymentCheckPanel('vercel', deployment));
        }
        if (deployment.status === 'READY' && deployment.url) {
          const link = element('a', 'Открыть деплой');
          link.href = row.domain ? 'https://' + row.domain : deployment.url;
          link.target = '_blank';
          link.rel = 'noopener';
          item.append(link);
        } else if (!finalStates.has(deployment.status)) {
          const refresh = element('button', 'Проверить статус ' + row.name);
          refresh.onclick = async () => {
            refresh.disabled = true;
            try {
              row.deployment = await api('publish/status', {id: row.id, deployment: deployment.id, token: token.value.trim()});
              panel.replaceWith(renderBatch(entry));
            } catch (error) { feedback.textContent = error.message; }
            finally { refresh.disabled = false; }
          };
          item.append(refresh);
        }
      }
      list.append(item);
    }
    panel.append(list);
    return panel;
  }

  function sync() {
    for (const input of [team, mode, ...rows.flatMap((row) => [row.target, row.domain])]) input.disabled = busy;
    approval.disabled = busy || batch?.stage !== 'planned';
    prepare.disabled = busy;
    run.disabled = busy || batch?.stage !== 'planned' || !approval.checked || !token.value.trim();
    progress.disabled = !batch;
  }

  function invalidate() {
    batch = null;
    approval.checked = false;
    report.replaceChildren();
    feedback.textContent = '';
    const production = mode.value === 'production';
    for (const row of rows) row.domainLabel.style.display = production ? '' : 'none';
    notice.textContent = production
      ? 'Production может обновить все основные домены указанных проектов Vercel.'
      : 'Preview закрывается для индексации. Доступ определяется настройками проекта Vercel.';
    sync();
  }
  for (const input of [mode, team, automatic.input, ...rows.flatMap((row) => [row.target, row.domain])]) input.oninput = invalidate;
  approval.onchange = token.oninput = sync;
  prepare.onclick = async () => {
    invalidate();
    busy = true;
    sync();
    try {
      batch = await api('batch-publish/prepare', {mode: mode.value, team: team.value.trim(),
        check_after_publish: automatic.input.checked,
        projects: rows.map(({project, target, domain}) => ({id: project.id, revision: project.revision,
          target: target.value.trim(), confirmation: domain.value.trim()}))});
      report.replaceChildren(renderBatch(batch));
      feedback.textContent = 'Проверьте проекты, ревизии и среду публикации.';
    } catch (error) { feedback.textContent = error.message; }
    finally { busy = false; sync(); }
  };
  run.onclick = async () => {
    if (run.disabled) return;
    busy = true;
    sync();
    feedback.textContent = 'Проверяем выбранные проекты и отправляем пакет…';
    try {
      batch = await api('batch-publish/run', {batch: batch.id, token: token.value.trim(), confirmed: approval.checked});
      report.replaceChildren(renderBatch(batch));
      feedback.textContent = statusNames[batch.stage];
    } catch (error) { feedback.textContent = error.message; }
    finally { busy = false; sync(); }
  };
  progress.onclick = async () => {
    try {
      const status = await api('batch-publish/status', {batch: batch.id});
      if (batch?.id !== status.id || stageOrder[status.stage] < stageOrder[batch.stage]) return;
      batch = status;
      report.replaceChildren(renderBatch(batch));
      feedback.textContent = statusNames[batch.stage];
      sync();
    } catch (error) { feedback.textContent = error.message; }
  };
  history.onclick = async () => {
    history.disabled = true;
    try {
      const batches = await api('batch-publish/history', {});
      report.replaceChildren(...batches.map((entry) => renderBatch(entry, false)));
      feedback.textContent = batches.length ? `Пакетов в истории ${batches.length}` : 'История пакетной публикации пуста.';
    } catch (error) { feedback.textContent = error.message; }
    finally { history.disabled = false; }
  };
  commands.append(...(projects.length ? [prepare, run, progress] : []), history);
  const setup = projects.length ? [options, notice, ...rows.map((row) => row.form), automatic.label, approvalLabel] : [];
  dialog('Пакетная публикация Vercel', [...setup, field('Vercel Access Token', token), commands, feedback, report]);
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => {
    token.value = '';
    root.classList.remove('geo-dialog');
  }, {once: true});
  invalidate();
  if (!projects.length) history.click();
}
