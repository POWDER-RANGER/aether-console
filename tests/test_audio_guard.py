"""A pad plugged in by USB must not keep the player's sound."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audio_guard import INPUT, OUTPUT, AudioGuard, Endpoint, pick  # noqa: E402

PAD, HEAD = Endpoint("p1", "Speakers (DualSense Wireless Controller)"), Endpoint("h1", "Speakers (Stealth 600P Gen 3)")
LAPTOP, STEAM = Endpoint("l1", "Speakers (Realtek(R) Audio)"), Endpoint("s1", "Speakers (Steam Streaming Speakers)")
PAD_MIC = Endpoint("p2", "Headset Microphone (DualSense Wireless Controller)")
HEAD_MIC, ARRAY = Endpoint("h2", "Microphone (Stealth 600P Gen 3)"), Endpoint("a2", "Microphone Array (Intel)")


class Fake:
    def __init__(self, outs, ins, out_defaults, in_defaults):
        self.lists = {OUTPUT: outs, INPUT: ins}
        self.now = {OUTPUT: dict(out_defaults), INPUT: dict(in_defaults)}

    def active(self, flow):
        return self.lists[flow]

    def defaults(self, flow):
        return dict(self.now[flow])

    def set_default(self, endpoint_id, role):
        flow = OUTPUT if any(e.id == endpoint_id for e in self.lists[OUTPUT]) else INPUT
        self.now[flow][role] = endpoint_id


def everywhere(e):
    return {0: e.id, 1: e.id, 2: e.id}


def test_sound_and_microphone_go_back_to_the_headset():
    fake = Fake(
        [LAPTOP, PAD, STEAM, HEAD], [ARRAY, HEAD_MIC, PAD_MIC], {0: "p1", 1: "p1", 2: "h1"}, everywhere(PAD_MIC)
    )
    moved = AudioGuard(fake).tick()
    assert fake.now == {OUTPUT: everywhere(HEAD), INPUT: everywhere(HEAD_MIC)}
    assert [m[2] for m in moved] == [HEAD.name, HEAD_MIC.name]
    assert AudioGuard(fake).tick() == []


def test_the_players_own_choice_is_left_alone_and_survives_a_restart(tmp_path):
    fake = Fake([LAPTOP, HEAD], [HEAD_MIC], everywhere(LAPTOP), everywhere(HEAD_MIC))
    assert AudioGuard(fake, tmp_path / "audio.json").tick() == []
    fake.lists[OUTPUT] = [HEAD, PAD, LAPTOP]  # restarted, with the pad now holding the sound
    fake.now[OUTPUT] = everywhere(PAD)
    AudioGuard(fake, tmp_path / "audio.json").tick()
    assert fake.now[OUTPUT] == everywhere(LAPTOP)


def test_a_missing_remembered_device_and_a_virtual_one_are_skipped():
    assert pick([STEAM, PAD, LAPTOP], everywhere(PAD), remembered="gone") == LAPTOP


def test_a_pad_that_is_the_only_device_keeps_the_sound():
    fake = Fake([PAD], [], everywhere(PAD), {})
    assert AudioGuard(fake).tick() == [] and fake.now[OUTPUT] == everywhere(PAD)


def test_a_damaged_note_is_ignored(tmp_path):
    (tmp_path / "audio.json").write_text("[1]", encoding="utf-8")
    assert AudioGuard(Fake([HEAD], [], everywhere(HEAD), {}), tmp_path / "audio.json").tick() == []
