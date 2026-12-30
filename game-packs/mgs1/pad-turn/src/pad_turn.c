/* dinput.dll that sits beside a game and lets one controller slot change hands.
 *
 * Metal Gear Solid keeps the first controller it finds at startup, so it never listens to the AI's pad while the
 * player's own is connected. This DLL passes every call on to the DirectInput the game had before. While Æther says it
 * is the AI's turn in this game, the game's own controller answers with the frame Æther's Governor last sent. The rest
 * of the time nothing the player does is changed.
 *
 * Æther says whose turn it is in a small block of shared memory (src/aether/control/pad_turn.py). A block that is
 * missing, meant for another program or not refreshed for STALE_MS means the player's turn. Between the two the game
 * always reads a moment of nothing pressed, so no button can stay down across a handover.
 *
 * dinput_next.dll beside it (the wrapper that GOG ships, renamed) is used when it is there, otherwise the Windows one.
 * If a file named pad_turn.log exists beside it, what the game does with its controllers is appended. Without that file
 * nothing is written.
 */
#define COBJMACROS
#define DIRECTINPUT_VERSION 0x0700
#include <windows.h>
#include <dinput.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#define STALE_MS 250 /* the console refreshes every 8 ms; gaps of 59 ms have been measured */
#define GAP_MS 40    /* a little over one frame at 30 fps */

static HMODULE self, real;
static HANDLE log_file = INVALID_HANDLE_VALUE;
static CRITICAL_SECTION lock;
static INIT_ONCE once = INIT_ONCE_STATIC_INIT;

static void say(const char *format, ...)
{
    char line[512];
    DWORD written;
    va_list args;
    int n;
    if (log_file == INVALID_HANDLE_VALUE) return;
    n = _snprintf(line, 32, "%10lu  ", GetTickCount());
    va_start(args, format);
    _vsnprintf(line + n, sizeof line - n - 3, format, args);
    va_end(args);
    line[sizeof line - 3] = 0;
    strcat(line, "\r\n");
    WriteFile(log_file, line, (DWORD)strlen(line), &written, NULL);
}

/* ---- whose turn it is ------------------------------------------------------------------------------------------ */

typedef struct { /* little endian; pad_turn.py packs the same layout and a test holds the two together */
    LONG magic, seq, ai;
    DWORD pid, beat, buttons;
    short lx, ly, rx, ry; /* up is positive */
    BYTE lt, rt, unused[2];
    DWORD reader_pid, reader_beat, reader_given, reads; /* written here: proof for Æther that the game is listening */
} Block;
#define MAGIC 0x31545041 /* "APT1" */

static volatile Block *shared;

/* TRUE and the AI's frame when it is the AI's turn. Called with the lock held. */
static BOOL ai_turn(Block *frame, DWORD now)
{
    static DWORD tried;
    static Block good;
    HANDLE map;
    LONG seq;
    int i;
    if (!shared && (!tried || now - tried >= 250)) {
        tried = now ? now : 1;
        if ((map = OpenFileMappingA(FILE_MAP_READ | FILE_MAP_WRITE, FALSE, "Local\\AetherPadTurn"))) {
            shared = MapViewOfFile(map, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, sizeof(Block));
            /* Kept open until the game ends: the block loses its name with its last handle, and a console that is
             * closed and opened again would then write to another block that the game never looks at. */
            if (!shared) CloseHandle(map);
        }
    }
    if (!shared || shared->magic != MAGIC) return FALSE;
    for (i = 0; i < 100; i++) { /* an odd number means a write is under way; if it never ends, the last one goes stale */
        seq = shared->seq;
        MemoryBarrier();
        if (!(seq & 1)) {
            memcpy(frame, (const void *)shared, sizeof *frame);
            MemoryBarrier();
            if (shared->seq == seq) {
                good = *frame;
                break;
            }
        }
        YieldProcessor();
    }
    *frame = good;
    return frame->ai == 1 && frame->pid == GetCurrentProcessId() && (LONG)(now - frame->beat) < STALE_MS;
}

/* ---- method hooks: one entry per COM method table --------------------------------------------------------------- */

typedef struct { void **table; void *original[27]; } Table;
static Table tables[16];
static int table_count;

