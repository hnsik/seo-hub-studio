from secrets import token_hex
from threading import Event, Lock
from time import monotonic


PROFILES = {
    'limited': (400, 400),
    'mobile': (1600, 150),
}
LIFETIME = 35
CHUNK_SIZE = 8192


class Transfer:
    def __init__(self, profile):
        if not isinstance(profile, str) or profile not in PROFILES:
            raise ValueError('Выберите профиль мобильного соединения.')
        self.kbps, latency = PROFILES[profile]
        self.latency = latency / 1000
        self.deadline = monotonic() + LIFETIME
        self.cancelled = Event()
        self.lock = Lock()
        self.next_chunk = 0

    def wait(self, until):
        deadline = min(until, self.deadline)
        return not self.cancelled.wait(max(0, deadline - monotonic())) and monotonic() < self.deadline

    def wait_for_headers(self):
        return self.wait(monotonic() + self.latency)

    def write(self, payload, stream):
        data = memoryview(payload)
        for offset in range(0, len(data), CHUNK_SIZE):
            chunk = data[offset:offset + CHUNK_SIZE]
            with self.lock:
                # All requests for one preview share the same byte budget.
                self.next_chunk = max(monotonic(), self.next_chunk) + len(chunk) * 8 / (self.kbps * 1000)
                ready = self.next_chunk
            if not self.wait(ready):
                return
            stream.write(chunk)


class Runs:
    def __init__(self):
        self.entries = {}
        self.lock = Lock()

    def start(self, profile, prepare):
        token = token_hex(16)
        url = f'/mobile-load/{token}/'
        transfer = Transfer(profile)
        with self.lock:
            self.entries = {key: entry for key, entry in self.entries.items() if entry[0].deadline > monotonic()}
            if len(self.entries) >= 4:
                raise ValueError('Слишком много замеров. Завершите один из них или повторите позже.')
            html, assets = prepare(url)
            self.entries[token] = transfer, html, {path.name: path for path in assets}
        return url

    def get(self, token):
        with self.lock:
            entry = self.entries.get(token)
            if not entry or entry[0].deadline <= monotonic():
                raise KeyError('Сеанс замера завершён.')
            return entry

    def close(self, token):
        with self.lock:
            entry = self.entries.pop(token, None)
            if entry:
                entry[0].cancelled.set()
