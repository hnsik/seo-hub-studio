'use strict';

$('indexing').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const target = element('input');
  target.placeholder = 'https://example.com/ или sc-domain:example.com';
  target.value = project.base;
  const url = element('input');
  url.type = 'url';
  url.placeholder = 'https://example.com/guide.html';
  if (project.base) {
    try { url.value = new URL(state.slug ? state.slug + '.html' : '', project.base).href; } catch (_) { /* Ошибка ввода проверяется сервером. */ }
  }
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const submit = element('button', 'Запросить статус', 'primary');
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const list = element('div', undefined, 'deployments');

  function label(caption, input) {
    const wrapper = element('label', caption);
    wrapper.append(input);
    return wrapper;
  }

  async function refresh() {
    const records = await api('indexing/' + project.id);
    list.replaceChildren(...records.map((item, index) => {
      const card = element('details');
      card.open = index === 0;
      const fields = item.report;
      card.append(element('summary', `${item.url} · ${fields.coverageState || fields.verdict || 'Статус неизвестен'}`));
      card.append(element('small', `${item.property} · ${new Date(item.created).toLocaleString()}`));
      for (const [key, caption] of [
        ['verdict', 'Результат Google'], ['indexingState', 'Индексирование'],
        ['robotsTxtState', 'robots.txt'], ['pageFetchState', 'Получение страницы'],
        ['lastCrawlTime', 'Последний обход'], ['googleCanonical', 'Canonical по версии Google'],
        ['userCanonical', 'Указанный canonical'], ['crawledAs', 'Тип робота']
      ]) if (fields[key]) card.append(element('p', caption + ' · ' + fields[key]));
      if (fields.sitemaps.length) card.append(element('p', 'Sitemap · ' + fields.sitemaps.join(', ')));
      return card;
    }));
    if (!records.length) list.append(element('p', 'Запросов к индексу пока нет.'));
  }
  submit.onclick = async () => {
    submit.disabled = true;
    statusLine.textContent = 'Запрашиваем Search Console…';
    try {
      await api('indexing/inspect', { id: project.id, url: url.value, property: target.value, token: token.value });
      await refresh();
      statusLine.textContent = 'Результат сохранён.';
    } catch (error) { statusLine.textContent = error.message; }
    finally { submit.disabled = false; token.value = ''; }
  };
  dialog('Индекс Google', [
    element('small', 'Google возвращает сведения о версии страницы в своём индексе. Для текущего состояния сайта запустите проверку опубликованного URL.'),
    label('Ресурс Search Console', target), label('Проверяемый URL', url),
    label('OAuth Access Token', token), submit, statusLine, list
  ]);
  $('dialog').addEventListener('close', () => { token.value = ''; }, { once: true });
  await refresh();
});
