'use strict';

const comparisonDialog = $('comparison-dialog');
const comparisonBody = $('comparison-body');
const comparisonDevices = [['Десктоп', '1366'], ['Планшет', '768'], ['Смартфон', '390']];
$('comparison-close').onclick = () => comparisonDialog.close();

function comparisonSelect(label, choices) {
  const field = element('label', label);
  const input = element('select');
  input.setAttribute('aria-label', label);
  input.replaceChildren(...choices.map(([text, value]) => new Option(text, value)));
  field.append(input);
  return {field, input};
}

function openComparison(title, items, cleanup = () => {}) {
  $('comparison-title').textContent = title;
  comparisonBody.replaceChildren(...items);
  comparisonDialog.addEventListener('close', () => {
    cleanup();
    comparisonBody.replaceChildren();
  }, {once: true});
  comparisonDialog.showModal();
}

function compareVersions(project, version, historicalPages) {
  const currentPages = new Map((project.pages ?? []).map((page) => [page.slug, page.name]));
  const previousPages = new Map(historicalPages.map((page) => [page.slug, page.name]));
  const pages = new Map([...previousPages, ...currentPages]);
  const pageChoice = comparisonSelect('Страница', [['Главная', ''], ...Array.from(pages, ([slug, name]) => [name, slug])]);
  pageChoice.input.value = pages.has(state.slug) ? state.slug : '';
  const device = comparisonSelect('Профиль', comparisonDevices);
  device.input.value = targetWidth < 600 ? '390' : targetWidth < 1024 ? '768' : '1366';
  const controls = element('div', undefined, 'comparison-controls');
  controls.append(pageChoice.field, device.field);
  const grid = element('div', undefined, 'comparison-grid');
  const panels = [[`Версия ${version}`, previousPages, version],
    [`Текущая версия ${project.revision}`, currentPages, project.revision]].map(([title, available, revision]) => {
    const panel = element('section');
    const holder = element('div', undefined, 'comparison-viewport');
    const frame = element('iframe');
    frame.title = title;
    frame.setAttribute('sandbox', 'allow-scripts');
    panel.append(element('h3', title), holder);
    grid.append(panel);
    return {holder, frame, available, revision};
  });

  const fit = () => {
    const width = Number(device.input.value);
    for (const {holder, frame} of panels) {
      frame.style.width = width + 'px';
      const scale = Math.min(1, holder.clientWidth / width);
      frame.style.zoom = scale;
      frame.style.height = Math.max(490, 420 / (scale || 1)) + 'px';
    }
  };

  function updatePages() {
    const slug = pageChoice.input.value;
    for (const {holder, frame, available, revision} of panels) {
      if (slug && !available.has(slug)) {
        holder.replaceChildren(element('p', 'В этой версии страницы нет.'));
        continue;
      }
      const query = new URLSearchParams({page: slug, version: revision});
      frame.src = '/preview/' + project.id + '?' + query;
      holder.replaceChildren(frame);
    }
    fit();
  }

  const observer = new ResizeObserver(fit);
  observer.observe(grid);
  device.input.onchange = fit;
  pageChoice.input.onchange = updatePages;
  openComparison('Сравнение версий проекта', [controls, grid], () => observer.disconnect());
  updatePages();
}

