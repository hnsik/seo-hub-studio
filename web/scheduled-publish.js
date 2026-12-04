'use strict';

function scheduledPublicationPanel(project, provider, settings, token, inputs) {
  const panel = element('details');
  const date = element('input');
  date.type = 'datetime-local';
  date.required = true;
  const soon = new Date(Date.now() + 5 * 60000);
  date.value = new Date(soon.getTime() - soon.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const when = element('label', 'Дата и время публикации');
  when.append(date);
  const prepare = element('button', 'Подготовить публикацию по расписанию');
  const confirm = element('button', 'Подтвердить расписание', 'primary');
  confirm.hidden = true;
  const refresh = element('button', 'Обновить расписание');
  const instructions = element('p');
  const feedback = element('p');
  feedback.setAttribute('aria-live', 'polite');
  const review = element('div');
  const history = element('div');
  const actions = element('div', undefined, 'segments');
  actions.append(prepare, confirm, refresh);
  panel.append(element('summary', 'Расписание публикаций'), when, instructions, review, actions, feedback, history);

  const states = {planned: 'Ожидает подтверждения', waiting: 'Запланировано', checking: 'Проверяется сборка',
    sending: 'Отправляется', sent: 'Принято площадкой', cancelled: 'Отменено', stale: 'Ревизия или сборка изменилась',
    missed: 'Время пропущено', needs_token: 'Требуется новый токен', failed: 'Отправка остановлена',
    restricted: 'Остановлено из-за ограничения', unknown: 'Ответ площадки не подтверждён'};
  const identity = {id: project.id, provider};
  let plan;
  let busy = false;
  let generation = 0;

  function invalidate() {
    generation += 1;
    plan = undefined;
    confirm.hidden = true;
    review.replaceChildren();
  }

  function summary(job) {
    const moment = new Date(job.due * 1000).toLocaleString('ru-RU', {year: 'numeric', month: 'short', day: 'numeric',
      hour: '2-digit', minute: '2-digit', timeZoneName: 'short'});
    const {mode, target, domain, team, account, branch} = job.target;
    return [moment, mode === 'production' ? 'Production' : 'Preview', target, team || account, domain || branch,
      `версия ${job.revision}`, `страниц: ${job.pages}`].filter(Boolean).join(' · ');
  }

  function showPlan(job) {
    plan = job;
    const preview = element('a', 'Открыть предпросмотр этой ревизии ↗');
    preview.href = `/preview/${project.id}?version=${job.revision}`;
    preview.target = '_blank';
    preview.rel = 'noopener';
    const {seo, mobile, total, content} = job.preflight;
    const checks = `SEO ${seo.passed}/${seo.total} · Мобильный аудит ${mobile.passed}/${mobile.total} · ` +
      `Замечаний по сайту ${total} · Замечаний по тексту ${content}`;
    review.replaceChildren(element('p', summary(job)), element('p', checks), preview);
    confirm.hidden = false;
  }

  async function load() {
    const result = await api('scheduled-publish/history', identity);
    instructions.textContent = (result.protected_credentials ? 'Windows защищает токен для этой учётной записи. ' :
      'Токен доступен до закрытия Studio. ') + 'Для отправки Studio должна работать в выбранную минуту.';
    history.replaceChildren();
    if (!result.jobs.length) history.append(element('p', 'Публикаций по расписанию пока нет.'));
    for (const job of result.jobs) {
      const row = element('div', undefined, 'deployment');
      const details = element('div');
      details.append(element('strong', states[job.state] || job.state), element('p', summary(job)));
      if (job.deployment) details.append(element('small', job.deployment));
      if (job.message) details.append(element('p', job.message));
      row.append(details);
      if (job.state === 'planned') {
        const inspect = element('button', 'Просмотреть план');
        inspect.onclick = () => { if (!busy) showPlan(job); };
        row.append(inspect);
      }
      if (['planned', 'waiting', 'checking'].includes(job.state)) {
        const cancel = element('button', 'Отменить отправку');
        cancel.onclick = () => run(async () => {
          await api('scheduled-publish/cancel', {...identity, schedule: job.id});
          if (plan?.id === job.id) invalidate();
          feedback.textContent = 'Отправка отменена.';
          await load();
        });
        row.append(cancel);
      }
      history.append(row);
    }
  }

  async function run(operation) {
    if (busy) return;
    busy = prepare.disabled = confirm.disabled = refresh.disabled = true;
    feedback.textContent = '';
    try { await operation(); }
    catch (error) { feedback.textContent = error.message; }
    finally { busy = prepare.disabled = confirm.disabled = refresh.disabled = false; }
  }

  prepare.onclick = () => run(async () => {
    if (!date.reportValidity()) return;
    invalidate();
    const requestGeneration = generation;
    const proposed = await api('scheduled-publish/plan', {...identity, ...settings(), revision: project.revision,
      due: Math.floor(new Date(date.value).getTime() / 1000)});
    if (generation === requestGeneration) showPlan(proposed);
    await load();
  });
  confirm.onclick = () => run(async () => {
    await api('scheduled-publish/confirm', {...identity, schedule: plan.id, token: token(), confirmed: true});
    invalidate();
    feedback.textContent = 'Публикация запланирована.';
    await load();
  });
  refresh.onclick = () => run(load);
  panel.addEventListener('toggle', () => { if (panel.open) run(load); });
  for (const input of [date, ...inputs]) input.addEventListener('input', invalidate);
  return panel;
}
