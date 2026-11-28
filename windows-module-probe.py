import os
import traceback
from unittest.mock import patch
from playwright.sync_api import sync_playwright
import import_dynamic
from site_screenshots import BrowserSession

app_capture = import_dynamic.run_worker
call = BrowserSession.call
send = BrowserSession.send

def traced_call(self, method, **arguments):
    try:
        result = call(self, method, **arguments)
    except Exception:
        print('CALL FAILED', method, flush=True)
        raise
    if method in ('Page.navigate', 'Runtime.evaluate'):
        result_text = str(result).replace('<', '[ LT ]')
        print('CALL', method, result_text[:1400], flush=True)
    return result

def traced_send(self, method, **arguments):
    if method.startswith('Fetch.'):
        print('SEND', method, {key: value for key, value in arguments.items() if key != 'body'}, flush=True)
    return send(self, method, **arguments)

with sync_playwright() as playwright:
    os.environ['STUDIO_CAPTURE_CHROMIUM'] = playwright.chromium.executable_path

html = '''<!doctype html><main></main><script type="module">
    export const title = await Promise.resolve("Queued fixture");
    document.querySelector("main").innerHTML = "<h1>" + title + "</h1><p>Queue result</p>";
</script>'''
plan = import_dynamic.collect_scripts(html, '')
print('CHROMIUM', os.environ['STUDIO_CAPTURE_CHROMIUM'], flush=True)
print('PLAN', plan.scripts, list(plan.modules), flush=True)
with patch.object(BrowserSession, 'call', traced_call), patch.object(BrowserSession, 'send', traced_send):
    try:
        output = app_capture(os.environ['STUDIO_CAPTURE_CHROMIUM'], html, '', plan)
        print('OUTPUT', output, flush=True)
    except Exception:
        traceback.print_exc()
        raise
    assert 'Queued fixture</h1>' in output.get('html', ''), 'Missing rendered module content'

count = 24
compiled = {
    f'/modules/{i}.js': (f'import {{value as next}} from "/modules/{i+1}.js";'
                         'export const value = await Promise.resolve(next + 1);').encode()
    for i in range(1, count - 1)
}
compiled[f'/modules/{count-1}.js'] = b'export const value = 1;'
compiled['/modules/0.js'] = b'\x20import {value} from "/modules/1.js"; document.querySelector("main").textContent = "Loaded " + value + " modules";'
plan = import_dynamic.ScriptPlan([{"module":"/modules/0.js"}], compiled, 0, 0)
output = app_capture(os.environ['STUDIO_CAPTURE_CHROMIUM'], '<html><body><main></main></body></html>', '', plan)
print('LARGE GRAPH', output, flush=True)
assert 'Loaded 23 modules' in output.get('html', ''), 'Missing rendered module graph'