function compareImages(token, initialWidth = '1366') {
  const device = comparisonSelect('Профиль снимков', comparisonDevices);
  device.input.value = initialWidth;
  const mode = comparisonSelect('Режим', [['Рядом', 'side'], ['Наложение', 'overlay'], ['Различия', 'difference']]);
  const opacity = element('label', 'Прозрачность верхнего снимка');
  const slider = element('input');
  Object.assign(slider, {type: 'range', min: 0, max: 100, value: 50});
  opacity.append(slider);
  const controls = element('div', undefined, 'comparison-controls');
  controls.append(device.field, mode.field, opacity);
  const capture = token ? element('button', 'Снять PNG выбранного профиля') : null;
  const batch = element('button', 'Снять все профили');
  const exportReport = element('button', 'Скачать сравнение CSV');
  if (capture) controls.append(capture, batch);
  controls.append(exportReport);
  const notice = element('p');
  notice.setAttribute('role', 'status');
  const grid = element('div', undefined, 'comparison-grid');
  const stacked = element('canvas');
  stacked.setAttribute('role', 'img');
  const profiles = new Map(comparisonDevices.map(([, value]) => [value, [null, null]]));
  const measuredDifferences = new Map();
  const names = ['Исходный сайт', 'Реконструированный сайт'];
  let closed = false;
  let capturing = false;
  let loading = 0;

  function syncButtons() {
    if (capture) capture.disabled = batch.disabled = capturing || loading > 0;
    exportReport.disabled = capturing || loading > 0 || !measuredDifferences.size;
  }

  exportReport.onclick = () => {
    const lines = ['profile,width,height,different,total,percent,above16,mean_channel_error'];
    for (const [label, width] of comparisonDevices) {
      const stats = measuredDifferences.get(width);
      if (!stats) continue;
      const {bitmap} = profiles.get(width)[0];
      lines.push([label, bitmap.width, bitmap.height, stats.different, stats.total,
        (100 * stats.different / stats.total).toFixed(3), stats.above16, stats.mean].join(','));
    }
    const link = element('a');
    link.href = URL.createObjectURL(new Blob(['\uFEFF', lines.join('\r\n')], {type: 'text/csv;charset=utf-8'}));
    link.download = 'visual-comparison.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };

  function replace(items, index, entry) {
    items[index]?.bitmap.close();
    items[index] = entry;
  }

  const slots = names.map((name, index) => {
    const label = element('label', name);
    const input = element('input');
    input.type = 'file';
    input.accept = 'image/png,image/jpeg,image/webp';
    const info = element('span');
    const canvas = element('canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', 'Снимок — ' + name);
    const panel = element('section');
    const download = element('button', 'Скачать снимок · ' + name);
    download.hidden = true;
    download.onclick = () => {
      const item = profiles.get(device.input.value)[index];
      if (!item) return;
      const url = URL.createObjectURL(item.blob);
      const link = element('a');
      link.href = url;
      link.download = item.name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    };
    label.append(input);
    panel.append(label, info, canvas, download);
    grid.append(panel);
    input.onchange = async () => {
      const file = input.files[0];
      input.value = '';
      if (!file) return;
      const activeDevice = device.input.value;
      const selected = profiles.get(activeDevice);
      loading++;
      syncButtons();
      input.disabled = true;
      let bitmap;
      try {
        if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 16 * 1024 * 1024) {
          throw Error('Выберите PNG, JPEG или WebP размером до 16 МиБ.');
        }
        bitmap = await createImageBitmap(file);
        if (bitmap.width > 4096 || bitmap.height > 4096 || bitmap.width * bitmap.height > 8_000_000) {
          throw Error('Уменьшите снимок до 4096 px по каждой стороне и 8 мегапикселей.');
        }
        if (closed) return;
        replace(selected, index, {bitmap, name: file.name, blob: file});
        measuredDifferences.delete(activeDevice);
        bitmap = null;
        update();
      } catch (error) {
        if (!closed) notice.textContent = error.message;
      } finally {
        bitmap?.close();
        loading--;
        input.disabled = capturing;
        syncButtons();
      }
    };
    return {canvas, info, input, download};
  });

  function paint(canvas, bitmap) {
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const context = canvas.getContext('2d');
    context.fillStyle = '#fff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0);
    return context;
  }

  function update() {
    const items = profiles.get(device.input.value);
    const [original, reconstructed] = items.map((item) => item?.bitmap);
    const sameSize = original && reconstructed && original.width === reconstructed.width &&
      original.height === reconstructed.height;
    const stackedMode = mode.input.value !== 'side';
    const combined = stackedMode && sameSize;
    opacity.hidden = mode.input.value !== 'overlay';
    slider.disabled = !combined;
    stacked.hidden = !combined;
    slots.forEach(({info, canvas, download}, index) => {
      const item = items[index];
      info.textContent = item ? `${item.name} · ${item.bitmap.width} × ${item.bitmap.height} px` : '';
      download.hidden = !item;
      canvas.hidden = Boolean(combined) || !item;
      if (!canvas.hidden) paint(canvas, item.bitmap);
      else if (canvas.width) canvas.width = 0;
    });
    let difference = '';
    if (!stacked.hidden) {
      const context = paint(stacked, original);
      stacked.setAttribute('aria-label', mode.input.value === 'overlay' ? 'Наложение снимков' : 'Различия снимков');
      const layer = document.createElement('canvas');
      paint(layer, reconstructed);
      if (mode.input.value === 'overlay') {
        context.globalAlpha = Number(slider.value) / 100;
      } else {
        context.globalCompositeOperation = 'difference';
      }
      context.drawImage(layer, 0, 0);
      if (mode.input.value === 'difference') {
        let measurement = measuredDifferences.get(device.input.value);
        if (!measurement) {
          const pixels = context.getImageData(0, 0, stacked.width, stacked.height).data;
          let different = 0;
          let above16 = 0;
          let sum = 0;
          for (let offset = 0; offset < pixels.length; offset += 4) {
            const max = Math.max(pixels[offset], pixels[offset + 1], pixels[offset + 2]);
            if (max) different++;
            if (max > 16) above16++;
            sum += pixels[offset] + pixels[offset + 1] + pixels[offset + 2];
          }
          const total = pixels.length / 4;
          measurement = {different, total, above16, mean: Number((sum / (3 * total)).toFixed(3))};
          measuredDifferences.set(device.input.value, measurement);
        }
        difference = `Различаются ${measurement.different.toLocaleString('ru')} из ${measurement.total.toLocaleString('ru')} пикселей.`;
        difference += ` Разница больше 16 из 255 хотя бы в одном канале у ${measurement.above16.toLocaleString('ru')} пикселей.`;
        difference += ` Среднее отклонение канала RGB — ${measurement.mean.toLocaleString('ru')} из 255.`;
      }
    } else if (stacked.width) {
      stacked.width = 0;
    }
    syncButtons();
    notice.textContent = capturing ? 'Создаём два PNG в Chromium…'
      : !original || !reconstructed ? 'Добавьте два снимка для выбранного профиля.'
      : !sameSize && stackedMode ? 'Для наложения и различий нужны снимки одинакового размера.'
      : difference ? 'Чёрные пиксели совпадают. ' + difference : '';
  }

  async function captureProfile(width) {
    const target = profiles.get(width);
    const prepared = [];
    try {
      const pair = await api('import-capture/screenshots', {token, width: Number(width)});
      if (closed) return;
      for (const [index, data] of [pair.original, pair.reconstructed].entries()) {
        const blob = new Blob([Uint8Array.from(atob(data), key => key.charCodeAt(0))], {type: 'image/png'});
        const bitmap = await createImageBitmap(blob);
        prepared.push({bitmap, blob, name: `studio-${index ? 'project' : 'source'}-${width}.png`});
        if (bitmap.width !== pair.width || bitmap.height !== pair.height) throw Error('Размер полученного PNG неверен.');
      }
      if (!closed) {
        prepared.splice(0).forEach((entry, index) => replace(target, index, entry));
        measuredDifferences.set(width, pair.difference);
      }
    } finally {
      for (const entry of prepared) entry.bitmap.close();
    }
  }

  async function takeScreenshots(widths) {
    if (capturing || loading) return;
    capturing = device.input.disabled = true;
    slots.forEach(({input}) => { input.disabled = true; });
    update();
    const failures = [];
    try {
      for (const width of widths) {
        if (closed) break;
        notice.textContent = 'Создаём снимки для ширины ' + width + ' px…';
        try {
          await captureProfile(width);
        } catch (error) {
          const retained = measuredDifferences.has(width) ? ' Сохранён предыдущий результат.' : '';
          failures.push(width + ' px — ' + error.message + retained);
        }
      }
    } finally {
      capturing = device.input.disabled = false;
      slots.forEach(({input}) => { input.disabled = false; });
      if (!closed) {
        update();
        if (failures.length) notice.textContent = failures.join(' ');
        else if (widths.length > 1) notice.textContent += ' Готово профилей: ' + widths.length + '.';
      }
    }
  }

  if (capture) capture.onclick = () => takeScreenshots([device.input.value]);
  batch.onclick = () => takeScreenshots([...profiles.keys()]);
  device.input.onchange = mode.input.onchange = slider.oninput = update;
  openComparison(token ? 'PNG-снимки после импорта' : 'Визуальное сравнение сайтов', [controls, notice, grid, stacked], () => {
    closed = true;
    for (const items of profiles.values()) for (const item of items) item?.bitmap.close();
  });
  update();
  if (capture) takeScreenshots([device.input.value]);
}

$('visual-comparison').onclick = () => compareImages();
