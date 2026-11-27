'use strict';

$('desktop-updates').onclick = action(async () => {
  let saved = await api('updates/status');
  const current = element('p', 'Установленная версия · ' + saved.installed_version);
  const access = element('input');
  access.type = 'password';
  access.autocomplete = 'off';
  access.maxLength = 1024;
  const check = element('button', 'Проверить выпуск', 'primary');
  const label = element('label', 'Токен GitHub с правом чтения выпусков');
  label.append(access);
  const release = element('section');
  const status = element('p');
  status.setAttribute('role', 'status');
  const stages = {available: 'Подпись опубликованного выпуска подтверждена.', current: 'Установленная версия актуальна.',
    no_release: 'В канале GitHub пока нет опубликованного стабильного выпуска.'};

  function screen() {
    release.replaceChildren();
    check.disabled = !saved.configured;
    access.disabled = !saved.configured;
    if (!saved.configured) {
      release.append(element('p', 'В этой сборке отсутствует открытый ключ канала обновления.'));
      return;
    }
    if (!saved.release) return;
    const candidate = saved.release;
    const changes = element('ul');
    changes.append(...candidate.changes.map((line) => element('li', line)));
    const confirm = element('input');
    const confirmLabel = element('label', 'Подтвердите номер выпуска');
    confirm.placeholder = candidate.version;
    confirmLabel.append(confirm);
    const prepare = element('button', 'Подготовить установщик и копию профиля');
    prepare.disabled = true;
    function enablePrepare() {
      prepare.disabled = check.disabled || confirm.value.trim() !== candidate.version || !access.value.trim();
    }
    access.oninput = confirm.oninput = enablePrepare;
    release.append(element('h3', 'Версия ' + candidate.version), changes,
      element('p', 'Коммит сборки · ' + candidate.source), confirmLabel, prepare);
    if (saved.package) {
      release.append(element('h3', 'Подготовленный пакет'),
        element('p', 'Установщик · ' + saved.package.installer),
        element('p', 'Копия профиля · ' + saved.package.profile),
        element('p', 'Создана · ' + new Date(saved.package.prepared).toLocaleString('ru')));
    }
    prepare.onclick = async () => {
      check.disabled = prepare.disabled = confirm.disabled = access.disabled = true;
      try {
        status.textContent = 'Загружаем установщик и создаём копию профиля…';
        saved = await api('updates/prepare', {
          token: access.value.trim(), confirm: confirm.value.trim(), identity: candidate.identity
        });
        status.textContent = 'Установщик проверен. Копия профиля сохранена.';
        access.value = '';
        screen();
      } catch (error) {
        status.textContent = error.message;
      } finally {
        check.disabled = confirm.disabled = access.disabled = false;
        enablePrepare();
      }
    };
  }

  check.onclick = async () => {
    check.disabled = access.disabled = true;
    access.oninput?.();
    try {
      status.textContent = 'Проверяем последнюю стабильную версию GitHub…';
      saved = await api('updates/check', {token: access.value.trim()});
      status.textContent = stages[saved.state];
      screen();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      check.disabled = access.disabled = false;
      access.oninput?.();
    }
  };

  screen();
  dialog('Обновления Studio', [current, label, check, status, release]);
  $('dialog').addEventListener('close', () => { access.value = ''; }, {once: true});
});
