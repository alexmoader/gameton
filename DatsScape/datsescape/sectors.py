"""Frontier assignment for the current squad. No API dependencies."""

from collections import defaultdict

from .escape import adj, dist


def match(candidates):
    """Minimum total cost matching. DP state is a bitmask of assigned mice.

    A second or later scout may enter the same sector for a surcharge.
    """
    ids = list(candidates)
    bids = defaultdict(list)
    for k, i in enumerate(ids):
        for region, (score, task) in candidates[i].items():
            bids[region].append((1 << k, i, score, task))
    dp = {0: (0, {})}
    for group in bids.values():
        for slot in range(len(group)):
            nxt = dp.copy()
            for mask, (total, choices) in dp.items():
                for bit, i, score, task in group:
                    if mask & bit:
                        continue
                    new = mask | bit
                    val = total + score + slot * 38
                    if new not in nxt or val < nxt[new][0]:
                        nxt[new] = (val, {**choices, i: task})
            dp = nxt
    return dp[(1 << len(ids)) - 1][1]


def allocate(bot):
    if bot.exits:
        return {}
    bids = {}
    regions = {}
    # Reuse the same graph for all scouts in this tick. Group frontier
    # cells by the 16x16 patch they open onto, not by walking distance.
    graph = {}
    gain = {}
    loot = set(bot.map.bags) | set(bot.map.resources["cheese"])
    for m in bot.mice:
        start = tuple(m["position"])
        i = m["id"]
        if i in bot.convoy_ids or i in bot.guides:
            continue
        role = bot.roles.get(i)
        if (
            (not bot.tunnels or bot.relay)
            and role == "support"
            and bot.rad(start) - min(bot.rad(a["position"]) for a in bot.mice) > 10
            and bot.t - bot.stale < 12
        ):
            continue
        if bot.assign_gate(m, start) or bot.rad(start) < 0.57 * bot.radius:
            continue
        old = bot.goals.get(i)
        cap = m["equipment"]["cap"]
        reach = max(110, min(420, 65 + int(3 * (bot.rad(start) - bot.trip_best))))
        queue = [(start, 0, 0)]
        seen = {start}
        choices = {}
        for u, d, toll in queue:
            if d > reach and choices:
                break
            if u not in graph:
                graph[u] = [
                    q for q in adj(u) if q not in bot.walls and q not in bot.block
                ]
            for q in graph[u]:
                if q in seen or (u, q) in bot.spawn_edges:
                    continue
                if bot.dynamic and (bot.hatch.get(q, bot.t + 1) <= bot.t):
                    continue
                if q in bot.map.bags and bot.avoid(m, q):
                    continue
                seen.add(q)
                if q in bot.floor:
                    fee = 0
                    if q in bot.hatch and bot.hatch[q] <= bot.t:
                        if not cap and m["hp"] <= 50:
                            continue
                        fee = 4 if cap else 15
                    queue.append((q, d + 1, toll + fee))
                    continue
                if not bot.open_space(q):
                    continue
                if q not in regions:
                    # Shift toward the unseen side of the frontier.
                    region = (
                        (q[0] + 5 * (q[0] - u[0])) // 16,
                        (q[1] + 5 * (q[1] - u[1])) // 16,
                    )
                    regions[q] = region
                    if region not in gain:
                        x, y = region
                        unknown = sum(
                            (a, b) not in bot.floor and (a, b) not in bot.walls
                            for a in range(x * 16, x * 16 + 16, 3)
                            for b in range(y * 16, y * 16 + 16, 3)
                        )
                        resources = sum((a // 16, b // 16) == region for a, b in loot)
                        gain[region] = unknown * 0.33 + min(resources, 2) * 4
                region = regions[q]
                r = bot.rad(q)
                score = (d + toll) * 5 / m["speed"] + 2.35 * r - gain[region]
                if bot.dynamic:
                    from .pack import frontier_bonus

                    score += r - frontier_bonus(bot, u, q)
                if role in ("scout", "explorer"):
                    score += 0.75 * r
                elif (
                    role in ("left", "right")
                    and bot.t - bot.entered.get(i, (bot.spawn_turn, None))[0] < 18
                ):
                    x, y = bot.entered.get(i, (None, bot.departures[i]))[1]
                    side = (
                        (x - bot.center[0]) * (q[1] - y)
                        - (y - bot.center[1]) * (q[0] - x)
                    ) / bot.radius
                    score += max(-28, min(28, side)) * (1 if role == "left" else -1)
                if r > 0.957 * bot.radius:
                    score += 60
                if old and dist(old, q) < 5:
                    score -= 7
                if q in loot:
                    score -= 4
                if region not in choices or score < choices[region][0]:
                    choices[region] = (score, (u, q))
        if choices:
            bids[i] = dict(sorted(choices.items(), key=lambda kv: kv[1][0])[:10])
    return match(bids)
