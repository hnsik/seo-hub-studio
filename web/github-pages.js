'use strict';

async function openGithubPages(migration = null) {
  await save();
  const project = state.project;
  if (!project) return;
  const repository = element('input');
  repository.placeholder = 'владелец/репозиторий';
  repository.maxLength = 140;
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const prepare = element('button', 'Подготовить публикацию GitHub Pages', 'primary');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const review = element('section', undefined, 'dashboard-section');
  review.hidden = true;
  const journal = element('div', undefined, 'deployments');
  const labels = {prepared: 'Ожидает подтверждения', sending: 'Отправка коммита', committed: 'Коммит создан',
    unknown: 'Статус отправки неизвестен', failed: 'GitHub отклонил коммит',
    pending: 'Ожидаем сведения о сборке', building: 'Сборка', built: 'Опубликовано', errored: 'Ошибка сборки'};
  const pageStates = {verified: 'Совпадает с ревизией', reachable: 'Страница доступна', missing: 'Страница не найдена',
    redirect: 'Перенаправление на другой сайт', protected: 'Нужна авторизация', unexpected: 'Ревизия или путь отличаются',
    unknown: 'Ответ не подтверждён'};

  function field(title, control) {
    const label = element('label', title);
    label.append(control);
    control.setAttribute('aria-label', title);
    return label;
  }

  function link(title, url) {
    const anchor = element('a', title);
    anchor.href = url;
    anchor.target = '_blank';
    anchor.rel = 'noopener noreferrer';
    return anchor;
  }

  function clearPlan() {
    review.hidden = true;
    review.replaceChildren();
  }

  async function request(action, plan, extra = {}) {
    return api('github-pages/' + action, {id: project.id, plan: plan?.id, token: token.value.trim(), ...extra});
  }

  function showPlan(plan) {
    const {target, checks, changes} = plan;
    const operation = plan.operation === 'rollback' ? 'Откат' : 'Публикация';
    const confirmation = element('input');
    confirmation.placeholder = target.repository;
    confirmation.maxLength = 140;
    const publish = element('button', 'Отправить подтверждённый коммит', 'primary');
    publish.disabled = true;
    confirmation.oninput = () => { publish.disabled = confirmation.value.trim().toLowerCase() !== target.repository.toLowerCase(); };
    review.hidden = false;
    review.replaceChildren(element('h3', operation + ' · ' + target.repository),
      element('p', [target.branch, target.folder, target.url, 'версия ' + plan.revision].join(' · ')),
      element('p', 'Исходный коммит · ' + target.head.slice(0, 12)));
    if (checks) {
      review.append(element('p', 'SEO · ' + checks.seo.passed + '/' + checks.seo.total
        + ' · Адаптивность · ' + checks.mobile.passed + '/' + checks.mobile.total
        + ' · Замечания о тексте · ' + checks.content.length));
    }
    if (plan.migration) review.append(element('p', 'Файлы из сохранённого пакета переноса.'));
    const files = element('div', undefined, 'deployments');
    for (const [key, title] of [['added', 'Будут добавлены'], ['updated', 'Будут изменены'], ['removed', 'Будут удалены']]) {
      const section = element('details');
      section.open = key === 'removed' && changes[key].length > 0;
      section.append(element('summary', title + ' · ' + changes[key].length));
      if (changes[key].length) {
        const paths = element('ul');
        for (const path of changes[key]) paths.append(element('li', path));
        section.append(paths);
      }
      files.append(section);
    }
    review.append(files, field('Подтвердите владелец/репозиторий', confirmation), publish);
    publish.onclick = async () => {
      publish.disabled = confirmation.disabled = true;
      feedback.textContent = 'Сверяем ревизию и источник Pages перед отправкой…';
      try {
        const result = await request('publish', plan, {confirmed: true, repository: confirmation.value.trim()});
        feedback.textContent = result.detail || labels[result.stage];
        clearPlan();
        await load(result.id);
      } catch (error) { feedback.textContent = error.message; }
      finally { confirmation.disabled = false; confirmation.oninput(); }
    };
  }

  async function load(selected) {
    const opened = new Set([...journal.querySelectorAll('details[open]')].map((card) => card.dataset.id));
    if (selected) opened.add(selected);
    const rows = await api('github-pages/history/' + project.id);
    journal.replaceChildren(element('h3', 'История GitHub Pages'));
    if (!rows.length) journal.append(element('p', 'Публикаций ещё нет.'));
    for (const row of rows) {
      const card = element('details');
      card.dataset.id = row.id;
      card.open = opened.has(row.id);
      const state = labels[row.build] || labels[row.stage];
      card.append(element('summary', [row.target.repository, row.target.branch, 'версия ' + row.revision,
        state, new Date(row.created).toLocaleString('ru')].join(' · ')));
      if (row.detail) card.append(element('p', row.detail, 'warn'));
      if (row.stage === 'prepared') {
        const open = element('button', 'Показать план GitHub Pages');
        open.onclick = () => showPlan(row);
        card.append(open);
      }
      if (row.stage === 'unknown') {
        const check = element('button', 'Сверить коммит ветки');
        check.onclick = async () => {
          check.disabled = true;
          try {
            const result = await request('status', row);
            feedback.textContent = result.detail || labels[result.stage];
            await load();
          } catch (error) { feedback.textContent = error.message; }
          finally { check.disabled = false; }
        };
        card.append(check);
      }
      if (row.commit) {
        const actions = element('div', undefined, 'segments');
        actions.append(link('Коммит ' + row.commit.slice(0, 8), 'https://github.com/' + row.target.repository + '/commit/' + row.commit));
        if (row.build === 'built') actions.append(link('Открыть сайт Pages', row.target.url));
        for (const [action, title] of [['status', 'Проверить статус сборки'], ['verify', 'Сверить публичные страницы']]) {
          const button = element('button', title);
          button.onclick = async () => {
            button.disabled = true;
            try {
              await request(action, row);
              feedback.textContent = action === 'verify' ? 'Отчёт о страницах сохранён.' : 'Сведения о сборке обновлены.';
              await load();
            } catch (error) { feedback.textContent = error.message; }
            finally { button.disabled = false; }
          };
          actions.append(button);
        }
        const restore = element('button', 'Подготовить откат GitHub Pages');
        restore.onclick = async () => {
          restore.disabled = true;
          try {
            showPlan(await request('prepare-rollback', row));
            feedback.textContent = 'Сверьте файлы отката и назначение.';
            await load();
          } catch (error) { feedback.textContent = error.message; }
          finally { restore.disabled = false; }
        };
        actions.append(restore);
        card.append(actions);
      }
      if (row.verification) {
        const results = element('ul');
        for (const page of row.verification.pages) results.append(element('li', page.path + ' · ' + pageStates[page.state]));
        card.append(results);
      }
      journal.append(card);
    }
  }

  repository.oninput = clearPlan;
  prepare.onclick = async () => {
    prepare.disabled = true;
    clearPlan();
    const selected = repository.value.trim();
    feedback.textContent = 'Читаем источник Pages и составляем список изменений…';
    try {
      const plan = await request('prepare', null, {
        repository: selected, revision: project.revision, migration: migration?.id
      });
      if (repository.value.trim() === selected) {
        showPlan(plan);
        feedback.textContent = 'Сверьте файлы и назначение.';
      }
      await load();
    } catch (error) { feedback.textContent = error.message; }
    finally { prepare.disabled = false; }
  };
  const terms = link('Лимиты и правила GitHub Pages',
    'https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits');
  dialog('GitHub Pages', [
    element('p', 'Выберите существующий сайт Pages со сборкой из ветки. Для токена нужны Contents Write и Pages Read.'),
    ...(migration ? [element('p', 'Адрес из пакета переноса · ' + migration.target)] : []),
    terms, field('Существующий репозиторий GitHub', repository), field('Токен доступа GitHub', token),
    prepare, feedback, review, journal
  ]);
  const root = $('dialog');
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => {
    token.value = '';
    root.classList.remove('geo-dialog');
  }, {once: true});
  await load();
}

$('github-pages').onclick = action(() => openGithubPages());
