"""Directed exploration of the two ring maze. Uses only current-round observations."""

from collections import Counter

from .escape import adj, dist, path
from .formation import position
from .hunt import angle
from .rally import Rally
from .lanes import look
from .tactics import Threats


def keep_pair(b):
    """Allow a loaded runner to backtrack a few turns around the inner ring."""
    inner = 0.54 * b.radius
    for m in b.mice:
        p = position(m)
        minimum = sum(max(0, abs(x - c) - 2) for x, c in zip(p, b.center))
        if minimum > (900 - b.t) * m["speed"]:
            continue
        if b.rad(p) < inner:
            return True
        best, turn = b.progress[m["id"]]
        if (m["pocket"]["coins"] and best < inner + 3 and b.t - turn <= 12
                and b.rad(p) <= inner + 3 * m["speed"]):
            return True
    return False


class Search:
    def __init__(self, b):
        self.b = b
        self.danger = Threats(b)
        self.closed = b.block | b.balls | {q for q, t in b.hatch.items() if t <= b.t}
        self.closed.update(q for q, t in b.tele.items() if t + 5 <= b.t)
        self.unsafe = b.future | {q for q, t in b.hatch.items() if t == b.t + 1}
        self.unsafe.update(q for q, t in b.tele.items() if t + 5 == b.t + 1)
        self.occupied = {position(m) for m in b.mice + b.enemies}
        self.edges = {}
        self.fronts = {}
        self.exits = self.exit_field()
        self.rally = Rally(self)
        self.cautious = None
        self.choices = []
        self.leads = []
        self.vulnerable = Counter()
        # Only stagger a compact column. Wounded mice in other branches
        # should not make this queue stop.
        self.fragile = [position(m) for m in b.mice if m["hp"] <= 75 and not m["equipment"]["cap"]]

    def exit_field(self, avoid=()):
        b = self.b
        todo = sorted(b.exits - self.closed - set(avoid))
        distance = dict.fromkeys(todo, 0)
        pending = {position(m) for m in b.mice} - distance.keys()
        for p in todo:
            if not pending:
                break
            for q in adj(p):
                if (q in distance or q not in b.map.cells or q in self.closed
                        or q in avoid or (q, p) in b.spawn_edges):
                    continue
                distance[q] = distance[p] + 1
                pending.discard(q)
                todo.append(q)
        return distance

    def neighbors(self, p):
        if p in self.edges:
            return self.edges[p]
        b = self.b
        edges, fronts = [], []
        for q in adj(p):
            if (q in self.closed or q in b.walls or (p, q) in b.spawn_edges
                    or not (0 <= q[0] < b.map.size[0] and 0 <= q[1] < b.map.size[1])):
                continue
            if q in b.floor:
                edges.append(q)
            else:
                r = b.rad(q)
                # Favour a mouth pointing inward over peeking behind the party.
                value = 3.8 * r + 4 * (r - b.rad(p))
                if r > 0.959 * b.radius:
                    value += 45
                if r <= 3 and abs(q[0] - b.center[0]) <= 2 and abs(q[1] - b.center[1]) <= 2:
                    value -= 80
                elif not b.open_space(q):
                    value += 50
                fronts.append((q, value))
        self.edges[p] = edges
        self.fronts[p] = fronts
        return edges

    def finish(self, m):
        """A longer path to a free exit this turn beats waiting in the queue."""
        b = self.b
        start = position(m)
        prev = {start: None}
        todo = [(start, 0)]
        for p, d in todo:
            if d >= m["speed"]:
                break
            for q in adj(p):
                if (q in prev or q not in b.map.cells or q in self.closed
                        or (p, q) in b.spawn_edges or b.avoid(m, q)):
                    continue
                prev[q] = p
                if q in b.exits and q not in b.taken and q not in self.occupied:
                    return path(prev, q)
                todo.append((q, d + 1))
        return []

    def approach(self, m, field):
        """A shortest path on the observed field. Allow different exit squares."""
        b = self.b
        p = position(m)
        route = []
        while field[p] > 0 and len(route) < m["speed"]:
            candidates = [q for q in adj(p) if field.get(q) == field[p] - 1
                          and (p, q) not in b.spawn_edges and not b.avoid(m, q)]
            if not candidates:
                break
            p = min(candidates, key=lambda q: (q in b.taken, q in self.unsafe,
                                                q in self.occupied, q in b.swept))
            route.append(p)
        return route

    def explore(self, m):
        b = self.b
        p, i, speed = position(m), m["id"], m["speed"]
        prev = {p: None}
        todo = [(p, 0)]
        best = None
        loot = []
        old = b.goals.get(i)
        history = b.trail[i]
        cycling = len(history) == 5 and len(set(history)) <= 3
        limit = (20 if cycling else 12) * speed
        weak = m["hp"] <= 50 and not m["equipment"]["cap"]
        follow = None
        # On the outer half, let a few scouts lead and let the rest reuse
        # the cells they actually crossed, including the turns of a passage.
        escort = weak or m["pocket"]["coins"] or len(self.leads) >= 3
        leaders = {q for q in self.leads if b.rad(q) < b.rad(p) - 4} if escort else set()
        for u, d in todo:
            if (d > limit and best) or len(prev) > 5500:
                break
            if d and d <= speed and u not in self.occupied and u not in b.taken:
                value = b.loot(m, u)
                if value and u not in self.unsafe:
                    loot.append((u, d, value))
            if u in leaders and 6 <= d <= 5 * speed and not cycling:
                if follow is None or b.rad(u) + d * 0.4 < b.rad(follow) + follow_cost:
                    follow, follow_cost = u, d * 0.4
            edges = self.neighbors(u)
            for q, value in self.fronts[u]:
                score = d + value
                if i in self.rally.behind:
                    score += 1.8 * dist(q, self.rally.front)
                if cycling:
                    score += 12 * sum(dist(q, z) < 10 for z in history)
                if old and dist(old, q) < 3:
                    score -= 4
                if best and score >= best[0]:
                    continue
                # Charge for whole neighbourhoods, not just identical cells.
                score += sum(max(0, 10 - dist(q, other)) * 1.7 for other in self.choices)
                if not best or score < best[0]:
                    best = score, u, q
            for q in edges:
                if q in prev or (q in b.map.bags and b.avoid(m, q)):
                    continue
                prev[q] = u
                todo.append((q, d + 1))
        if follow and not any(q in b.map.resources["cheese"] for q, _, _ in loot):
            b.roles[i] = "follow"
            route = path(prev, follow)
            # If possible rejoin the same track via proven steps. A small
            # detour is cheaper than testing another parallel lane at 50 HP.
            known = {p: None}
            track = [(p, 0)]
            for a, length in track:
                if a == follow:
                    route = path(known, a)
                    break
                if length >= len(route) + 4:
                    continue
                for q in self.neighbors(a):
                    if (q not in known and (q in b.walked or q == follow)
                            and not b.avoid(m, q)):
                        known[q] = a
                        track.append((q, length + 1))
            return route[:speed], follow
        if not best:
            # Small disconnected pocket: seek a fresh view or an active portal.
            portals = [(d, u, q) for u, d in todo for q in adj(u)
                       if q in b.tele and b.t - b.tele[q] >= 5 and q not in b.balls
                       and (u, q) not in b.spawn_edges and q not in b.taken]
            if portals:
                _, u, q = min(portals)
                return (path(prev, u) + [q])[:speed], q
            return [], p
        _, u, goal = best
        route = path(prev, u) + [goal]
        self.choices.append(goal)
        # A legal straight continuation is truncated at a hidden wall by the server.
        dx, dy = goal[0] - u[0], goal[1] - u[1]
        while len(route) < speed:
            a = route[-1]
            q = a[0] + dx, a[1] + dy
            if (q in self.closed or q in b.walls or (a, q) in b.spawn_edges
                    or b.avoid(m, q) or not (0 <= q[0] < b.map.size[0] and 0 <= q[1] < b.map.size[1])):
                break
            route.append(q)
        pickup = None
        for q, d, value in loot:
            gain = value - 1.5 * (d + dist(q, route[-1]) - len(route)) - 3 * b.visits[q]
            if q in b.map.resources["cheese"] and m["hp"] <= 50 and not m["pocket"]["cheese"]:
                gain += 20
            if gain > 0 and (not pickup or gain > pickup[0]):
                pickup = gain, q
        if pickup:
            b.roles[i] = "pickup"
            return path(prev, pickup[1]), pickup[1]
        return route[:speed], goal

    def order(self, m):
        b = self.b
        p, i = position(m), m["id"]
        if i in b.healing:
            b.roles[i] = "heal"
            return b.healing[i]
        field = self.exits
        if p in field and m["hp"] <= 50 and b.unsafe_bags:
            if self.cautious is None:
                self.cautious = self.exit_field(b.unsafe_bags)
            field = self.cautious
        delivering = p in field
        b.roles[i] = "deliver" if delivering else "explore"
        direct = delivering and field[p] <= m["speed"]
        action = self.danger.defense(m)
        if action and (not direct or self.danger.now[i]):
            b.roles[i] = "heal" if "heal" in action else "guard"
            b.taken.add(p)
            b.prev[i] = p, [], b.t
            return action
        if m["hp"] > 50 or m["equipment"]["cap"]:
            self.leads.append(p)
        if delivering:
            route = self.finish(m) if direct else []
            if not route:
                route = self.approach(m, field)
            goal = route[-1] if route else p
        else:
            route, goal = self.rally.route(m) or self.explore(m)
        if (self.rally.slow and b.rad(p) < self.rally.front_radius + 12
                and b.roles[i] == "explore" and b.t % 4 and p not in self.unsafe
                and not self.danger.now[i] and b.t < 800 and not b.exits):
            route = route[:max(1, m["speed"] // 3)]
        best, move = -1e9, []
        fragile = m["hp"] <= 75 and not m["equipment"]["cap"]
        stagger = (fragile and b.roles[i] in ("follow", "regroup", "portal") and b.rad(p) > 0.54 * b.radius
                   and sum(dist(p, x) <= m["speed"] for x in self.fragile) >= 5)
        for n, q in enumerate(route, 1):
            # A rolling ball can hit every mouse crossing a single square,
            # even on a track walked safely one turn ago. Stagger the queue.
            if stagger and self.vulnerable[q] >= 2 and p not in self.unsafe:
                break
            if (not delivering and q in b.swept and q not in b.walked
                    and not m["equipment"]["cap"] and m["hp"] <= 50
                    and p not in self.unsafe and len(set(b.trail[i][-3:])) > 1):
                break
            if q in b.taken or q in self.occupied:
                continue
            if q in b.exits or (abs(q[0] - b.center[0]) <= 2
                               and abs(q[1] - b.center[1]) <= 2 and not b.exits):
                move = route[:n]
                break
            if q in self.unsafe and not m["equipment"]["cap"]:
                continue
            score = n * 2 - min(b.visits[q], 4)
            if self.danger.ready:
                face = angle(route[n - 2] if n > 1 else p, q)
                score -= self.danger.risk(m, q, face)
            if score > best:
                best, move = score, route[:n]
        end = move[-1] if move else p
        b.taken.add(end)
        b.claimed.add(end)
        b.swept.update(move)
        if fragile:
            self.vulnerable.update(move)
        b.goals[i] = goal
        b.log[i[:4]] = [goal, len(move)]
        b.prev[i] = p, move, b.t
        if not move:
            return {"id": i, "facing": look(b, m)}
        return {"id": i, "path": move}

    def orders(self):
        b = self.b
        b.roles.clear()
        b.pack.phase = "exit" if self.exits else "explore"
        b.pack.events["turns_" + b.pack.phase] += 1
        mice = sorted(b.mice, key=lambda m: (self.exits.get(position(m), 1e6),
                                             m["hp"] <= 50 and not m["equipment"]["cap"],
                                             b.rad(position(m)), -m["hp"], m["id"]))
        return [self.order(m) for m in mice]
