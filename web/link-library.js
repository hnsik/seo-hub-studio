'use strict';

async function linkChangeHistory(id, panel, message, offset = 0) {
  const data = await api('links/history', {id, offset});
  const entries = data.items.map((row) => {
    const entry = element('article', undefined, 'link-entry');
    const line = row.line === null ? 'кнопка' : 'строка ' + (row.line + 1);
    entry.append(element('strong', `Версия ${row.revision} · ${row.page} · ${line}`),
      element('small', new Date(row.updated).toLocaleString('ru')));
    if (row.before) entry.append(element('div', 'Было · ' + row.before.join(' — ')));
    if (row.after) entry.append(element('div', 'Стало · ' + row.after.join(' — ')));
    return entry;
  });
  const nav = linkPages(data, offset, (start) =>
    linkChangeHistory(id, panel, message, start).catch(error => { message.textContent = error.message; }));
  panel.replaceChildren(element('small', 'Сравнение по блоку и номеру строки в сохранённых версиях.'), ...entries, nav);
  panel.scrollTop = 0;
  message.textContent = 'Изменений ссылок в истории · ' + data.total;
}

function linkPages(data, offset, load) {
  const bar = element('div', undefined, 'segments');
  if (offset || data.total > data.items.length) {
    for (const [label, start] of [['Назад', offset - 40], ['Далее', offset + 40]]) {
      const button = element('button', label);
      button.disabled = start < 0 || start >= data.total;
      button.onclick = () => load(start);
      bar.append(button);
    }
  }
  return bar;
}

