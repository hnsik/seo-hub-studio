'use strict';

$('site-migration').onclick = action(async () => {
  await save();
  const project = state.project;
  if (!project) return;
  const target = element('input');
  target.type = 'url';
  target.maxLength = 500;
  target.placeholder = 'https://preview.example.org';
  const label = element('label', 'Временный HTTPS-адрес нового хостинга');
  label.append(target);
  const prepare = element('button', 'Подготовить пакет переноса', 'primary');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const history = element('div', undefined, 'deployments');
  const dns = element('details');
  const zone = element('input');
  const zoneId = element('input');
  zoneId.maxLength = 32;
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  function dnsField(text, control) {
    const field = element('label', text);
    field.append(control);
    return field;
  }
  dns.append(element('summary', 'Добавить снимок DNS Cloudflare'), dnsField('Имя зоны', zone),
    dnsField('Zone ID для снимка', zoneId), dnsField('API Token Zone Read и DNS Read', token));
  const results = {
    verified: 'Совпадает с пакетом', missing: 'Страница не найдена', redirect: 'Перенаправление на другой сайт',
    protected: 'Нужна авторизация', unknown: 'Ответ не подтверждён', unexpected: 'Другая страница или ревизия',
    unavailable: 'Файл недоступен', different: 'Файл отличается',
    ok: 'Доступна', redirected: 'Доступна после перенаправления', broken: 'Ссылка не работает'
  };

  function verificationPanel(report) {
    const card = element('div');
    card.append(element('p', (report.ready ? 'Проверки размещения прошли' : 'Остались замечания по размещению')
      + ' · ' + new Date(report.at).toLocaleString('ru'), report.ready ? undefined : 'warn'));
    card.append(element('p', report.https_verified ? 'HTTPS проверен' : 'HTTPS не подтверждён'));
    const checks = element('details');
    checks.append(element('summary', 'Страницы и файлы'));
    for (const row of report.pages) checks.append(element('p', row.path + ' · ' + results[row.state]));
    for (const row of report.documents) checks.append(element('p', row.file + ' · ' + results[row.state]));
    const links = element('details');
    links.append(element('summary', 'Проверено внешних ссылок · ' + report.checked_links + '/' + report.total_links));
    for (const row of report.links) links.append(element('p', row.address + ' · ' + results[row.status]));
    card.append(checks, links);
    return card;
  }

  function planCard(plan, open) {
    const card = element('details');
    card.open = open;
    const current = plan.revision === project.revision;
    card.append(element('summary', [plan.target, 'версия ' + plan.revision, new Date(plan.created).toLocaleString('ru')].join(' · ')));
    const source = element('p', 'Рабочий адрес · ' + plan.source);
    const zip = element('a', 'Скачать пакет переноса');
    zip.href = '/api/site-migration/bundle/' + project.id + '/' + plan.id;
    zip.download = 'seo-studio-migration.zip';
    const verify = element('button', 'Проверить новое размещение и ссылки');
    verify.disabled = !current;
    if (plan.broken_local_links.length) {
      const issues = element('details');
      issues.append(element('summary', 'Проблемы в исходных ссылках и медиа · ' + plan.broken_local_links.length));
      for (const row of plan.broken_local_links.slice(0, 30)) {
        issues.append(element('p', row.page + ' · ' + row.target));
      }
      card.append(issues);
    }
    card.append(source, zip, verify);
    if (plan.dns) card.append(element('p', 'Снимок DNS · ' + plan.dns.name + ' · записей: ' + plan.dns.count));
    const github = element('button', 'Разместить пакет на GitHub Pages');
    github.disabled = !current;
    github.onclick = action(async () => {
      const root = $('dialog');
      const closed = new Promise((resolve) => root.addEventListener('close', resolve, {once: true}));
      root.close();
      await closed;
      await openGithubPages(plan);
    });
    card.append(github);
    const sftp = element('button', 'Разместить пакет по SFTP');
    sftp.disabled = !current;
    sftp.onclick = action(async () => {
      const root = $('dialog');
      const closed = new Promise((resolve) => root.addEventListener('close', resolve, {once: true}));
      root.close();
      await closed;
      await openSftpPublisher(plan);
    });
    card.append(sftp);
    if (!current) card.append(element('p', 'Для текущей ревизии подготовьте новый пакет.'));
    if (plan.verification) card.append(verificationPanel(plan.verification));
    const more = element('button', 'Проверить следующие ссылки');
    const remaining = plan.verification && plan.verification.checked_links < plan.verification.total_links;
    if (remaining) {
      more.disabled = !current;
      card.append(more);
    }
    async function runVerification(offset) {
      verify.disabled = more.disabled = true;
      feedback.textContent = 'Проверяем HTTPS, страницы, файлы и ссылки нового размещения…';
      try {
        await api('site-migration/verify', {id: project.id, migration: plan.id, offset});
        await load(plan.id);
        feedback.textContent = 'Отчёт о новом размещении сохранён.';
      } catch (error) { feedback.textContent = error.message; }
      finally { verify.disabled = more.disabled = !current; }
    }
    verify.onclick = () => runVerification(0);
    more.onclick = () => runVerification(plan.verification.checked_links);
    return card;
  }

  async function load(selected) {
    const plans = await api('site-migration/history/' + project.id);
    history.replaceChildren(...plans.map((plan, index) => planCard(plan, selected ? plan.id === selected : index === 0)));
    if (!plans.length) history.append(element('p', 'Планов переноса пока нет.'));
  }
  prepare.onclick = async () => {
    prepare.disabled = true;
    feedback.textContent = 'Собираем статические файлы и резервную копию…';
    try {
      const request = {id: project.id, revision: project.revision, target: target.value};
      if ([zone, zoneId, token].some((control) => control.value.trim())) {
        request.dns = {zone: zone.value, zone_id: zoneId.value.trim(), token: token.value.trim()};
      }
      const plan = await api('site-migration/prepare', request);
      token.value = '';
      await load(plan.id);
      feedback.textContent = 'Пакет переноса подготовлен.';
    } catch (error) { feedback.textContent = error.message; }
    finally { prepare.disabled = false; }
  };
  dialog('Перенос сайта', [
    element('p', 'Скачайте пакет и загрузите каталог site на новое размещение. Перед переключением рабочего домена запустите проверку. План переключения и отката находится в CUTOVER.txt.'),
    label, dns, prepare, feedback, history
  ]);
  const root = $('dialog');
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => root.classList.remove('geo-dialog'), {once: true});
  await load();
});
