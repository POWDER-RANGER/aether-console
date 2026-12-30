/* A stand-in for the game's DirectInput with controllers that a test can press, unplug and plug in again.
 * FAKE_PADS lists their product IDs in the order Windows would, for example "0CE6054C,0CE6054C,028E045E". */
#define DIRECTINPUT_VERSION 0x0700
#include <windows.h>
#include <dinput.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const void *const *methods;
    DWORD product;
    BOOL plugged, acquired;
    DIJOYSTATE state;
    LONG low, high, buffer;
    DIDEVICEOBJECTDATA queue[64];
    DWORD queued;
} Device;
static Device devices[8];
static int count;

static void push(Device *d, DWORD at, DWORD v)
{
    if (!d->acquired || !d->buffer || d->queued == 64) return;
    memset(&d->queue[d->queued], 0, sizeof *d->queue);
    d->queue[d->queued].dwOfs = at;
    d->queue[d->queued++].dwData = v;
}

__declspec(dllexport) void __cdecl fake_set(int i, LONG x, LONG y, DWORD pov, DWORD buttons)
{
    Device *d = &devices[i];
    int b;
    if (d->state.lX != x) push(d, DIJOFS_X, d->state.lX = x);
    if (d->state.lY != y) push(d, DIJOFS_Y, d->state.lY = y);
    if (d->state.rgdwPOV[0] != pov) push(d, DIJOFS_POV(0), d->state.rgdwPOV[0] = pov);
    for (b = 0; b < 32; b++) {
        BYTE v = buttons >> b & 1 ? 0x80 : 0;
        if (d->state.rgbButtons[b] != v) push(d, DIJOFS_BUTTON(b), d->state.rgbButtons[b] = v);
    }
}
__declspec(dllexport) void __cdecl fake_plug(int i, int plugged)
{
    devices[i].plugged = plugged;
    if (!plugged) devices[i].acquired = FALSE;
}

static ULONG WINAPI one(void *o) { return 1; }
static HRESULT WINAPI fine(void *o) { return DI_OK; }
static HRESULT WINAPI no(void *o) { return E_NOTIMPL; }

static HRESULT WINAPI d_query(void *o, REFIID iid, void **out)
{
    BOOL known = IsEqualIID(iid, &IID_IUnknown) || IsEqualIID(iid, &IID_IDirectInputDeviceA)
                 || IsEqualIID(iid, &IID_IDirectInputDevice2A);
    *out = known ? o : NULL;
    return known ? S_OK : E_NOINTERFACE;
}
static HRESULT WINAPI d_caps(Device *d, DIDEVCAPS *c)
{
    c->dwDevType = DIDEVTYPE_JOYSTICK | DIDEVTYPEJOYSTICK_GAMEPAD << 8;
    c->dwAxes = 5;
    c->dwButtons = 13;
    c->dwPOVs = 1;
    return DI_OK;
}
static HRESULT WINAPI d_get(Device *d, REFGUID what, DIPROPHEADER *h)
{
    if (what != DIPROP_RANGE || h->dwObj == DIJOFS_RZ || h->dwObj >= DIJOFS_SLIDER(0)) return DIERR_OBJECTNOTFOUND;
    ((DIPROPRANGE *)h)->lMin = d->low;
    ((DIPROPRANGE *)h)->lMax = d->high;
    return DI_OK;
}
static HRESULT WINAPI d_set(Device *d, REFGUID what, const DIPROPHEADER *h)
{
    if (what == DIPROP_RANGE) {
        d->low = ((const DIPROPRANGE *)h)->lMin;
        d->high = ((const DIPROPRANGE *)h)->lMax;
        d->state.lX = d->state.lY = d->state.lRx = d->state.lRy = d->state.lZ = d->low + (d->high - d->low) / 2;
    }
    if (what == DIPROP_BUFFERSIZE) d->buffer = ((const DIPROPDWORD *)h)->dwData;
    return DI_OK;
}
static HRESULT WINAPI d_acquire(Device *d) { return d->plugged ? (d->acquired = TRUE, DI_OK) : DIERR_UNPLUGGED; }
static HRESULT WINAPI d_unacquire(Device *d) { d->acquired = FALSE; return DI_OK; }
static HRESULT lost(Device *d) { return d->plugged ? DIERR_NOTACQUIRED : DIERR_INPUTLOST; }
static HRESULT WINAPI d_poll(Device *d) { return d->acquired ? DI_OK : lost(d); }
static HRESULT WINAPI d_state(Device *d, DWORD size, void *out)
{
    if (!d->acquired) return lost(d);
    if (size != sizeof d->state) return DIERR_INVALIDPARAM;
    memcpy(out, &d->state, size);
    return DI_OK;
}
static HRESULT WINAPI d_data(Device *d, DWORD each, void *out, DWORD *n, DWORD flags)
{
    if (!d->acquired) return lost(d);
    if (*n > d->queued) *n = d->queued;
    if (out) memcpy(out, d->queue, *n * each);
    if (!(flags & DIGDD_PEEK)) {
        d->queued -= *n;
        memmove(d->queue, d->queue + *n, d->queued * sizeof *d->queue);
    }
    return DI_OK;
}
static HRESULT WINAPI d_format(Device *d, const DIDATAFORMAT *f) { return f->dwDataSize == 80 ? DI_OK : E_FAIL; }
static HRESULT WINAPI d_event(Device *d, HANDLE e) { return DI_OK; }
static HRESULT WINAPI d_level(Device *d, HWND w, DWORD l) { return DI_OK; }