static void *original(void *object, int slot)
{
    void **table = *(void ***)object;
    int i;
    for (i = 0; i < table_count; i++)
        if (tables[i].table == table) return tables[i].original[slot];
    return table[slot];
}

static void hook(void *object, int slots, const int *which, void *const *with, int n)
{
    void **table = *(void ***)object;
    DWORD old;
    int i;
    for (i = 0; i < table_count && tables[i].table != table; i++) {}
    if (i < table_count || i == (int)(sizeof tables / sizeof *tables)
        || !VirtualProtect(table, slots * sizeof *table, PAGE_EXECUTE_READWRITE, &old))
        return;
    tables[i].table = table;
    memcpy(tables[i].original, table, slots * sizeof *table);
    table_count++; /* recorded before the first hook goes live */
    for (i = 0; i < n; i++) InterlockedExchangePointer(&table[which[i]], with[i]);
    VirtualProtect(table, slots * sizeof *table, old, &old);
}

/* ---- the game's controllers -------------------------------------------------------------------------------------- */

enum { X, Y, Z, RX, RY, RZ, SLIDER, POV, BUTTON }; /* what one entry of the game's data format holds */
typedef struct { DWORD at; int kind, index; LONG low, high; } Entry;
enum { PLAYER, AI, GAP };

typedef struct {
    void *object[4]; /* the same controller seen through different interfaces */
    Entry entry[256];
    int entries;
    DWORD size;
    BOOL ranges_known, acquired, ai, gap_seen, resync;
    DWORD switched, sequence;
    BYTE told[1024]; /* what the game believes from buffered data */
} Pad;
static Pad *pads[16];

static Pad *pad_of(void *object)
{
    int i, j;
    for (i = 0; i < 16; i++)
        for (j = 0; pads[i] && j < 4; j++)
            if (pads[i]->object[j] == object) return pads[i];
    return NULL;
}

static void read_ranges(void *d, Pad *p)
{
    HRESULT(WINAPI *get)(void *, REFGUID, DIPROPHEADER *) = original(d, 5);
    DIPROPRANGE r;
    int i;
    if (p->ranges_known) return;
    for (i = 0; i < p->entries; i++) {
        if (p->entry[i].kind > SLIDER) continue;
        r.diph.dwSize = sizeof r;
        r.diph.dwHeaderSize = sizeof r.diph;
        r.diph.dwObj = p->entry[i].at;
        r.diph.dwHow = DIPH_BYOFFSET;
        p->entry[i].low = p->entry[i].high = 0; /* an axis this controller lacks reads 0 */
        if (SUCCEEDED(get(d, DIPROP_RANGE, &r.diph))) {
            p->entry[i].low = r.lMin;
            p->entry[i].high = r.lMax;
        }
    }
    p->ranges_known = TRUE;
}

/* The order in which GOG's wrapper numbers an Xbox pad's buttons (its dixi.ini turns the triggers into 6 and 7).
 * It gives a DualSense another order, by its labels, so ai_pad.py picks the AI's buttons by this one.
 * Bits follow BUTTONS in src/aether/control/intent.py. */
static const DWORD NUMBERED[] = {1 << 0, 1 << 1, 1 << 2, 1 << 3, 1 << 4, 1 << 5, 0, 0, 1 << 13, 1 << 12, 1 << 6, 1 << 7,
                                 1 << 14};

static DWORD value(const Entry *e, const Block *f)
{
    static const DWORD ANGLE[3][3] = {{31500, 0, 4500}, {27000, 0xFFFFFFFF, 9000}, {22500, 18000, 13500}};
    int v = 0, i = e->index;
    if (e->kind == BUTTON) {
        if (i == 6) return f->lt >= 0x80 ? 0x80 : 0;
        if (i == 7) return f->rt >= 0x80 ? 0x80 : 0;
        return i < (int)(sizeof NUMBERED / sizeof *NUMBERED) && f->buttons & NUMBERED[i] ? 0x80 : 0;
    }
    if (e->kind == POV) {
        DWORD b = f->buttons >> 8; /* up, down, left, right */
        return i ? 0xFFFFFFFF : ANGLE[1 - (int)(b & 1) + (int)(b >> 1 & 1)][1 - (int)(b >> 2 & 1) + (int)(b >> 3 & 1)];
    }
    if (e->kind == X) v = f->lx;
    if (e->kind == Y) v = -f->ly; /* DirectInput counts down as positive */
    if (e->kind == RX) v = f->rx;
    if (e->kind == RY) v = -f->ry;
    return (DWORD)(e->low + (LONG)((LONGLONG)(v + 32767) * ((LONGLONG)e->high - e->low) / 65534));
}

