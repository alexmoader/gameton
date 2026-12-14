"""Falsifiable geometry hypotheses for the observed 823-square maps."""

import argparse
import json
from collections import Counter
from pathlib import Path


def band(p):
    x, y = p
    d = (x - 411) ** 2 + (y - 411) ** 2
    return 225**2 < d < 370**2 or 40**2 < d < 190**2


def predict(p, walkable):
    x, y = p
    if not band(p):
        return
    # Core of a grid junction or a paired cross-section. No extrapolation
    # along a connector: a single row of it may be a wall.
    if x % 4 in (0, 3):
        q = (x + (1 if x % 4 else -1), y)
        if band(q):
            yield q, walkable
    if y % 4 in (0, 3):
        q = (x, y + (1 if y % 4 else -1))
        if band(q):
            yield q, walkable
    for a, b in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
        if a % 4 in (0, 3) and b % 4 in (0, 3) and band((a, b)):
            yield (a, b), True


class Lattice:
    def __init__(self):
        self.forecast = {}
        self.disabled = False
        self.seen = set()

    def update(self, state):
        if tuple(state.get("size", ())) != (823, 823):
            return
        frame = {tuple(p): True for p in state.get("cells", [])}
        frame.update({tuple(p): False for p in state.get("walls", [])})
        self.seen.update(frame)
        for p, v in frame.items():
            if p in self.forecast:
                expected = self.forecast.pop(p)
                if expected != v:
                    self.disabled = True

        for p, v in frame.items():
            for q, is_floor in predict(p, v):
                if q not in self.seen:
                    self.forecast[q] = is_floor

    def overlay(self, bot, state):
        self.update(state)
        if self.disabled:
            return
        # The overlay is disposable; observations and failed moves win.
        bot.floor = bot.floor | {
            p
            for p, v in self.forecast.items()
            if v and p not in bot.walls and p not in bot.block
        }
        bot.walls = bot.walls | {
            p for p, v in self.forecast.items() if not v and p not in bot.map.cells
        }


def audit(files):
    worlds = {}
    for file in files:
        with file.open(encoding="utf-8") as f:
            for line in f:
                if not line.endswith("\n"):
                    continue
                row = json.loads(line)
                if row.get("kind") == "arena":
                    s = row["data"]
                elif row.get("path") == "/api/arena" and row.get("status") == 200:
                    s = row["response"]
                else:
                    continue
                if s.get("size") != [823, 823]:
                    continue
                frames = worlds.setdefault(s["roundId"], {})
                frame = frames.setdefault(s["turnNo"], {})
                frame.update({tuple(p): True for p in s.get("cells", [])})
                frame.update({tuple(p): False for p in s.get("walls", [])})
    for rid, frames in worlds.items():
        seen = {}
        forecast = {}
        counts = Counter()
        for _, frame in sorted(frames.items()):
            # No scoring against labels from the same observation.
            for p, v in frame.items():
                if p not in seen and p in forecast:
                    counts["verified_floor" if v else "verified_wall"] += 1
                    counts["errors"] += int(forecast[p] != v)
            seen.update(frame)
            for p, v in frame.items():
                for q, w in predict(p, v):
                    if q not in seen:
                        forecast.setdefault(q, w)
        for (x, y), v in seen.items():
            if not band((x, y)):
                continue
            if x % 4 in (0, 3) and y % 4 in (0, 3):
                counts["core"] += 1
                counts["core_walls"] += int(not v)
            for a, b in ((1, 0), (0, 1)):
                q = (x + a, y + b)
                if (x if a else y) % 4 == 3 and q in seen and band(q):
                    counts["pairs"] += 1
                    counts["different"] += int(v != seen[q])
            if (
                x % 4 == y % 4 == 3
                and all(
                    seen.get((x + i, y + j))
                    for i in range(6)
                    for j in range(6)
                    if i not in (2, 3) or j not in (2, 3)
                )
                and any(
                    seen.get((x + i, y + j)) is False for i in (2, 3) for j in (2, 3)
                )
            ):
                counts["loops"] += 1
        yield rid, dict(counts)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("files", type=Path, nargs="+")
    print(json.dumps(dict(audit(cli.parse_args().files)), indent=2))
