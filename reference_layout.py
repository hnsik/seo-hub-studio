"""Inspect one inert competitor document at three widths, without running page scripts."""
from base64 import b64decode
from struct import unpack

import import_capture
import site_screenshots as photos

# Executed by DevTools against the sanitized document only. Return counters and
# positions, never the page text, form values, identifiers or live DOM nodes.
PROBE = r"""(() => {
  const root = document.documentElement;
  const width = root.clientWidth, height = innerHeight;
  const nodes = document.querySelectorAll('p,li,small,blockquote,figcaption,h1,h2,h3,h4,h5,h6,a[href],button,summary,td,th,img');
  const body = getComputedStyle(document.body || root);
  const title = document.querySelector('h1');
  const result = {
    font: body.fontFamily.split(',')[0].trim().slice(0, 80),
    background: body.backgroundColor.slice(0, 64), color: body.color.slice(0, 64),
    title_size: title ? Math.round(parseFloat(getComputedStyle(title).fontSize)*10)/10 : null,
    scroll_width: root.scrollWidth, viewport: width, overflow: Math.max(0, root.scrollWidth - width),
    texts: 0, small: 0, targets: 0, small_targets: 0, covered: 0, wide_images: 0,
    visible_headings: 0, hidden_headings: 0, truncated: nodes.length > 1600, examples: []
  };
  const sample = (kind, tag, rect, value) => {
    if (result.examples.length < 12)
      result.examples.push({kind, tag, x: Math.round(rect.x), y: Math.round(rect.y), value});
  };
  for (let i = 0; i < Math.min(1600, nodes.length); i++) {
    const node = nodes[i], tag = node.localName;
    const heading = /^h[1-6]$/.test(tag);
    const rect = node.getBoundingClientRect(), style = getComputedStyle(node);
    if (rect.width < 1 || rect.height < 1 || style.visibility !== 'visible' ||
        !node.checkVisibility({opacityProperty:true,visibilityProperty:true})) {
      if (heading) result.hidden_headings++;
      continue;
    }
    if (tag === 'img') {
      if (rect.width > width + 1) {
        result.wide_images++;
        sample('image', tag, rect, Math.round(rect.width));
      }
      continue;
    }
    if (heading) result.visible_headings++;
    const control = ['a','button','summary'].includes(tag);
    const inline = tag === 'a' && !!node.closest('p,blockquote,figcaption,td') && style.display === 'inline';
    if (control && !inline && !node.disabled && style.pointerEvents !== 'none') {
      result.targets++;
      const minimum = Math.min(rect.width, rect.height);
      if (minimum < 44) {
        result.small_targets++;
        sample('target', tag, rect, Math.floor(minimum));
      }
      const x = rect.left + rect.width/2, y = rect.top + rect.height/2;
      if (x >= 0 && x < width && y >= 0 && y < height) {
        const top = document.elementFromPoint(x, y);
        if (top && !node.contains(top)) {
          result.covered++;
          sample('covered', tag, rect, 1);
        }
      }
    }
    if (!node.textContent.trim()) continue;
    const size = parseFloat(style.fontSize);
    result.texts++;
    if (size < 14) {
      result.small++;
      sample('text', tag, rect, Math.round(size * 10) / 10);
    }
  }
  return result;
})()"""


def measurements(browser):
    profiles = []
    for width, height in photos.PROFILES.items():
        browser.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=False)
        reply = browser.call('Runtime.evaluate', expression=PROBE, returnByValue=True)
        result = reply.get('result', {}).get('value')
        if 'exceptionDetails' in reply or not isinstance(result, dict) or not result.get('viewport'):
            raise ValueError('Измерение страницы прервано.')
        profiles.append(dict(result, width=width, height=height))
    return profiles


def frame(payload, width, height):
    data = b64decode(payload, validate=True)
    if (len(data) < 33 or data[:8] != b'\x89PNG\r\n\x1a\n' or data[12:16] != b'IHDR'
            or unpack('>II', data[16:24]) != (width, height) or not data.endswith(b'IEND\xaeB`\x82')):
        raise ValueError('Получен неполный кадр.')
    return data


def capture_image(html, width, *, stylesheet_origin=''):
    """Retry the browser once. Preparing the inert document (including CSS) is never retried."""
    if type(width) is not int or width not in photos.PROFILES:
        raise ValueError('Неизвестная ширина снимка.')
    if not photos.WORKER.acquire(blocking=False):
        return dict(unavailable=True, reason='busy', attempts=0), None
    try:
        program = photos.browser_program()
        if not program:
            return dict(unavailable=True, reason='browser', attempts=0), None
        try:
            document, _, loaded, skipped = import_capture.snapshot(html, stylesheet_origin)
            content = document.decode()
        except (OSError, ValueError, RecursionError):
            return dict(unavailable=True, reason='document', attempts=0), None
        height = photos.PROFILES[width]
        info = dict(loaded=loaded, skipped=skipped, styles_requested=bool(stylesheet_origin))
        png = None
        for attempt in (1, 2):
            reason = 'startup'
            try:
                with photos.snapshot_session(program, width, height, software=attempt == 2) as browser:
                    reason = 'capture'
                    encoded = browser.photograph_embedded(content, width, height, direct=attempt == 2)
                    reason = 'format'
                    png = frame(encoded, width, height)
                    reason = 'measurement'
                    profiles = measurements(browser)
                return dict(info, width=width, height=height, attempts=attempt, profiles=profiles), png
            except (ValueError, OSError, RuntimeError, KeyError, RecursionError, TypeError) as exc:
                if isinstance(exc, TimeoutError):
                    reason = 'timeout'
                if attempt == 1:
                    info['first_error'] = reason
        # A failed optional measurement must not discard a valid screenshot.
        if png:
            return dict(info, width=width, height=height, attempts=2, measurement_error=reason), png
        return dict(info, unavailable=True, reason=reason, attempts=2), None
    finally:
        photos.WORKER.release()