static void put(BYTE *state, const Entry *e, DWORD v)
{
    if (e->kind == BUTTON) state[e->at] = (BYTE)v;
    else memcpy(state + e->at, &v, sizeof v);
}

static DWORD get(const BYTE *state, const Entry *e)
{
    DWORD v;
    if (e->kind == BUTTON) return state[e->at] & 0x80;
    memcpy(&v, state + e->at, sizeof v);
    return v;
}

static void fill(Pad *p, BYTE *state, const Block *frame)
{
    int i;
    memset(state, 0, p->size);
    for (i = 0; i < p->entries; i++) put(state, &p->entry[i], value(&p->entry[i], frame));
}

/* Who answers this read. PLAYER: the real controller, untouched. GAP: nothing pressed. */
static int whose(Pad *p, Block *frame)
{
    static const Block nothing;
    DWORD now = GetTickCount();
    BOOL ai = ai_turn(frame, now);
    int given;
    if (ai != p->ai) {
        p->ai = ai;
        p->switched = now;
        p->gap_seen = FALSE;
        p->resync = TRUE;
        say(ai ? "the AI's turn" : "the player's turn");
    }
    if (!p->gap_seen || now - p->switched < GAP_MS) {
        p->gap_seen = TRUE;
        given = GAP;
    } else
        given = ai ? AI : PLAYER;
    if (given != AI) *frame = nothing;
    if (shared) {
        shared->reader_pid = GetCurrentProcessId();
        shared->reader_given = given;
        shared->reads++;
        shared->reader_beat = now;
    }
    return given;
}

static HRESULT WINAPI pad_state(void *d, DWORD size, void *out)
{
    HRESULT(WINAPI *f)(void *, DWORD, void *) = original(d, 9);
    Block frame;
    Pad *p;
    EnterCriticalSection(&lock);
    p = pad_of(d);
    if (p && p->acquired && out && size == p->size && p->entries && whose(p, &frame) != PLAYER) {
        read_ranges(d, p);
        fill(p, out, &frame);
        LeaveCriticalSection(&lock);
        return DI_OK; /* also when the player's controller is asleep or unplugged */
    }
    LeaveCriticalSection(&lock);
    return f(d, size, out);
}

/* Hands the game the difference between what it believes and `want`. TRUE when nothing is left to say. */
static BOOL tell(Pad *p, const BYTE *want, DWORD each, BYTE *out, DWORD *count, BOOL peek)
{
    DWORD room = *count, n = 0;
    BOOL all = TRUE;
    int i;
    for (i = 0; i < p->entries; i++) {
        DWORD v = get(want, &p->entry[i]);
        if (v == get(p->told, &p->entry[i])) continue;
        if (n == room) {
            all = FALSE;
            break;
        }
        if (out) {
            DIDEVICEOBJECTDATA *e = (DIDEVICEOBJECTDATA *)(out + n * each);
            memset(e, 0, each);
            e->dwOfs = p->entry[i].at;
            e->dwData = v;
            e->dwTimeStamp = GetTickCount();
            e->dwSequence = ++p->sequence;
        }
        if (!peek) put(p->told, &p->entry[i], v);
        n++;
    }
    *count = n;
    return all && !peek;
}

