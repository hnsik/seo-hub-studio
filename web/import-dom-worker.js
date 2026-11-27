/* Appended to the LinkeDOM worker before Chromium starts it. */
globalThis.addEventListener('message', async ({data: {input, token}}) => {
  const send = globalThis.postMessage.bind(globalThis);
  const execute = globalThis.eval;
  const makeBlob = globalThis.URL.createObjectURL.bind(globalThis.URL);
  const revokeBlob = globalThis.URL.revokeObjectURL.bind(globalThis.URL);
  const wait = globalThis.setTimeout.bind(globalThis);
  const Source = globalThis.Blob;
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
  for (const {code, module} of input.scripts) {
    try {
      if (module) {
        const url = makeBlob(new Source([code], {type: 'text/javascript'}));
        try { await import(url); }
        finally { revokeBlob(url); }
      } else execute(code);
    }
    catch (_) { errors += 1; }
  }
  try {
    imported.dispatchEvent(new constructors.Event('DOMContentLoaded'));
    view.dispatchEvent(new constructors.Event('load'));
  } catch (_) { errors += 1; }
  await new Promise(resolve => wait(resolve, 550));
  const changed = serialize() !== before;
  for (const script of imported.querySelectorAll('script')) script.remove();
  const html = serialize();
  send({token, html: html.length <= input.limit ? html : '', errors, changed});
}, {once: true});
