/* A stand-in for the game: it keeps the first controller it is shown at startup, as Metal Gear Solid does.
 * It takes one command a line and answers each with one line, so that tests/pad_turn can drive it. */
#define COBJMACROS
#define DIRECTINPUT_VERSION 0x0700
#include <windows.h>
#include <dinput.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static IDirectInputA *input;
static IDirectInputDeviceA *pad;
static IDirectInputDevice2A *pad2;
static DIDEVICEINSTANCEA first;
static int seen;
static BYTE believed[sizeof(DIJOYSTATE)];
static HANDLE mapping;
static BYTE *block;

static BOOL CALLBACK take(const DIDEVICEINSTANCEA *d, void *context)
{
    if (!seen++) first = *d;
    return DIENUM_CONTINUE;
}

static void show(const DIJOYSTATE *s)
{
    int b;
    printf("x=%ld y=%ld rx=%ld ry=%ld rz=%ld pov=%ld", s->lX, s->lY, s->lRx, s->lRy, s->lRz, (long)s->rgdwPOV[0]);
    for (b = 0; b < 32; b++)
        if (s->rgbButtons[b] & 0x80) printf(" b%d", b);
    printf("\n");
}

static BYTE *memory(void)
{
    if (!block) {
        mapping = CreateFileMappingA(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, 64, "Local\\AetherPadTurn");
        block = MapViewOfFile(mapping, FILE_MAP_WRITE, 0, 0, 64);
    }
    return block;
}

static void forget(void) /* what Windows does with the console's side of the block when the console closes */
{
    UnmapViewOfFile(block);
    CloseHandle(mapping);
    block = NULL;
}

static void start(const char *how)
{
    DIPROPDWORD size = {{sizeof size, sizeof size.diph, 0, DIPH_DEVICE}, 32};
    DIPROPRANGE range = {{sizeof range, sizeof range.diph, 0, DIPH_BYOFFSET}, -1000, 1000};
    HRESULT hr = DirectInputCreateA(GetModuleHandle(NULL), DIRECTINPUT_VERSION, &input, NULL);
    IDirectInputDeviceA *keyboard = NULL;
    BYTE keys[256];
    if (SUCCEEDED(hr) && !strcmp(how, "keyboard")) {
        HRESULT got = IDirectInput_CreateDevice(input, &GUID_SysKeyboard, &keyboard, NULL);
        if (SUCCEEDED(got)) got = IDirectInputDevice_SetDataFormat(keyboard, &c_dfDIKeyboard);
        IDirectInputDevice_SetCooperativeLevel(keyboard, GetDesktopWindow(), DISCL_BACKGROUND | DISCL_NONEXCLUSIVE);
        IDirectInputDevice_Acquire(keyboard);
        if (SUCCEEDED(got)) got = IDirectInputDevice_GetDeviceState(keyboard, sizeof keys, keys);
        IDirectInput_EnumDevices(input, DIDEVTYPE_JOYSTICK, take, NULL, DIEDFL_ATTACHEDONLY);
        printf("keyboard %08lx pads %d\n", got, seen);
        return;
    }
    if (SUCCEEDED(hr)) hr = IDirectInput_EnumDevices(input, DIDEVTYPE_JOYSTICK, take, NULL, DIEDFL_ATTACHEDONLY);
    if (FAILED(hr) || !seen) {
        printf("none %08lx\n", hr);
        return;
    }
    IDirectInput_CreateDevice(input, &first.guidInstance, &pad, NULL);
    IDirectInputDevice_QueryInterface(pad, &IID_IDirectInputDevice2A, (void **)&pad2);
    IDirectInputDevice_SetDataFormat(pad, &c_dfDIJoystick);
    if (strstr(how, "range"))
        for (range.diph.dwObj = 0; range.diph.dwObj <= DIJOFS_RY; range.diph.dwObj += 4)
            IDirectInputDevice_SetProperty(pad, DIPROP_RANGE, &range.diph);
    if (strstr(how, "buffered")) IDirectInputDevice_SetProperty(pad, DIPROP_BUFFERSIZE, &size.diph);
    IDirectInputDevice_Acquire(pad);
    IDirectInputDevice_GetDeviceState(pad, sizeof believed, believed);
    printf("%08lX\n", first.guidProduct.Data1);
}

int main(void)
{
    void(__cdecl * set)(int, LONG, LONG, DWORD, DWORD);
    void(__cdecl * plug)(int, int);
    char line[512], text[256] = "";
    setvbuf(stdout, NULL, _IONBF, 0);
    while (fgets(line, sizeof line, stdin)) {
        HMODULE fake = GetModuleHandleA("dinput_next.dll");
        int a = 0, b = 0;
        long x, y, pov, buttons;
        set = (void *)GetProcAddress(fake, "fake_set");
        plug = (void *)GetProcAddress(fake, "fake_plug");
        if (sscanf(line, "start %255s", text) == 1) start(text);
        else if (!strncmp(line, "read", 4)) {
            DIJOYSTATE s;
            if (FAILED(IDirectInputDevice2_Poll(pad2)) | FAILED(IDirectInputDevice_GetDeviceState(pad, sizeof s, &s))) {
                HRESULT hr = IDirectInputDevice_Acquire(pad); /* what every DirectInput game does on a lost pad */
                if (SUCCEEDED(hr)) hr = IDirectInputDevice_GetDeviceState(pad, sizeof s, &s);
                if (FAILED(hr)) { printf("lost\n"); continue; }
            }
            show(&s);
        } else if (sscanf(line, "events %d", &a) == 1) { /* reads up to that many, then shows what the game now believes */
            DIDEVICEOBJECTDATA e[64];
            DWORD n = a, i;
            if (FAILED(IDirectInputDevice_GetDeviceData(pad, sizeof *e, e, &n, 0))) { printf("lost\n"); continue; }
            for (i = 0; i < n; i++) {
                if (e[i].dwOfs >= DIJOFS_BUTTON0) believed[e[i].dwOfs] = (BYTE)e[i].dwData;
                else memcpy(believed + e[i].dwOfs, &e[i].dwData, 4);
            }
            printf("n=%lu ", n);
            show((DIJOYSTATE *)believed);
        } else if (sscanf(line, "set %d %ld %ld %ld %lx", &a, &x, &y, &pov, &buttons) == 5) {
            set(a, x, y, pov, buttons);
            printf("ok\n");
        } else if (sscanf(line, "plug %d %d", &a, &b) == 2) {
            plug(a, b);
            printf("ok\n");
        } else if (sscanf(line, "poke %d %255s", &a, text) == 2) {
            for (b = 0; text[2 * b]; b++) {
                char two[3] = {text[2 * b], text[2 * b + 1], 0};
                memory()[a + b] = (BYTE)strtoul(two, NULL, 16);
            }
            printf("ok\n");
        } else if (sscanf(line, "peek %d %d", &a, &b) == 2) {
            for (; a < b; a++) printf("%02x", memory()[a]);
            printf("\n");
        } else if (!strncmp(line, "forget", 6)) {
            forget();
            printf("ok\n");
        } else if (!strncmp(line, "tick", 4)) printf("%lu\n", GetTickCount());
        else if (!strncmp(line, "pid", 3)) printf("%lu\n", GetCurrentProcessId());
        else printf("? %s", line);
    }
    return 0;
}