static HRESULT WINAPI pad_data(void *d, DWORD each, void *out, DWORD *count, DWORD flags)
{
    HRESULT(WINAPI *f)(void *, DWORD, void *, DWORD *, DWORD) = original(d, 10);
    HRESULT(WINAPI *state)(void *, DWORD, void *) = original(d, 9);
    BYTE want[sizeof((Pad *)0)->told];
    DWORD drop = INFINITE, i;
    BOOL peek = (flags & DIGDD_PEEK) != 0;
    Block frame;
    HRESULT hr;
    Pad *p;
    int j, given;
    EnterCriticalSection(&lock);
    p = pad_of(d);
    if (p && p->acquired && count && p->entries && each >= 16) {
        given = whose(p, &frame);
        if (given != PLAYER || p->resync) {
            read_ranges(d, p);
            f(d, each, NULL, &drop, 0); /* what the player pressed on the AI's turn is dropped, not kept for later */
            if (given != PLAYER || FAILED(state(d, p->size, want))) fill(p, want, &frame);
            if (tell(p, want, each, out, count, peek) && given == PLAYER) p->resync = FALSE;
            LeaveCriticalSection(&lock);
            return DI_OK;
        }
        hr = f(d, each, out, count, flags);
        if (SUCCEEDED(hr) && !peek) {
            for (i = 0; out && i < *count; i++) {
                const DIDEVICEOBJECTDATA *e = (const DIDEVICEOBJECTDATA *)((BYTE *)out + i * each);
                p->sequence = e->dwSequence;
                for (j = 0; j < p->entries; j++)
                    if (p->entry[j].at == e->dwOfs) put(p->told, &p->entry[j], e->dwData);
            }
            if (!out) state(d, p->size, p->told); /* the game threw its buffer away */
        }
        LeaveCriticalSection(&lock);
        return hr;
    }
    LeaveCriticalSection(&lock);
    return f(d, each, out, count, flags);
}

static int kind_of(const DIOBJECTDATAFORMAT *o)
{
    static const GUID *const AXES[] = {&GUID_XAxis, &GUID_YAxis, &GUID_ZAxis, &GUID_RxAxis, &GUID_RyAxis, &GUID_RzAxis,
                                       &GUID_Slider};
    DWORD aspect = o->dwFlags & DIDOI_ASPECTMASK;
    int i;
    if (o->dwType & DIDFT_BUTTON) return BUTTON;
    if (o->dwType & DIDFT_POV) return POV;
    if (!(o->dwType & DIDFT_AXIS) || (aspect && aspect != DIDOI_ASPECTPOSITION)) return -1;
    for (i = 0; o->pguid && i < 7; i++)
        if (IsEqualGUID(o->pguid, AXES[i])) return i;
    i = DIDFT_GETINSTANCE(o->dwType);
    return o->pguid ? -1 : i < 6 ? i : -1; /* "any axis": Windows numbers them in this order */
}

static HRESULT WINAPI pad_format(void *d, const DIDATAFORMAT *format)
{
    HRESULT hr = ((HRESULT(WINAPI *)(void *, const DIDATAFORMAT *))original(d, 11))(d, format);
    static const Block nothing;
    int next[BUTTON + 1] = {0}, kind;
    DWORD i;
    Pad *p;
    EnterCriticalSection(&lock);
    p = pad_of(d);
    if (p && SUCCEEDED(hr)) {
        p->entries = 0;
        p->ranges_known = FALSE;
        p->size = format->dwDataSize;
        for (i = 0; p->size <= sizeof p->told && i < format->dwNumObjs && p->entries < 256; i++) {
            const DIOBJECTDATAFORMAT *o =
                (const DIOBJECTDATAFORMAT *)((const BYTE *)format->rgodf + i * format->dwObjSize);
            if ((kind = kind_of(o)) < 0) continue;
            p->entry[p->entries].at = o->dwOfs;
            p->entry[p->entries].kind = kind;
            p->entry[p->entries++].index = (o->dwType & DIDFT_ANYINSTANCE) == DIDFT_ANYINSTANCE || kind < POV
                                               ? next[kind]++ : (int)DIDFT_GETINSTANCE(o->dwType);
        }
        read_ranges(d, p);
        fill(p, p->told, &nothing);
        say("data format: %lu bytes, %d of %lu objects understood", p->size, p->entries, format->dwNumObjs);
    }
    LeaveCriticalSection(&lock);
    return hr;
}

