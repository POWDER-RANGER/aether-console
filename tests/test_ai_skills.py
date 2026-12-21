"""Skill skeleton. SYNTHETIC: scripted senses, a recording Governor and a scripted model."""

import sys
from pathlib import Path

from test_ai_player import Gov, picture, run

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_player  # noqa: E402
import ai_skills as skills  # noqa: E402


def outcomes(skill, limit=100):
    moves = []
    for _ in range(limit):
        move, outcome = skill.step(None, None)
        if outcome:
            return moves, outcome
        moves.append(move)
    raise AssertionError("the skill never ended")


def test_unknown_perception_never_moves():
    book = skills.SkillBook(route=["forward"])
    assert outcomes(book.make("cross_to_pocket")) == ([], "window closed or unknown")
    moves, outcome = outcomes(book.make("wait_for_window"))
    assert set(moves) == {"wait"} and outcome == "window unknown"
    assert outcomes(book.make("press everything"))[1] == "holding"


def test_cross_stops_when_the_window_closes_and_needs_to_see_arrival():
    seen = iter([True, False])
    closing = skills.SkillBook(skills.Senses(window_open=lambda *_: next(seen)), ["forward", "left"])
    assert outcomes(closing.make("cross_to_pocket")) == (["forward"], "window closed or unknown")
    blind = skills.SkillBook(skills.Senses(window_open=lambda *_: True), ["forward"])
    assert outcomes(blind.make("cross_to_pocket")) == (["forward"], "arrival unknown")
    sure = skills.SkillBook(skills.Senses(lambda *_: True, lambda *_: True), ["forward"])
    assert outcomes(sure.make("cross_to_pocket")) == (["forward"], "done")


def test_the_model_picks_skills_and_blind_skills_hand_the_game_back():
    asked = []

    def decide(pictures, prompt, moves):
        asked.append(tuple(moves))
        return {"move": "cross_to_pocket"}

    gov = Gov()
    player = ai_player.AIPlayer(gov, picture, decide)
    player.skills = skills.SkillBook()
    player.start()
    run(player, lambda: not player.playing)
    assert asked == [skills.SKILLS]
    assert player.error == "cross_to_pocket: no route mapped"
    assert "intent" not in gov.sent and gov.sent[-1] == "revoke"


def test_a_skill_is_dropped_on_takeback_and_skills_are_off_by_default():
    player = ai_player.AIPlayer(Gov(), picture, lambda *_: {"move": "wait_for_window"})
    assert player.skills is None
    player.skills = skills.SkillBook()
    player.start()
    run(player, lambda: player.skill is not None)
    player.stop(took_back=True)
    assert player.skill is None
