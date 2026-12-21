'use strict';

const registrationStatus = {
  verified: 'Дата подтверждена ответом RDAP.',
  undisclosed: 'RDAP не сообщил дату окончания регистрации.',
  conflict: 'В ответе RDAP несколько разных дат окончания регистрации.',
  unsupported: 'Для этой зоны нет HTTPS-сервиса в реестре IANA.',
  not_found: 'Запись для указанного имени не найдена в RDAP.',
  unavailable: 'Сервис RDAP не вернул проверяемый ответ. Повторите запрос позже.'
};
const domainReminderIntervals = [[30, 'За 30 дней'], [14, 'За 14 дней'], [7, 'За 7 дней'], [1, 'За 1 день']];
const registrationDate = (value) => new Date(value).toLocaleString('ru');
const domainReminderButton = $('domain-reminders');
const domainReminderStatus = $('domain-reminder-count');
let domainReminderRefresh = 0;

async function updateDomainReminders() {
  const generation = ++domainReminderRefresh;
  const rows = await api('domain-registration/reminders');
  if (generation === domainReminderRefresh) {
    domainReminderButton.hidden = rows.length === 0;
    const nearest = rows[0];
    const label = nearest ? 'Напоминаний о доменах: ' + rows.length : 'Напоминания о доменах';
    const status = nearest ? label + '. ' + nearest.domain + ' · '
      + (nearest.expired ? 'Срок истёк' : 'Осталось не более ' + nearest.threshold + ' дн.') : '';
    if (domainReminderButton.textContent !== label) domainReminderButton.textContent = label;
    if (domainReminderStatus.textContent !== status) domainReminderStatus.textContent = status;
  }
  return rows;
}

domainReminderButton.onclick = action(async () => {
  const result = element('div', undefined, 'deployments');
  const refresh = element('button', 'Обновить напоминания');
  async function render() {
    const rows = await updateDomainReminders();
    const items = element('ul');
    for (const row of rows) {
      const countdown = row.expired ? 'Срок истёк' : 'Осталось ' + row.days_left + ' дн.';
      items.append(element('li', [
        row.project, row.domain, countdown, 'Дата окончания ' + registrationDate(row.expiration),
        'Проверено ' + registrationDate(row.checked)
      ].join(' · ')));
    }
    result.replaceChildren(rows.length ? items : element('p', 'Активных напоминаний нет.'));
  }
  refresh.onclick = action(render);
  dialog('Напоминания о доменах', [refresh, result]);
  await render();
});

function pollDomainReminders() {
  updateDomainReminders().catch(() => {}).finally(() => setTimeout(pollDomainReminders, 60000));
}
pollDomainReminders();

$('domain-registration').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const domain = element('input');
  domain.maxLength = 254;
  domain.placeholder = 'example.org';
  domain.spellcheck = false;
  if (project.base) domain.value = new URL(project.base).hostname;
  const label = element('label', 'Имя зарегистрированного домена');
  label.append(domain);
  const check = element('button', 'Получить дату по RDAP', 'primary');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const results = element('div', undefined, 'deployments');

  function card(row) {
    const group = element('details');
    group.open = true;
    group.append(element('summary', row.domain),
      element('p', [registrationStatus[row.status], 'Проверено ' + registrationDate(row.checked)].join(' · ')));
    if (row.source) {
      const source = element('a', 'Ответ RDAP');
      source.href = row.source;
      source.target = '_blank';
      source.rel = 'noopener noreferrer';
      group.append(source);
    }
    if (!row.expiration) return group;
    group.append(element('p', 'Дата окончания · ' + registrationDate(row.expiration)));
    const thresholds = element('fieldset');
    thresholds.append(element('legend', 'Напоминания'));
    const choices = domainReminderIntervals.map(([value, caption]) => {
      const input = element('input');
      input.type = 'checkbox';
      input.checked = row.days.includes(value);
      const option = element('label', undefined, 'link-selection');
      option.append(input, element('span', caption));
      thresholds.append(option);
      return [value, input];
    });
    const save = element('button', 'Сохранить напоминания');
    save.onclick = async () => {
      save.disabled = true;
      try {
        const days = choices.filter(([, input]) => input.checked).map(([value]) => value);
        await api('domain-registration/reminders', {id: project.id, domain: row.domain, days});
        await updateDomainReminders();
        feedback.textContent = 'Напоминания сохранены.';
      } catch (error) { feedback.textContent = error.message; }
      finally { save.disabled = false; }
    };
    group.append(thresholds, save);
    return group;
  }

  async function load() {
    const rows = await api('domain-registration/' + project.id);
    results.replaceChildren(...rows.map(card));
  }
  check.onclick = async () => {
    check.disabled = true;
    feedback.textContent = 'Запрашиваем сведения о домене…';
    try {
      const row = await api('domain-registration/check', {id: project.id, domain: domain.value});
      await Promise.all([load(), updateDomainReminders()]);
      feedback.textContent = registrationStatus[row.status];
    } catch (error) { feedback.textContent = error.message; }
    finally { check.disabled = false; }
  };
  dialog('Срок регистрации домена', [
    element('p', 'Укажите домен, который зарегистрирован у регистратора. Проверка обращается к сервису RDAP из реестра IANA.'),
    label, check, feedback, results
  ]);
  await load();
});