static HRESULT WINAPI pad_set_property(void *d, REFGUID what, const DIPROPHEADER *header)
{
    HRESULT hr = ((HRESULT(WINAPI *)(void *, REFGUID, const DIPROPHEADER *))original(d, 6))(d, what, header);
    static const Block nothing;
    Pad *p;
    EnterCriticalSection(&lock);
    if ((p = pad_of(d))) {
        if (what == DIPROP_BUFFERSIZE) say("the game reads buffered data, %lu events", ((const DIPROPDWORD *)header)->dwData);
        if (what == DIPROP_RANGE && p->entries) {
            p->ranges_known = FALSE;
            read_ranges(d, p);
            fill(p, p->told, &nothing);
        }
    }
    LeaveCriticalSection(&lock);
    return hr;
}

static HRESULT acquire(void *d, int slot, BOOL wanted)
{
    HRESULT hr = ((HRESULT(WINAPI *)(void *))original(d, slot))(d);
    Pad *p;
    EnterCriticalSection(&lock);
    if ((p = pad_of(d))) {
        if (slot != 25) p->acquired = wanted;
        if (FAILED(hr) && wanted && p->acquired && p->ai) hr = DI_OK; /* the player's controller is off: the AI plays on */
    }
    LeaveCriticalSection(&lock);
    return hr;
}
static HRESULT WINAPI pad_acquire(void *d) { return acquire(d, 7, TRUE); }
static HRESULT WINAPI pad_unacquire(void *d) { return acquire(d, 8, FALSE); }
static HRESULT WINAPI pad_poll(void *d) { return acquire(d, 25, TRUE); }

static HRESULT WINAPI pad_event(void *d, HANDLE event)
{
    if (event && pad_of(d)) say("the game waits for controller events: it may not notice the AI's moves");
    return ((HRESULT(WINAPI *)(void *, HANDLE))original(d, 12))(d, event);
}

static ULONG WINAPI pad_release(void *d)
{
    ULONG left = ((ULONG(WINAPI *)(void *))original(d, 2))(d);
    int i, j, used = 0;
    if (left) return left;
    EnterCriticalSection(&lock);
    for (i = 0; i < 16; i++)
        for (j = used = 0; pads[i] && j < 4; j++) {
            if (pads[i]->object[j] == d) pads[i]->object[j] = NULL;
            used |= pads[i]->object[j] != NULL;
            if (j == 3 && !used) {
                HeapFree(GetProcessHeap(), 0, pads[i]);
                pads[i] = NULL;
                break;
            }
        }
    LeaveCriticalSection(&lock);
    return 0;
}

static HRESULT WINAPI pad_query(void *d, REFIID iid, void **out);

static void hook_pad(void *d)
{
    /* The older interfaces have fewer methods: IDirectInputDevice ends at 17, IDirectInputDevice2 at 26. */
    static const int which[] = {0, 2, 6, 7, 8, 9, 10, 11, 12, 25};
    static void *const with[] = {pad_query, pad_release, pad_set_property, pad_acquire, pad_unacquire,
                                 pad_state, pad_data,    pad_format,       pad_event,   pad_poll};
    HRESULT(WINAPI *query)(void *, REFIID, void **) = original(d, 0);
    IUnknown *narrow = NULL, *wide = NULL;
    BOOL old;
    query(d, &IID_IDirectInputDevice2A, (void **)&narrow);
    query(d, &IID_IDirectInputDevice2W, (void **)&wide);
    old = (void *)narrow != d && (void *)wide != d;
    if (narrow) IUnknown_Release(narrow);
    if (wide) IUnknown_Release(wide);
    hook(d, old ? 18 : 27, which, with, old ? 9 : 10);
}

static HRESULT WINAPI pad_query(void *d, REFIID iid, void **out)
{
    HRESULT hr = ((HRESULT(WINAPI *)(void *, REFIID, void **))original(d, 0))(d, iid, out);
    Pad *p;
    int j;
    EnterCriticalSection(&lock);
    if (SUCCEEDED(hr) && out && *out && *out != d && !IsEqualIID(iid, &IID_IUnknown) && (p = pad_of(d)) && !pad_of(*out)) {
        for (j = 0; j < 4 && p->object[j]; j++) {}
        if (j < 4) {
            p->object[j] = *out;
            hook_pad(*out);
        }
    }
    LeaveCriticalSection(&lock);
    return hr;
}

