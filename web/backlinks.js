'use strict';

$('backlinks').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const importFields = element('div', undefined, 'geo-fields');
  const reports = element('div', undefined, 'geo-fields');
  const reportPages = element('div', undefined, 'segments');
  const resultPages = element('div', undefined, 'segments');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const summary = element('p');
  const output = element('div', undefined, 'rank-results');
  const day = element('input');
  day.type = 'date';
  const today = new Date();
  day.value = new Date(today - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const provider = element('input');
  provider.maxLength = 180;
  const scope = element('input');
  scope.maxLength = 180;
  scope.placeholder = 'example.org или профиль отчёта';
  const complete = element('input');
  complete.type = 'checkbox';
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  const upload = element('button', 'Импортировать отчёт', 'primary');
  for (const input of [day, provider, scope, file]) input.required = true;
  const example = element('a', 'Скачать образец CSV');
  const exampleUrl = URL.createObjectURL(new Blob([
    'source_url,target_url,anchor,rel\r\nhttps://example.net/article,https://example.org/guide,Guide,nofollow\r\n'
  ], {type: 'text/csv;charset=utf-8'}));
  example.href = exampleUrl;
  example.download = 'backlinks-example.csv';
  const picker = element('select');
  const search = element('input');
  search.type = 'search';
  search.maxLength = 500;
  const statusFilter = element('select');
  const captions = {all: 'Все ссылки', current: 'В отчёте', new: 'Новая', lost: 'Потеряна',
    observed_new: 'Впервые в наблюдении', unconfirmed: 'Потеря не подтверждена'};
  for (const [value, caption] of Object.entries(captions)) statusFilter.add(new Option(caption, value));
  const apply = element('button', 'Найти ссылки');
  const download = element('button', 'Скачать историю CSV');
  let reportRequest = 0;
  let viewRequest = 0;

  function label(title, control) {
    control.setAttribute('aria-label', title);
    const row = element('label', title);
    row.append(control);
    return row;
  }
  function showError(error) { feedback.textContent = error.message; }

  function pager(holder, position, size, total, load) {
    holder.replaceChildren();
    if (total <= size) return;
    for (const [name, delta, disabled] of [['Назад', -size, !position], ['Далее', size, position + size >= total]]) {
      const button = element('button', name);
      button.disabled = disabled;
      button.onclick = () => load(position + delta).catch(showError);
      holder.append(button);
    }
  }

  async function view(offset = 0) {
    const request = ++viewRequest;
    if (!picker.value) {
      summary.textContent = 'Импортируйте CSV, чтобы открыть историю.';
      output.replaceChildren();
      resultPages.replaceChildren();
      return;
    }
    const report = await api('backlinks/view', {id: project.id, report: picker.value,
      state: statusFilter.value, query: search.value.trim(), offset});
    if (request !== viewRequest) return;
    const context = report.baseline ? `${report.baseline} → ${report.report.day}` : report.report.day;
    summary.textContent = `${context} · ${report.report.provider} · ${report.report.scope} · ${report.report.complete ? 'полный отчёт' : 'неполный отчёт'}`;
    output.replaceChildren();
    const statusLine = Object.entries(captions).slice(1).map(([state, caption]) =>
      `${caption}: ${report.counts[state]}`).join(' · ');
    output.append(element('p', statusLine));
    if (!report.rows.length) output.append(element('p', 'По выбранным условиям ссылок нет.'));
    else {
      const grid = element('table');
      const head = grid.createTHead().insertRow();
      for (const title of ['Статус', 'Источник ссылки', 'Целевой адрес', 'Текст ссылки', 'rel']) {
        const heading = element('th', title);
        heading.scope = 'col';
        head.append(heading);
      }
      const body = grid.createTBody();
      for (const row of report.rows) {
        const line = body.insertRow();
        for (const value of [captions[row.state], row.source_url, row.target_url,
          row.anchors.join(' · ') || '—', row.rels.join(' ') || '—']) {
          line.insertCell().textContent = value;
        }
      }
      output.append(grid);
    }
    pager(resultPages, offset, 50, report.total, view);
  }

  async function refresh(offset = 0, selected = '') {
    const request = ++reportRequest;
    viewRequest++;
    const data = await api('backlinks/list', {id: project.id, offset});
    if (request !== reportRequest) return;
    picker.replaceChildren(...data.reports.map((row) => new Option(
      `${row.day} · ${row.provider} · ${row.scope} · ${row.total}`, row.id)));
    if (selected && data.reports.some((row) => row.id === selected)) picker.value = selected;
    picker.disabled = download.disabled = apply.disabled = !data.reports.length;
    pager(reportPages, offset, 20, data.total, refresh);
    await view();
  }

  upload.onclick = async () => {
    if (![provider, scope, day, file].every((input) => input.reportValidity())) return;
    upload.disabled = true;
    try {
      const params = new URLSearchParams({id: project.id, day: day.value, provider: provider.value.trim(),
        scope: scope.value.trim(), complete: complete.checked ? '1' : '0'});
      const report = await api('backlinks/import?' + params, file.files[0], true);
      file.value = search.value = '';
      statusFilter.value = 'all';
      await refresh(0, report.id);
      feedback.textContent = report.repeated ? 'Этот снимок уже в архиве.' : `Импортировано ссылок: ${report.total}`;
    } catch (error) { showError(error); }
    finally { upload.disabled = false; }
  };
  download.onclick = async () => {
    try {
      const blob = await api('backlinks/export', {id: project.id, report: picker.value});
      const url = URL.createObjectURL(blob);
      const link = element('a');
      link.href = url;
      link.download = 'backlink-history.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) { showError(error); }
  };
  picker.onchange = statusFilter.onchange = apply.onclick = () => view().catch(showError);
  search.onkeydown = (event) => { if (event.key === 'Enter') apply.click(); };
  importFields.append(label('Дата отчёта', day), label('Источник данных', provider), label('Область выгрузки', scope),
    label('Полная выгрузка для этой области', complete), label('CSV обратных ссылок', file), upload);
  reports.append(label('Сохранённый отчёт', picker), label('Статус ссылки', statusFilter), label('Адрес или текст ссылки', search),
    apply, download);
  const importing = element('details');
  importing.open = true;
  importing.append(element('summary', 'Импорт отчёта'), example, importFields);
  dialog('Обратные ссылки', [importing, feedback, reports, reportPages, summary, output, resultPages]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => {
    reportRequest++;
    viewRequest++;
    URL.revokeObjectURL(exampleUrl);
    $('dialog').classList.remove('geo-dialog');
  }, {once: true});
  await refresh();
});
