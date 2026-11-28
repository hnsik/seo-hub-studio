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
