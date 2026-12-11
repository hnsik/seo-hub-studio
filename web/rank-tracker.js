'use strict';

$('rank-tracker').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  const upload = element('button', 'Импортировать наблюдения', 'primary');
  const example = element('a', 'Скачать образец CSV');
  const template = 'date,engine,geo,language,device,query,domain,target_url,position,result_url\r\n' +
    '2026-10-01,google,DE,de,mobile,Beispiel,example.org,https://example.org/,5,https://example.org/\r\n' +
    '2026-10-02,google,DE,de,mobile,Beispiel,example.org,https://example.org/,,\r\n';
  const sampleUrl = URL.createObjectURL(new Blob([template], {type: 'text/csv;charset=utf-8'}));
  example.href = sampleUrl;
  example.download = 'rank-tracker-example.csv';
  const picker = element('select');
  picker.setAttribute('aria-label', 'Серия наблюдений');
  const message = element('p');
  message.setAttribute('role', 'status');
  const summary = element('p');
  const seriesPager = element('div', undefined, 'segments');
  const historyPager = element('div', undefined, 'segments');
  const table = element('div', undefined, 'rank-results');
  let seriesOffset = 0;
  let historyOffset = 0;
  let generation = 0;
  const devices = {desktop: 'десктоп', mobile: 'смартфон', tablet: 'планшет'};
  const events = {appeared: 'Появилась', disappeared: 'Исчезла', changed: 'Сменилась'};

  function label(title, control) {
    const row = element('label', title);
    row.append(control);
    return row;
  }
  function pager(holder, offset, size, total, refresh) {
    holder.replaceChildren();
    if (total <= size && offset === 0) return;
    for (const [text, delta, disabled] of [['Назад', -size, offset === 0], ['Далее', size, offset + size >= total]]) {
      const button = element('button', text);
      button.disabled = disabled;
      button.onclick = () => refresh(offset + delta).catch(showError);
      holder.append(button);
    }
  }
  function showError(error) { message.textContent = error.message; }

  async function history(offset = 0) {
    historyOffset = offset;
    const request = ++generation;
    if (!picker.value) {
      summary.textContent = 'Импортируйте CSV, чтобы открыть историю.';
      table.replaceChildren();
      historyPager.replaceChildren();
      return;
    }
    const data = await api('rank-tracker/history', {id: project.id, series: Number(picker.value), offset: historyOffset});
    if (generation !== request) return;
    const position = (entry) => !entry ? '—' : entry.position ?? 'не найдена';
    const delta = data.change === null ? '—' : data.change > 0 ? '+' + data.change : data.change;
    summary.textContent = `Текущая: ${position(data.latest[0])} · предыдущая: ${position(data.latest[1])} · изменение: ${delta} · лучшая: ${data.best ?? '—'}`;
    const grid = element('table');
    const head = grid.createTHead().insertRow();
    for (const name of ['Дата', 'Позиция', 'Результат', 'Изменение страницы']) {
      const heading = element('th', name);
      heading.scope = 'col';
      head.append(heading);
    }
    const body = grid.createTBody();
    for (const row of data.rows) {
      const line = body.insertRow();
      for (const value of [row.day, position(row), row.result_url || '—',
        row.event ? events[row.event] + (row.previous_url ? ' · ' + row.previous_url : '') : '—']) {
        line.insertCell().textContent = value;
      }
    }
    table.replaceChildren(grid);
    pager(historyPager, historyOffset, 60, data.total, history);
  }

  async function series(offset = 0) {
    seriesOffset = offset;
    const selected = picker.value;
    const request = ++generation;
    const data = await api('rank-tracker/series', {id: project.id, offset: seriesOffset});
    if (generation !== request) return;
    picker.replaceChildren(...data.series.map((row) => new Option(
      [row.query, row.engine, row.geo, row.language, devices[row.device], row.domain, row.target_url]
        .filter(Boolean).join(' · '), row.id)));
    if ([...picker.options].some((option) => option.value === selected)) picker.value = selected;
    picker.disabled = !data.series.length;
    pager(seriesPager, seriesOffset, 30, data.total, series);
    await history();
  }
  picker.onchange = () => history().catch(showError);
  upload.onclick = async () => {
    if (!file.files.length) { message.textContent = 'Выберите файл CSV.'; return; }
    upload.disabled = true;
    try {
      const result = await api('rank-tracker/import?id=' + encodeURIComponent(project.id), file.files[0], true);
      file.value = '';
      await series();
      message.textContent = 'Обработано наблюдений: ' + result.imported;
    } catch (error) { showError(error); }
    finally { upload.disabled = false; }
  };

  dialog('Позиции в поиске', [element('small',
    'Ручные снимки выдачи. Пустые position и result_url означают, что домен не найден. Повторный импорт уточняет наблюдение за ту же дату.'),
    example, label('CSV со снимками выдачи', file), upload, message, label('Серия наблюдений', picker),
    seriesPager, summary, table, historyPager]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    generation++;
    URL.revokeObjectURL(sampleUrl);
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
  await series();
});
