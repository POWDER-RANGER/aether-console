"""Keep sound on the player's own headset or speakers when a PlayStation pad is plugged in by USB.

Over USB a DualSense is also a sound card, and Windows can make it the default output and microphone. The game then
plays into the controller. This hands the default back to the device the player was using, for this Windows user only
and without admin rights. Windows gives the pad a new endpoint for each port, so it is matched by name, not by id.
"""

import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread

OUTPUT, INPUT = 0, 1
ROLES = (0, 1, 2)  # console, multimedia, communications
PAD_NAMES = ("dualsense", "dualshock", "wireless controller")
VIRTUAL_NAMES = ("steam streaming",)  # nobody hears these: last resort only
POLL_S = 1.0


@dataclass(frozen=True)
class Endpoint:
    id: str
    name: str  # as Windows shows it: "Speakers (Stealth 600P Gen 3)"

    @property
    def device(self):
        return self.name.partition("(")[2].rstrip(")") or self.name


def is_pad(endpoint):
    return any(word in endpoint.name.casefold() for word in PAD_NAMES)


def is_virtual(endpoint):
    return any(word in endpoint.name.casefold() for word in VIRTUAL_NAMES)


def pick(active, defaults, remembered=None, partner=None):
    """The endpoint that should replace a pad as the default, or None when there is nothing better.

    Order: the last one the player used, one still set for another role, the same physical device as ``partner``
    (a headset's microphone goes with its speakers), any real device, any device.
    """
    choices = [e for e in active if not is_pad(e)]
    by_id = {e.id: e for e in choices}
    for wanted in (remembered, *(defaults.get(role) for role in ROLES)):
        if wanted in by_id:
            return by_id[wanted]
    same = [e for e in choices if partner and e.device == partner.device]
    real = [e for e in choices if not is_virtual(e)]
    return next(iter(same or real or choices), None)


class AudioGuard:
    """``backend`` offers active(flow), defaults(flow) and set_default(id, role)."""

    def __init__(self, backend, store=None):
        self.backend, self.store = backend, Path(store) if store else None
        self.remembered = {}
        try:
            saved = json.loads(self.store.read_text(encoding="utf-8")) if self.store else {}
            self.remembered = {int(k): v for k, v in saved.items() if isinstance(v, str)}
        except (OSError, ValueError, AttributeError):
            pass  # no usable note of the last device: pick() works without one

    def tick(self):
        """Hand back every default a pad holds. Returns [(flow, from name, to name)]."""
        moved, partner = [], None
        for flow in (OUTPUT, INPUT):
            active, defaults = self.backend.active(flow), self.backend.defaults(flow)
            by_id = {e.id: e for e in active}
            taken = [role for role in ROLES if defaults.get(role) in by_id and is_pad(by_id[defaults[role]])]
            current = by_id.get(defaults.get(0))
            if taken:
                target = pick(active, defaults, self.remembered.get(flow), partner)
                if target:
                    for role in taken:
                        self.backend.set_default(target.id, role)
                    moved.append((flow, by_id[defaults[taken[0]]].name, target.name))
                    current = target
            if current and not is_pad(current):
                partner = current
                self._remember(flow, current.id)
        return moved

    def _remember(self, flow, endpoint_id):
        if self.remembered.get(flow) == endpoint_id:
            return
        self.remembered[flow] = endpoint_id
        if self.store:
            try:
                self.store.write_text(json.dumps(self.remembered), encoding="utf-8")
            except OSError:
                pass  # still remembered for this run