static void new_device(void *d, REFGUID id)
{
    DIDEVCAPS caps;
    BYTE type;
    int i;
    memset(&caps, 0, sizeof caps);
    caps.dwSize = sizeof(DIDEVCAPS_DX3);
    if (FAILED(((HRESULT(WINAPI *)(void *, DIDEVCAPS *))original(d, 3))(d, &caps))) return;
    type = (BYTE)caps.dwDevType;
    if (type != DIDEVTYPE_JOYSTICK && type < 0x14) return; /* keyboards and mice are never touched */
    EnterCriticalSection(&lock);
    for (i = 0; i < 16 && pads[i]; i++) {}
    if (i < 16 && !pad_of(d) && (pads[i] = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(Pad)))) {
        pads[i]->object[0] = d;
        pads[i]->gap_seen = TRUE;
        pads[i]->switched = GetTickCount() - GAP_MS;
        hook_pad(d);
        say("the game opened controller %08lX: %lu axes, %lu buttons", id ? id->Data1 : 0, caps.dwAxes, caps.dwButtons);
    }
    LeaveCriticalSection(&lock);
}

/* ---- IDirectInput ----------------------------------------------------------------------------------------------- */

static void hook_input(void *input);

static HRESULT WINAPI input_query(void *o, REFIID iid, void **out)
{
    HRESULT hr = ((HRESULT(WINAPI *)(void *, REFIID, void **))original(o, 0))(o, iid, out);
    if (SUCCEEDED(hr) && out && *out && !IsEqualIID(iid, &IID_IUnknown)) hook_input(*out);
    return hr;
}

static HRESULT WINAPI input_create(void *o, REFGUID id, void **out, IUnknown *outer)
{
    HRESULT hr =
        ((HRESULT(WINAPI *)(void *, REFGUID, void **, IUnknown *))original(o, 3))(o, id, out, outer);
    if (SUCCEEDED(hr) && out && *out) new_device(*out, id);
    return hr;
}

static HRESULT WINAPI input_create_ex(void *o, REFGUID id, REFIID iid, void **out, IUnknown *outer)
{
    HRESULT hr = ((HRESULT(WINAPI *)(void *, REFGUID, REFIID, void **, IUnknown *))original(o, 9))(o, id, iid, out, outer);
    if (SUCCEEDED(hr) && out && *out) new_device(*out, id);
    return hr;
}

/* The game takes the first controller it is shown. The kinds of pad that Æther plugs in for the AI are shown last, so
 * one that is already plugged in when the game starts does not take the player's place. */
typedef struct { DIDEVICEINSTANCEW device[64]; int n; } Found; /* the W form is the longer; both begin the same way */

static BOOL is_ai_kind(const DIDEVICEINSTANCEW *d)
{
    return d->guidProduct.Data1 == 0x028E045E || d->guidProduct.Data1 == 0x05C4054C;
}

static BOOL CALLBACK collect(const DIDEVICEINSTANCEW *d, void *context)
{
    Found *found = context;
    if (found->n < 64 && d->dwSize <= sizeof *d) memcpy(&found->device[found->n++], d, d->dwSize);
    return DIENUM_CONTINUE;
}

static HRESULT WINAPI input_enumerate(void *o, DWORD type, LPDIENUMDEVICESCALLBACKW callback, void *context, DWORD flags)
{
    HRESULT(WINAPI *f)(void *, DWORD, LPDIENUMDEVICESCALLBACKW, void *, DWORD) = original(o, 4);
    Found *found = callback ? HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof *found) : NULL;
    HRESULT hr;
    int late, i, go = DIENUM_CONTINUE;
    if (!found) return f(o, type, callback, context, flags);
    hr = f(o, type, collect, found, flags);
    for (late = 0; SUCCEEDED(hr) && late < 2; late++)
        for (i = 0; i < found->n && go == DIENUM_CONTINUE; i++)
            if (is_ai_kind(&found->device[i]) == late) {
                say("shown to the game: %08lX, type %lX", found->device[i].guidProduct.Data1, found->device[i].dwDevType);
                go = callback(&found->device[i], context);
            }
    HeapFree(GetProcessHeap(), 0, found);
    return hr;
}

