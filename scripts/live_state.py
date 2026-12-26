"""What a running game says about itself, read-only and in one shape for every game.

A source has read(), which returns a frozen dataclass or None; brief(), one line for the AI player; and close().
ReaderState wraps a reader that already returns a dataclass, such as the Metal Gear Solid one. MatchFeed is Rocket
League's: positions, boost, score and clock from RLBot, and the playlist from the game's own Stats API.

Both of those are local servers the player runs or switches on. Neither is started, configured or required here, and
nothing is sent to them beyond the greeting RLBot expects from a listener.
"""

import dataclasses
import json
import math
import socket
import threading
import time
from dataclasses import dataclass

RLBOT = ("127.0.0.1", 23234)
STATS = ("127.0.0.1", 49123)
RETRY_S = 2.0
FRESH_S = 1.0
MAX_BUFFER = 1_000_000
# Season, exhibition, training, workshop, training editor, custom training and local match. The numbers are a
# community list, not Psyonix's, so anything else counts as online, private matches (6) included.
OFFLINE_PLAYLISTS = frozenset({7, 8, 9, 19, 20, 21, 24})
TEAMS = ("blue", "orange")


@dataclass(frozen=True)
class Car:
    name: str
    team: str
    you: bool
    xyz: tuple
    yaw: float  # radians, 0 along +x
    speed: float
    boost: int
    demolished: bool


@dataclass(frozen=True)
class MatchState:
    phase: str
    clock: float
    overtime: bool
    blue: int
    orange: int
    ball_xyz: tuple | None
    ball_speed: float
    cars: tuple


def _xyz(vector):
    return round(vector.x), round(vector.y), round(vector.z)


def _speed(vector):
    return round(math.sqrt(vector.x**2 + vector.y**2 + vector.z**2))


def match_state(packet):
    """RLBot's GamePacket as plain data. "You" is the first car that is not a bot."""
    you = next((i for i, p in enumerate(packet.players) if not p.is_bot), None)
    cars = tuple(
        Car(
            p.name,
            TEAMS[p.team] if p.team < 2 else "none",
            i == you,
            _xyz(p.physics.location),
            round(p.physics.rotation.yaw, 3),
            _speed(p.physics.velocity),
            round(p.boost),
            p.demolished_timeout >= 0,
        )
        for i, p in enumerate(packet.players)
    )
    scores = {team.team_index: team.score for team in packet.teams}
    info, ball = packet.match_info, packet.balls[0].physics if packet.balls else None
    return MatchState(
        str(info.match_phase).rsplit(".", 1)[-1],
        round(info.game_time_remaining, 1),
        info.is_overtime,
        scores.get(0, 0),
        scores.get(1, 0),
        _xyz(ball.location) if ball else None,
        _speed(ball.velocity) if ball else 0,
        cars,
    )


def clock_text(state):
    seconds = max(0, int(state.clock))
    return f"{'+' if state.overtime else ''}{seconds // 60}:{seconds % 60:02d}"


def score_line(state):
    """For the player: score, clock, boost and ball."""
    you = next((car for car in state.cars if car.you), None)
    boost = f"   BOOST {you.boost}" if you else ""
    ball = f"   BALL {round(state.ball_speed * 0.036)} km/h" if state.ball_xyz else ""
    return f"BLUE {state.blue} : {state.orange} ORANGE   {clock_text(state)}{boost}{ball}"


def bearing(car, point):
    """Where a point lies from the driver's seat, and how far along the ground."""
    dx, dy = point[0] - car.xyz[0], point[1] - car.xyz[1]
    turn = math.degrees(math.atan2(dy, dx) - car.yaw)
    turn = round((turn + 180) % 360 - 180)
    side = "straight ahead" if abs(turn) < 10 else f"{abs(turn)} degrees to the {'right' if turn > 0 else 'left'}"
    return f"{side}, {round(math.hypot(dx, dy) / 100)} m away"


def match_brief(state):
    """For the AI player: the same facts from the driver's seat."""
    text = f"Game data: score blue {state.blue}, orange {state.orange}; clock {clock_text(state)}; {state.phase}."
    you = next((car for car in state.cars if car.you), None)
    if not you:
        return text
    if you.demolished:
        return f"{text} Your car is wrecked and will respawn."
    text += f" You are {you.team} with {you.boost} boost, moving at {round(you.speed / 100)} m/s."
    if state.ball_xyz:
        text += f" The ball is {bearing(you, state.ball_xyz)}, {round(state.ball_xyz[2] / 100)} m up."
    goal = (0, 5120 if you.team == "blue" else -5120)
    return f"{text} The goal to score in is {bearing(you, goal)}."


class ReaderState:
    """A reader that returns a dataclass (or raises while its game cannot be read) as a live state."""

    def __init__(self, read, close=None, brief=None):
        self._read, self._close, self._brief = read, close, brief

    def read(self):
        try:
            state = self._read()
        except (OSError, ValueError):
            return None
        return state if dataclasses.is_dataclass(state) else None

    def brief(self):
        state = self.read()
        return self._brief(state) if state is not None and self._brief else ""

    def close(self):
        if self._close:
            self._close()