function linkLibrary(onApply) {
  const panel = element('section', undefined, 'link-library');
  const search = element('input');
  search.type = 'search';
  search.maxLength = 300;
  const scope = element('select');
  for (const [value, title] of Object.entries({all: 'Все адреса', external: 'Внешние',
    local: 'Внутренние', utm: 'С метками UTM'})) scope.add(new Option(title, value));
  function field(name, control) {
    const label = element('label', name);
    control.setAttribute('aria-label', name);
    label.append(control);
    return label;
  }
  function toggle(name) {
    const control = element('input');
    control.type = 'checkbox';
    const label = element('label', undefined, 'link-selection');
    label.append(control, element('span', name));
    return {label, control};
  }
  const archived = toggle('Включить архивные проекты');
  const find = element('button', 'Искать по проектам');
  const csv = element('button', 'Выгрузить найденные ссылки · CSV');
  const filters = element('div', undefined, 'link-filters');
  filters.append(field('Проект, страница, текст или адрес', search), field('Тип адреса', scope),
    archived.label, find, csv);
  const results = element('div', undefined, 'deployments');
  const count = element('small');
  const pages = element('div');
  const controls = element('fieldset', undefined, 'link-replace');
  const clear = element('button', 'Очистить выбор');
  const selected = new Map();
  const totals = element('strong');
  const url = element('input');
  url.maxLength = 2000;
  const tags = element('details');
  tags.append(element('summary', 'Метки UTM для нового адреса'));
  const fields = element('div', undefined, 'geo-fields');
  const tagInputs = {};
  for (const key of ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term']) {
    const input = element('input');
    input.maxLength = 200;
    fields.append(field(key, input));
    tagInputs[key] = input;
  }
  tags.append(element('small', 'Пустые поля сохраняют параметры, уже указанные в новом адресе.'), fields);
  const partner = toggle('Партнёрская ссылка');
  const disclosure = element('textarea');
  disclosure.maxLength = 2000;
  const notice = field('Текст раскрытия на затронутых страницах', disclosure);
  notice.hidden = true;
  partner.control.onchange = () => { notice.hidden = !partner.control.checked; invalidate(); };
  const actions = element('div', undefined, 'segments');
  const preview = element('button', 'Показать план замены');
  const commit = element('button', 'Создать копии и заменить ссылки', 'primary');
  const confirmation = toggle('Подтверждаю изменения во всех перечисленных проектах');
  const plan = element('div', undefined, 'deployments');
  const summary = element('p');
  summary.setAttribute('role', 'status');
  let lastPlan = null;
  let sequence = 0;
  let busy = false;

  function sync() {
    const sites = new Set([...selected.values()].map(r => r.id));
    totals.textContent = `Выбрано ссылок · ${selected.size} из 100. Проектов · ${sites.size} из 10`;
    clear.disabled = preview.disabled = busy || !selected.size;
    confirmation.label.hidden = commit.hidden = !lastPlan;
    commit.disabled = busy || !lastPlan || !confirmation.control.checked;
    controls.disabled = busy;
    for (const control of filters.querySelectorAll('button,select,input')) control.disabled = busy;
    for (const box of results.querySelectorAll('input')) box.disabled = busy;
  }
  function invalidate() {
    lastPlan = null;
    plan.replaceChildren();
    confirmation.control.checked = false;
    summary.textContent = '';
    sync();
  }
  function error(e) { summary.textContent = e.message; }
  function options() {
    return {query: search.value, scope: scope.value, archived: archived.control.checked};
  }
  async function refresh(offset = 0) {
    if (busy) return;
    const request = ++sequence;
    invalidate();
    results.replaceChildren();
    pages.replaceChildren();
    count.textContent = 'Ищем ссылки…';
    try {
      const data = await api('links/library', {...options(), offset});
      if (request !== sequence) return;
      count.textContent = `Найдено ссылок · ${data.total}. Проектов · ${data.sites}`;
      for (const row of data.items) {
        const key = JSON.stringify([row.id, row.slug, row.block, row.line]);
        const caption = row.name + ' · ' + (row.slug || 'index') + '.html · ' + row.caption;
        const entry = element('div', undefined, 'link-entry');
        const pick = toggle(caption);
        if (row.archived) {
          entry.append(element('strong', caption + ' · архив'));
        } else {
          pick.control.checked = selected.has(key);
          pick.control.onchange = () => {
            if (!pick.control.checked) selected.delete(key);
            else {
              const sites = new Set([...selected.values()].map(v => v.id));
              sites.add(row.id);
              if (selected.size >= 100 || sites.size > 10) {
                pick.control.checked = false;
                summary.textContent = 'Выберите до 100 ссылок в десяти проектах.';
                return;
              }
              selected.set(key, {id: row.id, revision: row.revision, slug: row.slug, block: row.block,
                line: row.line, previous: row.url});
            }
            invalidate();
          };
          entry.append(pick.label);
        }
        entry.append(element('small', 'Версия ' + row.revision + ' · ' + row.url));
        results.append(entry);
      }
      pages.append(linkPages(data, offset, refresh));
      results.scrollTop = 0;
    } catch (e) {
      if (request === sequence) { count.textContent = ''; error(e); }
    }
  }
  function payload() {
    const tags = Object.fromEntries(Object.entries(tagInputs).map(([key, input]) => [key, input.value.trim()]));
    return {selected: [...selected.values()], url: url.value.trim(), tags,
      partner: partner.control.checked, notice: disclosure.value.trim()};
  }
  function showPlan(data) {
    plan.append(element('strong', 'Новый адрес · ' + data.url));
    if (data.notice) plan.append(element('p', 'Текст раскрытия · ' + data.notice));
    for (const project of data.projects) {
      const line = element('article', undefined, 'link-entry');
      line.append(element('strong', project.name + ' · версия ' + project.revision));
      for (const change of project.changes) {
        const location = change.line === null ? 'кнопка' : 'строка ' + (change.line + 1);
        line.append(element('div', change.page + ' · ' + location + ' · ' + change.before));
      }
      if (project.disclosures.length) line.append(element('small',
        'Добавится раскрытие · ' + project.disclosures.join(', ')));
      plan.append(line);
    }
  }
  find.onclick = () => refresh();
  search.onkeydown = event => { if (event.key === 'Enter') find.click(); };
  scope.onchange = archived.control.onchange = () => refresh();
  clear.onclick = () => {
    selected.clear();
    for (const box of results.querySelectorAll('input')) box.checked = false;
    invalidate();
  };
  csv.onclick = async () => {
    try {
      const blob = await api('links/csv', options());
      const link = element('a');
      const href = URL.createObjectURL(blob);
      link.href = href;
      link.download = 'links.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(href), 30000);
    } catch (e) { error(e); }
  };
  for (const input of [url, disclosure, ...Object.values(tagInputs)]) input.oninput = invalidate;
  confirmation.control.onchange = sync;
  preview.onclick = async () => {
    if (busy) return;
    busy = true;
    invalidate();
    try {
      const request = payload();
      const data = await api('links/preview', request);
      lastPlan = {request, id: data.plan};
      showPlan(data);
      summary.textContent = 'Проверьте список перед заменой. Проектов с изменениями · ' + data.projects.length;
    } catch (e) { error(e); }
    finally { busy = false; sync(); }
  };
  commit.onclick = async () => {
    if (busy || !lastPlan || !confirmation.control.checked) return;
    busy = true;
    sync();
    try {
      const data = await api('links/apply', {...lastPlan.request, plan: lastPlan.id, confirmed: true});
      selected.clear();
      busy = false;
      await refresh();
      for (const row of data.backups) {
        const link = element('a', `Копия до замены · ${row.name} · версия ${row.revision}`);
        link.href = '/api/style-backup/' + row.id;
        link.download = 'links-backup.zip';
        plan.append(link);
      }
      summary.textContent = 'Обновлено проектов · ' + data.updated.length;
      await onApply(data.updated);
    } catch (e) { invalidate(); error(e); }
    finally { busy = false; sync(); }
  };
  actions.append(clear, preview);
  controls.append(element('legend', 'Замена выбранных ссылок'), totals,
    field('Новый адрес для всех проектов', url), tags, partner.label, notice, actions,
    plan, summary, confirmation.label, commit);
  panel.append(filters, count, results, pages, controls);
  sync();
  return {panel, refresh};
}
