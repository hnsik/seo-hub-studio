"""Measure an inert import snapshot without an open editor dialog."""
from html import escape

from import_capture import CAPTURE_POLICY, validate_measurements
from render import WEB
from site_screenshots import WORKER, browser_program, isolated_chromium


def collect(capture):
    program = browser_program()
    if not program:
        raise ValueError('Для замера оформления установите Chromium, Chrome или Microsoft Edge.')
    if not WORKER.acquire(timeout=25):
        raise ValueError('Chromium занят другим захватом. Повторите импорт.')
    try:
        _, html = capture.document.decode().split('>', 1)
        policy = escape(CAPTURE_POLICY, quote=True)
        document = f'<!doctype html><meta http-equiv="Content-Security-Policy" content="{policy}">' + html
        script = (WEB / 'import-measurements.js').read_text(encoding='utf-8')
        with isolated_chromium(program) as browser:
            browser.phase = 'замер оформления импорта'
            browser.call('Network.emulateNetworkConditions', offline=True, latency=0,
                         downloadThroughput=0, uploadThroughput=0)
            frame = browser.call('Page.getFrameTree')['frameTree']['frame']['id']
            browser.call('Page.setDocumentContent', frameId=frame, html=document)
            evaluate = f'(() => {{ {script}\n return captureProfiles; }})()'
            sizes = browser.call('Runtime.evaluate', expression=evaluate, returnByValue=True)['result']['value']
            expression = f'''(async () => {{ {script}
                if (document.readyState !== 'complete') {{
                    await new Promise(resolve => addEventListener('load', resolve, {{once: true}}));
                }}
                await new Promise(resolve => requestAnimationFrame(resolve));
                return sourceMeasurements(document);
            }})()'''
            measurements = {}
            for device, width, height in sizes:
                browser.call('Emulation.setDeviceMetricsOverride', width=width, height=height,
                             deviceScaleFactor=1, mobile=False)
                reply = browser.call('Runtime.evaluate', expression=expression, awaitPromise=True, returnByValue=True)
                if 'exceptionDetails' in reply:
                    raise ValueError('Chromium не измерил оформление исходного макета.')
                measurements[device] = reply.get('result', {}).get('value')
        return validate_measurements(measurements, capture.probes)
    finally:
        WORKER.release()
