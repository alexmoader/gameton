"""Shared approach to a single ring opening, plus conditional focus fire."""

from collections import deque

from .balance import dash_limit
from .escape import DIR, adj, dist, path


def dash(bot, m, e, *, spend_shield=False):
    if (
        m["id"] not in e.get("seenBy", ())
        or m.get("dashCooldown")
        or e.get("immunityTurns")
        or (m.get("immunityTurns") and not spend_shield)
        or (m["hp"] < 75 and m["pocket"]["cheese"])
    ):
        return
    start = tuple(m["position"])
    victim = tuple(e["position"])
    dx, dy = DIR[m["facing"]]
    pos = victim[0] - dx, victim[1] - dy
    limit = dash_limit(m)
    reserve = dash_limit(m, m["pocket"]["cheese"])
    if dist(start, pos) > reserve or pos in bot.taken:
        return
    avoid = bot.walls | bot.block | bot.balls | set(bot.tele) | set(bot.hatch)
    if bot.survival and m["hp"] <= 50:
        avoid.update(bot.unsafe_bags)
    if pos in avoid or any(
        tuple(a["position"]) == pos and a["id"] != m["id"]
        for a in bot.mice + bot.enemies
    ):
        return
    q = deque([(start, 0)])
    prev = {start: None}
    while q:
        p, d = q.popleft()
        if p == pos:
            route = path(prev, pos)
            attack = {"id": m["id"], "path": route + [victim], "target": e["id"]}
            if len(route) > limit:
                attack["boost"] = True
            facing = DIR[e["facing"]]
            damage = 50 if facing == (dx, dy) else 20 if facing == (-dx, -dy) else 30
            return damage, pos, attack
        if d < reserve:
            for a in adj(p):
                if (
                    (p, a) not in bot.spawn_edges
                    and a in bot.floor
                    and a not in prev
                    and a not in avoid
                    and a != victim
                    and d + 1 + dist(a, pos) <= reserve
                ):
                    prev[a] = p
                    q.append((a, d + 1))


def focus(bot, group):
    # Only fight within the outer lane. Count visible opponents who can
    # retaliate; use independent approach cells and conservative armor loss.
    if len(group) < 2:
        return {}
    best = 0
    selected = []
    for enemy in bot.enemies:
        victim = tuple(enemy["position"])
        if bot.rad(victim) < 0.925 * bot.radius:
            continue
        support = [m for m in group if dist(m["position"], victim) <= 12]
        nearby = [e for e in bot.enemies if dist(e["position"], victim) <= 12]
        if len(support) < len(nearby):
            continue
        ours = sum(m["hp"] + 30 * bool(m["equipment"]["armor"]) for m in support)
        theirs = sum(e["hp"] + 30 * bool(e["equipment"]["armor"]) for e in nearby)
        if ours < theirs:
            continue
        options = {}
        for m in group:
            hit = dash(bot, m, enemy)
            if hit:
                _damage, pos, cmd = hit
                if pos not in options or len(cmd["path"]) < len(
                    options[pos][2]["path"]
                ):
                    options[pos] = hit
        hits = sorted(options.values(), key=lambda x: -x[0])
        if not hits:
            continue
        active = hits[1:] if enemy["equipment"]["armor"] else hits
        power = sum(hit[0] for hit in active)
        lethal = power >= enemy["hp"]
        if not lethal and (len(active) < 2 or power < 60 or ours < 1.6 * theirs):
            continue
        value = (
            100 * lethal
            + min(power, enemy["hp"])
            - sum(len(h[2]["path"]) for h in hits)
        )
        if value > best:
            best = value
            selected = hits
    bot.taken.update(pos for _, pos, _ in selected)
    return {cmd["id"]: cmd for _, _, cmd in selected}


def prepare(bot):
    # A bend in the corridor can point outward. Release each mouse after
    # crossing and don't pull it back until it reaches the actual lane.
    group = []
    for m in bot.mice:
        i = m["id"]
        r = bot.rad(m["position"]) / bot.radius
        if r >= 0.946:
            bot.inside.discard(i)
        elif r < 0.934 or (
            bot.rally and dist(m["position"], bot.rally) <= 5 and r < 0.943
        ):
            bot.inside.add(i)
        if i not in bot.inside:
            group.append(m)
    bot.convoy_ids = {m["id"] for m in group}
    bot.shared = None
    bot.shared_gate = None
    if not group:
        bot.rally = None
        bot.captain = None
        return {}
    if bot.rally and bot.rally not in bot.block and bot.rally not in bot.walls:
        bot.shared = bot.rally
        return focus(bot, group)
    # Use one leader for a whole approach. Once it crosses the ring, the
    # group follows its actual trail instead of a fresh radial estimate.
    leader = next((m for m in bot.mice if m["id"] == bot.captain), None)
    if not leader or bot.rad(leader["position"]) < 0.82 * bot.radius:
        leader = min(group, key=lambda m: (bot.rad(m["position"]), m["id"]))
        bot.captain = leader["id"]
    p = tuple(leader["position"])
    if leader["id"] not in bot.convoy_ids:
        bot.rally = bot.shared = p
    else:
        gate = bot.return_gate(p)
        if gate:
            q, z, _ = gate
            if (dist(q, p) <= 70 or dist(q, p) <= 46 * leader["speed"]) and dist(
                q, p
            ) + dist(q, z) + dist(z, bot.center) < (900 - bot.t) * leader["speed"]:
                bot.shared_gate = gate
    return focus(bot, group)


