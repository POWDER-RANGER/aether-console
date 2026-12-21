"""The AI run record. SYNTHETIC: plain pictures and a made-up world."""

import dataclasses
import json
import sys
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_player  # noqa: E402
import run_log  # noqa: E402


@dataclasses.dataclass
class World:
    x: int = 7


class Gov:
    def handle(self, kind, body):
        pass


def test_a_run_records_state_intent_delta_and_outcome(tmp_path):
    journal = run_log.RunLog("reach the lift", world=World, root=tmp_path)
    player = ai_player.AIPlayer(Gov(), lambda: Image.new("RGB", (64, 48)), lambda *_: {"move": "forward"})
    player.journal = journal
    player.start()
    end = time.monotonic() + 5
    while player.playing and time.monotonic() < end:
        player.ready_at = 0.0
        player.poll()
        time.sleep(0.002)
    rows = [json.loads(line) for line in (journal.folder / "steps.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["kind"] for row in rows[:3]] == ["start", "step", "delta"]
    assert (
        rows[1]["world"] == {"x": 7}
        and rows[1]["intent"] == "forward"
        and (journal.folder / rows[1]["screen"]).exists()
    )
    assert rows[2]["screen_changed"] is False
    assert rows[-1]["kind"] == "end" and rows[-1]["reason"].startswith("stuck")


def test_no_game_to_read_says_why(tmp_path):
    read, close, why = run_log.open_world(0)
    assert read is None and close is None and why
    assert run_log.RunLog("g", note=why, root=tmp_path).sense() is None


def test_a_demonstration_row_keeps_the_pad_beside_the_screen(tmp_path):
    from aether.control.intent import GamepadFrame

    journal = run_log.RunLog("g", world=World, root=tmp_path)
    journal.demonstrate(Image.new("RGB", (64, 48)), GamepadFrame(ly=1.0, buttons=frozenset({"SOUTH"})))
    row = json.loads((journal.folder / "steps.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["kind"] == "demo" and row["pad"]["ly"] == 1.0 and row["pad"]["buttons"] == ["SOUTH"]
    assert row["world"] == {"x": 7} and (journal.folder / row["screen"]).exists()
