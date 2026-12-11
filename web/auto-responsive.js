'use strict';

function mobileGeometry(frame) {
  const view = frame.contentWindow;
  const doc = frame.contentDocument;
  const boxes = [...doc.querySelectorAll('[data-block]')].map(node => {
    const style = view.getComputedStyle(node);
    return style.display === 'none' || style.visibility === 'hidden' ||
      ['fixed', 'sticky'].includes(style.position) ? null : node.getBoundingClientRect();
  }).filter(rect => rect && rect.width && rect.height);
  let overlaps = 0;
  for (const [index, first] of boxes.entries()) {
    for (const second of boxes.slice(index + 1)) {
      if (Math.min(first.right, second.right) - Math.max(first.left, second.left) > 2 &&
          Math.min(first.bottom, second.bottom) - Math.max(first.top, second.top) > 2) overlaps++;
    }
  }
  return {overflow: Math.max(0, doc.documentElement.scrollWidth - doc.documentElement.clientWidth), overlaps};
}

async function openAutoResponsive() {
  await save();
  const project = state.project;
  if (!project) return;
  const slug = state.slug;
  const payload = {id: project.id, revision: project.revision, page: slug};
  const proposal = await api('auto-responsive/plan', payload);
  if (state.project !== project || state.slug !== slug) return;
  const root = $('dialog');
  const list = element('div', undefined, 'mobile-plan');
  const screens = element('div', undefined, 'mobile-plan-screens');
  const status = element('p');
  status.setAttribute('role', 'status');
  const apply = element('button', 'Применить выбранную адаптацию', 'primary');
  const width = element('select');
  width.setAttribute('aria-label', 'Ширина мобильного сравнения');
  for (const size of [320, 360, 390, 430]) width.add(new Option(`${size} px`, size));
  width.value = '390';
  const label = element('label', 'Ширина мобильного сравнения');
  label.append(width);
  const switches = new Map();

  function addScreen(caption) {
    const section = element('section', undefined, 'mobile-plan-screen');
    const frame = element('iframe');
    frame.title = caption;
    const metrics = element('p');
    function measure() {
      if (!frame.contentDocument?.body || !frame.contentDocument.querySelector('.site')) return;
      const result = mobileGeometry(frame);
      metrics.textContent = `Горизонтальный выход ${result.overflow} px · Перекрытия блоков ${result.overlaps}`;
    }
    frame.addEventListener('load', () => {
      frame.contentDocument?.addEventListener('click', (event) => {
        if (event.target.closest?.('a[href]')) event.preventDefault();
      });
      if (frame.contentDocument?.querySelector('.site')) measure();
      else if (frame.hasAttribute('src')) metrics.textContent = 'Обновите план, чтобы повторить предпросмотр.';
    });
    section.append(element('h3', caption), metrics, frame);
    screens.append(section);
    return {frame, metrics, measure};
  }

  const before = addScreen('До адаптации');
  const after = addScreen('С выбранной адаптацией');
  const chosen = () => [...switches].filter(([, control]) => control.checked).map(([id]) => id);
  function showAfter() {
    const groups = chosen();
    apply.disabled = !groups.length;
    after.metrics.textContent = 'Загрузка макета…';
    after.frame.src = '/api/auto-responsive/view?' + new URLSearchParams({...payload, groups: groups.join(',')});
  }
  width.onchange = () => {
    for (const panel of [before, after]) panel.frame.style.width = `${width.value}px`;
    requestAnimationFrame(() => { before.measure(); after.measure(); });
  };
  for (const group of proposal.groups) {
    const row = element('div');
    const checkbox = element('input');
    checkbox.type = 'checkbox';
    checkbox.checked = true;
    checkbox.onchange = showAfter;
    switches.set(group.id, checkbox);
    const groupLabel = element('label', group.label);
    groupLabel.append(checkbox);
    const descriptions = element('ul');
    for (const item of group.items) descriptions.append(element('li', `${item.title} · ${item.detail}`));
    row.append(groupLabel, descriptions);
    list.append(row);
  }
  if (!switches.size) list.append(element('p', 'Для текущих блоков предложений нет.'));
  apply.onclick = async () => {
    apply.disabled = true;
    for (const input of switches.values()) input.disabled = true;
    try {
      const saved = await api('auto-responsive/apply', {...payload, groups: chosen()});
      if (state.project !== project || state.slug !== slug) return;
      if (root.open && screens.isConnected) root.close();
      open(saved, slug, true);
    } catch (error) { status.textContent = error.message; }
    finally {
      for (const input of switches.values()) input.disabled = false;
      apply.disabled = !chosen().length;
    }
  };
  dialog('Мобильная адаптация страницы', [list, label, screens, apply, status]);
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => {
    root.classList.remove('geo-dialog');
    for (const {frame} of [before, after]) frame.removeAttribute('src');
  }, {once: true});
  before.frame.src = '/preview/' + project.id + '?' + new URLSearchParams({page: slug, version: project.revision});
  width.onchange();
  showAfter();
}

async function switchToAutoResponsive() {
  const panel = $('dialog');
  if (panel.open) {
    await new Promise(resolve => {
      panel.addEventListener('close', resolve, {once: true});
      panel.close();
    });
  }
  await openAutoResponsive();
}

$('auto-responsive').onclick = action(openAutoResponsive);
