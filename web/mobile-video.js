'use strict';

function setBlockMedia(block, source) {
  if (source !== block.image) delete block.mobile_video;
  block.image = source;
}

function mobileVideoFields(block, page, project) {
  const original = block.image;
  const source = block.mobile_video || original;
  const isCurrent = () => state.project === project && activePage() === page &&
    page.blocks.includes(block) && block.image === original && (block.mobile_video || original) === source;
  async function apply(name) {
    if (!isCurrent()) throw Error('Исходное видео изменилось. Откройте настройки блока заново.');
    if (name && name !== original) block.mobile_video = name;
    else delete block.mobile_video;
    changed();
    if (block.id === state.selected && state.tab === 'responsive') fields();
    await save();
  }
  const upload = element('input');
  upload.type = 'file';
  upload.accept = 'video/mp4';
  upload.onchange = action(async () => {
    if (!upload.files.length) return;
    const asset = await api('media', upload.files[0], true);
    if (!asset.name.endsWith('.mp4')) throw Error('Выберите видео MP4.');
    await apply(asset.name);
  });
  const label = element('label', 'Загрузить MP4 для смартфона');
  label.append(upload);
  const items = [label];
  if (block.mobile_video) {
    const remove = element('button', 'Убрать мобильную копию видео');
    remove.onclick = action(() => apply(''));
    items.push(remove);
  }
  if (catalog.videoProcessing.available) {
    const optimize = element('button', 'Создать лёгкую копию видео');
    optimize.onclick = () => mobileVideoDialog(source, false, isCurrent, apply);
    items.push(optimize);
  } else {
    items.push(element('small', 'Для перекодирования установите FFmpeg и FFprobe и добавьте их в PATH.'));
  }
  return items;
}

function mobileVideoDialog(source, mute, isCurrent, use) {
  const {profiles, durationLimit} = catalog.videoProcessing;
  const label = element('label', 'Профиль видео');
  const profile = element('select');
  profile.add(new Option(`Сбалансированный · до ${profiles.balanced} px`, 'balanced'));
  profile.add(new Option(`Лёгкий · до ${profiles.light} px`, 'light'));
  label.append(profile);
  const generate = element('button', 'Сравнить MP4');
  const apply = element('button', 'Применить мобильную копию', 'primary');
  apply.disabled = true;
  const report = element('p');
  report.setAttribute('role', 'status');
  const comparison = element('div', undefined, 'video-comparison');
  comparison.hidden = true;
  function previewVideo(title, src) {
    const video = element('video');
    video.controls = video.playsInline = true;
    video.preload = 'none';
    video.muted = mute;
    video.setAttribute('aria-label', title);
    if (src) video.src = src;
    const wrapper = element('div');
    wrapper.append(element('span', title), video);
    comparison.append(wrapper);
    return video;
  }
  const original = previewVideo('Исходное видео', '/assets/' + source);
  const optimized = previewVideo('Мобильная копия', '');
  const controller = new AbortController();
  let candidate;
  let url;
  function clearPreview() {
    original.pause();
    optimized.pause();
    optimized.removeAttribute('src');
    optimized.load();
    if (url) URL.revokeObjectURL(url);
    url = undefined;
    candidate = undefined;
    apply.disabled = true;
    comparison.hidden = true;
  }
  $('dialog').addEventListener('close', () => { controller.abort(); clearPreview(); }, {once: true});
  profile.onchange = () => { clearPreview(); report.textContent = ''; };
  generate.onclick = async () => {
    clearPreview();
    profile.disabled = generate.disabled = true;
    report.textContent = 'Перекодируем видео на этом компьютере…';
    try {
      const response = await fetch('/api/mobile-video/optimize', {method: 'POST', signal: controller.signal,
        headers: {'X-Studio': '1', 'Content-Type': 'application/json'},
        body: JSON.stringify({source, profile: profile.value, mute})});
      if (!response.ok) throw Error((await response.json()).error);
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      if (blob.type !== 'video/mp4') throw Error('Сервер не вернул мобильный MP4.');
      const size = bytes => (bytes / 1024).toLocaleString('ru', {maximumFractionDigits: 1}) + ' КиБ';
      report.textContent = `${size(Number(response.headers.get('X-Studio-Original-Bytes')))} → ${size(blob.size)}`;
      url = URL.createObjectURL(blob);
      optimized.src = url;
      candidate = blob;
      comparison.hidden = false;
      apply.disabled = false;
    } catch (error) {
      if (!controller.signal.aborted) report.textContent = error.message;
    } finally {
      profile.disabled = generate.disabled = false;
    }
  };
  apply.onclick = async () => {
    if (!candidate || !isCurrent()) {
      report.textContent = 'Исходное видео изменилось. Откройте настройки блока заново.';
      return;
    }
    apply.disabled = profile.disabled = generate.disabled = true;
    try {
      const uploaded = await api('media', candidate, true);
      if (controller.signal.aborted) return;
      if (!isCurrent()) throw Error('Исходное видео изменилось. Откройте настройки блока заново.');
      await use(uploaded.name);
      if (!controller.signal.aborted) $('dialog').close();
    } catch (error) {
      if (!controller.signal.aborted) report.textContent = error.message;
    } finally {
      apply.disabled = !candidate;
      profile.disabled = generate.disabled = false;
    }
  };
  dialog('Мобильная копия видео', [label, element('small',
    `MP4 до 15 МБ и ${durationLimit} с. ${mute ? 'Копия фонового видео сохраняется без звука.' :
      'Первую звуковую дорожку копия сохраняет в моно.'}`), generate, report, comparison, apply]);
}
