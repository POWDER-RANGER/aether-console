"""SYNTHETIC. A tiny Game Boy cartridge written for these tests, assembled here byte by byte.

Hold right to walk; 60 steps finish a level. Hold left to lose lives; three are gone in three frames.
C000 level (0-based), C001 steps, C002 lives, C003 this frame's result: 2 level finished, 1 out of lives, else 0.
"""

LEVEL, STEPS, LIVES, RESULT = 0xC000, 0xC001, 0xC002, 0xC003
STEP_OPERAND = "step"  # label of the byte that says how far one frame of walking goes


def build() -> tuple[bytes, dict[str, int]]:
    code, labels, jumps = bytearray(), {}, []
    origin = 0x150

    def put(*items):
        for item in items:
            code.append(item)

    def label(name):
        labels[name] = origin + len(code)

    def jump(op, name):
        put(op, 0)
        jumps.append((len(code), name))

    def store(address):
        put(0xEA, address & 0xFF, address >> 8)

    def fetch(address):
        put(0xFA, address & 0xFF, address >> 8)

    put(0xF3, 0x31, 0xFE, 0xFF, 0xAF)  # di; sp = FFFE; a = 0
    for address in (LEVEL, STEPS, RESULT):
        store(address)
    put(0x3E, 3)
    store(LIVES)
    put(0x3E, 0x91, 0xE0, 0x40, 0x3E, 1, 0xE0, 0xFF, 0xFB)  # screen on, vblank interrupt on
    label("loop")
    put(0x76, 0x00, 0xAF)  # wait for vblank; a = 0
    store(RESULT)
    put(0x3E, 0x20, 0xE0, 0x00, 0xF0, 0x00, 0xF0, 0x00, 0x2F, 0x47)  # b = the d-pad, pressed = 1
    put(0xE6, 0x01)
    jump(0x28, "not_right")
    fetch(STEPS)
    put(0xC6)
    label(STEP_OPERAND)
    put(1)
    store(STEPS)
    put(0xFE, 60)
    jump(0x38, "not_right")
    put(0xAF)
    store(STEPS)
    fetch(LEVEL)
    put(0x3C)
    store(LEVEL)
    put(0x3E, 2)
    store(RESULT)
    label("not_right")
    put(0x78, 0xE6, 0x02)
    jump(0x28, "loop")
    fetch(LIVES)
    put(0x3D)
    store(LIVES)
    jump(0x20, "loop")
    put(0x3E, 3)
    store(LIVES)
    put(0x3E, 1)
    store(RESULT)
    jump(0x18, "loop")
    for at, name in jumps:
        code[at - 1] = (labels[name] - (origin + at)) & 0xFF

    rom = bytearray(0x8000)
    rom[0x40] = 0xD9  # reti
    rom[0x100:0x104] = bytes((0x00, 0xC3, origin & 0xFF, origin >> 8))
    rom[0x134 : 0x134 + 8] = b"SYNTHETC"
    rom[0x14D] = -sum(b + 1 for b in rom[0x134:0x14D]) & 0xFF
    rom[origin : origin + len(code)] = code
    return bytes(rom), labels


def genie(address: int, value: int, expect: int) -> str:
    """The Game Genie code for one byte of the cartridge."""
    old = expect ^ 0xBA
    old = (old << 2 | old >> 6) & 0xFF
    d = (value >> 4, value & 15, address >> 8 & 15, address >> 4 & 15, address & 15, address >> 12 ^ 15)
    text = "".join(f"{n:X}" for n in (*d, old >> 4, 0, old & 15))
    return f"{text[:3]}-{text[3:6]}-{text[6:]}"


def game() -> dict:
    """A shelf entry for the synthetic cartridge."""
    labels = build()[1]
    return {
        "id": "synthetic",
        "title": "Synthetic walk",
        "goal": {"name": "level", "watch": hex(RESULT), "passed": 2, "failed": 1, "level": hex(LEVEL)},
        "cheats": [
            {"id": "lives", "label": "Endless lives", "hold": {hex(LIVES): 3}},
            {"id": "stride", "label": "Long stride", "genie": [genie(labels[STEP_OPERAND], 10, 1)]},
        ],
    }
