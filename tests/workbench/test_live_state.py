"""SYNTHETIC live data: stand-in packets and local stand-in servers; no RLBot, game or memory."""

import json
import math
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "agent-eval" / "live")]

import live_state  # noqa: E402
from live_state import (  # noqa: E402
    Car,
    MatchFeed,
    ReaderState,
    bearing,
    clock_text,
    match_brief,
    match_state,
    score_line,
)


def vec(x=0.0, y=0.0, z=0.0):
    return NS(x=x, y=y, z=z)


def body(at=(0, 0, 17), moving=(0, 0, 0), yaw=0.0):
    return NS(location=vec(*at), velocity=vec(*moving), rotation=NS(yaw=yaw))


def player(name="You", team=0, bot=False, boost=33.4, wrecked=-1.0, **where):
    return NS(name=name, team=team, is_bot=bot, boost=boost, demolished_timeout=wrecked, physics=body(**where))


RESTING = body(at=(0, 0, 93))


def packet(*players, ball=RESTING, blue=2, orange=1, left=125.9, overtime=False):
    return NS(
        players=list(players),
        balls=[NS(physics=ball)] if ball else [],
        teams=[NS(team_index=0, score=blue), NS(team_index=1, score=orange)],
        match_info=NS(match_phase="MatchPhase.Active", game_time_remaining=left, is_overtime=overtime),
    )


def wait_until(check):
    end = time.monotonic() + 5
    while not check():
        assert time.monotonic() < end, "nothing arrived"
        time.sleep(0.01)


@pytest.fixture
def serve():
    """Start a local server that sends the given chunks to the first caller; returns (address, what it received)."""
    opened = []

    def start(*chunks):
        listener = socket.create_server(("127.0.0.1", 0))
        got = bytearray()

        def run():
            try:
                link, _ = listener.accept()
                opened.append(link)
                for chunk in chunks:
                    link.sendall(chunk)
                    time.sleep(0.02)
                while data := link.recv(4096):
                    got.extend(data)
            except OSError:
                pass

        threading.Thread(target=run, daemon=True).start()
        opened.append(listener)
        return listener.getsockname(), got

    yield start
    for item in opened:
        item.close()


def nowhere():
    with socket.create_server(("127.0.0.1", 0)) as free:
        return free.getsockname()


# ---- what the numbers say


def test_a_packet_becomes_plain_data_with_the_human_as_you():
    state = match_state(packet(player("Rival", 1, bot=True), player(wrecked=1.5, moving=(300, 400, 0))))
    assert (state.phase, state.clock, state.blue, state.orange) == ("Active", 125.9, 2, 1)
    assert [car.you for car in state.cars] == [False, True]
    assert state.cars[1].speed == 500 and state.cars[1].boost == 33 and state.cars[1].demolished
    assert state.cars[0].team == "orange" and not state.cars[0].demolished


def test_the_player_sees_score_clock_boost_and_ball_speed():
    fast = body(at=(0, 0, 93), moving=(0, 1000, 0))
    assert score_line(match_state(packet(player(), ball=fast))) == "BLUE 2 : 1 ORANGE   2:05   BOOST 33   BALL 36 km/h"
    assert score_line(match_state(packet(ball=None))) == "BLUE 2 : 1 ORANGE   2:05"
    assert clock_text(match_state(packet(left=61.0, overtime=True))) == "+1:01"


@pytest.mark.parametrize(
    "point, says",
    [
        ((0, 1000), "straight ahead, 10 m"),
        ((-1000, 0), "90 degrees to the right, 10 m"),  # the game's axes are left-handed
        ((1000, 0), "90 degrees to the left, 10 m"),
        ((0, -1000), "180 degrees"),
    ],
)
def test_directions_are_given_from_the_drivers_seat(point, says):
    car = Car("You", "blue", True, (0, 0, 17), math.pi / 2, 0, 0, False)
    assert bearing(car, point).startswith(says)


def test_the_ai_is_told_where_the_ball_and_its_goal_are():
    ball = body(at=(0, 2000, 500))
    text = match_brief(match_state(packet(player(yaw=math.pi / 2), ball=ball)))
    assert "score blue 2, orange 1; clock 2:05" in text and "33 boost" in text
    assert "The ball is straight ahead, 20 m away, 5 m up" in text
    assert "goal to score in is straight ahead, 51 m away" in text
    orange = match_brief(match_state(packet(player(team=1, yaw=math.pi / 2), ball=ball)))
    assert "goal to score in is 180 degrees" in orange
    assert "wrecked" in match_brief(match_state(packet(player(wrecked=2.0))))
    assert "You are" not in match_brief(match_state(packet(player(bot=True))))


# ---- the two servers


@pytest.fixture
def stand_in(monkeypatch):
    """Stands in for rlbot_flatbuffers: a message is JSON naming a packet, so the framing itself is tested."""

    class GamePacket:
        def __init__(self, blue):
            self.__dict__.update(vars(packet(player(), blue=blue)))

    class Unreadable(Exception):
        pass

    def unpack(raw):
        try:
            return NS(message=GamePacket(json.loads(raw)))
        except ValueError as err:
            raise Unreadable from err

    flat = NS(
        ConnectionSettings=lambda **kw: "listen",
        InitComplete=lambda: "ready",
        InterfacePacket=lambda message: NS(pack=message.encode),
        CorePacket=NS(unpack=unpack),
        GamePacket=GamePacket,
        InvalidFlatbuffer=Unreadable,
    )
    monkeypatch.setitem(sys.modules, "rlbot_flatbuffers", flat)


