"""What Windows itself says, for the desktop tests. Prints one JSON value.

Window titles can hold people's names, so titles are only matched here and never printed.
"""

import json
import re
import sys

import psutil
import uiautomation as auto


def windows():
    for w in auto.GetRootControl().GetChildren():
        try:
            yield w, psutil.Process(w.ProcessId).name().lower()
        except Exception:
            continue


def has(process: str, title: str = "") -> bool:
    p, t = re.compile(process, re.I), re.compile(title, re.I)
    return any((p.search(name) or p.search(w.Name or "")) and t.search(w.Name or "") for w, name in windows())


def finds(process: str, pattern: str, depth: str = "14") -> bool:
    """Is there a control in this app whose name or value matches?"""
    p, rx = re.compile(process, re.I), re.compile(pattern, re.I)
    for w, name in windows():
        if not (p.search(name) or p.search(w.Name or "")):
            continue
        for c, _ in auto.WalkControl(w, includeTop=True, maxDepth=int(depth)):
            value = ""
            try:
                value = c.GetValuePattern().Value or ""
            except Exception:
                pass
            if rx.search(c.Name or "") or rx.search(value):
                return True
    return False


def volume(level: str | None = None) -> int:
    """Speaker volume in percent, set first when a level is given (Windows Core Audio)."""
    from ctypes import POINTER, c_float, c_int, c_uint, c_void_p

    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    def skip(name):
        return COMMETHOD([], HRESULT, name)

    class Endpoint(IUnknown):
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [
            *(skip(f"_{i}") for i in range(4)),
            COMMETHOD([], HRESULT, "SetScalar", (["in"], c_float, "v"), (["in"], c_void_p, "ctx")),
            skip("_5"),
            COMMETHOD([], HRESULT, "GetScalar", (["out"], POINTER(c_float), "v")),
        ]

    class Device(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [
            COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"), (["in"], c_uint, "ctx"),
                      (["in"], c_void_p, "p"), (["out"], POINTER(POINTER(IUnknown)), "out")),
        ]

    class Enumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            skip("_0"),
            COMMETHOD([], HRESULT, "GetDefault", (["in"], c_int, "flow"), (["in"], c_int, "role"),
                      (["out"], POINTER(POINTER(Device)), "out")),
        ]

    found = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), interface=Enumerator)
    v = found.GetDefault(0, 1).Activate(Endpoint._iid_, 23, None).QueryInterface(Endpoint)
    if level is not None:
        v.SetScalar(int(level) / 100, None)
    return round(v.GetScalar() * 100)


if __name__ == "__main__":
    print(json.dumps({"has": has, "finds": finds, "volume": volume}[sys.argv[1]](*sys.argv[2:])))
