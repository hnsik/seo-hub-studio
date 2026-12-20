from base64 import b64encode
import os
from time import monotonic, sleep
from urllib.parse import quote
import site_screenshots as capture
import performance_audit as audit

body = b'<!doctype html><meta charset=utf-8><h1>Measured heading</h1>'
data = 'data:text/html;base64,' + b64encode(body).decode()
script = "URL.createObjectURL(new Blob(['<!doctype html><h1>Measured heading</h1>'],{type:'text/html'}))"
for mode in ('data', 'blob', 'document', 'fetch'):
    try:
        with capture.isolated_chromium(capture.browser_program()) as b:
            b.deadline = monotonic()+10
            def send(cmd, **payload):
                b.phase = mode+' '+cmd
                print(mode,cmd,flush=True)
                result = b.call(cmd, **payload)
                return result
            send('Page.enable')
            send('Page.bringToFront')
            send('Emulation.setFocusEmulationEnabled', enabled=True)
            send('Emulation.setDeviceMetricsOverride',width=390,height=844,deviceScaleFactor=1,mobile=True)
            send('Page.addScriptToEvaluateOnNewDocument', source=audit.OBSERVERS)
            if mode == 'document':
                frame = send('Page.getFrameTree')['frameTree']['frame']['id']
                b.set_document_content(frame,body.decode())
            else:
                target=data
                if mode=='blob':
                    target=send('Runtime.evaluate',expression=script,returnByValue=True)['result']['value']
                if mode=='fetch':
                    target='https://studio.invalid/index.html'
                    audit.intercept(b,{target:capture.Resource(body,'text/html')})
                r=send('Page.navigate', url=target)
                print(mode, r)
            sleep(1)
            result = send('Runtime.evaluate',returnByValue=True,expression="""[document.readyState,location.protocol,
                document.querySelector('h1')?.textContent,performance.getEntriesByType('navigation')[0]?.loadEventEnd,
                performance.getEntriesByType('paint').map(x=>x.startTime),window.__studioMeasurement]""")
            print(mode,result)
    except Exception as exc:
        print(mode,type(exc).__name__,str(exc)[:240])
