'use strict';

async function openSftpPublisher(migration = null) {
  await save();
  const project = state.project;
  if (!project) return;
  const host = element('input');
  const port = Object.assign(element('input'), {type: 'number', min: 1, max: 65535, value: '22'});
  const user = element('input');
  const rootPath = element('input');
  rootPath.placeholder = '/srv/site';
  const fingerprint = element('input');
  fingerprint.placeholder = 'SHA256:…';
  const url = Object.assign(element('input'), {type: 'url', value: migration?.target || project.base || ''});
  const password = Object.assign(element('input'), {type: 'password', autocomplete: 'off'});
  const keyFile = Object.assign(element('input'), {type: 'file'});
  let key = '';
  const prepare = element('button', 'Подготовить публикацию SFTP', 'primary');
  const status = element('p');
  status.setAttribute('role', 'status');
  const planPanel = element('section', undefined, 'dashboard-section');
  planPanel.hidden = true;
  const journal = element('div', undefined, 'deployments');
  const stages = {
    prepared: 'Ожидает подтверждения', sending: 'Передача', published: 'Версия активна на сервере',
    failed: 'Ошибка передачи', conflict: 'Изменились исходные данные', unknown: 'Требуется сверка версии'
  };
  const pageStates = {verified: 'Совпадает с ревизией', reachable: 'Доступна', missing: 'Страница не найдена',
    redirect: 'Перенаправление', protected: 'Нужна авторизация', unexpected: 'Ревизия или путь отличаются',
    unknown: 'Доступность не подтверждена'};

  function field(title, input) {
    const label = element('label', title);
    input.setAttribute('aria-label', title);
    label.append(input);
    return label;
  }

  function clearPlan() {
    planPanel.hidden = true;
    planPanel.replaceChildren();
  }

  async function request(action, plan, options = {}) {
    return api('sftp/' + action, {id: project.id, plan: plan?.id, ...options,
      ...(action === 'verify' ? {} : {password: password.value, private_key: key})});
  }

  keyFile.onchange = async () => {
    key = '';
    const entry = keyFile.files[0];
    if (!entry) return;
    if (entry.size > 64000) {
      keyFile.value = '';
      status.textContent = 'Файл приватного ключа превышает 64 КБ.';
      return;
    }
    prepare.disabled = true;
    try {
      const value = await entry.text();
      if (keyFile.files[0] === entry) key = value;
    } catch (error) { status.textContent = 'Файл приватного ключа не прочитан.'; }
    finally { prepare.disabled = false; }
  };

  function showPlan(plan) {
    const confirm = element('input');
    confirm.placeholder = plan.confirmation;
    const send = element('button', 'Подтвердить переключение SFTP', 'primary');
    send.disabled = true;
    confirm.oninput = () => { send.disabled = confirm.value.trim() !== plan.confirmation; };
    planPanel.hidden = false;
    planPanel.replaceChildren(element('h3', plan.operation === 'rollback' ? 'План отката' : 'План публикации'),
      element('p', plan.confirmation), element('p', plan.target.url),
      element('p', (plan.previous || 'Первое размещение') + ' → ' + plan.release),
      element('p', 'Ревизия · ' + plan.revision));
    if (plan.operation === 'publish') {
      planPanel.append(element('p', 'Статических файлов · ' + Object.keys(plan.files).length));
    }
    planPanel.append(field('Введите назначение SFTP полностью', confirm), send);
    send.onclick = async () => {
      send.disabled = confirm.disabled = true;
      status.textContent = 'Отправляем файлы и сверяем активную версию…';
      try {
        const result = await request('publish', plan, {confirm: confirm.value.trim()});
        status.textContent = result.detail || stages[result.stage];
        clearPlan();
        await load(result.id);
      } catch (error) { status.textContent = error.message; }
      finally { confirm.disabled = false; confirm.oninput(); }
    };
  }

  async function load(selected) {
    const opened = new Set([...journal.querySelectorAll('details[open]')].map((card) => card.dataset.id));
    if (selected) opened.add(selected);
    const saved = await api('sftp/history/' + project.id);
    journal.replaceChildren(element('h3', 'История SFTP'));
    if (!saved.length) journal.append(element('p', 'Публикаций ещё нет.'));
    for (const row of saved) {
      const card = element('details');
      card.dataset.id = row.id;
      card.open = opened.has(row.id);
      card.append(element('summary', [row.target.url, 'версия ' + row.revision, stages[row.stage],
        new Date(row.created).toLocaleString('ru')].join(' · ')), element('p', row.confirmation));
      if (row.detail) card.append(element('p', row.detail, 'warn'));
      const actions = element('div', undefined, 'segments');
      if (row.stage === 'prepared') {
        const restore = element('button', 'Показать план SFTP');
        restore.onclick = () => showPlan(row);
        actions.append(restore);
      }
      const commands = [];
      if (row.stage === 'unknown') commands.push(['status', 'Сверить активную версию']);
      if (row.stage === 'published') {
        const visit = element('a', 'Открыть сайт');
        visit.href = row.target.url;
        visit.target = '_blank';
        visit.rel = 'noopener noreferrer';
        actions.append(visit);
        commands.push(['verify', 'Сверить HTTPS и страницы']);
        if (row.previous) commands.push(['prepare-rollback', 'Подготовить откат SFTP']);
      }
      for (const [action, title] of commands) {
        const button = element('button', title);
        button.onclick = async () => {
          button.disabled = true;
          try {
            const result = await request(action, row);
            if (action === 'prepare-rollback') showPlan(result);
            status.textContent = result.detail || (action === 'verify' ? 'Отчёт о доступности сохранён.' : stages[result.stage]);
            await load(row.id);
          } catch (error) { status.textContent = error.message; }
          finally { button.disabled = false; }
        };
        actions.append(button);
      }
      card.append(actions);
      if (row.verification) {
        const results = element('ul');
        for (const page of row.verification.pages) results.append(element('li', page.path + ' · ' + pageStates[page.state]));
        card.append(results);
      }
      journal.append(card);
    }
  }

  const inputs = element('div', undefined, 'geo-fields');
  inputs.append(field('Хост SFTP', host), field('Порт SFTP', port), field('Пользователь SSH', user),
    field('Каталог публикаций SFTP', rootPath), field('Отпечаток ключа сервера SSH', fingerprint), field('Публичный HTTPS-адрес', url));
  inputs.oninput = clearPlan;
  const login = element('div', undefined, 'geo-fields');
  login.append(field('Пароль SFTP или пароль ключа', password), field('Файл приватного ключа SSH', keyFile));
  prepare.onclick = async () => {
    prepare.disabled = true;
    clearPlan();
    try {
      status.textContent = 'Сверяем сервер SSH и каталог версий…';
      const plan = await request('prepare', null, {revision: project.revision, host: host.value.trim(),
        port: port.valueAsNumber, user: user.value.trim(), root: rootPath.value.trim(),
        fingerprint: fingerprint.value.trim(), url: url.value.trim(), migration: migration?.id});
      showPlan(plan);
      status.textContent = 'Сверьте назначение и версию.';
      await load();
    } catch (error) { status.textContent = error.message; }
    finally { prepare.disabled = false; }
  };
  dialog('Публикация SFTP', [
    element('p', 'На существующем хостинге каталог releases хранит версии. Веб-сервер обслуживает ссылку current.'),
    ...(migration ? [element('p', 'Статические файлы из пакета переноса · ' + migration.target)] : []),
    inputs, login, prepare, status, planPanel, journal
  ]);
  const root = $('dialog');
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => {
    password.value = key = keyFile.value = '';
    root.classList.remove('geo-dialog');
  }, {once: true});
  await load();
}

$('sftp-publish').onclick = action(() => openSftpPublisher());
