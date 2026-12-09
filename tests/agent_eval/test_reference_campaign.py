"""Read-only campaign reference and scene-recovery helpers in agent-eval/.

The campaign tests validate the owner-authored pack shipped in game-packs/ and SYNTHETIC corrupted
copies of it written to tmp_path. The frame tests use SYNTHETIC solid and noise images only; they
check that recovery detectors fail closed, not that they recognize a real scene.
"""

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent-eval"))

import mgs_campaign as campaign  # noqa: E402
import mgs_scene_retry as retry  # noqa: E402


@pytest.fixture(scope="module")
def shipped():
    return campaign.load_campaign()


def write(tmp_path, data):
    path = tmp_path / "campaign.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_shipped_reference_loads_and_is_reference_only(shipped):
    assert shipped["policy"]["default"] == "reference_only"
    visits = shipped["visits"]
    assert len(visits) == shipped["stats"]["visits"]
    assert all("actions" not in v for v in visits)
    assert all(v["live_status"] == "reference" for v in visits[1:])


def test_next_reference_walks_the_whole_chain(shipped):
    seen, cursor = [], shipped["anchors"]["start"]
    while cursor is not None:
        seen.append(cursor)
        step = campaign.next_reference(shipped, cursor)
        if step is None:
            break
        assert step["live_status"] == "reference" and step["label"]
        cursor = step["id"]
    assert seen[-1] == shipped["anchors"]["terminal"]
    assert len(seen) == len(set(seen)) == len(shipped["visits"])


def test_every_chapter_start_is_a_visit(shipped):
    ids = {v["id"] for v in shipped["visits"]}
    assert set(shipped["anchors"]["chapter_starts"].values()) <= ids


def test_unknown_visit_id_raises(shipped):
    with pytest.raises(KeyError):
        campaign.next_reference(shipped, "no-such-visit")


def corrupt(shipped, mutate):
    data = copy.deepcopy(shipped)
    mutate(data)
    return data


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d["policy"].update(default="execute"), "unsafe execution policy"),
        (lambda d: d["visits"][3].update(actions=["press"]), "unverified live authority"),
        (lambda d: d["visits"][5].update(live_status="verified"), "unverified live authority"),
        (lambda d: d["visits"][4].update(next=d["visits"][6]["id"]), "Broken visit sequence"),
        (lambda d: d["visits"].pop(10), "coverage mismatch"),
        (lambda d: d["visits"][7].update(id=d["visits"][8]["id"]), "Duplicate visit ids"),
        (lambda d: d["anchors"].update(start="v999"), "Wrong campaign anchors"),
        (lambda d: d["visits"][2].update(stage="unlisted-stage"), "Broken visit sequence"),
    ],
)
def test_corrupted_reference_is_rejected(tmp_path, shipped, mutate, message):
    with pytest.raises(ValueError, match=message):
        campaign.load_campaign(write(tmp_path, corrupt(shipped, mutate)))


def test_oversize_reference_is_rejected(tmp_path):
    path = tmp_path / "big.json"
    path.write_bytes(b" " * 128_001)
    with pytest.raises(ValueError, match="too large"):
        campaign.load_campaign(path)


def frame(kind, size=(640, 480), seed=0):
    if kind == "black":
        return Image.new("RGB", size)
    if kind == "white":
        return Image.new("RGB", size, (255, 255, 255))
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 256, (size[1], size[0], 3), dtype=np.uint8))


@pytest.mark.parametrize("kind, seed", [("black", 0), ("white", 0), ("noise", 1), ("noise", 2), ("noise", 3)])
def test_recovery_detectors_fail_closed_on_unrelated_frames(kind, seed):
    im = frame(kind, seed=seed)
    assert retry.continue_selected(im) is False
    assert retry.dock_spawn(im) is False


def test_detectors_accept_any_frame_size():
    for size in ((320, 240), (1920, 1080), (17, 9)):
        assert retry.dock_spawn(frame("black", size)) is False
        assert len(retry.dock_spawn_metrics(frame("noise", size))) == 7


def test_stable_needs_consecutive_confirmations_and_resets_on_a_miss():
    s = retry.Stable(minimum=3)
    assert [s.check(x) for x in (True, True, False, True, True, True, True)] == [
        False,
        False,
        False,
        False,
        False,
        True,
        True,
    ]
    default = retry.Stable()
    assert [default.check(x) for x in (True, True)] == [False, True]
