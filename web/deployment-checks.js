'use strict';

function automaticDeploymentCheckOption() {
  const input = element('input');
  input.type = 'checkbox';
  const label = element('label', undefined, 'link-selection');
  label.append(input, element('span', 'Проверить доступность автоматически после публикации'));
  return {input, label};
}

function deploymentCheckPanel(provider, deployment) {
  const panel = element('details');
  panel.append(element('summary', 'Доступность страниц'));
  const controls = element('div', undefined, 'segments');
  const check = element('button', 'Проверить доступность страниц');
  const history = element('button', 'История проверок деплоя');
  const feedback = element('p');
  feedback.setAttribute('aria-live', 'polite');
  const output = element('div');
  const payload = {provider, id: deployment.studio_id, deployment: deployment.id};
  const states = {verified: 'Ревизия подтверждена', reachable: 'Доступна',
    protected: 'Требуется доступ', missing: 'Страница отсутствует', redirect: 'Перенаправление на другой сайт',
    unexpected: 'Неожиданная страница', unknown: 'Доступность не подтверждена'};
  const automaticStates = {waiting: 'Автоматическая проверка ждёт готовности деплоя.',
    queued: 'Автоматическая проверка в очереди.', checking: 'Выполняется автоматическая проверка.',
    complete: 'Автоматическая проверка завершена.', unavailable: 'Автоматическая проверка недоступна.'};

  function render(report, open) {
    const group = element('details');
    group.open = open;
    const method = report.source === 'automatic' ? ' · Автоматическая проверка' : '';
    group.append(element('summary', `Версия ${report.revision} · ${new Date(report.created).toLocaleString('ru')}${method}`));
    if (!report.found_revision) group.append(element('p', 'Список страниц этой ревизии недоступен. Проверена главная страница.'));
    if (!report.markers) group.append(element('p', 'В этой публикации доступна проверка HTTP и пути страницы.'));
    if (report.page_count > report.checked_count) {
      group.append(element('p', `Проверено ${report.checked_count} из ${report.page_count} страниц.`));
    }
    for (const scope of report.scopes) {
      const label = scope.kind === 'domain' ? 'Домен Production' : 'Адрес деплоя';
      group.append(element('h4', `${label} · ${scope.origin}`));
      const rows = element('ul');
      for (const row of scope.rows) {
        const columns = [row.path, states[row.state]];
        if (row.chain.length) columns.push('HTTP ' + row.chain.join(' → '));
        if (row.final_path && row.final_path !== row.path) columns.push(row.final_path);
        if (row.message) columns.push(row.message);
        rows.append(element('li', columns.join(' · ')));
      }
      group.append(rows);
    }
    return group;
  }

  async function load(run) {
    check.disabled = history.disabled = true;
    feedback.textContent = run ? 'Проверяем сохранённые адреса деплоя…' : 'Загружаем историю…';
    try {
      const data = await api('deployment-checks/' + (run ? 'run' : 'history'), {...payload, include_automatic: !run});
      const reports = run ? [data] : data.reports;
      output.replaceChildren(...reports.map((report, index) => render(report, index === 0)));
      feedback.textContent = run ? 'Проверка сохранена.' : automaticStates[data.automatic] || (reports.length
        ? `Отчётов в истории ${reports.length}` : 'Проверок в истории пока нет.');
    } catch (error) { feedback.textContent = error.message; }
    finally { check.disabled = history.disabled = false; }
  }

  check.onclick = () => load(true);
  history.onclick = () => load(false);
  controls.append(check, history);
  panel.append(controls, feedback, output);
  return panel;
}
