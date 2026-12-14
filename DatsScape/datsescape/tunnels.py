"""Recognise inward passages from actual movement and observed side walls."""

from collections import deque

from .escape import adj, dist


def narrow(walls, p, d):
    x, y = p
    dx, dy = d
    for side in (-1, 1):
        for step in (1, 2, 3):
            if (x + dy * side * step, y - dx * side * step) in walls:
                if side < 0:
                    left = step
                elif left + step <= 4:
                    return True
                break
        else:
            return False
    return False


def record(bot, i, start, steps, reason):
    trace = bot.traces.get(i, [])
    if not trace or trace[-1] != start:
        trace = [start]
    for q in steps:
        if q in trace:
            trace = trace[: trace.index(q) + 1]
        else:
            trace.append(q)
    trace = trace[-14:]
    bot.traces[i] = trace
    if reason in ("trap", "teleport") or any(p in bot.hatch for p in trace[-5:]):
        bot.passages.pop(i, None)
        bot.traces.pop(i, None)
        return
    if not steps or len(trace) < 6:
        return
    end = trace[-1]
    if bot.rad(end) > 0.93 * bot.radius:
        return
    # Test the last few tiles as well as a longer approach. A wide chamber
    # leading up to a short passage should not count against the passage.
    for n in range(5, min(11, len(trace) - 1) + 1):
        points = trace[-n - 1 :]
        gain = bot.rad(points[0]) - bot.rad(end)
        if gain < max(3, n * 0.52):
            continue
        necks = [
            narrow(bot.map.walls, q, (q[0] - p[0], q[1] - p[1]))
            for p, q in zip(points, points[1:])
        ]
        if sum(necks) * 3 >= 2 * n and any(necks[-2:]):
            bot.passages[i] = (bot.t, tuple(points))
            break


def escorts(bot):
    bot.guides = {}
    if bot.exits:
        return
    here = {m["id"]: tuple(m["position"]) for m in bot.mice}
    # Follow the strongest recent observation. Drop reports on a reversal,
    # death, teleport or a stale lead. Verify connectivity on known floor.
    candidates = []
    for i, (t, points) in bot.passages.items():
        end = points[-1]
        if i not in here or bot.t - t > 5 or bot.rad(here[i]) > bot.rad(end) + 2:
            continue
        candidates.append((bot.rad(end) + 2 * (bot.t - t), i, points))
    if not candidates:
        return
    _, leader, points = min(candidates)
    tip = points[-1]
    # Require both a proven narrow segment and 30 cells of inward gain.
    # A teleporter resets the origin and cannot qualify by itself.
    origin = bot.inward_origin.get(leader, bot.departures.get(leader, tip))
    deep = bot.reinforce and bot.rad(origin) - bot.rad(tip) >= 30
    if bot.relay and (
        not deep
        or bot.t - t > 2
        or not any(bot.rad(p) - bot.rad(tip) >= 30 for p in here.values())
    ):
        return
    paths = {tip: 0}
    toward = {}
    todo = deque([tip])
    while todo:
        p = todo.popleft()
        if paths[p] >= (144 if deep else 48):
            continue
        for q in adj(p):
            if q in paths or q not in bot.map.cells or q in bot.block or q in bot.hatch:
                continue
            paths[q] = paths[p] + 1
            toward[q] = p
            todo.append(q)
    bids = []
    for i, p in here.items():
        if (
            i == leader
            or i in bot.convoy_ids
            or p not in paths
            or bot.rad(p) - bot.rad(tip) < 5
        ):
            continue
        if paths[p] > 2.5 * dist(p, tip) + 8 or paths[p] > (900 - bot.t) * 5:
            continue
        bids.append((paths[p] - 6 * (bot.roles.get(i) == "support"), i))
    for j, (_, i) in enumerate(sorted(x for x in bids if paths[here[x[1]]] <= 48)[:2]):
        waypoint = points[-(3 + 2 * j)]
        if paths[here[i]] >= 5 + 2 * j and bot.rad(waypoint) < bot.rad(here[i]) - 1:
            bot.guides[i] = waypoint

    if not deep:
        return
    extras = []
    for _, i in bids:
        if i in bot.guides:
            continue
        p = here[i]
        # An alternative opening nearby is worth exploring. Check the
        # component away from the leader, not the leader's own frontier.
        if paths[p] < 10 or bot.rad(p) - bot.rad(tip) < 9:
            continue
        dead = not local_branch(bot, p, toward.get(p), paths)
        if not dead and bot.rad(p) - bot.rad(tip) < 30:
            continue
        extras.append((not dead, -bot.rad(p), paths[p], i))
    for j, (*_, i) in enumerate(sorted(extras)[:2]):
        waypoint = here[i]
        while paths[waypoint] > 6 + 2 * j:
            waypoint = toward[waypoint]
        if waypoint not in bot.guides.values():
            bot.guides[i] = waypoint


def local_branch(bot, start, back, paths):
    seen = {start, back}
    queue = [(start, 0)]
    for p, d in queue:
        if d >= 10:
            continue
        for q in adj(p):
            if q in seen or q in bot.walls or q in bot.block or q in bot.hatch:
                continue
            seen.add(q)
            if q not in bot.floor:
                if bot.open_space(q):
                    return True
            elif paths.get(q, 999) >= paths[start] - 2:
                queue.append((q, d + 1))
    return False


def separate(bot, m, move):
    """Allow a crossing but never send a second scout into the same blind lane."""
    if not move or m["id"] in bot.convoy_ids or move[-1] in bot.exits:
        return move
    cap = m["equipment"]["cap"]
    inner = bot.rad(m["position"]) < 0.56 * bot.radius
    history = bot.trail.get(m["id"], [])
    stalled = len(history) >= 3 and len(set(history[-3:])) == 1
    safe = []
    overlap = 0
    for q in move:
        if q in bot.swept:
            overlap += 1
            if (q not in bot.walked or overlap >= 2 or inner) and not cap:
                break
        if (
            q in bot.hatch
            and bot.hatch[q] <= bot.t
            and not cap
            and not (stalled and m["hp"] > 50)
        ):
            break
        safe.append(q)
    if len(safe) == len(move):
        return move
    while safe and (
        safe[-1] in bot.taken or safe[-1] in bot.future or safe[-1] in bot.swept
    ):
        safe.pop()
    if (
        not safe
        and tuple(m["position"]) in bot.future
        and not any(q in bot.hatch for q in move)
    ):
        return move
    return safe
