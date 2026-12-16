'use strict';

function restoreResource(report, row) {
  const panel = element('details');
  const choose = element('input');
  choose.type = 'file';
  choose.setAttribute('aria-label', 'Исходный файл ' + row.target);
  const confirm = element('input');
  confirm.type = 'checkbox';
  const label = element('label', undefined, 'link-selection');
  label.append(confirm, element('span', 'Подтверждаю восстановление для всех проектов с этим файлом'));
  const restore = element('button', 'Восстановить оригинал');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  function sync() {
    restore.disabled = !choose.files.length || !confirm.checked;
  }
  choose.onchange = () => { confirm.checked = false; feedback.textContent = ''; sync(); };
  confirm.onchange = sync;
  restore.onclick = async () => {
    if (restore.disabled || !confirm.checked || !choose.files.length) return;
    restore.disabled = confirm.disabled = choose.disabled = true;
    feedback.textContent = 'Сверяем SHA-256 и формат файла…';
    try {
      const params = new URLSearchParams({id: report.id, revision: report.revision, name: row.target, confirmed: '1'});
      const result = await api('link-checks/restore?' + params, choose.files[0], true);
      const details = result.preserved ? ' Предыдущие данные сохранены в профиле ' + result.preserved + '.' : '';
      feedback.textContent = (result.restored ? 'Файл восстановлен.' : 'Файл уже соответствует оригиналу.') +
        details + ' Повторите проверку для нового отчёта.';
    } catch (error) {
      feedback.textContent = error.message;
      confirm.disabled = choose.disabled = false;
      confirm.checked = false;
      sync();
    }
  };
  sync();
  panel.append(element('summary', 'Восстановить из файла'),
    element('small', 'Выберите исходный файл без изменений. Studio сверит его с сохранённой контрольной суммой.'),
    choose, label, restore, feedback);
  return panel;
}

function renderLinkCheck(report, open = false) {
  const wrapper = element('details');
  wrapper.open = open;
  const counts = report.counts;
  const checked = new Date(report.checked_at).toLocaleString('ru');
  wrapper.append(element('summary',
    `${report.name} · версия ${report.revision} · ${checked} · недоступны ${counts.broken ?? 0}`));
  const statuses = {ok: 'Доступны', broken: 'Недоступны', redirected: 'Перенаправляются',
    unknown: 'Не подтверждены', skipped: 'Без сетевой проверки'};
  const kinds = {internal: 'Внутренние ссылки', external: 'Внешние ссылки', media: 'Медиафайлы'};
  const totals = Object.entries(kinds).map(([key, title]) => `${title} ${report.kinds[key] ?? 0}`);
  wrapper.append(element('p', [`Страниц ${report.pages}`, ...totals].join(' · ')));
  wrapper.append(element('p', Object.entries(statuses).map(([key, title]) => `${title} ${counts[key] ?? 0}`).join(' · ')));
  if (report.findings.length) {
    const list = element('ul');
    for (const row of report.findings) {
      const path = [row.page, row.target, statuses[row.status]];
      if (row.chain?.length) path.push(row.chain.join(' → '));
      if (row.message) path.push(row.message);
      const item = element('li', path.join(' · '));
      if (row.kind === 'media' && row.repairable) item.append(restoreResource(report, row));
      list.append(item);
    }
    wrapper.append(list);
  }
  if (report.finding_count > report.findings.length) {
    wrapper.append(element('p', `Показано ${report.findings.length} из ${report.finding_count} замечаний.`));
  }
  return wrapper;
}

function linkCheckControls(projects, panel, feedback, caption) {
  const network = element('input');
  network.type = 'checkbox';
  const label = element('label', undefined, 'link-selection');
  label.append(network, element('span', 'Проверить внешние URL по сети'));
  const run = element('button', caption);
  const next = element('button', 'Следующие внешние ссылки');
  let pending = false;
  let continuation = null;

  function sync() {
    const selection = projects();
    if (continuation && (!network.checked || continuation.key !== JSON.stringify(selection))) continuation = null;
    network.disabled = pending;
    run.disabled = pending || !selection.length;
    next.disabled = pending || !continuation;
    next.style.display = continuation ? '' : 'none';
  }

  async function check(offset) {
    if (pending) return;
    const selection = projects();
    if (!selection.length) return;
    const external = network.checked;
    pending = true;
    sync();
    feedback.textContent = external ? 'Запрашиваем HTTP-статусы выбранных адресов…' : 'Проверяем локальные ссылки и файлы…';
    try {
      const data = await api('link-checks/run', {projects: selection, external, offset});
      panel.replaceChildren(...data.projects.map((report) => renderLinkCheck(report, true)));
      feedback.textContent = `Проверка сохранена · сайтов ${data.projects.length}`;
      if (external) {
        const range = data.external_checked ? `${offset + 1}–${offset + data.external_checked}` : '0';
        feedback.textContent += ` · внешние адреса ${range} из ${data.external_count}`;
      }
      continuation = data.next_offset === null ? null
        : {key: JSON.stringify(selection), offset: data.next_offset};
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      pending = false;
      sync();
    }
  }

  network.onchange = sync;
  run.onclick = () => check(0);
  next.onclick = () => { if (continuation) check(continuation.offset); };
  sync();
  return {elements: [label, run, next], sync};
}