def windows_backend():
    """Core Audio through comtypes. Create and use it on one thread."""
    import ctypes as ct
    from ctypes import wintypes as wt

    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class PropertyKey(ct.Structure):
        _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]

    class PropVariant(ct.Structure):
        _fields_ = [
            ("vt", wt.USHORT),
            ("r1", wt.USHORT),
            ("r2", wt.USHORT),
            ("r3", wt.USHORT),
            ("text", ct.c_void_p),
            ("rest", ct.c_void_p),
        ]

    def method(name, *args):
        return COMMETHOD([], HRESULT, name, *args)

    def unused(count):
        return [method(f"unused{i}") for i in range(count)]

    def out(kind):
        return (["out"], ct.POINTER(kind))

    class IPropertyStore(IUnknown):
        _iid_ = GUID("{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}")
        _methods_ = [
            *unused(2),
            method("GetValue", (["in"], ct.POINTER(PropertyKey)), (["in"], ct.POINTER(PropVariant))),
        ]

    class IMMDevice(IUnknown):
        _iid_ = GUID("{d666063f-1587-4e43-81f1-b948e807363f}")
        _methods_ = [
            *unused(1),
            method("OpenPropertyStore", (["in"], wt.DWORD), out(ct.POINTER(IPropertyStore))),
            method("GetId", out(ct.c_void_p)),
        ]

    class IMMDeviceCollection(IUnknown):
        _iid_ = GUID("{0bd7a1be-7a1a-44db-8397-cc5392387b5e}")
        _methods_ = [method("GetCount", out(wt.UINT)), method("Item", (["in"], wt.UINT), out(ct.POINTER(IMMDevice)))]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{a95664d2-9614-4f35-a746-de8db63617e6}")
        _methods_ = [
            method("EnumAudioEndpoints", (["in"], ct.c_int), (["in"], wt.DWORD), out(ct.POINTER(IMMDeviceCollection))),
            method("GetDefaultAudioEndpoint", (["in"], ct.c_int), (["in"], ct.c_int), out(ct.POINTER(IMMDevice))),
        ]

    class IPolicyConfig(IUnknown):  # undocumented Windows interface for choosing the default device
        _iid_ = GUID("{f8679f50-850a-41cf-9c72-430f290290c8}")
        _methods_ = [*unused(10), method("SetDefaultEndpoint", (["in"], wt.LPCWSTR), (["in"], ct.c_int))]

    ole = ct.WinDLL("ole32")
    ole.CoTaskMemFree.argtypes = (ct.c_void_p,)
    ole.PropVariantClear.argtypes = (ct.POINTER(PropVariant),)
    friendly = PropertyKey(GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 14)
    devices = comtypes.CoCreateInstance(GUID("{bcde0395-e52f-467c-8e3d-c4579291692e}"), IMMDeviceEnumerator)
    policy = comtypes.CoCreateInstance(GUID("{870af99c-171d-4f9e-af0d-e63df40c2bc9}"), IPolicyConfig)

    def id_of(device):
        raw = device.GetId()
        try:
            return ct.wstring_at(raw)
        finally:
            ole.CoTaskMemFree(raw)

    def name_of(device):
        value = PropVariant()
        device.OpenPropertyStore(0).GetValue(ct.byref(friendly), ct.byref(value))
        try:
            return ct.wstring_at(value.text) if value.vt == 31 and value.text else ""
        finally:
            ole.PropVariantClear(ct.byref(value))

    class Backend:
        def active(self, flow):
            found = devices.EnumAudioEndpoints(flow, 1)
            items = [found.Item(i) for i in range(found.GetCount())]
            return [Endpoint(id_of(d), name_of(d)) for d in items]

        def defaults(self, flow):
            result = {}
            for role in ROLES:
                try:
                    result[role] = id_of(devices.GetDefaultAudioEndpoint(flow, role))
                except (comtypes.COMError, OSError):
                    pass  # no device of this kind at all
            return result

        def set_default(self, endpoint_id, role):
            policy.SetDefaultEndpoint(endpoint_id, role)

    return Backend()


class AudioWatch:
    """Runs the guard on its own thread. The console collects what happened from ``events``."""

    def __init__(self, store=None, backend=windows_backend, poll_s=POLL_S):
        self.events = deque(maxlen=50)
        self._stop = Event()
        self._thread = Thread(target=self._run, args=(store, backend, poll_s), daemon=True)
        self._thread.start()

    def _run(self, store, backend, poll_s):
        guard = last_error = None
        while not self._stop.is_set():
            try:
                if guard is None:
                    import comtypes

                    comtypes.CoInitialize()
                    guard = AudioGuard(backend(), store)
                for flow, old, new in guard.tick():
                    side = "output" if flow == OUTPUT else "input"
                    self.events.append(("audio_returned", {"side": side, "taken_by": old, "returned_to": new}))
                last_error = None
            except Exception as err:  # a device vanishing mid-call must not end the watch
                if str(err) != last_error:
                    last_error = str(err)
                    self.events.append(("audio_guard_error", {"error": last_error}))
            self._stop.wait(poll_s)

    def close(self):
        self._stop.set()
        self._thread.join(2)


if __name__ == "__main__":
    changes = AudioGuard(windows_backend()).tick()
    for _flow, _old, _new in changes:
        print(f"{_old} -> {_new}")
    if not changes:
        print("Sound is not on a controller. Nothing changed.")