static void hook_input(void *input)
{
    static const int which[] = {0, 3, 4, 9};
    static void *const with[] = {input_query, input_create, input_enumerate, input_create_ex};
    IUnknown *narrow = NULL, *wide = NULL;
    HRESULT(WINAPI *query)(void *, REFIID, void **) = original(input, 0);
    BOOL seven;
    query(input, &IID_IDirectInput7A, (void **)&narrow);
    query(input, &IID_IDirectInput7W, (void **)&wide);
    seven = (void *)narrow == input || (void *)wide == input;
    if (narrow) IUnknown_Release(narrow);
    if (wide) IUnknown_Release(wide);
    EnterCriticalSection(&lock);
    hook(input, seven ? 10 : 8, which, with, seven ? 4 : 3);
    LeaveCriticalSection(&lock);
}

/* ---- the DirectInput the game had before -------------------------------------------------------------------------- */

static BOOL CALLBACK load(INIT_ONCE *o, void *p, void **c)
{
    WCHAR here[MAX_PATH], path[MAX_PATH], *name;
    DWORD n = GetModuleFileNameW(self, here, MAX_PATH);
    if (n && n < MAX_PATH - 32 && (name = wcsrchr(here, L'\\'))) {
        wcscpy(name + 1, L"pad_turn.log");
        log_file = CreateFileW(here, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
        wcscpy(name + 1, L"dinput_next.dll");
        if (GetFileAttributesW(here) != INVALID_FILE_ATTRIBUTES) real = LoadLibraryW(wcscpy(path, here));
    }
    if (!real) {
        n = GetSystemDirectoryW(path, MAX_PATH - 16);
        wcscpy(path + n, L"\\dinput.dll");
        real = LoadLibraryW(path);
    }
    say("---- started, passing calls to %ls%s", path, real ? "" : " (COULD NOT LOAD IT)");
    return TRUE;
}

static FARPROC real_function(const char *name)
{
    InitOnceExecuteOnce(&once, load, NULL, NULL);
    return real ? GetProcAddress(real, name) : NULL;
}

static HRESULT created(const char *name, HRESULT hr, void **out)
{
    say("%s: result 0x%08lx", name, hr);
    if (SUCCEEDED(hr) && out && *out) hook_input(*out);
    return hr;
}

#define CREATE(name)                                                                                       \
    HRESULT WINAPI turn_##name(HINSTANCE game, DWORD version, void **out, IUnknown *outer)                 \
    {                                                                                                      \
        HRESULT(WINAPI *f)(HINSTANCE, DWORD, void **, IUnknown *) =                                        \
            (HRESULT(WINAPI *)(HINSTANCE, DWORD, void **, IUnknown *))real_function(#name);                \
        return created(#name, f ? f(game, version, out, outer) : DIERR_NOTFOUND, out);                     \
    }
CREATE(DirectInputCreateA)
CREATE(DirectInputCreateW)

HRESULT WINAPI turn_DirectInputCreateEx(HINSTANCE game, DWORD version, REFIID iid, void **out, IUnknown *outer)
{
    HRESULT(WINAPI *f)(HINSTANCE, DWORD, REFIID, void **, IUnknown *) =
        (HRESULT(WINAPI *)(HINSTANCE, DWORD, REFIID, void **, IUnknown *))real_function("DirectInputCreateEx");
    return created("DirectInputCreateEx", f ? f(game, version, iid, out, outer) : DIERR_NOTFOUND, out);
}

HRESULT WINAPI turn_DllGetClassObject(REFCLSID cls, REFIID iid, void **out)
{
    HRESULT(WINAPI *f)(REFCLSID, REFIID, void **) =
        (HRESULT(WINAPI *)(REFCLSID, REFIID, void **))real_function("DllGetClassObject");
    return f ? f(cls, iid, out) : CLASS_E_CLASSNOTAVAILABLE;
}

HRESULT WINAPI turn_DllCanUnloadNow(void) { return S_FALSE; } /* the hooks point in here: stay until the game ends */

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, void *reserved)
{
    HMODULE pinned;
    if (reason == DLL_PROCESS_ATTACH) {
        self = instance;
        InitializeCriticalSection(&lock);
        DisableThreadLibraryCalls(instance);
        GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN | GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS, (LPCWSTR)&self, &pinned);
    }
    return TRUE;
}
