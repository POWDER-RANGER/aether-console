"""Many matches at once, spread over the processor.

Each process plays a handful of matches in step. Results go through shared memory; a small pipe says
"go" and "done". A process that loses its parent sees the pipe close and ends by itself.
"""

from __future__ import annotations

import multiprocessing as mp
import signal
import traceback
from multiprocessing.shared_memory import SharedMemory

import numpy as np

from .env import OBS_SIZE, make_env
from .settings import Stage

WAIT_SECONDS = 120
PLAYING, ENDED, CUT = 0, 1, 2  # cut = out of time: the match had more to give


def _layout(matches: int, cars: int) -> list[tuple[str, tuple[int, ...], type]]:
    return [
        ("over", (matches,), np.int64),
        ("touches", (matches,), np.int64),
        ("goals", (matches,), np.int64),
        ("choice", (matches, cars), np.int64),
        ("obs", (matches, cars, OBS_SIZE), np.float32),  # what each car sees now
        ("last_obs", (matches, cars, OBS_SIZE), np.float32),  # what it saw when its match was over
        ("reward", (matches, cars), np.float32),
    ]


def _views(memory: SharedMemory, matches: int, cars: int) -> dict[str, np.ndarray]:
    views, offset = {}, 0
    for name, shape, kind in _layout(matches, cars):
        views[name] = np.ndarray(shape, kind, memory.buf, offset)
        offset += views[name].nbytes
    return views


def _size(matches: int, cars: int) -> int:
    return sum(int(np.prod(shape)) * np.dtype(kind).itemsize for _, shape, kind in _layout(matches, cars))


def _worker(pipe, memory_name: str, stage: Stage, arena: str, ticks: int, matches: int, cars: int, seed: int):
    # Ctrl+C and shutdown reach every process at once. Only the main process decides what happens then.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    memory = SharedMemory(name=memory_name)
    try:
        v = _views(memory, matches, cars)
        envs = [make_env(stage, arena, ticks, seed + i) for i in range(matches)]
        agents = []
        for m, env in enumerate(envs):
            seen = env.reset()
            agents.append(list(seen))
            v["obs"][m] = list(seen.values())
        pipe.send_bytes(b"ready")
        while pipe.recv_bytes() == b"go":
            for m, env in enumerate(envs):
                order = agents[m]
                seen, reward, ended, cut = env.step({a: v["choice"][m, i : i + 1] for i, a in enumerate(order)})
                state = env.state
                v["reward"][m] = [reward[a] for a in order]
                v["touches"][m] = sum(car.ball_touches > 0 for car in state.cars.values())
                v["goals"][m] = state.goal_scored
                over = ENDED if ended[order[0]] else CUT if cut[order[0]] else PLAYING
                v["over"][m] = over
                if over:
                    v["last_obs"][m] = [seen[a] for a in order]
                    seen = env.reset()
                v["obs"][m] = [seen[a] for a in order]
            pipe.send_bytes(b"done")
    except (EOFError, BrokenPipeError, ConnectionResetError):
        pass  # the main process is gone
    except Exception:
        pipe.send_bytes(b"error" + traceback.format_exc().encode())
    finally:
        v = None
        memory.close()


class Matches:
    """Steps every match together. ``obs`` is always what each car sees now, one row per car."""

    def __init__(self, stage: Stage, *, arena: str, ticks: int, workers: int, matches_per_worker: int, seed: int):
        self.cars = 2 if stage.opponent else 1
        self.matches, self.rows = workers * matches_per_worker, workers * matches_per_worker * self.cars
        self.pipes, self.processes, self.memories, self.views = [], [], [], []
        context = mp.get_context("spawn")  # the only way Windows has, so use it everywhere
        try:
            for w in range(workers):
                memory = SharedMemory(create=True, size=_size(matches_per_worker, self.cars))
                self.memories.append(memory)
                self.views.append(_views(memory, matches_per_worker, self.cars))
                ours, theirs = context.Pipe()
                worker_seed = seed + 100_003 * w
                setup = (theirs, memory.name, stage, arena, ticks, matches_per_worker, self.cars, worker_seed)
                process = context.Process(target=_worker, args=setup, daemon=True, name=f"matches-{w}")
                process.start()
                theirs.close()
                self.pipes.append(ours)
                self.processes.append(process)
            self._wait(b"ready")
        except BaseException:
            self.close()
            raise

    def _wait(self, word: bytes) -> None:
        for pipe, process in zip(self.pipes, self.processes):
            try:
                if not pipe.poll(WAIT_SECONDS):
                    raise RuntimeError(f"{process.name} has not answered for {WAIT_SECONDS} seconds")
                answer = pipe.recv_bytes()
            except (EOFError, ConnectionResetError, BrokenPipeError):
                raise RuntimeError(f"{process.name} ended unexpectedly") from None
            if answer != word:
                raise RuntimeError(f"{process.name} failed:\n{answer.removeprefix(b'error').decode()}")

    def _gather(self, name: str) -> np.ndarray:
        return np.concatenate([v[name] for v in self.views])

    @property
    def obs(self) -> np.ndarray:
        return self._gather("obs").reshape(self.rows, OBS_SIZE)

    def step(self, choice: np.ndarray) -> dict[str, np.ndarray]:
        for view, part in zip(self.views, np.split(choice.reshape(self.matches, self.cars), len(self.views))):
            view["choice"][:] = part
        for pipe in self.pipes:
            pipe.send_bytes(b"go")
        self._wait(b"done")
        over = np.repeat(self._gather("over"), self.cars)
        return {
            "reward": self._gather("reward").reshape(self.rows),
            "over": over,
            "last_obs": self._gather("last_obs").reshape(self.rows, OBS_SIZE)[over == CUT],
            "touches": int(self._gather("touches").sum()),
            "goals": int(self._gather("goals").sum()),
        }

    def close(self) -> None:
        for pipe in self.pipes:
            try:
                pipe.send_bytes(b"stop")
            except OSError:
                pass
        for process in self.processes:
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(5)
        for pipe in self.pipes:
            pipe.close()
        self.views = []
        for memory in self.memories:
            memory.close()
            try:
                memory.unlink()
            except FileNotFoundError:
                pass
        self.pipes, self.processes, self.memories = [], [], []
