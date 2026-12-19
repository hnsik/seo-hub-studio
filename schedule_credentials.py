"""Keep scheduled publication credentials scoped to the local user."""
from hashlib import sha256
import json
import os
from threading import Lock


def context(row):
    fields = ('id', 'studio_id', 'revision', 'provider', 'due', 'target', 'fingerprint', 'check_after_publish')
    payload = json.dumps([row[key] for key in fields], separators=(',', ':')).encode()
    return sha256(b'SEO Hub Studio scheduled publication v1\0' + payload).digest()


def dpapi(data, entropy, *, protect):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]

    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    transform = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    blob_pointer = ctypes.POINTER(Blob)
    transform.argtypes = [blob_pointer, ctypes.c_void_p, blob_pointer, ctypes.c_void_p, ctypes.c_void_p,
                          wintypes.DWORD, blob_pointer]
    transform.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    source = ctypes.create_string_buffer(data)
    salt = ctypes.create_string_buffer(entropy)
    original = Blob(len(data), ctypes.addressof(source))
    purpose = Blob(len(entropy), ctypes.addressof(salt))
    result = Blob()
    try:
        if not transform(ctypes.byref(original), None, ctypes.byref(purpose), None, None, 1, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(ctypes.addressof(source), 0, ctypes.sizeof(source))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            kernel.LocalFree(result.data)


class Credentials:
    def __init__(self):
        self.lock = Lock()
        self.tokens = {}

    def put(self, row, token):
        purpose = context(row)
        if os.name == 'nt':
            return dpapi(token.encode(), purpose, protect=True)
        with self.lock:
            self.tokens[row['id']] = (purpose, token)
        return None

    def get(self, row):
        purpose = context(row)
        if row['credential'] is not None and os.name == 'nt':
            return dpapi(row['credential'], purpose, protect=False).decode()
        with self.lock:
            stored = self.tokens.get(row['id'])
        return stored[1] if stored and stored[0] == purpose else ''

    def discard(self, ident):
        with self.lock:
            self.tokens.pop(ident, None)