class Feed:
    """Listen to one local server on a thread, reconnecting until closed. Keeps only the newest value."""

    def __init__(self, address, greet=None, clock=time.monotonic):
        self.address, self.greet, self.clock = address, greet, clock
        self.latest, self.at, self.error = None, None, ""
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self.done.is_set():
            try:
                with socket.create_connection(self.address, timeout=RETRY_S) as link:
                    link.settimeout(0.5)
                    if self.greet:
                        link.sendall(self.greet())
                    self.error = ""
                    self._listen(link)
            except (OSError, ValueError) as err:
                self.error = str(err)
            self.latest = self.at = None  # a closed connection says nothing about now
            self.done.wait(RETRY_S)

    def _listen(self, link):
        buffer = b""
        while not self.done.is_set():
            try:
                data = link.recv(65536)
            except TimeoutError:
                continue
            if not data:
                return
            buffer = self.take(buffer + data)
            if len(buffer) > MAX_BUFFER:
                raise ValueError("not the expected server")

    def keep(self, value):
        self.latest, self.at = value, self.clock()

    def fresh(self, within):
        latest, at = self.latest, self.at
        return latest if at is not None and self.clock() - at <= within else None

    def close(self):
        self.done.set()


class RLBotFeed(Feed):
    """RLBot v5: each message is a two-byte big-endian length and a FlatBuffer."""

    def __init__(self, address=RLBOT, clock=time.monotonic):
        import rlbot_flatbuffers as flat

        self.flat = flat
        super().__init__(address, self._greeting, clock)

    def _greeting(self):
        flat = self.flat
        listener = flat.ConnectionSettings(
            agent_id="", wants_ball_predictions=False, wants_comms=False, close_between_matches=False
        )
        messages = (flat.InterfacePacket(m).pack() for m in (listener, flat.InitComplete()))
        return b"".join(len(m).to_bytes(2, "big") + m for m in messages)

    def take(self, buffer):
        newest = None
        while len(buffer) >= 2:
            end = 2 + int.from_bytes(buffer[:2], "big")
            if len(buffer) < end:
                break
            newest, buffer = self._packet(buffer[2:end]) or newest, buffer[end:]
        if newest is not None:  # older packets of the same burst are not worth converting
            self.keep(match_state(newest))
        return buffer

    def _packet(self, body):
        try:
            message = self.flat.CorePacket.unpack(body).message
        except self.flat.InvalidFlatbuffer as err:
            raise ValueError(f"RLBot sent something unreadable: {err}") from err
        return message if isinstance(message, self.flat.GamePacket) else None


class StatsFeed(Feed):
    """The game's own Stats API: a stream of JSON objects. Only the playlist of the current match is kept."""

    def __init__(self, address=STATS, clock=time.monotonic):
        self.decoder = json.JSONDecoder()
        super().__init__(address, None, clock)

    def take(self, buffer):
        try:
            text = buffer.decode("utf-8")
        except UnicodeDecodeError:  # cut inside a character
            return buffer
        while text := text.lstrip(" \r\n\t\0"):
            try:
                message, end = self.decoder.raw_decode(text)
            except ValueError:  # the rest has not arrived
                break
            self._event(message)
            text = text[end:]
        return text.encode("utf-8")

    def _event(self, message):
        if not isinstance(message, dict):
            raise ValueError("not the Stats API")
        data = message.get("Data")
        if isinstance(data, str):
            data = json.loads(data)
        if message.get("Event") == "MatchDestroyed":
            self.latest = self.at = None
        elif message.get("Event") == "UpdateState" and isinstance(data, dict):
            playlist = (data.get("Game") or {}).get("PlaylistId")
            if isinstance(playlist, int):
                self.keep(playlist)


class MatchFeed:
    """Rocket League's live state. Works with either server missing; without both it reads None."""

    def __init__(self, rlbot=RLBOT, stats=STATS, clock=time.monotonic):
        self.missing = ""
        try:
            self.rlbot = RLBotFeed(rlbot, clock)
        except ImportError:
            self.rlbot, self.missing = None, "The rlbot_flatbuffers package is not installed."
        self.stats = StatsFeed(stats, clock)

    def read(self):
        return self.rlbot.fresh(FRESH_S) if self.rlbot else None

    def brief(self):
        state = self.read()
        return match_brief(state) if state else ""

    def online(self):
        """The playlist's number when the game itself reports one that is not known to be offline, else None."""
        playlist = self.stats.latest
        return None if playlist is None or playlist in OFFLINE_PLAYLISTS else playlist

    def close(self):
        for feed in (self.rlbot, self.stats):
            if feed:
                feed.close()


SOURCES = {"rlbot": MatchFeed}


def open_live(name):
    return SOURCES[name]() if name in SOURCES else None