static const void *const device_methods[27] = {
    d_query, one, one, d_caps, no, d_get, d_set, d_acquire, d_unacquire, d_state, d_data, d_format, d_event, d_level,
    no, no, no, fine, no, no, no, no, no, no, no, d_poll, no};

static HRESULT WINAPI i_query(void *o, REFIID iid, void **out)
{
    BOOL known = IsEqualIID(iid, &IID_IUnknown) || IsEqualIID(iid, &IID_IDirectInputA);
    *out = known ? o : NULL;
    return known ? S_OK : E_NOINTERFACE;
}
static HRESULT WINAPI i_create(void *o, REFGUID id, void **out, IUnknown *outer)
{
    *out = NULL;
    if (id->Data1 != 0xFA4E || id->Data2 >= count) return DIERR_DEVICENOTREG;
    *out = &devices[id->Data2];
    return DI_OK;
}
static HRESULT WINAPI i_enumerate(void *o, DWORD type, LPDIENUMDEVICESCALLBACKA callback, void *context, DWORD flags)
{
    DIDEVICEINSTANCEA d;
    int i;
    for (i = 0; i < count; i++) {
        memset(&d, 0, sizeof d);
        d.dwSize = sizeof d;
        d.guidInstance.Data1 = 0xFA4E;
        d.guidInstance.Data2 = (WORD)i;
        d.guidProduct.Data1 = devices[i].product;
        d.dwDevType = DIDEVTYPE_JOYSTICK | DIDEVTYPEJOYSTICK_GAMEPAD << 8;
        if (devices[i].plugged && callback(&d, context) != DIENUM_CONTINUE) break;
    }
    return DI_OK;
}
static const void *const input_methods[8] = {i_query, one, one, i_create, i_enumerate, no, no, no};
static const void *const *input = input_methods;

__declspec(dllexport) HRESULT WINAPI DirectInputCreateA(HINSTANCE game, DWORD version, IDirectInputA **out, IUnknown *outer)
{
    char list[256] = "", *at = list;
    GetEnvironmentVariableA("FAKE_PADS", list, sizeof list);
    for (count = 0; *at && count < 8; at += *at == ',') {
        Device *d = &devices[count++];
        d->methods = device_methods;
        d->product = strtoul(at, &at, 16);
        d->plugged = TRUE;
        d->high = 65535;
        d->state.lX = d->state.lY = d->state.lRx = d->state.lRy = d->state.lZ = 32767;
        memset(d->state.rgdwPOV, 0xFF, sizeof d->state.rgdwPOV);
    }
    *out = (IDirectInputA *)&input;
    return DI_OK;
}
