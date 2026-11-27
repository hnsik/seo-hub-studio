/* Appended to the LinkeDOM worker before Chromium starts it. */
globalThis.addEventListener('message', async ({data: {input, token}}) => {
  const send = globalThis.postMessage.bind(globalThis);
  const execute = globalThis.eval;
  const pause = new Promise(resolve => setTimeout(resolve, 550));
  const {parseHTML, ...constructors} = studioVirtualDOM;
  const globals = input.source ? {location: new URL(input.source)} : null;
  let view = parseHTML(input.html, globals);
  if (view.document.documentElement?.localName !== 'html') {
    view = parseHTML('<!doctype html><html><body>' + input.html + '</body></html>', globals);
  }
  const {document: imported} = view;
  const serialize = imported.toString.bind(imported);
  const before = serialize();
  Object.assign(globalThis, constructors, {document: imported, window: view,
    MutationObserver: view.MutationObserver, customElements: view.customElements});
  let errors = 0;
  for (const code of input.scripts) {
    try { execute(code); }
    catch (_) { errors += 1; }
  }
  try {
    imported.dispatchEvent(new constructors.Event('DOMContentLoaded'));
    view.dispatchEvent(new constructors.Event('load'));
  } catch (_) { errors += 1; }
  await pause;
  const changed = serialize() !== before;
  for (const script of imported.querySelectorAll('script')) script.remove();
  const html = serialize();
  send({token, html: html.length <= input.limit ? html : '', errors, changed});
}, {once: true});
