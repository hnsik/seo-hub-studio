/* Link preloaded ES modules without browser navigation or resource requests. */
function studioModuleLoader(entries) {
  const root = 'https://seo-studio-import.invalid/';
  const modules = new Map(Object.entries(entries).map(([path, body]) => [new URL(path, root).href, body]));
  const transform = globalThis.Babel.transform;
  const loader = new globalThis.System.constructor();
  const compile = globalThis.Function;
  delete globalThis.Babel;
  delete globalThis.System;

  loader.resolve = (specifier, parent = root) => {
    const address = new URL(specifier, parent).href;
    if (!modules.has(address)) throw new TypeError('Module outside the saved graph');
    return address;
  };
  loader.instantiate = (address) => {
    const source = modules.get(address);
    const program = transform(source, {
      sourceType: 'module', babelrc: false, configFile: false, compact: true,
      plugins: ['transform-dynamic-import', 'transform-modules-systemjs'],
    }).code;
    let registration;
    const api = Object.freeze({register: (dependencies, declaration) => { registration = [dependencies, declaration]; }});
    new compile('System', program)(api);
    return registration;
  };
  return (specifier) => loader.import(specifier);
}
