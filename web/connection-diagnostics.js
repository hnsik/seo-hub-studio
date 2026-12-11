'use strict';

const connectionCheckStates = {
  connected: 'Сеанс MCP подтверждён', reachable: 'HTTPS доступен',
  restricted: 'HTTPS доступен, требуется доступ к API', rate_limit: 'API ограничил запросы',
  http_error: 'HTTPS доступен, получена ошибка HTTP', timeout: 'Время ожидания истекло',
  dns_error: 'Имя API не разрешилось', tls_error: 'Ошибка TLS', redirect: 'API перенаправляет на другой адрес',
  unavailable: 'Соединение недоступно', unexpected: 'Ответ не соответствует ожидаемому',
  missing: 'Компонент MCP отсутствует'
};

function describeConnection(row) {
  return [connectionCheckStates[row.state], row.http ? 'HTTP ' + row.http : '',
    row.protocol ? 'stdio · ' + row.protocol + ' · выбранный проект, чтение' : '',
    Number.isFinite(row.milliseconds) ? row.milliseconds + ' мс' : ''].filter(Boolean).join(' · ');
}

$('connection-diagnostics').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const labels = await api('connection-diagnostics/options');
  const form = element('fieldset', undefined, 'finder-zones');
  form.append(element('legend', 'Подключения для проверки'));
  const choices = Object.entries(labels).map(([key, label]) => {
    const checkbox = element('input');
    checkbox.type = 'checkbox';
    checkbox.checked = key === 'mcp';
    const field = element('label');
    field.append(checkbox, element('span', label));
    form.append(field);
    return [key, checkbox];
  });
  const trigger = element('button', 'Проверить подключения', 'primary');
  const status = element('p');
  status.setAttribute('role', 'status');
  const history = element('div', undefined, 'deployments');

  async function refresh() {
    const reports = await api('connection-diagnostics/history/' + project.id);
    history.replaceChildren(...reports.map((report, index) => {
      const row = element('details');
      row.open = index === 0;
      row.append(element('summary', new Date(report.observed).toLocaleString('ru')));
      const values = element('ul');
      for (const result of report.checks) values.append(element('li', labels[result.target] + ' · ' + describeConnection(result)));
      row.append(values);
      return row;
    }));
    if (!reports.length) history.append(element('p', 'Проверок подключений пока нет.'));
  }

  trigger.onclick = async () => {
    trigger.disabled = true;
    try {
      const targets = choices.filter(([, control]) => control.checked).map(([key]) => key);
      status.textContent = 'Проверяем выбранные подключения…';
      await api('connection-diagnostics/run', {id: project.id, targets});
      await refresh();
      status.textContent = 'Результаты подключения сохранены.';
    } catch (error) { status.textContent = error.message; }
    finally { trigger.disabled = false; }
  };
  dialog('Диагностика подключений', [
    element('p', 'MCP проверяется через локальный сеанс чтения выбранного проекта. Проверки API показывают доступность HTTPS без токенов.'),
    form, trigger, status, history
  ]);
  const root = $('dialog');
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => root.classList.remove('geo-dialog'), {once: true});
  await refresh();
});
