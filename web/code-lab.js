'use strict';

const siteOrigin = new URL(window.location.href).origin;
const send = (message) => window.parent.postMessage(message, siteOrigin);

function validateCss(css) {
  const stack = [];
  const pairs = {'{': '}', '[': ']', '(': ')'};
  let quote = '';
  for (let index = 0; index < css.length; index++) {
    const char = css[index];
    if (char === '\\') { index++; continue; }
    if (quote) {
      if (char === quote) quote = '';
      continue;
    }
    if (char === '"' || char === "'") { quote = char; continue; }
    if (char === '/' && css[index + 1] === '*') {
      const end = css.indexOf('*/', index + 2);
      if (end === -1) return 'CSS · Закройте комментарий.';
      index = end + 1;
      continue;
    }
    if (char in pairs) stack.push(pairs[char]);
    if ('}])'.includes(char) && char !== stack.pop()) return 'CSS · Проверьте закрывающую скобку.';
  }
  if (quote || stack.length) return 'CSS · Закройте строку или скобки.';
  if (css.replace(/\/\*[\s\S]*?\*\//g, '').trim()) {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(css);
    if (!sheet.cssRules.length) return 'CSS · Браузер не распознал правила.';
  }
  return '';
}

window.navigation?.addEventListener('navigate', (event) => {
  if (event.cancelable) event.preventDefault();
});

function paintPage(context) {
  const page = new DOMParser().parseFromString(context.html, 'text/html');
  page.querySelectorAll('script, iframe, source, video').forEach(node => node.remove());
  for (const image of page.body.querySelectorAll('img')) {
    const encoded = context.images[image.getAttribute('src')];
    image.removeAttribute('srcset');
    if (encoded) image.src = encoded;
    else image.removeAttribute('src');
  }
  document.head.querySelector('style').remove();
  const siteCss = document.createElement('style');
  siteCss.textContent = [context.stylesheet, ...Array.from(page.head.querySelectorAll('style'), rule => rule.textContent)]
    .join('\n').replace(/\/assets\/[a-zA-Z0-9_.-]+/g, name => context.images[name] ?? name);
  document.head.append(siteCss);
  document.documentElement.lang = page.documentElement.lang;
  document.documentElement.dir = page.documentElement.dir;
  document.body.className = page.body.className;
  document.body.replaceChildren(...page.body.childNodes);
}

function receive(event) {
  if (event.source !== window.parent || event.origin !== siteOrigin || event.data?.type !== 'code-fragment') return;
  window.removeEventListener('message', receive);
  const {html, css, js, run} = event.data;
  const errors = [];
  const styleError = validateCss(css);
  if (styleError) errors.push(styleError);
  let script;
  try { script = new Function(js); }
  catch (error) { errors.push('JavaScript · ' + error.message); }
  if (event.data.document) paintPage(event.data.document);
  else document.querySelector('main').innerHTML = html;
  if (!styleError) {
    const style = document.createElement('style');
    style.textContent = css;
    document.head.append(style);
  }
  if (run && !errors.length) {
    window.addEventListener('error', (error) => send({type: 'code-runtime', message: String(error.message).slice(0, 300)}));
    window.addEventListener('unhandledrejection', (error) =>
      send({type: 'code-runtime', message: String(error.reason).slice(0, 300)}));
    try { script(); }
    catch (error) { errors.push('JavaScript · ' + String(error).slice(0, 300)); }
  }
  send({type: 'code-result', errors});
}
window.addEventListener('message', receive);
send({type: 'code-ready'});
