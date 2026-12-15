'use strict';

$('mcp').onclick = action(async () => {
  await save();
  if (!state.project) return;
  let project = state.project;
  const identifier = element('input');
  identifier.readOnly = true;
  identifier.value = project.id;
  identifier.setAttribute('aria-label', 'Идентификатор проекта');
  const status = element('p');
  status.setAttribute('role', 'status');
  const queue = element('div', undefined, 'deployments studio-flow');
  const reload = element('button', 'Обновить очередь');
  const labels = { title: 'SEO-заголовок', description: 'Метаописание', block_title: 'Заголовок блока',
    body: 'Текст блока', alt: 'Alt изображения', create_project: 'Создание сайта', duplicate_project: 'Копия проекта',
    create_from_template: 'Сайт из шаблона', import_website: 'Импорт HTML', localize_project: 'Языковая версия',
    add_block: 'Добавление блока', update_block: 'Оформление блока', move_block: 'Перемещение блока',
    remove_block: 'Удаление блока', update_theme: 'Цвета сайта', update_content: 'Правка текста',
    generate_content: 'Задание для AI', request_deployment: 'Запрос публикации', build_site: 'Экспорт сайта',
    create_backup: 'Резервная копия проекта', request_rollback: 'Восстановление версии' };
  const states = { pending: 'Ожидает решения', applied: 'Применено', rejected: 'Отклонено',
    cancelled: 'Отменено', forwarded: 'Передано в редактор', prepared: 'Архив подготовлен' };
  const config = element('details',undefined,'studio-flow');
  config.append(element('summary','Настроить аргументы локального MCP-клиента'));
  const roles = element('div',undefined,'flow-checks');
  const options = [
    ['research','Исследования'], ['content-editor','Редактор текста'], ['design-editor','Редактор дизайна'],
    ['project-manager','Управление проектами'], ['deployment-request','Запросы на публикацию']
  ].map(([mode, label]) => [mode, flowCheck(roles,label)]);
  const expense = flowCheck(roles,'Сводка расходов');
  const screenshots = flowCheck(roles,'Снимки страниц');
  const data = element('div',undefined,'flow-grid');
  const dataset = flowSelect(data,'Набор для исследования',{'':'Выберите набор данных'});
  for (const item of await api('research')) dataset.add(new Option(item.name,item.id));
  const output = flowField(config,'Аргументы доступа',element('textarea'));
  output.readOnly = true;
  output.rows = 3;
  config.insertBefore(roles,output.parentNode);
  config.insertBefore(data,output.parentNode);
  const hint = element('p',undefined,'flow-subtle');
  config.append(hint,element('p','Вставьте значения после --data и пути к профилю в настройках stdio и перезапустите клиент. Здесь создаётся только пример аргументов. Для отзыва завершите процесс MCP или перезапустите его с меньшими правами.', 'flow-subtle'));
  function permissions() {
    const args = ['--project', project.id];
    for (const [mode, check] of options) if (check.checked) args.push('--role',mode);
    data.hidden = !options[0][1].checked;
    if (!data.hidden) args.push('--dataset',dataset.value);
    if (expense.checked) args.push('--allow-expenses');
    if (screenshots.checked) args.push('--allow-screenshots');
    const missing = !data.hidden && !dataset.value;
    output.value = missing ? '' : JSON.stringify(args);
    hint.textContent = missing ? 'Выберите набор. Доступ распространяется на все его строки.' :
      (args.length === 2 ? 'Только чтение текущего проекта.' :
      'Права ограничены выбранным проектом. Для применения правок требуется ваше решение в очереди.');
  }
  config.onchange = permissions;
  permissions();

  let busy = false;
  function proposalView(proposal) {
    const card = element('details');
    const op = proposal.operation;
    const page = proposal.slug ? project.pages?.find(item=>item.slug === proposal.slug) : project;
    const block = page?.blocks.find((item) => item.id === proposal.block);
    const description = [labels[proposal.field], labels[proposal.content_field], block?.title, states[proposal.status]].filter(Boolean).join(' · ');
    card.append(element('summary', description));
    card.append(element('small', [new Date(proposal.created).toLocaleString('ru'), 'Версия ' + proposal.revision,
      proposal.slug || 'Главная'].join(' · ')));
    const views = element('div', undefined, 'geo-fields');
    for (const [label, value] of [['Было', proposal.original], ['Предложено', proposal.candidate]]) {
      const wrapper = element('label', label);
      const area = element('textarea');
      area.readOnly = true;
      area.value = value;
      wrapper.append(area);
      views.append(wrapper);
    }
    card.append(views);
    if (proposal.status !== 'pending') return card;
    const stale = proposal.revision !== project.revision;
    const archive = ['build_site','create_backup'].includes(op);
    const provider = op === 'request_deployment';
    const ai = op === 'generate_content';
    if (stale) {
      card.append(element('p','Проект изменился. Отклоните старое предложение и запросите новое.', 'flow-alert'));
    } else if (!archive && !provider && !ai) {
      const preview = element('details');
      preview.append(element('summary','Предпросмотр изменений'));
      preview.ontoggle = () => {
        if (!preview.open || preview.querySelector('iframe')) return;
        const params = new URLSearchParams({id:project.id, proposal:proposal.id});
        const frame = element('iframe',undefined,'template-preview');
        frame.setAttribute('sandbox','');
        frame.title = 'Предложенный вариант страницы';
        frame.src = '/api/mcp/view?' + params;
        preview.append(frame);
      };
      card.append(preview);
    }
    if (ai) card.append(element('p','Откроется задание в AI-редакторе. Модель, расходы и отправку вы подтверждаете там.'));
    const checks = element('div', undefined, 'flow-checks');
    const confirm = op && !stale ? flowCheck(checks, 'Проверил предложение и подтверждаю действие') : null;
    const separate = !stale && ['remove_block','request_rollback'].includes(op) ?
      flowCheck(checks, op === 'remove_block' ? 'Отдельно подтверждаю удаление блока' : 'Отдельно подтверждаю замену текущей версии') : null;
    const buttons = element('div', undefined, 'segments');
    const title = archive ? 'Скачать ZIP' : provider ? 'Открыть настройки публикации' : ai ? 'Передать в AI-редактор' : 'Применить';
    const approve = element('button', title, 'primary');
    const reject = element('button', 'Отклонить');
    const review = async (decision) => {
      if (busy) return;
      if (decision === 'apply' && ((confirm && !confirm.checked) || (separate && !separate.checked))) {
        status.textContent = 'Отметьте необходимые подтверждения.';
        return;
      }
      busy = true;
      approve.disabled = reject.disabled = reload.disabled = true;
      try {
        const payload = {id:project.id, proposal:proposal.id, decision, revision:project.revision,
          confirmed:!!confirm?.checked, destructive:!!separate?.checked};
        if (archive && decision === 'apply') {
          const url = URL.createObjectURL(await api('mcp/archive',payload));
          const file = element('a');
          file.href = url;
          file.download = op === 'build_site' ? 'site.zip' : 'project-backup.zip';
          file.click();
          setTimeout(()=>URL.revokeObjectURL(url),30000);
          status.textContent = states.prepared;
        } else {
          const response = await api('mcp/review',payload);
          if (response.proposal.status === 'forwarded') {
            $('dialog').close();
            if (ai) {
              selectPage(proposal.slug,proposal.block);
              await openAiEditor(proposal);
            } else {
              const id = {vercel:'publish',github:'github-pages',cloudflare:'cloudflare',sftp:'sftp-publish'}[response.provider];
              $(id).click();
            }
            return;
          }
          if (response.project) {
            const created = response.project.id !== project.id;
            project = response.project;
            if (created) catalog = await api('library');
            open(project,proposal.slug || '');
            if (created) {
              $('dialog').close();
              return;
            }
          }
          status.textContent = states[response.proposal.status];
        }
        await update();
      } catch (error) {
        status.textContent = error.message;
        if (!$('dialog').open) throw error;
      } finally {
        busy = false;
        approve.disabled = reject.disabled = reload.disabled = false;
      }
    };
    approve.onclick = action(() => review('apply'));
    reject.onclick = action(() => review('reject'));
    if (!stale) buttons.append(approve);
    buttons.append(reject);
    card.append(checks,buttons);
    return card;
  }

  async function update() {
    const entries = await api('mcp/proposals/' + project.id);
    queue.replaceChildren(...entries.map(proposalView));
    if (!entries.length) queue.append(element('p', 'Предложений для этого проекта пока нет.'));
  }
  reload.onclick = () => update().catch((error) => { status.textContent = error.message; });
  dialog('Предложения MCP', [element('small', 'ID проекта для настройки локального MCP-клиента через --project.'),
    identifier, config, reload, status, queue]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await update();
});