def commands(bot):
    attacks = prepare(bot)
    if bot.survival and attacks:
        from .survival import remember_attack

        remember_attack(bot, attacks)
    if bot.dynamic:
        bot.pack.assign(bot)
    elif bot.tunnels:
        from .tunnels import escorts

        escorts(bot)
    bot.assignments = bot.allocate()
    if attacks:
        # Rally reinforcements behind the closest attacker during combat.
        bot.shared = min(
            (tuple(m["position"]) for m in bot.mice if m["id"] in attacks),
            key=lambda p: dist(p, next(iter(attacks.values()))["path"][-1]),
        )
    result = []
    for m in sorted(
        bot.mice,
        key=lambda m: (
            m["id"] in bot.pack.wave.followers,
            m["id"] != bot.captain,
            bot.rad(m["position"]),
        ),
    ):
        i = m["id"]
        if i in attacks:
            cmd = attacks[i]
            bot.prev[i] = tuple(m["position"]), cmd["path"][:-1], bot.t
        else:
            leader = bot.pack.wave.followers.get(i)
            if leader and leader[:4] in bot.log:
                # The lead chooses the passage. Other mice still compute
                # their own safe paths and independent pickup endpoints.
                bot.guides[i] = bot.goals[leader]
            cmd = bot.plan(m)
        result.append(cmd)
        if not bot.shared and i in bot.convoy_ids and i not in bot.food:
            goal = bot.goals.get(i) if cmd.get("path") else None
            if goal and goal not in bot.block and goal not in bot.walls:
                bot.shared = goal
            elif cmd.get("path"):
                bot.shared = tuple(cmd["path"][-1])
    return clear_jam(bot, result)


def clear_jam(bot, orders):
    """Stagger traffic at junctions after an observed zero-step collision."""
    if not bot.jammed:
        return orders
    starts = {m["id"]: tuple(m["position"]) for m in bot.mice}
    blocked = set(starts.values()) | {tuple(m["position"]) for m in bot.enemies}
    for cmd in orders:
        if cmd.get("target"):
            blocked.update(cmd["path"][:-1])
    # A hidden hatch or teleport may shorten distinct paths to the same
    # endpoint. Let the best protected mouse enter the overlap first.
    rank = {
        m["id"]: (bool(m["equipment"]["cap"]), m["hp"], -m["pocket"]["coins"])
        for m in bot.mice
    }
    for cmd in sorted(orders, key=lambda a: rank[a["id"]], reverse=True):
        if not cmd.get("path") or cmd.get("target"):
            continue
        route = []
        for q in cmd["path"]:
            if q in blocked:
                break
            route.append(q)
        if route:
            cmd["path"] = route
            blocked.update(route)
        else:
            del cmd["path"]
            cmd["facing"] = next(
                m.get("facing", "up") for m in bot.mice if m["id"] == cmd["id"]
            )
        bot.prev[cmd["id"]] = starts[cmd["id"]], route, bot.t
    return orders


def leave_spawn(bot, orders):
    """If the group is leaving without us, route to the ring independently."""
    if bot.spawn_turn is None or bot.t - bot.spawn_turn < 4 or bot.radius != 411:
        return orders
    by_id = {m["id"]: m for m in bot.mice}
    reserved = {tuple(m["position"]) for m in bot.enemies + bot.mice}
    reserved.update(a["path"][-2 if a.get("target") else -1] for a in orders
                    if len(a.get("path", ())) > int(bool(a.get("target"))))
    for j, a in enumerate(orders):
        i = a["id"]
        m = by_id[i]
        p = tuple(m["position"])
        if (
            m.get("immunityTurns")
            or bot.rad(p) < 395.5
            or (bot.hunt and i in bot.hunt.outside)
            or i in bot.entered
            or bot.rad(bot.departures.get(i, p)) < 395.5
            or a.get("target")
            or a.get("heal")
        ):
            continue
        if a.get("path") and bot.rad(a["path"][-1]) < 395.5:
            continue
        prev = {p: None}
        todo = [(p, 0)]
        options = []
        for u, d in todo:
            if d and u not in reserved:
                options.append((abs(bot.rad(u) - 393.5), d, u))
            if d >= m["speed"]:
                continue
            for q in adj(u):
                if (
                    q in prev
                    or q not in bot.map.cells
                    or q in bot.block
                    or q in bot.balls
                    or q in bot.hatch
                    or q in bot.tele
                    or (u, q) in bot.spawn_edges
                    or bot.avoid(m, q)
                ):
                    continue
                prev[q] = u
                todo.append((q, d + 1))
        if not options:
            continue
        _, _, q = min(options)
        if bot.rad(q) >= bot.rad(p) and a.get("path"):
            continue
        seq = path(prev, q)
        orders[j] = {"id": i, "path": seq}
        bot.prev[i] = p, seq, bot.t
        bot.log[i[:4]] = [q, len(seq)]
        bot.roles[i] = "leave_spawn"
        bot.pack.events["leave_spawn"] += 1
        reserved.add(q)
    return orders