def test_it_greets_rlbot_and_keeps_the_newest_packet(serve, stand_in):
    stream = b"".join(len(m).to_bytes(2, "big") + m for m in (b"3", b"41", b"7"))
    address, got = serve(stream[:4], stream[4:])  # cut inside a message
    feed = MatchFeed(address, nowhere())
    try:
        wait_until(lambda: feed.read() and feed.read().blue == 7)
        wait_until(lambda: bytes(got) == b"\0\6listen\0\5ready")
        assert "score blue 7" in feed.brief() and feed.online() is None
        feed.rlbot.clock = lambda: time.monotonic() + 5  # a paused or silent RLBot is not shown as now
        assert feed.read() is None and feed.brief() == ""
    finally:
        feed.close()


def test_another_program_on_the_port_is_dropped(serve, stand_in):
    address, _ = serve(b"\0\5hello")
    feed = MatchFeed(address, nowhere())
    try:
        wait_until(lambda: "unreadable" in feed.rlbot.error)
        assert feed.read() is None
    finally:
        feed.close()


def test_without_rlbot_installed_the_playlist_check_still_works(serve, monkeypatch):
    monkeypatch.setitem(sys.modules, "rlbot_flatbuffers", None)
    address, _ = serve(stats(11))
    feed = MatchFeed(nowhere(), address)
    try:
        wait_until(lambda: feed.online() == 11)
        assert feed.read() is None and feed.brief() == "" and "not installed" in feed.missing
    finally:
        feed.close()


def stats(playlist, event="UpdateState"):
    return json.dumps({"Event": event, "Data": {"MatchGuid": "é", "Game": {"PlaylistId": playlist}}}).encode()


def playlists(*chunks):
    feed = live_state.StatsFeed.__new__(live_state.StatsFeed)
    feed.decoder, feed.clock, feed.latest, feed.at = json.JSONDecoder(), time.monotonic, None, None
    rest = b""
    for chunk in chunks:
        rest = feed.take(rest + chunk)
    match = MatchFeed.__new__(MatchFeed)
    match.stats = feed
    return match.online()


def test_only_known_offline_playlists_are_offline():
    assert playlists(stats(8)) is None and playlists(stats(24)) is None
    assert playlists(stats(6)) == 6  # a private match others join with a name and password
    assert playlists(stats(999)) == 999
    assert playlists() is None


def test_the_stream_may_be_cut_anywhere_and_ends_with_the_match():
    raw = json.dumps({"Event": "UpdateState", "Data": {"n": "é", "Game": {"PlaylistId": 10}}}, ensure_ascii=False)
    raw = raw.encode()
    for cut in range(len(raw)):
        assert playlists(raw[:cut], raw[cut:] + b"\r\n") == 10
    assert playlists(raw + stats(8)) is None
    assert playlists(raw, json.dumps({"Event": "MatchDestroyed", "Data": {}}).encode()) is None
    as_text = json.dumps({"Event": "UpdateState", "Data": json.dumps({"Game": {"PlaylistId": 13}})}).encode()
    assert playlists(as_text) == 13


# ---- the same shape for another game


def test_the_existing_memory_reader_fits_the_same_shape():
    world_state = pytest.importorskip("world_state")
    closed = []
    source = ReaderState(
        lambda: world_state.WorldState(life=100, stage="s01a"),
        lambda: closed.append(True),
        lambda state: f"Life {state.life}.",
    )
    assert source.read().life == 100 and source.brief() == "Life 100."
    source.close()
    assert closed

    def gone():
        raise OSError("the game closed")

    assert ReaderState(gone, brief=str).read() is None and ReaderState(gone, brief=str).brief() == ""


# ---- RLBot's real wire format, where its package is installed


def test_real_rlbot_messages_are_understood(serve):
    flat = pytest.importorskip("rlbot_flatbuffers")
    sent = flat.GamePacket(
        players=[flat.PlayerInfo(name="You", team=1, boost=50, demolished_timeout=-1, is_bot=False)],
        balls=[flat.BallInfo(physics=flat.Physics(location=flat.Vector3(100, 200, 93)))],
        teams=[flat.TeamInfo(0, 4), flat.TeamInfo(1, 5)],
        match_info=flat.MatchInfo(match_phase=flat.MatchPhase.Active, game_time_remaining=30),
    )
    raw = flat.CorePacket(sent).pack()
    address, got = serve(len(raw).to_bytes(2, "big") + raw)
    feed = MatchFeed(address, nowhere())
    try:
        wait_until(feed.read)
        state = feed.read()
        assert (state.phase, state.blue, state.orange, state.ball_xyz) == ("Active", 4, 5, (100, 200, 93))
        assert state.cars[0].you and state.cars[0].team == "orange" and state.cars[0].boost == 50
        wait_until(lambda: len(got) > 4)
        first = bytes(got[2 : 2 + int.from_bytes(got[:2], "big")])
        assert isinstance(flat.InterfacePacket.unpack(first).message, flat.ConnectionSettings)
    finally:
        feed.close()
