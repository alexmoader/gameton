"""Outer-ring geometry, squad rendezvous and short supply runs."""

from .escape import adj, dist, path

GATHER_RADIUS = 9
MAX_SPAN = 13
TRIP_STEPS = 5
TRIP_INTERVAL = 6


def position(m):
    return tuple(m["position"])


def ring_radius(b):
    return b.radius * 393.5 / 411


def on_ring(b, q):
    return -3.5 <= b.rad(q) - ring_radius(b) <= 3


def blocked(b, q):
    return (
        q in b.block or q in b.walls or q in b.balls
        or q in b.tele or q in b.hatch or q in b.exits
    )


def distances(b, goals, limit=None, ring_only=False, stops=None):
    """Shortest known routes towards goals, respecting one-way spawn doors."""
    queue = list(goals)
    costs = dict.fromkeys(queue, 0)
    pending = set(stops or ()).difference(costs)
    for p in queue:
        if (limit is not None and costs[p] >= limit) or (stops and not pending):
            break
        for q in adj(p):
            if (q in costs or q not in b.map.cells or (q, p) in b.spawn_edges
                    or blocked(b, q) or ring_only and not on_ring(b, q)):
                continue
            costs[q] = costs[p] + 1
            pending.discard(q)
            queue.append(q)
    return costs


def formation(b):
    members = [m for m in b.mice if on_ring(b, position(m))]
    b.convoy_ids = {m["id"] for m in members}
    if not members:
        return None, False
    lead = min(members, key=lambda m: (
        blocked(b, position(m)),
        sum(dist(position(m), position(a)) for a in members),
        m["id"],
    ))
    b.pack.leader = lead["id"]
    center = position(lead)
    points = [position(a) for a in members]
    if len(members) != len(b.mice) or any(
        dist(p, q) > MAX_SPAN for p in points for q in points
    ) or blocked(b, center):
        return center, False
    reach = distances(b, [center], GATHER_RADIUS, ring_only=True, stops=points)
    return center, all(p in reach for p in points)


def return_field(b, center):
    starts = {position(m) for m in b.mice}
    if center and not blocked(b, center):
        return distances(b, [center], ring_only=all(on_ring(b, p) for p in starts),
                         stops=starts)
    goals = [q for q in b.map.cells if on_ring(b, q) and not blocked(b, q)]
    return distances(b, goals, stops=starts) if goals else {}


def supplies(b, m, q):
    inv, eq = m["pocket"], m["equipment"]
    resources = b.map.resources
    if q in resources["cheese"] and inv["cheese"] < 2 + 2 * eq["belt"]:
        return 100 - m["hp"] + (30 if not inv["cheese"] else 8)
    for kind, slot, value in (("armors", "armor", 32), ("boots", "boots", 22),
                              ("caps", "cap", 16), ("belts", "belt", 12)):
        if q in resources[kind] and not eq[slot]:
            return value
    if q in b.map.bags and (m["id"], q) not in b.checked_bags:
        return 14
    return 0


def sortie(b, center, occupied, collector=None, spent=0):
    """Only one collector. Every outward edge must also work in reverse."""
    r = ring_radius(b)
    targets = {
        q for kind, items in b.map.resources.items() if kind != "coins"
        for q, (_, t) in items.items() if t == b.t
    }
    targets.update(q for q, bag in b.map.bags.items() if bag["last_seen"] == b.t)
    targets = {q for q in targets if q not in occupied and r - 3.5 - TRIP_STEPS
               <= b.rad(q) < r - 3.5 and dist(center, q) <= GATHER_RADIUS}
    if not targets:
        return
    offers = []
    for m in ([collector] if collector else b.mice):
        start = position(m)
        limit = min(TRIP_STEPS - spent, m["speed"])
        if m["hp"] <= 90 and m["pocket"]["cheese"]:
            continue
        if not any(dist(start, q) <= limit for q in targets):
            continue
        prev = {start: None}
        queue = [(start, 0)]
        for p, d in queue:
            if p in targets:
                value = supplies(b, m, p)
                if value:
                    offers.append((2 * d - value, m["id"], path(prev, p)))
            if d >= limit:
                continue
            for q in adj(p):
                if (q in prev or q not in b.map.cells or blocked(b, q)
                        or q in b.future or b.avoid(m, q) or (p, q) in b.spawn_edges
                        or (q, p) in b.spawn_edges or b.rad(q) > r + 3):
                    continue
                prev[q] = p
                queue.append((q, d + 1))
    if offers:
        _, i, route = min(offers)
        return i, route


def scout(b, occupied):
    """Look down a known entrance only when someone needs food."""
    if b.food or b.bag_orders or not any(
        m["hp"] <= 60 and not m["pocket"]["cheese"] for m in b.mice
    ):
        return
    fringe = ring_radius(b) - 3.5
    choices = []
    for m in b.mice:
        start = position(m)
        if b.rad(start) > fringe + 2 or m["hp"] <= 90 and m["pocket"]["cheese"]:
            continue
        queue = [(start, [])]
        seen = {start}
        for p, route in queue:
            if b.rad(p) < fringe and p not in occupied and not b.visits[p]:
                if any(q not in b.map.cells and q not in b.walls for q in adj(p)):
                    choices.append((m["hp"], -len(route), m["id"], route))
            if len(route) == 2:
                continue
            for q in adj(p):
                if (q in seen or q not in b.map.cells or q in b.future or blocked(b, q)
                        or b.avoid(m, q) or (q, p) in b.spawn_edges
                        or (p, q) in b.spawn_edges or b.rad(q) >= b.rad(p)):
                    continue
                seen.add(q)
                queue.append((q, route + [q]))
    if choices:
        _, _, i, route = max(choices)
        return i, route


def ring_supply(b, center, occupied):
    """Offer one known, reversible approach to useful loot within two turns."""
    targets = {q for kind in ("cheese", "armors", "boots", "caps", "belts")
               for q, (_, seen) in b.map.resources[kind].items()
               if b.t - seen <= 2 and q not in occupied and on_ring(b, q)
               and q not in b.food_claims and q not in b.future and not blocked(b, q)}
    if not targets:
        return
    offers = []
    for m in b.mice:
        start, speed = position(m), m["speed"]
        if m["hp"] <= 75 and m["pocket"]["cheese"]:
            continue
        if not any(dist(start, q) <= 2 * speed for q in targets):
            continue
        queue = [(start, 0)]
        prev = {start: None}
        for p, d in queue:
            if p in targets and supplies(b, m, p):
                route = path(prev, p)
                # Replan on the next observation. Keep the collector in formation.
                for k in range(min(d, speed), max(0, d - speed - 1), -1):
                    end = route[k - 1]
                    if (end in occupied or end in b.food_claims
                            or dist(center, end) > GATHER_RADIUS):
                        continue
                    offers.append((d - supplies(b, m, p), m["id"], route[:k]))
                    break
            if d >= 2 * speed:
                continue
            for q in adj(p):
                if (q in prev or q not in b.map.cells or not on_ring(b, q)
                        or blocked(b, q) or q in b.future or b.avoid(m, q)
                        or (p, q) in b.spawn_edges or (q, p) in b.spawn_edges):
                    continue
                prev[q] = p
                queue.append((q, d + 1))
    if offers:
        _, i, route = min(offers)
        return i, route
