"""One sequential API worker. Ctrl+C or create OUTPUT/stop to stop."""

import argparse
import getpass
import json
import os
import tempfile
import time
import warnings
from http.client import HTTPException
from pathlib import Path

from . import escape
from .api import ApiClient
from .server import API_HOST


LIVE_STRATEGIES = ("center", "hunt")


def restore(bot, source):
    """Replay observations and accepted orders locally, without resending them."""
    last = None
    with (source / "http.jsonl").open(encoding="utf-8") as log:
        for line in log:
            row = json.loads(line)
            if row.get("status") != 200:
                continue
            data = row.get("response") or {}
            if row["path"] == "/api/arena":
                key = data["roundId"], data["turnNo"]
                if key == last:
                    continue
                last = key
                bot.observe(data)
                bot.rings()
            elif (
                row["path"] == "/api/move"
                and data.get("code") == 0
                and not data.get("errors")
            ):
                orders = row["request"]
                if (orders["roundId"], orders["turnNo"]) != last:
                    continue
                starts = {m["id"]: tuple(m["position"]) for m in bot.mice}
                for a in orders.get("mice", []):
                    route = list(map(tuple, a.get("path", [])))
                    if a.get("target"):
                        route = route[:-1]
                    if a["id"] in starts:
                        bot.prev[a["id"]] = starts[a["id"]], route, bot.t
    return last


def run(
    out,
    seconds=None,
    last_turn=None,
    strategy="center",
    lattice=True,
    lanes=True,
    resume=None,
    survival=True,
    wide_food=False,
    next_strategy=None,
    after_round=None,
    logs_every=0,
    token=None,
):
    end = None if seconds is None else time.monotonic() + seconds
    bot = escape.Escape.configured(strategy)
    bot.survival = survival
    bot.wide_food = wide_food
    bot.use_lattice = lattice
    bot.use_lanes = lanes
    last = None
    for source in resume or []:
        last = restore(bot, source)
    if after_round is None and last:
        after_round = last[0]
    limit_round = None
    with ApiClient(out, token=token, interval=0.37, timeout=5) as api:
        while (end is None or time.monotonic() < end) and not (out / "stop").exists():
            try:
                status, s = api.request("GET", "/api/arena")
                if (
                    status != 200
                    or not isinstance(s, dict)
                    or not {"roundId", "turnNo", "nextTurnIn", "size"} <= s.keys()
                ):
                    if status in (401, 403):
                        break
                    time.sleep(2)
                    continue
                key = s["roundId"], s["turnNo"]
                if last_turn is not None:
                    # The last snapshot can be lost between polls. Never send
                    # the next round's first action in a bounded round run.
                    if limit_round is None:
                        limit_round = key[0]
                    if key[0] != limit_round or key[1] > last_turn:
                        break
                boundary = time.monotonic() + s["nextTurnIn"]
                if key != last and s["nextTurnIn"] > 0.49:
                    if next_strategy:
                        if after_round is None:
                            after_round = key[0]
                        elif key[0] != after_round:
                            strategy, next_strategy = next_strategy, None
                            bot = escape.Escape.configured(strategy)
                            bot.survival = survival
                            bot.wide_food = wide_food
                            bot.use_lattice = lattice
                            bot.use_lanes = lanes
                            print("Switched to", strategy, "on", key, flush=True)
                    last = key
                    t0 = time.monotonic()
                    body = bot.act(s)
                    ms = round((time.monotonic() - t0) * 1000)
                    resp = None
                    if (body["mice"] or body.get("recall")) and max(
                        time.monotonic(), api.last + api.interval
                    ) + 0.1 < boundary:
                        resp = api.request("POST", "/api/move", body)
                    info = {
                        "strategy": strategy,
                        "lanes": lanes,
                        "lattice": lattice
                        and bot.lattice is not None
                        and not bot.lattice.disabled,
                        "round": key[0],
                        "turn": key[1],
                        "best": round(bot.best, 1),
                        "mice": {
                            m["id"][:4]: [
                                m["position"],
                                round(bot.rad(m["position"])),
                                m["hp"],
                                m["pocket"]["cheese"],
                                m["pocket"]["coins"],
                                m["speed"],
                            ]
                            for m in bot.mice
                        },
                        "floor": len(bot.floor),
                        "exits": list(bot.exits),
                        "goals": bot.log,
                        "rally": bot.shared,
                        "food_orders": len(bot.food),
                        "bag_orders": len(bot.bag_orders),
                        "guides": len(bot.guides),
                        "phase": bot.pack.phase,
                        "branches": bot.pack.wave.arms,
                        "leader": (bot.pack.leader or "")[:4],
                        "anchor": bot.pack.wave.anchor
                        if bot.pack.phase in ("gather", "spread", "column")
                        else None,
                        "roles": {k[:4]: v for k, v in bot.roles.items()},
                        "squad_events": dict(bot.pack.events),
                        "recall": bool(body.get("recall")),
                        "ring": len(bot.convoy_ids),
                        "attacks": sum("target" in a for a in body["mice"]),
                        "ms": ms,
                        "result": resp,
                    }
                    with (out / "progress.jsonl").open("a") as f:
                        print(json.dumps(info), file=f)
                    if resp and "already submitted" in str(resp[1]).lower():
                        print(
                            "Another controller submitted this turn. Stopping.",
                            flush=True,
                        )
                        break
                    if (logs_every and key[1] % logs_every == 0
                            and max(time.monotonic(), api.last + api.interval) + 0.45 < boundary):
                        # Share the move client's request budget. Do not retry
                        # a telemetry read at the expense of the next command.
                        try:
                            api.logs_once()
                        except (OSError, HTTPException):
                            pass
                    if key[1] % 25 == 0:
                        print(key, info["best"], info["floor"], flush=True)
                if last_turn is not None and key[1] >= last_turn:
                    break
                time.sleep(max(0, boundary - time.monotonic() + 0.02))
            except (OSError, HTTPException) as exc:
                print(type(exc).__name__, flush=True)
                time.sleep(1)


