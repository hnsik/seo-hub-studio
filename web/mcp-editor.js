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
  const queue = element('div', undefined, 'deployments');
  const reload = element('button', 'Обновить очередь');
  const labels = { title: 'SEO-заголовок', description: 'Метаописание', block_title: 'Заголовок блока',
    body: 'Текст блока', alt: 'Alt изображения' };
  const states = { pending: 'Ожидает решения', applied: 'Применено', rejected: 'Отклонено' };

  function proposalView(proposal) {
    const card = element('details');
    const block = project.blocks.find((item) => item.id === proposal.block);
    const description = [labels[proposal.field], block?.title, states[proposal.status]].filter(Boolean).join(' · ');
    card.append(element('summary', description));
    card.append(element('small', new Date(proposal.created).toLocaleString('ru')));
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
    const buttons = element('div', undefined, 'segments');
    const approve = element('button', 'Применить', 'primary');
    const reject = element('button', 'Отклонить');
    const review = async (decision) => {
      approve.disabled = reject.disabled = true;
      try {
        const response = await api('mcp/review', { id: project.id,
          proposal: proposal.id, decision, revision: project.revision });
        if (response.project) {
          project = response.project;
          open(project);
        }
        await update();
        status.textContent = states[response.proposal.status];
      } catch (error) {
        status.textContent = error.message;
      } finally {
        approve.disabled = reject.disabled = false;
      }
    };
    approve.onclick = () => review('apply');
    reject.onclick = () => review('reject');
    buttons.append(approve, reject);
    card.append(buttons);
    return card;
  }

  async function update() {
    const entries = await api('mcp/proposals/' + project.id);
    queue.replaceChildren(...entries.map(proposalView));
    if (!entries.length) queue.append(element('p', 'Предложений для этого проекта пока нет.'));
  }
  reload.onclick = () => update().catch((error) => { status.textContent = error.message; });
  dialog('Предложения MCP', [element('small', 'ID проекта для настройки локального MCP-клиента через --project.'),
    identifier, reload, status, queue]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await update();
});
