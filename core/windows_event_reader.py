"""Phase 12: bounded, local, read-only Windows Event Log access via wevtapi."""
import ctypes as ct
import os
from ctypes import wintypes as wt

DEFAULT_CHANNELS = ("System", "Application")
OPTIONAL_CHANNELS = ("Microsoft-Windows-CodeIntegrity/Operational",
                     "Microsoft-Windows-DriverFrameworks-UserMode/Operational")
CHANNELS = DEFAULT_CHANNELS + OPTIONAL_CHANNELS
# Include selected information-level restart/report events as well as levels 1..3.
MATCH = ("((Level=1 or Level=2 or Level=3) or EventID=1001 or "
         "EventID=1074 or EventID=6005 or EventID=6006 or EventID=6008)")
MAX_BYTES = 2 * 1024 * 1024
ERROR_NO_MORE_ITEMS = 259
ERROR_INSUFFICIENT_BUFFER = 122


class LogReadError(Exception):
    def __init__(self, operation, code):
        self.code = code
        self.status = {5: "ACCESS_DENIED", 15007: "CHANNEL_NOT_FOUND",
                       15011: "STALE_QUERY", 1460: "TIMEOUT",
                       15001: "INVALID_QUERY"}.get(code, "READ_ERROR")
        super().__init__(f"{operation}: {self.status} (Windows error {code})")


class WindowsEventReader:
    """Only local allowlisted channels. Each query runs and closes on one thread."""
    def __init__(self):
        if os.name != "nt":
            raise OSError("Live collection requires Windows. Offline tests work on other systems.")
        lib = ct.WinDLL("wevtapi.dll", use_last_error=True)
        handle, dword, ptr = wt.HANDLE, wt.DWORD, ct.POINTER
        self.query, self.next, self.render, self.close = (
            lib.EvtQuery, lib.EvtNext, lib.EvtRender, lib.EvtClose)
        self.query.argtypes = [handle, wt.LPCWSTR, wt.LPCWSTR, dword]
        self.query.restype = handle
        self.next.argtypes = [handle, dword, ptr(handle), dword, dword, ptr(dword)]
        self.next.restype = wt.BOOL
        self.render.argtypes = [handle, handle, dword, dword, ct.c_void_p,
                                ptr(dword), ptr(dword)]
        self.render.restype = wt.BOOL
        self.close.argtypes = [handle]
        self.close.restype = wt.BOOL
        self.last_error = ct.get_last_error

    def _xml(self, event):
        used, props = wt.DWORD(), wt.DWORD()
        refs = ct.byref(used), ct.byref(props)
        if not self.render(None, event, 1, 0, None, *refs):
            code = self.last_error()
            if code != ERROR_INSUFFICIENT_BUFFER:
                raise LogReadError("EvtRender(size)", code)
        if not 0 < used.value <= MAX_BYTES:
            raise ValueError("Invalid or oversized event XML; page not committed.")
        buf = ct.create_unicode_buffer((used.value + ct.sizeof(ct.c_wchar)-1)//ct.sizeof(ct.c_wchar))
        if not self.render(None, event, 1, ct.sizeof(buf), buf, *refs):
            raise LogReadError("EvtRender(XML)", self.last_error())
        return buf.value

    def _read(self, channel, expression, limit, reverse):
        if channel not in CHANNELS:
            raise ValueError("Unsupported local event channel.")
        flags = 0x1 | (0x200 if reverse else 0x100)
        result = self.query(None, channel, expression, flags)
        if not result:
            raise LogReadError("EvtQuery", self.last_error())
        rows = []
        try:
            while len(rows) < limit:
                handles = (wt.HANDLE * 1)()
                count = wt.DWORD()
                if not self.next(result, 1, handles, 3000, 0, ct.byref(count)):
                    code = self.last_error()
                    if code == ERROR_NO_MORE_ITEMS:
                        break
                    raise LogReadError("EvtNext", code)
                if count.value != 1 or not handles[0]:
                    raise ValueError("EvtNext returned no valid handle.")
                try:
                    rows.append(self._xml(handles[0]))
                finally:
                    self.close(handles[0])
        finally:
            self.close(result)
        return rows

    def lookup(self, channel, record):
        if type(record) is not int or record <= 0:
            raise ValueError("Invalid cursor.")
        found = self._read(channel, f"*[System[EventRecordID={record}]]", 1, False)
        return found[0] if found else None

    def page(self, channel, after, limit):
        if type(limit) is not int or not 1 <= limit <= 1001:
            raise ValueError("Invalid page limit.")
        if after is not None and (type(after) is not int or after <= 0):
            raise ValueError("Invalid cursor.")
        extra = "" if after is None else f" and EventRecordID > {after}"
        return self._read(channel, f"*[System[{MATCH}{extra}]]", limit, after is None)
