"""SYNTHETIC tests for the read-only world reader and probe. Every test runs against a hand-built fake memory image
(a sparse byte map with a linked actor list: cycles, bad pointers, torn reads, hundreds of nodes). No game, no process.
Passing shows the decoder walks defensively, validates every pointer and field, returns partial results and never
raises; it says NOTHING about whether the live offsets are right (those carry evidence labels in the profile)."""

import copy
import io
import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import memtap  # noqa: E402
import world_probe as wp  # noqa: E402
import world_reader as wr  # noqa: E402
import world_state as ws  # noqa: E402

PROFILE_PATH = ROOT / "game-packs" / "mgs1" / "world-profile.json"
HASH = "795f92c157d820fca62740f2144b45dd14a77d480585b60e3fec53475064f23e"
PAGE = 4096
LISTS = 0x6BFC78
NAME_BASE = 0x00700000
HEAP = 0x01000000
ACTOR_SIZE = 0xD00


def profile():
    return wr.load_world_profile(PROFILE_PATH, exe_hash=HASH)


class FakeMem(memtap.Reader):
    """SYNTHETIC sparse memory: unmapped bytes make a read return None (like an unreadable page)."""

    def __init__(self):
        self.pages = {}
        self.hook = None  # hook(addr, n, data) -> data, to inject torn reads
        self.reads = 0

    def write(self, addr, data):
        for i, b in enumerate(data):
            a = addr + i
            self.pages.setdefault(a // PAGE, bytearray(PAGE))[a % PAGE] = b

    def mapped(self, addr, n):
        return all((a // PAGE) in self.pages for a in {addr, addr + n - 1})

    def read(self, addr, n):
        self.reads += 1
        if n <= 0 or not self.mapped(addr, n):
            return None
        out = bytes(self.pages[(addr + i) // PAGE][(addr + i) % PAGE] for i in range(n))
        return self.hook(addr, n, out) if self.hook else out

    def poke(self, addr, fmt, *vals):
        self.write(addr, struct.pack("<" + fmt, *vals))


class Image:
    """Builds a fake game: globals from the real profile, actor lists, names, actors."""

    def __init__(self, prof=None):
        self.p = prof or profile()
        self.m = FakeMem()
        self.lists = {i: [] for i in range(9)}  # list index -> [actor addr]
        self.names = {}  # name -> ptr
        self.next_actor = HEAP
        self.next_name = NAME_BASE
        # empty lists first, so an untouched list is valid
        for i in range(9):
            self.link(i)

    def g(self, name, *vals):
        s = self.p["globals"][name]
        self.m.poke(wr._num(s["addr"]), s["fmt"], *vals)

    def globals_default(self, **over):
        v = dict(
            pos=(1000, 0, 2000), life=256, max_life=256, alert=0, o2=1024, status=0x40, weapon=0, item=17, stance=0,
            magazine=12, mag_capacity=12,
        )  # fmt: skip
        v.update(over)
        self.m.write(wr._num(self.p["globals"]["stage"]["addr"]), b"s02c")
        self.g("pos", *v["pos"])
        for k in ("life", "max_life", "alert", "o2", "status", "weapon", "item", "stance", "magazine", "mag_capacity"):
            self.g(k, v[k])
        ammo = [-1] * 10
        ammo[0], ammo[1], ammo[2] = 38, 101, 12
        self.g("ammo", *ammo)
        self.g("ammo_max", *([-1] * 10))
        items = [-1] * 24
        items[13], items[17], items[2], items[23] = 2, 2, 1, 0  # Ration 2, Card Lv2, BoxA, Suppressor 0
        self.g("items", *items)
        # control block: starts with the position, yaw at +0xA
        ctl = HEAP - 0x10000
        self.m.poke(ctl, "3hxxxxh", *v["pos"], v.get("yaw", 1024))
        self.g("control_ptr", ctl)
        return self

    def name_ptr(self, name):
        if name not in self.names:
            self.names[name] = self.next_name
            self.m.write(self.next_name, name.encode() + b"\0")
            self.next_name += 0x40
        return self.names[name]

    def node(self, addr, prev, nxt, fname_ptr):
        self.m.poke(addr, "8I", prev, nxt, 0, 0, 0, fname_ptr, 0, 0)

    def link(self, li):
        base = LISTS + li * 0x44
        end = base + 0x20
        chain = self.lists[li]
        prev = base
        for a in chain:
            self.m.poke(prev + 4, "I", a)  # prev.next = a (start node's next sits at base+4 too)
            nodeprev = prev
            self.m.poke(a, "I", nodeprev)
            prev = a
        self.m.poke(prev + 4, "I", end)
        self.m.poke(end, "I", prev)

    def actor(self, li, fname, **fields):
        a = self.next_actor
        self.next_actor += ACTOR_SIZE
        fp = self.name_ptr(fname)
        self.node(a, 0, 0, fp)
        self.m.write(a + 0xCF0, b"\0")  # map the whole actor struct
        self.m.write(a + ACTOR_SIZE - 1, b"\0")
        self.lists[li].append(a)
        for off, fmt, vals in fields.values():
            self.m.poke(a + off, fmt, *vals)
        self.link(li)
        return a

    def guard(
        self,
        li=2,
        pos=(0, 0, 0),
        yaw=0,
        alert=0,
        sn_dis=0,
        sn_dir=0,
        life=None,
        fname="C:\\game\\source\\Enemy\\watcher.c",
    ):
        f = {
            "pos": (0x20, "3h", pos),
            "yaw": (0x2A, "h", (yaw,)),
            "alert": (0xB98, "i", (alert,)),
            "sn_dis": (0xC24, "i", (sn_dis,)),
            "sn_dir": (0xC28, "i", (sn_dir,)),
            "vis": (0xB90, "h", (5000,)),
        }
        a = self.actor(li, fname, **f)
        if life is not None:
            tgt = self.next_actor
            self.next_actor += 0x100
            self.m.write(tgt + 0xFF, b"\0")
            self.m.poke(tgt + 0x26, "h", life)
            self.m.poke(a + 0x900, "I", tgt)
        return a

    def door(self, pos, mask=1, state=0, proc=0x7453):
        return self.actor(
            5, "C:\\game\\source\\Thing\\door.c",
            pos=(0x20, "3h", pos), mask=(0xE0, "H", (mask,)), st=(0xE2, "h", (state,)), proc=(0x100, "H", (proc,)),
        )  # fmt: skip

    def item(self, pos, typ=0, iid=13, num=1):
        return self.actor(
            6, "C:\\game\\source\\Game\\item.c",
            pos=(0x20, "3h", pos), s=(0x112, "BB", (0, typ)), i=(0x114, "hh", (iid, num)),
        )  # fmt: skip

    def reader(self, **kw):
        return wr.WorldReader(self.m, self.p, clock=lambda: 12.5, **kw)


def standard():
    img = Image().globals_default()
    img.guard(pos=(1000, 0, 3000), yaw=2048, alert=0, sn_dis=1000, sn_dir=0, life=256)  # 1000 ahead (+z)
    img.guard(pos=(4000, 0, 2000), yaw=3072, alert=255)  # 3000 on +x
    img.guard(pos=(-3000, 0, 2000), yaw=1024)  # 4000 on -x
    img.actor(1, "C:\\game\\source\\libgv\\something_else.c")  # an actor we do not decode
    img.door((12250, 0, -7000), mask=3, proc=0x85D7)
    img.item((20500, 4750, -5000), typ=0, iid=13, num=1)  # a ration
    img.item((-20000, 4750, -2500), typ=1, iid=8, num=3)  # chaff grenades
    return img


# -- profile -------------------------------------------------------------------------------------------------------------
def test_profile_loads_and_every_field_has_an_evidence_label():
    p = profile()
    assert wr.validate_profile(p) == []
    ev = wr.field_evidence(p)
    assert len(ev) > 40
    assert all(v in wr.EVIDENCE_LABELS for v in ev.values())
    assert "player_yaw" in ev and "globals.weapon" in ev and "layouts.watcher.life" in ev


def test_unverified_fields_are_exactly_the_decomp_only_ones():
    """SYNTHETIC. Pins labels: nothing may be VERIFIED that has no recorded reproduction (stance and o2 are PARTIAL)."""
    ev = wr.field_evidence(profile())
    for k in ("layouts.watcher.act_status", "layouts.watcher.target_ptr", "layouts.watcher.life", "layouts.door.state"):
        assert ev[k] == "UNVERIFIED", k
    assert all(v == "UNVERIFIED" for k, v in ev.items() if k.startswith("layouts.zako."))
    for k in (
        "layouts.watcher.pos",
        "layouts.watcher.yaw",
        "layouts.watcher.sn_dir",
        "layouts.door.proc_hash",
        "player_yaw",
    ):
        assert ev[k] == "VERIFIED", k
    assert ev["globals.stance"] == "PARTIALLY VERIFIED" and ev["globals.o2"] == "PARTIALLY VERIFIED"
    assert ev["globals.ammo"] == "PARTIALLY VERIFIED"


def test_profile_without_evidence_label_is_refused():
    p = copy.deepcopy(profile())
    del p["globals"]["alert"]["evidence"]
    assert any("globals.alert" in s for s in wr.validate_profile(p))
    with pytest.raises(ValueError, match="invalid world profile"):
        wr.WorldReader(FakeMem(), p)
    p2 = copy.deepcopy(profile())
    p2["globals"]["alert"]["evidence"] = "PROBABLY"
    assert wr.validate_profile(p2)


def test_profile_refuses_other_executable_and_needs_a_hash():
    with pytest.raises(ValueError, match="different executable"):
        wr.load_world_profile(PROFILE_PATH, exe_hash="0" * 64)
    with pytest.raises(ValueError, match="exe_path or exe_hash"):
        wr.load_world_profile(PROFILE_PATH)


def test_profile_with_a_kind_naming_a_missing_layout_is_refused():
    p = copy.deepcopy(profile())
    p["actors"]["kinds"][0]["layout"] = "nope"
    assert any("missing layout" in s for s in wr.validate_profile(p))


def test_profile_hex_strings_and_ints_both_parse():
    assert wr._num("0x20") == 32 and wr._num(32) == 32
    with pytest.raises(ValueError):
        wr._num(True)


# -- a clean read --------------------------------------------------------------------------------------------------------
def test_full_read_decodes_world():
    r = standard().reader()
    w = r.read()
    assert w.readable and w.t == 12.5 and w.stage == "s02c"
    assert w.player_xyz == (1000, 0, 2000) and w.player_yaw == 1024
    assert (w.life, w.max_life, w.alert, w.o2) == (256, 256, 0, 1024)
    inv = w.inventory
    assert (inv.weapon, inv.ammo, inv.magazine, inv.mag_capacity) == ("SOCOM", 38, 12, 12)
    assert inv.item == "Card" and inv.card_level == 2 and inv.stance == 0 and inv.status == 0x40
    assert inv.items == {"BoxA": 1, "Ration": 2, "Card": 2} and inv.items_zero == ("Suppressor",)
    assert inv.ammo_all == {"SOCOM": 38, "FAMAS": 101, "Grenade": 12} and inv.spare == 26
    assert [e.dist for e in w.enemies] == [1000.0, 3000.0, 4000.0]  # nearest first
    near = w.enemies[0]
    assert (near.x, near.y, near.z, near.yaw, near.kind, near.source) == (1000, 0, 3000, 2048, "guard", "watcher.c")
    assert (
        near.bearing == 0.0 and near.life == 256 and near.alert == 0 and near.sn_dis == 1000 and near.vision_len == 5000
    )
    assert w.enemies[1].bearing == 90.0 and w.enemies[1].alert == 255 and w.enemies[1].life is None
    assert w.enemies[2].bearing == 270.0
    # player yaw 1024 faces +x: the +x guard is dead ahead, the +z guard is 90 deg counter-clockwise
    assert w.facing_error(w.enemies[1]) == 0.0 and w.facing_error(near) == -90.0
    assert (
        len(w.doors) == 1
        and w.doors[0].proc_hash == 0x85D7
        and w.doors[0].area_mask == 3
        and w.doors[0].card_level is None
    )
    assert {i.name for i in w.items} == {"Ration", "Chaff"} and {i.num for i in w.items} == {1, 3}
    assert [i.type for i in w.items if i.name == "Chaff"] == [1]
    rep = r.report
    assert rep.ok and rep.cycles == rep.bad_pointers == rep.cap_hits == rep.duplicates == 0
    assert rep.by_file["watcher.c"] == 3 and rep.by_file["something_else.c"] == 1 and rep.nodes == 7


def test_read_is_repeatable_and_report_resets():
    r = standard().reader()
    a, b = r.read(), r.read()
    assert a.enemies == b.enemies and r.report.nodes == 7


def test_door_card_levels_come_from_the_profile_table():
    p = copy.deepcopy(profile())
    p["door_card_levels"]["levels"]["s02c:0x85D7"] = 3
    img = standard()
    img.p = p
    w = img.reader().read()
    assert w.doors[0].card_level == 3


def test_world_state_is_never_a_writer():
    r = standard().reader()
    assert not any(hasattr(r.reader, n) for n in ("write_process_memory", "write_memory"))
    ro = wr.ReadOnlyReader(FakeMem())
    assert not hasattr(ro, "write") and ro.read(1, 1) is None
    img = standard()
    before = {k: bytes(v) for k, v in img.m.pages.items()}
    img.reader().read()
    assert {k: bytes(v) for k, v in img.m.pages.items()} == before  # a read changes nothing


# -- hostile images ------------------------------------------------------------------------------------------------------
def test_cycle_is_detected_and_partial_result_returned():
    img = standard()
    chain = img.lists[2]
    img.m.poke(chain[-1] + 4, "I", chain[0])  # last.next -> first: a loop
    r = img.reader()
    w = r.read()
    assert r.report.cycles >= 1
    assert len(w.enemies) == 3  # each guard still reported exactly once
    assert len({e.id for e in w.enemies}) == 3


def test_self_loop_node_does_not_hang():
    img = standard()
    a = img.lists[2][0]
    img.m.poke(a + 4, "I", a)
    r = img.reader()
    w = r.read()
    assert r.report.cycles == 1 and len(w.enemies) == 1


def test_bad_pointers_stop_the_walk_but_keep_earlier_nodes():
    for bad in (0, 0x41414141, 0xFFFFFFF0, 0x7FFFFFF1, 0x1000):  # null, mapped-nowhere, out of range, unaligned, low
        img = standard()
        chain = img.lists[2]
        img.m.poke(chain[1] + 4, "I", bad)  # the second guard points into nothing
        r = img.reader()
        w = r.read()
        assert [e.dist for e in w.enemies] == [1000.0, 3000.0], bad  # first two kept, third lost
        assert r.report.bad_pointers >= 1, bad
        assert w.doors and w.items  # other lists are unaffected


def test_unmapped_pointer_in_range_is_counted_not_raised():
    img = standard()
    img.m.poke(img.lists[2][0] + 4, "I", 0x3333_0000)  # in range, aligned, unmapped
    r = img.reader()
    w = r.read()
    assert len(w.enemies) == 1 and r.report.bad_pointers == 1


def test_bad_filename_pointer_skips_that_actor_only():
    img = standard()
    a = img.lists[2][0]
    img.m.poke(a + 0x14, "I", 0x44440000)  # unmapped name
    r = img.reader()
    w = r.read()
    assert len(w.enemies) == 2 and r.report.bad_names == 1 and r.report.nodes == 7
    img2 = standard()
    img2.m.write(img2.names["C:\\game\\source\\Enemy\\watcher.c"], b"\x01\x02\x03garbage\0")  # unprintable name
    w2 = img2.reader().read()
    assert w2.enemies == () and w2.doors  # watcher actors no longer identifiable; others fine


def test_torn_node_read_is_retried():
    img = standard()
    r = img.reader()
    target = img.lists[2][1]
    state = {"n": 0}

    def hook(addr, n, data):
        if addr == target and n == 0x20 and state["n"] == 0:
            state["n"] += 1
            return struct.pack("<8I", 0xDEAD0000, *struct.unpack("<8I", data)[1:])  # corrupt prev on the first look
        return data

    img.m.hook = hook
    w = r.read()
    assert len(w.enemies) == 3
    assert r.report.link_mismatch == 1 and r.report.torn >= 1


def test_persistent_link_mismatch_still_returns_the_node():
    img = standard()
    img.m.poke(img.lists[2][1], "I", 0x12345670)  # prev never matches
    r = img.reader()
    w = r.read()
    assert len(w.enemies) == 3 and r.report.link_mismatch == 1


def test_torn_position_read_uses_the_settled_value():
    img = standard()
    r = img.reader()
    g = img.lists[2][0]
    state = {"n": 0}

    def hook(addr, n, data):
        if addr == g + 0x20 and n == 6:
            state["n"] += 1
            if state["n"] == 1:  # the guard moves between the first two reads
                return struct.pack("<3h", 1111, 0, 3000)
        return data

    img.m.hook = hook
    w = r.read()
    near = w.enemies[0]
    assert (near.x, near.z) == (1000, 3000) and r.report.torn == 1  # the third (settled) read wins


def test_player_position_torn_read():
    img = standard()
    r = img.reader()
    pos_addr = wr._num(img.p["globals"]["pos"]["addr"])
    state = {"n": 0}

    def hook(addr, n, data):
        if addr == pos_addr:
            state["n"] += 1
            if state["n"] == 1:
                return struct.pack("<3h", 1, 2, 3)
        return data

    img.m.hook = hook
    assert r.read().player_xyz == (1000, 0, 2000) and r.report.torn == 1


def test_200_plus_nodes_are_walked_fully():
    img = Image().globals_default()
    for _ in range(230):
        img.actor(3, "C:\\game\\source\\libgv\\noise.c")
    for i in range(5):
        img.guard(li=3, pos=(i * 100, 0, 0))
    r = img.reader()
    w = r.read()
    assert len(w.enemies) == 5 and r.report.nodes == 235 and r.report.cap_hits == 0
    assert r.report.by_file["noise.c"] == 230


def test_runaway_list_hits_the_cap_and_returns_what_it_has():
    img = Image().globals_default()
    for _ in range(600):
        img.actor(0, "C:\\game\\source\\libgv\\noise.c")
    img.guard(li=1, pos=(5, 0, 5))
    r = img.reader()
    w = r.read()
    assert r.report.cap_hits >= 1 and r.report.nodes <= 1024
    assert len(w.enemies) == 1  # list 1 is walked after the capped list 0


def test_total_cap_bounds_work_across_lists():
    p = copy.deepcopy(profile())
    p["actors"]["lists"]["max_total"] = 50
    img = Image(p).globals_default()
    for li in range(4):
        for _ in range(30):
            img.actor(li, "C:\\game\\source\\libgv\\noise.c")
    r = img.reader()
    r.read()
    assert r.report.nodes == 50 and r.report.cap_hits >= 1


def test_actor_listed_twice_across_lists_is_counted_once():
    img = standard()
    g = img.lists[2][0]
    img.lists[4].append(g)
    img.link(4)  # also rewires the node's prev/next: the same address now sits in two lists
    img.link(2)
    r = img.reader()
    w = r.read()
    assert len({e.id for e in w.enemies}) == len(w.enemies)
    assert r.report.duplicates >= 1


def test_everything_unreadable_returns_an_unreadable_state_without_raising():
    r = wr.WorldReader(FakeMem(), profile())
    w = r.read()
    assert not w.readable and w.enemies == () and w.stage is None and not r.report.ok


def test_reader_that_raises_is_survived():
    class Boom(memtap.Reader):
        def read(self, addr, n):
            raise RuntimeError("process vanished")

    w = wr.WorldReader(Boom(), profile()).read()
    assert not w.readable


def test_unexpected_internal_error_is_contained(monkeypatch):
    r = standard().reader()
    monkeypatch.setattr(r, "_inventory", lambda: 1 / 0)
    w = r.read()
    assert not w.readable and any("ZeroDivisionError" in n for n in r.report.notes)


def test_out_of_range_values_become_none_but_keep_the_actor():
    img = standard()
    img.m.poke(img.lists[2][1] + 0xB98, "i", 100000)  # alert counter beyond 255
    img.m.write(wr._num(img.p["globals"]["stage"]["addr"]), b"zz!!")  # not a stage name
    img.g("alert", 9)  # global alert beyond 3
    r = img.reader()
    w = r.read()
    assert w.stage is None and w.alert is None
    assert len(w.enemies) == 3 and {e.alert for e in w.enemies if e.dist == 3000.0} == {None}
    assert r.report.field_failures["watcher.alert"] >= 1 and r.report.field_failures["alert"] == 1


def test_guard_life_needs_a_valid_target_pointer_and_value():
    img = standard()
    near = img.lists[2][0]
    for bad in (0, 0x2222_0000, 0xFFFFFFF0):
        img.m.poke(near + 0x900, "I", bad)
        assert img.reader().read().enemies[0].life is None, hex(bad)
    tgt = img.next_actor
    img.m.write(tgt + 0x40, b"\0")
    img.m.poke(tgt + 0x26, "h", 30000)  # out of the 0..4096 range
    img.m.poke(near + 0x900, "I", tgt)
    assert img.reader().read().enemies[0].life is None
    img.m.poke(tgt + 0x26, "h", 150)
    assert img.reader().read().enemies[0].life == 150


def test_stale_control_pointer_gives_no_yaw():
    img = standard()
    img.g("pos", 9000, 0, 9000)  # the control block still holds the old position: the pointer is stale
    assert img.reader().read().player_yaw is None
    img2 = standard()
    img2.g("control_ptr", 0)
    assert img2.reader().read().player_yaw is None
    img3 = standard()
    img3.m.poke(HEAP - 0x10000 + 0xA, "h", -1024)  # negative yaw wraps into 0..4095
    assert img3.reader().read().player_yaw == 3072


def test_magazine_only_for_the_first_weapon():
    img = standard()
    img.g("weapon", 1)  # second weapon: its magazine address is unknown
    inv = img.reader().read().inventory
    assert inv.weapon == "FAMAS" and inv.ammo == 101 and inv.magazine is None and inv.mag_capacity is None
    img.g("weapon", -1)
    inv = img.reader().read().inventory
    assert inv.weapon is None and inv.ammo is None and inv.weapon_id is None


def test_not_owned_and_out_of_range_inventory():
    img = standard()
    img.g("weapon", 3)  # a weapon the player does not own (ammo -1)
    inv = img.reader().read().inventory
    assert inv.weapon == "Nikita" and inv.ammo is None
    img.g("weapon", 77)
    assert img.reader().read().inventory.weapon is None
    img.g("items", *([5000] + [-1] * 23))  # beyond range -> unknown, not a crash
    inv = img.reader().read().inventory
    assert inv.items == {} and inv.card_level == 0  # card slot -1 = not owned = level 0


def test_zako_family_and_disabled_kinds():
    img = Image().globals_default()
    img.actor(
        2, "C:\\game\\source\\Enemy\\zako11.c",
        pos=(0x20, "3h", (0, 0, 500)), yaw=(0x2A, "h", (512,)), dis=(0xC2C, "i", (500,)), life=(0xB7E, "h", (64,)),
    )  # fmt: skip
    w = img.reader().read()
    assert (
        len(w.enemies) == 1 and w.enemies[0].kind == "zako" and w.enemies[0].life == 64 and w.enemies[0].alert is None
    )
    p = copy.deepcopy(profile())
    p["actors"]["kinds"][1]["enabled"] = False
    img.p = p
    assert img.reader().read().enemies == ()


def test_actor_with_zero_position_is_still_reported():
    img2 = Image().globals_default()
    img2.actor(2, "C:\\game\\source\\Enemy\\watcher.c")  # struct mapped, position all zero: a real position
    assert len(img2.reader().read().enemies) == 1


def test_actor_with_unreadable_position_is_dropped():
    img3 = Image().globals_default()
    fp = img3.name_ptr("C:\\game\\source\\Enemy\\watcher.c")
    a3 = 0x02000000 + PAGE - 0x20  # the node fills the end of its page; the position at +0x20 is an unmapped page
    img3.node(a3, 0, 0, fp)
    img3.lists[2].append(a3)
    img3.link(2)
    r = img3.reader()
    assert r.read().enemies == ()
    assert r.report.nodes == 1


def test_enemies_without_a_known_player_position_have_no_distance():
    img = standard()
    img.g("pos", 0, 0, 0)
    w = img.reader().read()
    assert w.player_xyz == (0, 0, 0)  # (0,0,0) is a real position, distances are still computed
    assert all(e.dist is not None for e in w.enemies)
    # unreadable position: remove the page holding it
    pos_addr = wr._num(img.p["globals"]["pos"]["addr"])
    img.m.pages.pop(pos_addr // PAGE)
    w = img.reader().read()
    assert w.player_xyz is None and all(e.dist is None and e.bearing is None for e in w.enemies)


# -- read-only guarantees ------------------------------------------------------------------------------------------------
def test_sources_contain_no_write_or_input_apis():
    banned = (
        "WriteProcessMemory", "VirtualProtect", "VirtualAlloc", "CreateRemoteThread", "SendInput", "keybd_event",
        "mouse_event", "PostMessage", "SendMessage", "SetForegroundWindow", "TerminateProcess", "Popen",
        "PROCESS_VM_WRITE", "PROCESS_ALL_ACCESS",
    )  # fmt: skip
    for name in ("world_reader.py", "world_probe.py", "world_state.py"):
        src = (ROOT / "agent-eval" / "live" / name).read_text(encoding="utf-8")
        for b in banned:
            assert b not in src, f"{name} mentions {b}"
    # nothing in the three modules reads a clock for decisions except WorldReader's injected clock
    assert "time.time(" not in (ROOT / "agent-eval" / "live" / "world_state.py").read_text(encoding="utf-8")


# -- probe ---------------------------------------------------------------------------------------------------------------
def test_format_line_shows_guards_nearest_first_and_inventory():
    r = standard().reader()
    w = r.read()
    line = wp.format_line(w, r.report, max_guards=2)
    assert line.startswith("t=12.5 s02c pos=(1000,0,2000) yaw=1024")
    assert "wpn=SOCOM ammo=38 mag=12/12" in line and "card=2" in line and "stance=stand" in line
    assert "guards(3)=" in line and line.count(" d=") == 2 and "+1" in line
    assert line.index("d=1000") < line.index("d=3000")
    assert "doors=1 items=2" in line and "Ration:2" in line


def test_format_line_when_unreadable_or_sparse():
    assert "UNREADABLE" in wp.format_line(ws.WorldState(t=3.0))
    sparse = ws.WorldState(t=1.0, stage="s00a", inventory=ws.Inventory())
    line = wp.format_line(sparse)
    assert "s00a" in line and "wpn=-" in line and "guards(0)=-" in line


def test_probe_run_prints_json_lines_and_counts(tmp_path):
    r = standard().reader()
    out = io.StringIO()
    args = wp.argparse.Namespace(log=None, actors=False, raw=64, json=True, count=3, interval=0.1, max_guards=6)
    sleeps = []
    assert wp.run(r, args, out=out, sleep=sleeps.append) == 0
    lines = out.getvalue().strip().splitlines()
    assert len(lines) == 3 and sleeps == [0.1, 0.1]
    d = json.loads(lines[0])
    assert d["stage"] == "s02c" and len(d["enemies"]) == 3 and d["report"]["nodes"] == 7
    assert len(d["raw_nearest_guard_hex"]) == 128


def test_probe_actor_census():
    r = standard().reader()
    out = io.StringIO()
    args = wp.argparse.Namespace(log=None, actors=True, raw=0, json=False, count=1, interval=1.0, max_guards=6)
    assert wp.run(r, args, out=out, sleep=lambda s: None) == 0
    text = out.getvalue()
    assert "watcher.c" in text and "door.c" in text and "something_else.c" in text


def test_probe_log_inside_the_repo_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="inside the repository"):
        wp._check_log_path(str(ROOT / "agent-eval" / "probe.jsonl"))
    ok = wp._check_log_path(str(tmp_path / "probe.jsonl"))
    assert ok.name == "probe.jsonl"
    r = standard().reader()
    args = wp.argparse.Namespace(
        log=str(tmp_path / "p.jsonl"), actors=False, raw=0, json=False, count=2, interval=0.1, max_guards=6
    )
    wp.run(r, args, out=io.StringIO(), sleep=lambda s: None)
    assert len((tmp_path / "p.jsonl").read_text().splitlines()) == 2


def test_probe_main_reports_open_failure(monkeypatch, capsys):
    def fail(pid, profile_path):
        raise ValueError("world profile is for a different executable")

    monkeypatch.setattr(wp, "open_for_pid", fail)
    assert wp.main(["--pid", "1"]) == 2
    assert "different executable" in capsys.readouterr().err


# -- review fixes (all SYNTHETIC) ------------------------------------------------------------------------------------------
def test_synthetic_raising_clock_does_not_escape_read():
    def boom():
        raise RuntimeError("clock down")

    r = wr.WorldReader(memtap.BytesReader({}), profile(), clock=boom)
    w = r.read()
    assert w.t == 0.0 and not w.readable and any("clock failed" in n for n in r.report.notes)


def test_synthetic_one_bad_actor_does_not_discard_the_snapshot(monkeypatch):
    img = standard()
    r = img.reader()
    real = r._enemy
    calls = []

    def flaky(actor, name, kind, player):
        calls.append(actor)
        if len(calls) == 2:
            raise ValueError("bad actor")
        return real(actor, name, kind, player)

    monkeypatch.setattr(r, "_enemy", flaky)
    w = r.read()
    assert w.player_xyz == (1000, 0, 2000) and w.inventory is not None
    assert len(w.enemies) == 2 and r.report.field_failures["actor_decode_error"] == 1


def test_synthetic_profile_via_must_name_an_existing_field():
    p = copy.deepcopy(profile())
    p["actors"]["layouts"]["watcher"]["life"]["via"] = "no_such_field"
    assert any("via" in m and "missing" in m for m in wr.validate_profile(p))


def test_synthetic_no_player_position_means_no_yaw():
    img = standard()
    pos_addr = wr._num(img.p["globals"]["pos"]["addr"])
    img.m.pages.pop(pos_addr // PAGE)
    r = img.reader()
    w = r.read()
    assert w.player_xyz is None and w.player_yaw is None
    assert r.report.field_failures["player_yaw.no_position_check"] == 1


def test_synthetic_open_for_pid_wraps_psutil_errors(monkeypatch):
    try:
        import psutil
    except ModuleNotFoundError:  # not in requirements-dev.lock: stand in a minimal module with the same error types
        import types

        psutil = types.ModuleType("psutil")
        psutil.Error = type("Error", (Exception,), {})
        psutil.NoSuchProcess = type("NoSuchProcess", (psutil.Error,), {})
        psutil.Process = None
        monkeypatch.setitem(sys.modules, "psutil", psutil)

    def gone(pid):
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(psutil, "Process", gone)
    with pytest.raises(OSError):
        wr.open_for_pid(99999999)
