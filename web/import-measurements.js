'use strict';

const captureProfiles = [['mobile', 390, 844], ['tablet', 768, 1024], ['desktop', 1366, 900]];
const captureText = ['color', 'font-family', 'font-size', 'font-weight', 'letter-spacing', 'text-align'];
const captureBlock = ['background-color', 'background-image', 'border-radius', 'padding-block', 'padding-inline',
  'max-width', 'display', 'gap', 'align-items', 'flex-direction'];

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
  return Object.fromEntries([...doc.querySelectorAll('body, [data-studio-probe]')].map(node => {
    const computed = view.getComputedStyle(node);
    const properties = node.matches('body') ? ['background-color', 'color', 'font-family']
      : node.matches('section,article,aside,header,footer,nav,div,figure') ? [...captureText, ...captureBlock] : captureText;
    const declarations = properties.map(name => {
      if (node === doc.body && name === 'background-color') return [name, canvasBackground(doc, computed, context)];
      const value = computed.getPropertyValue(name);
      return [name, name === 'color' || name === 'background-color' ? measuredColor(value) : value];
    });
    const fontSize = parseFloat(computed.fontSize);
    if (!node.matches('body') && computed.lineHeight.endsWith('px') && fontSize > 0) {
      declarations.push(['line-height', Math.round(parseFloat(computed.lineHeight) / fontSize * 100) + '%']);
    }
    if (computed.display === 'none' && !properties.includes('display')) declarations.push(['display', 'none']);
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
