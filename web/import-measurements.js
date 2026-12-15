'use strict';

const captureProfiles = [['mobile', 390, 844], ['tablet', 768, 1024], ['desktop', 1366, 900]];
const captureText = ['color', 'font-family', 'font-size', 'font-weight', 'letter-spacing', 'text-align'];
const captureBlock = ['background-color', 'background-image', 'border-radius', 'padding-block', 'padding-inline',
  'max-width', 'min-height', 'border-width', 'border-color', 'display', 'gap', 'align-items', 'flex-direction'];

function canvasBackground(doc, bodyStyle, context) {
  const view = doc.defaultView;
  const sample = doc.createElement('span');
  sample.style.setProperty('color', 'Canvas', 'important');
  sample.style.setProperty('display', 'none', 'important');
  doc.body.appendChild(sample);
  const systemCanvas = view.getComputedStyle(sample).color;
  sample.remove();
  context.clearRect(0, 0, 1, 1);
  for (const color of [systemCanvas, view.getComputedStyle(doc.documentElement).backgroundColor, bodyStyle.backgroundColor]) {
    context.fillStyle = color;
    context.fillRect(0, 0, 1, 1);
  }
  const [red, green, blue] = context.getImageData(0, 0, 1, 1).data;
  return `rgb(${red}, ${green}, ${blue})`;
}

// Keep a side illustration separate from the text. Only accept a rectangle
// touching three edges, with the heading wholly in the remaining space.
function leadPanel(box, heading) {
  const rect = box.getBoundingClientRect();
  const title = heading.getBoundingClientRect();
  if (!rect.width || !rect.height || !title.width) return [];
  for (const node of box.querySelectorAll('figure')) {
    const art = node.getBoundingClientRect();
    const style = node.ownerDocument.defaultView.getComputedStyle(node);
    if (!art.width || !art.height || style.visibility !== 'visible' || style.opacity === '0') continue;
    const fill = style.backgroundImage === 'none' ? style.backgroundColor : style.backgroundImage;
    if (!/^(?:rgb\(|linear-gradient\()/.test(fill)) continue;
    const near = edge => Math.abs(art[edge] - rect[edge]) <= 5;
    const width = Math.round(100 * art.width / rect.width);
    const height = Math.round(art.height);
    let edge, size;
    if (near('top') && near('bottom') && width >= 15 && width <= 75) {
      size = width;
      if (near('right') && title.right <= art.left + 5) edge = 'right';
      if (near('left') && title.left >= art.right - 5) edge = 'left';
    } else if (near('left') && near('right') && height >= 60 && height <= 800) {
      size = height;
      if (near('bottom') && title.bottom <= art.top + 5) edge = 'bottom';
      if (near('top') && title.top >= art.bottom - 5) edge = 'top';
    }
    if (edge) return [['--studio-panel-edge', edge], ['--studio-panel-size', String(size)], ['--studio-panel-fill', fill]];
  }
  return [];
}

function sourceMeasurements(doc) {
  const view = doc.defaultView;
  const canvas = doc.createElement('canvas');
  canvas.width = canvas.height = 1;
  const context = canvas.getContext('2d');
  function measuredColor(value) {
    if (!value || value.startsWith('rgb(') || value.startsWith('rgba(')) return value;
    context.clearRect(0, 0, 1, 1);
    context.fillStyle = value;
    context.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = context.getImageData(0, 0, 1, 1).data;
    return a === 255 ? `rgb(${r}, ${g}, ${b})` : value;
  }
  const heading = doc.querySelector('h1[data-studio-probe]');
  const leadBox = heading?.closest('section,header') || heading?.closest('[class~="hero"],[id="hero"],[class*="hero-"],[class*="-hero"]');
  const intro = leadBox && [...leadBox.querySelectorAll('p')].find(p =>
    (heading.compareDocumentPosition(p) & 4) && p.textContent.trim() && !p.id && p.getClientRects().length && view.getComputedStyle(p).visibility === 'visible');
  return Object.fromEntries([...doc.querySelectorAll('body, [data-studio-probe]')].map(node => {
    const computed = view.getComputedStyle(node);
    const properties = node.matches('body') ? ['background-color', 'color', 'font-family']
      : node.matches('section,article,aside,header,footer,nav,div,figure,main') ? [...captureText, ...captureBlock] : captureText;
    const declarations = properties.map(name => {
      if (node === doc.body && name === 'background-color') return [name, canvasBackground(doc, computed, context)];
      const value = computed.getPropertyValue(name);
      return [name, name === 'color' || name === 'background-color' ? measuredColor(value) : value];
    });
    const fontSize = parseFloat(computed.fontSize);
    if (!node.matches('body') && computed.lineHeight.endsWith('px') && fontSize > 0) {
      declarations.push(['line-height', Math.round(parseFloat(computed.lineHeight) / fontSize * 100) + '%']);
    }
    if (!node.getClientRects().length || computed.visibility === 'hidden') {
      declarations.push(['display', 'none']);
    }
    if (node === heading) {
      if (leadBox) declarations.push(...leadPanel(leadBox, node));
      // Keep the first screen flexible when text wraps or the user changes a font.
      const height = (leadBox || node).getBoundingClientRect().height;
      if (height > 0) declarations.push(['min-height', Math.min(800, Math.ceil(height)) + 'px']);
      const size = Math.round(fontSize);
      if (size > 96) declarations.push(['font-size', '96px']);
    }
    if (node === intro) declarations.push(['--studio-intro', '1']);
    if (node.matches('header')) {
      const height = Math.ceil(node.getBoundingClientRect().height);
      if (height > 0 && height <= 240) declarations.push(['min-height', height + 'px']);
    }
    if (computed.display === 'grid') {
      const tracks = computed.gridTemplateColumns.trim().split(/\s+/);
      const values = tracks.map(value => /^\d+(?:\.\d+)?px$/.test(value) ? Number.parseFloat(value) : NaN);
      if (values.length <= 4 && values.every(value => value > 0 && Math.abs(value - values[0]) < 2)) {
        declarations.push(['grid-template-columns', values.map(() => '1fr').join(' ')]);
      } else if (computed.gridTemplateColumns !== 'none') {
        declarations.push(['grid-template-columns', 'unsupported']);
      }
    }
    return [node.dataset.studioProbe || 'document-body', declarations.filter(([, value]) =>
      value && value.length <= 200 && !/[;{}]/.test(value)).map(([name, value]) => name + ':' + value).join(';')];
  }));
}
