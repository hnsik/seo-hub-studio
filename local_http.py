"""Platform-independent content types and early rejections for the loopback servers."""
import mimetypes
from time import monotonic

from site_fonts import MIME as FONT_MIME


CONTENT_TYPES = {
    **FONT_MIME,
    '.webp': 'image/webp', '.avif': 'image/avif', '.png': 'image/png', '.jpg': 'image/jpeg',
    '.svg': 'image/svg+xml', '.mp4': 'video/mp4', '.html': 'text/html',
    '.js': 'application/javascript', '.css': 'text/css',
}


def content_type(path):
    # Windows registry entries may be absent or mapped to generic binary data.
    return CONTENT_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or 'application/octet-stream'


def discard_rejected_body(handler):
    """Drain a small, framed request without interpreting any of its data.

    Closing a socket with unread request bytes can reset the response on Windows.
    The byte and time limits apply even when a client supplies a false length.
    """
    handler.close_connection = True
    lengths = handler.headers.get_all('Content-Length', [])
    if (handler.command != 'POST' or 'Transfer-Encoding' in handler.headers
            or len(lengths) != 1 or len(lengths[0]) > 5 or not lengths[0].isascii()
            or not lengths[0].isdecimal()):
        return
    remaining = int(lengths[0])
    if not 0 < remaining <= 65536:
        return
    initial = handler.connection.gettimeout()
    deadline = monotonic() + 0.25
    try:
        while remaining:
            left = deadline - monotonic()
            if left <= 0:
                break
            handler.connection.settimeout(left)
            part = handler.rfile.read1(remaining)
            if not part:
                break
            remaining -= len(part)
    except OSError:
        pass
    finally:
        handler.connection.settimeout(initial)
