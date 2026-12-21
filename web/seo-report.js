'use strict';

async function openSeoReport() {
  await save();
  if (!state.project) return;
  const context = {id: state.project.id, revision: state.project.revision};
  const data = await api('seo-report', context);
  const levels = {error: 'Критические ошибки', warning: 'Предупреждения', advice: 'Рекомендации', pass: 'Успешные проверки'};
  const level = element('select');
  level.setAttribute('aria-label', 'Важность');
  level.add(new Option('Все результаты', ''));
  const totals = element('div', undefined, 'traffic-totals');
  for (const [key, title] of Object.entries(levels)) {
    level.add(new Option(title, key));
    const card = element('div');
    card.append(element('small', title), element('strong', String(data.counts[key])));
    totals.append(card);
  }
  const page = element('select');
  page.setAttribute('aria-label', 'Страница отчёта');
  page.add(new Option('Все страницы', '*'));
  page.add(new Option('Итоги проекта', ''));
  for (const name of data.pages) page.add(new Option(name, name));
  const term = element('input');
  term.type = 'search';
  term.placeholder = 'Проверка или источник';
  term.setAttribute('aria-label', term.placeholder);
  const controls = element('div', undefined, 'segments');
  controls.append(level, page, term);
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');
  const more = element('button', 'Показать ещё');
  const download = element('button', 'Скачать выборку CSV');
  const footer = element('div', undefined, 'segments');
  const fixes = element('button', 'Подготовить безопасные исправления');
  fixes.onclick = action(async () => {
    if (state.project?.id !== context.id || state.project.revision !== context.revision) {
      statusLine.textContent = 'Версия изменилась. Сформируйте отчёт заново.';
      return;
    }
    $('dialog').close();
    await openBulkUpdates(true, new Set([context.id]));
  });
  footer.append(more, download, fixes);
  let matches = [];
  function append() {
    const start = list.childElementCount;
    for (const row of matches.slice(start, start + 50)) {
      const box = element('article', undefined, 'link-entry');
      const date = row.checked ? ' · ' + new Date(row.checked).toLocaleString('ru') : '';
      const style = {error: 'error-text', warning: 'warn', pass: 'pass'}[row.level];
      box.append(element('small', [row.page || 'Проект', row.source].join(' · ') + date),
        element('strong', levels[row.level] + ' · ' + row.title, style), element('div', row.message));
      if (row.action) box.append(element('small', row.action));
      list.append(box);
    }
    statusLine.textContent = 'Показано ' + list.childElementCount + ' из ' + matches.length;
    more.hidden = list.childElementCount >= matches.length;
    download.disabled = !matches.length;
  }
  function filter() {
    const query = term.value.trim().toLocaleLowerCase();
    matches = data.rows.filter(row => (!level.value || row.level === level.value) &&
      (page.value === '*' || row.page === page.value) &&
      [row.title, row.source, row.message, row.action].some(s => s.toLocaleLowerCase().includes(query)));
    list.replaceChildren();
    append();
  }
  function cell(value) {
    const text = String(value);
    return '"' + (/^\s*[=+@-]/u.test(text) ? "'" : '') + text.replaceAll('"', '""') + '"';
  }
  download.onclick = () => {
    const rows = [['Версия', 'Сформирован', 'Страница', 'Важность', 'Проверка', 'Источник', 'Дата наблюдения',
      'Результат', 'Действие'], ...matches.map(row => [data.revision, data.generated, row.page, levels[row.level],
      row.title, row.source, row.checked, row.message, row.action])];
    const blob = new Blob(['\ufeff', rows.map(r => r.map(cell).join(',')).join('\r\n')], {type: 'text/csv;charset=utf-8'});
    const link = element('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'seo-report-v' + data.revision + '.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  };
  more.onclick = append;
  level.onchange = page.onchange = term.oninput = filter;
  const panel = element('section', undefined, 'traffic-panel');
  panel.append(element('strong', 'Версия ' + data.revision + ' · ' + new Date(data.generated).toLocaleString('ru')),
    element('small', 'Сводка по всему сайту. Адреса повторно не запрашиваются. Даты относятся к сохранённым наблюдениям. Полевые значения CrUX привязаны к адресу и периоду, лабораторные замеры — к версии. CSV включает все строки выбранного фильтра.'),
    totals, controls, statusLine, list, footer);
  filter();
  dialog('Сводный отчёт SEO', [panel]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), {once: true});
}