def main(argv=None):
    args = argparse.ArgumentParser(description="Run one bot on the configured DatsEscape server.")
    args.add_argument("--output", type=Path, help="Log folder (default: new folder under data)")
    args.add_argument("--seconds", type=int)
    args.add_argument("--last-turn", type=int)
    args.add_argument("--logs-every", type=int, default=0)
    args.add_argument(
        "--strategy",
        choices=LIVE_STRATEGIES,
        default=LIVE_STRATEGIES[0],
    )
    args.add_argument("--next-strategy", choices=LIVE_STRATEGIES)
    args.add_argument("--after-round")
    args.add_argument("--resume", type=Path, nargs="+")
    args.add_argument("--wide-food", action="store_true")
    args.add_argument("--legacy-loot", action="store_true")
    args.add_argument("--no-lattice", action="store_true")
    args.add_argument("--no-lanes", action="store_true")
    opts = args.parse_args(argv)
    token = os.environ.get("DATSESCAPE_TOKEN", "").strip()
    if not token:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass("DatsEscape token: ").strip()
        except (EOFError, getpass.GetPassWarning):
            args.error("Use an interactive terminal or set DATSESCAPE_TOKEN.")
    if not token:
        args.error("Empty token. No connection made.")

    if opts.output is None:
        Path("data").mkdir(exist_ok=True)
        prefix = f"{opts.strategy}-{time.strftime('%Y%m%d-%H%M%S')}-"
        opts.output = Path(tempfile.mkdtemp(prefix=prefix, dir="data"))
    print(f"https://{API_HOST} | {opts.strategy} | {opts.output} | Ctrl+C to stop", flush=True)
    run(
        opts.output,
        opts.seconds,
        opts.last_turn,
        opts.strategy,
        not opts.no_lattice,
        not opts.no_lanes,
        opts.resume,
        not opts.legacy_loot,
        opts.wide_food,
        opts.next_strategy,
        opts.after_round,
        opts.logs_every,
        token=token,
    )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
