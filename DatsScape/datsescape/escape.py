"""Shared frontier exploration, with a separate local movement planner."""

import math
from collections import Counter
from heapq import heappop, heappush

from .world import WorldMemory

DIR = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


def adj(p):
    x, y = p
    return (x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)


def dist(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def path(prev, p):
    out = []
    while prev[p] is not None:
        out.append(p)
        p = prev[p]
    return out[::-1]


STRATEGIES = (
    "center",
    "center_team",
    "hybrid",
    "wide",
    "wave",
    "hunt",
    "pack",
    "frontier",
    "sectors",
    "adaptive",
    "convoy",
    "regroup",
    "tunnels",
    "reinforce",
    "relay",
)


class Escape:
    @classmethod
    def configured(cls, strategy):
        if strategy not in STRATEGIES:
            raise ValueError(f"Unknown strategy {strategy}")
        bot = cls()
        bot.use_sectors = strategy != "frontier"
        bot.relay = strategy == "relay"
        bot.dynamic = strategy in ("pack", "hybrid", "wide", "wave", "hunt")
        bot.mode = strategy
        bot.reinforce = strategy == "reinforce" or bot.relay or bot.dynamic
        bot.tunnels = strategy in ("center", "center_team", "tunnels") or bot.reinforce
        bot.regroup = strategy == "regroup" or bot.tunnels
        bot.convoy = strategy == "convoy" or bot.regroup
        bot.adaptive = strategy == "adaptive" or bot.convoy
        return bot

    use_sectors = True
    use_lattice = True
    use_lanes = True
    adaptive = False
    convoy = False
    regroup = False
    tunnels = False
    reinforce = False
    relay = False
    dynamic = False
    mode = "pack"
    survival = True
    wide_food = False

    def __init__(self):
        from .pack import Pack

        self.pack = Pack()
        self.hunt = None
        self.lattice = None
        self.map = WorldMemory()
        self.block = set()
        self.spawn_edges = set()
        self.peeked = set()
        self.hatch = {}
        self.tele = {}
        self.portal_destinations = {}
        self.regroup_ids = set()
        self.prev = {}
        self.healing = {}
        self.goals = {}
        self.exits = set()
        self.visits = Counter()
        self.trail = {}
        self.best = 1e6
        self.escorts = set()
        self.log = {}
        self.tele_tries = Counter()
        self.ball_tracks = {}
        self.gates = [{}, {}]
        self.entry = {}
        self.previous_ids = set()
        self.passed = set()
        self.arrived = set()
        self.departures = {}
        self.runners = set()
        self.roles = {}
        self.convoy_ids = set()
        self.captain = None
        self.rally = None
        self.entered = {}
        self.inside = set()
        self.shared = None
        self.shared_gate = None
        self.spawn_turn = None
        self.trip_best = 1e6
        self.stale = 0
        self.progress = {}
        self.inward_origin = {}
        self.traces = {}
        self.passages = {}
        self.walked = set()
        self.guides = {}
        self.inspected = {}
        self.finishes = {}
        self.bag_orders = {}
        self.checked_bags = {}
        self.food_claims = {}
        self.food = {}
        self.unsafe_bags = set()

    def observe(self, s):
        if s["roundId"] != self.map.round_id:
            self.__init__()
        self.map.update(s)
        self.t = s["turnNo"]
        self.center = tuple(n // 2 for n in self.map.size)
        self.radius = min(self.center)
        self.exits.update(map(tuple, s.get("evacuationCells", [])))
        self.walls = self.map.walls
        self.floor = self.map.cells
        self.floor.update(self.exits)
        self.jammed = (
            sum(
                mv.get("reason") == "collision" and not mv.get("steps")
                for mv in s.get("moves", [])
            )
            >= 2
        )
        for mv in s.get("moves", []):
            i = mv["mouseId"]
            if i not in self.prev:
                continue
            origin, route, t = self.prev[i]
            if t != self.t - 1:
                continue
            n = mv.get("steps", 0)
            self.floor.update(route[:n])
            reason = mv.get("reason")
            if self.tunnels:
                from .tunnels import record

                self.walked.update(route[:n])
                record(self, i, origin, route[:n], reason)
                if reason == "teleport":
                    self.inward_origin.pop(i, None)
            if reason == "spawn" and n < len(route):
                # The server forbids re-entry, not leaving the same doorway.
                self.spawn_edges.add((route[n - 1] if n else origin, route[n]))
            if reason == "wall" and n < len(route):
                self.block.add(route[n])
            if reason in ("trap", "teleport") and (
                mv.get("alive") or n < len(route) or reason == "teleport"
                or (self.mode in ("center", "center_team") and n and n == len(route)
                    and tuple(mv.get("position", ())) == route[-1])
            ):
                pos = route[n - 1] if n else origin
                if reason == "trap":
                    self.hatch[pos] = t + 5
                else:
                    self.tele[pos] = t
                    self.tele_tries[pos] += 1
                    if self.mode == "center_team" and mv.get("position"):
                        self.portal_destinations.setdefault(pos, set()).add(tuple(mv["position"]))
        self.mice = s.get("mice", [])
        if self.mice and not self.previous_ids.intersection(m["id"] for m in self.mice):
            starts = [tuple(m["position"]) for m in self.mice]
            self.block = {
                p
                for p in self.block
                if p not in self.floor or all(dist(p, a) > 8 for a in starts)
            }
        self.enemies = s.get("enemy", [])
        for e in self.enemies:
            self.floor.add(tuple(e["position"]))
            self.floor.update(map(tuple, e.get("walked", [])))
        self.balls = set()
        visible = set(map(tuple, s.get("cells", [])))
        self.visible = visible
        self.traffic = Counter()
        self.swept = set()
        self.future = set()
        self.ball_tracks = {
            pos: state
            for pos, state in self.ball_tracks.items()
            if pos not in visible
            and state[3] == self.t
            and (self.t - state[2] <= 8 or pos in self.floor)
        }
        for b in s.get("traps", []):
            if b.get("type") != "ball":
                continue
            p = tuple(b["position"])
            dx, dy = DIR[b["facing"]]
            self.ball_tracks[p] = (dx, dy, self.t, self.t)
        following = {}
        for p, (dx, dy, seen, _) in self.ball_tracks.items():
            self.balls.add(p)
            for _ in range(6):
                q = p[0] + dx, p[1] + dy
                if q in self.walls:
                    dx, dy = -dx, -dy
                    q = p[0] + dx, p[1] + dy
                p = q
                self.balls.add(p)
            following[p] = (dx, dy, seen, self.t + 1)
            self.future.add(p)
            for _ in range(6):
                q = p[0] + dx, p[1] + dy
                if q in self.walls:
                    dx, dy = -dx, -dy
                    q = p[0] + dx, p[1] + dy
                self.future.add(q)
                p = q
        self.ball_tracks = following
        for m in self.mice:
            p = tuple(m["position"])
            self.floor.add(p)
            self.visits[p] += 1
            r = self.rad(p)
            self.best = min(self.best, r)
        if self.use_lattice and tuple(self.map.size) == (823, 823):
            from .lattice import Lattice

            if self.lattice is None:
                self.lattice = Lattice()
            self.lattice.overlay(self, s)
        if self.survival:
            from .survival import watch

            watch(self, s)
        self.unknown = {}
        self.targets = []
        self.taken = set()
        self.claimed = set()
        self.log = {}

    def rad(self, p):
        return math.hypot(p[0] - self.center[0], p[1] - self.center[1])

    def rings(self):
        # An entry is promoted only after the mouse reaches the next region.
        ids = {m["id"] for m in self.mice}
        if not ids.intersection(self.previous_ids):
            self.entry.clear()
            self.regroup_ids.clear()
            self.pack.reset_trip()
            self.escorts.clear()
            self.passed.clear()
            self.arrived.clear()
            self.departures.clear()
            self.trail.clear()
            self.runners = set(sorted(ids)[:2])
            self.spawn_turn = self.t if len(ids) == 7 else None
            self.roles.clear()
            self.captain = None
            self.rally = None
            self.entered.clear()
            self.inside.clear()
            self.progress.clear()
            self.inward_origin.clear()
            self.traces.clear()
            self.passages.clear()
            self.goals.clear()
            self.convoy_ids.clear()
            if len(ids) == 7:
                # The two runners can reuse a previous gate. Otherwise they
                # follow the leading scout. Flanks stay on different arcs.
                order = sorted(ids)
                self.roles = dict(
                    zip(
                        order,
                        [
                            "support",
                            "support",
                            "left",
                            "right",
                            "scout",
                            "scout",
                            "scout",
                        ],
                    )
                )
            self.trip_best = 1e6
            self.stale = self.t
        self.previous_ids = ids
        for m in self.mice:
            p = tuple(m["position"])
            r = self.rad(p)
            if r + 3 < self.progress.get(m["id"], (1e6, 0))[0]:
                self.progress[m["id"]] = (r, self.t)
            if r < (0.934 if self.convoy else 0.92) * self.radius:
                self.entered.setdefault(m["id"], (self.t, p))
            self.departures.setdefault(m["id"], p)
            self.inward_origin.setdefault(m["id"], p)
            self.trail[m["id"]] = (self.trail.get(m["id"], []) + [p])[-5:]
            gate = self.return_gate(p)
            if gate and dist(p, gate[0]) <= 28:
                self.arrived.add((m["id"], gate[0]))
            if r + 3 < self.trip_best:
                self.trip_best = r
                self.stale = self.t
            for j, (ring, threshold) in enumerate(((0.95, 0.51), (0.50, 0.40))):
                key = m["id"], j
                if r < threshold * self.radius:
                    self.passed.add(key)
                if abs(r - ring * self.radius) < 7:
                    self.entry[key] = p
                if r < threshold * self.radius and key in self.entry:
                    a = self.entry.pop(key)
                    self.gates[j][a] = p

    def return_gate(self, p):
        r = self.rad(p) / self.radius
        if r < 0.475 or 0.54 < r < 0.925:
            return
        j = int(r <= 0.54)

        def angle(q):
            return math.atan2(q[1] - self.center[1], q[0] - self.center[0])

        a = angle(p)
        options = []
        for q, z in self.gates[j].items():
            arc = abs(math.remainder(angle(q) - a, 2 * math.pi))
            if j or arc <= 0.75 * math.pi:
                options.append((arc, q, z))
        if options:
            _, q, z = min(options)
            return q, z, j

    def assign_gate(self, m, p):
        if self.convoy and m["id"] in self.convoy_ids:
            return self.shared_gate
        gate = self.return_gate(p)
        if gate and (m["id"], gate[2]) in self.passed:
            return None
        if not gate or gate[2] == 1:
            return gate
        # A long exposed run risks losing the entire team to one ambush.
        # Reserve two runners for that trip and explore fresh corridors too.
        q, z, _ = gate
        if self.roles.get(m["id"]) in ("left", "right") and dist(q, p) > 18:
            return None
        # Compare the exposed return with time for an independent attempt.
        # Fix the decision to the trip's starting point to avoid oscillation.
        initial = self.departures.get(m["id"], p)
        chord = math.dist(initial, q)
        radius = 0.95 * self.radius
        arc = 2 * radius * math.asin(min(1, chord / (2 * radius)))
        # Mean Manhattan cost of following a circular arc is 4/pi.
        exposed_turns = arc * 4 / math.pi / m["speed"]
        if exposed_turns > 46 and dist(p, q) > 70:
            return None
        if dist(q, p) < 70:
            return gate
        if dist(q, p) + dist(q, z) + dist(z, self.center) > (900 - self.t) * m["speed"]:
            return None
        if m["id"] not in self.runners:
            return None
        return gate

    def open_space(self, p):
        if p in self.unknown:
            return self.unknown[p]
        queue = [p]
        seen = {p}
        for q in queue:
            if len(seen) >= 30 or dist(p, q) >= 8:
                self.unknown[p] = True
                return True
            for z in adj(q):
                if (
                    z not in seen
                    and z not in self.floor
                    and z not in self.walls
                    and z not in self.block
                ):
                    seen.add(z)
                    queue.append(z)
        for q in seen:
            self.unknown[q] = False
        return False

    def avoid(self, m, p):
        if p not in self.map.bags:
            return False
        from .survival import avoid

        return avoid(self, m, p)

    def loot(self, m, p):
        eq = m["equipment"]
        inv = m["pocket"]
        value = 0
        if (
            p in self.claimed
            or self.avoid(m, p)
            or self.food_claims.get(p, m.get("id")) != m.get("id")
        ):
            return 0
        if p in self.map.bags and self.t - self.map.bags[p]["last_seen"] < 65:
            value = 9 if not eq["boots"] or not eq["cap"] else 5
        if p in self.map.resources["cheese"] and inv["cheese"] < 2 + 2 * eq["belt"]:
            value += 12 if inv["cheese"] == 0 else 5
        if p in self.map.resources["coins"] and inv["coins"] < 5 + 2 * eq["belt"]:
            value += 6 if not inv["coins"] else 4
        return value

    def plan(self, m):
        i = m["id"]
        if i in self.healing:
            self.roles[i] = "heal"
            return self.healing[i]
        p = tuple(m["position"])
        speed = m["speed"]
        hp = m["hp"]
        cheese = m["pocket"]["cheese"]
        cap = m["equipment"]["cap"]
        if p in self.exits:
            self.taken.add(p)
            return {"id": i, "facing": m.get("facing", "up")}
        if (
            hp < 100
            and cheese
            and (hp <= 75 or cheese >= 2 or (self.survival and hp <= 90))
        ):
            self.taken.add(p)
            return {"id": i, "heal": min(cheese, math.ceil((100 - hp) / 50))}
        danger = Counter()
        for e in self.enemies:
            q = tuple(e["position"])
            if (
                dist(p, q) > 23
                or e.get("dashCooldown", 0) > 1
                or m.get("immunityTurns", 0) > 1
            ):
                continue
            dx, dy = DIR[e["facing"]]
            reach = (
                9
                + 2 * bool(e.get("equipment", {}).get("boots"))
                + 3 * bool(e.get("pocket", {}).get("cheese"))
            )
            for x in range(-reach, reach + 1):
                for y in range(-reach + abs(x), reach + 1 - abs(x)):
                    if dx * x + dy * y >= 0:
                        danger[q[0] + x, q[1] + y] += 5 if hp > 50 else 12
        if i in self.food or i in self.bag_orders:
            from .survival import pickup

            order = pickup(self, m, danger)
            if order:
                return order
        prev = {p: None}
        cost = {p: 0}
        queue = [(0, p)]
        best = 1e9
        target = None
        fallback = None
        reward = 2.7
        old = self.goals.get(i)
        gate = self.assign_gate(m, p)
        task = self.assignments.get(i) if not gate and not self.exits else None
        follow = self.shared if i in self.convoy_ids and not self.exits else None
        if self.tunnels and i in self.guides and (not gate or self.dynamic):
            gate = None
            follow = self.guides[i]
            task = None
        if self.dynamic and i not in self.convoy_ids and not self.exits:
            from .pack import corridor

            direct = corridor(self, m)
            if direct:
                self.pack.events["corridors"] += 1
                follow = direct
                task = gate = None
            elif task and any(dist(task[1], g) < 4 for g in self.targets):
                task = None
        if follow == p:
            from .lanes import look

            self.taken.add(p)
            return {"id": i, "facing": look(self, m)}
        jump = None
        leader = min(self.mice, key=lambda a: self.rad(a["position"]))
        lead = tuple(leader["position"])
        gap = self.rad(p) - self.rad(lead)
        # Two escorts converge on a successful scout. Others keep scouting
        # until the lead is substantial. Only use actually connected paths.
        role = self.roles.get(i)
        escort = self.mode not in ("wave", "hybrid", "wide") and (
            (
                (role == "support" and gap > 10)
                or gap > 36
                or (gap > 15 and len(self.targets) <= 2)
                or (gap > 6 and i in self.escorts)
            )
            and self.t - self.stale < 12
            and (role not in ("left", "right") or gap > 70)
        )
        while queue:
            d, u = heappop(queue)
            if d != cost[u]:
                continue
            if (u in self.exits and u not in self.taken) or (
                not self.exits and u == self.center
            ):
                target = u
                best = d
                break
            if gate and not follow and u == gate[1] and not self.exits:
                target = u
                break
            if task and u == task[0]:
                target = task
                break
            if follow and (
                u == follow or (follow not in self.floor and dist(u, follow) == 1)
            ):
                target = u if u == follow else (u, follow)
                break
            # A previously triggered teleport near the inner wall of a dead
            # end can reach a different component. Never assume a destination.
            if (
                u in self.tele
                and u != p
                and self.t - self.tele[u] >= 6
                and self.tele_tries[u] < 4
                and d <= 65
                and not self.exits
                and not gate
                and self.t - self.stale > 9
                and u not in self.targets
            ):
                unexplored = sum(
                    z not in self.floor
                    and z not in self.walls
                    and self.rad(z) < self.rad(u) - 2
                    for x in range(-9, 10, 2)
                    for y in range(-9, 10, 2)
                    if x * x + y * y <= 100
                    for z in [(u[0] + x, u[1] + y)]
                )
                if unexplored >= 7:
                    rating = d - 20 + reward * (self.rad(u) - 3)
                    if jump is None or rating < jump[0]:
                        jump = rating, u
            if (
                d > max(110, 4 * (self.rad(p) - self.best) + 80)
                and not self.exits
                and not gate
                and not task
                and not follow
                and target
            ):
                break
            for q in adj(u):
                if (
                    i in self.pack.wave.locked
                    and q in self.floor
                    and q not in self.pack.wave.region
                ):
                    continue
                if q in self.walls or q in self.block or (u, q) in self.spawn_edges:
                    continue
                if self.dynamic and (self.hatch.get(q, self.t + 1) <= self.t):
                    continue
                if q in self.map.bags and self.avoid(m, q):
                    continue
                nd = d + 1
                if (
                    self.tunnels
                    and (not self.relay or self.rad(p) < 0.56 * self.radius)
                    and d < speed
                    and i not in self.convoy_ids
                    and q in self.swept
                ):
                    nd += (
                        5
                        if self.rad(q) < 0.56 * self.radius or q not in self.walked
                        else 2
                    )
                if q in self.balls and d < speed:
                    nd += 4 if cap else 18
                if q in self.hatch and self.hatch[q] <= self.t:
                    if hp <= 50 and not cap:
                        continue
                    nd += 8 if cap else 32
                if q not in self.floor:
                    if (
                        self.dynamic
                        and not follow
                        and i not in self.convoy_ids
                        and any(dist(q, g) < 3 for g in self.targets)
                    ):
                        continue
                    score = nd + reward * self.rad(q)
                    if self.dynamic and not gate and not follow:
                        from .pack import frontier_bonus

                        score += self.rad(q) - frontier_bonus(self, u, q)
                    if self.rad(q) > 0.957 * self.radius:
                        score += 50
                    if gate and not self.exits and (i, gate[0]) not in self.arrived:
                        entry, _, ring = gate
                        ring_r = self.radius * (0.50 if ring else 0.95)
                        score = (
                            nd + 1.6 * dist(q, entry) + 3 * abs(self.rad(q) - ring_r)
                        )
                    if follow:
                        score = nd + 3 * dist(q, follow)
                    if fallback is None or score < fallback[0]:
                        fallback = (score, u, q)
                    if score > best + 6 or not self.open_space(q):
                        continue
                    score += sum(max(0, 14 - dist(q, a)) for a in self.targets)
                    if q == old:
                        score -= 5
                    if score < best:
                        target = (u, q)
                        best = score
                    continue
                if nd >= cost.get(q, 1e9):
                    continue
                cost[q] = nd
                prev[q] = u
                heappush(queue, (nd, q))
        if (
            gate
            and not self.exits
            and not follow
            and target != gate[1]
            and (i, gate[0]) in self.arrived
        ):
            # A previous scout may have arrived via a random teleport.
            # Prefer a reachable entrance to a portal near that route over
            # searching the spawn side of the same ring again.
            possible = [
                a
                for a, t in self.tele.items()
                if a in prev
                and self.t - t >= 6
                and a not in self.targets
                and self.tele_tries[a] < 4
                and dist(a, gate[0]) <= 55
                and self.rad(a) < self.rad(p) - 8
            ]
            if possible:
                target = min(possible, key=lambda a: cost[a] + 2 * self.rad(a))
        if jump and jump[0] < best and not follow:
            target = jump[1]
        if (
            escort
            and not follow
            and (not self.tunnels or (self.relay and not self.guides))
            and i not in self.convoy_ids
            and not task
            and not gate
            and not self.exits
            and cost.get(lead, 1e9) < gap * 4 + 48
        ):
            target = lead
            self.escorts.add(i)
        else:
            self.escorts.discard(i)
        if not target and fallback:
            target = fallback[1:]
        if not target or target == p:
            self.taken.add(p)
            from .lanes import look

            return {"id": i, "facing": look(self, m)}
        if target in prev:
            route = path(prev, target)
            goal = target
        else:
            u, goal = target
            route = path(prev, u) + [goal]
            while len(route) < speed:
                a = route[-1]
                b = route[-2] if len(route) > 1 else p
                q = 2 * a[0] - b[0], 2 * a[1] - b[1]
                if (
                    q in self.walls
                    or q in self.block
                    or q in self.balls
                    or q in self.hatch
                    or self.avoid(m, q)
                ):
                    break
                route.append(q)
        self.goals[i] = goal
        self.targets.append(goal)
        self.log[i[:4]] = [goal, len(route)]
        # Choose a short pickup detour if it still yields useful progress.
        short = route[:speed]
        history = self.trail.get(i, [])
        stalled = len(history) == 5 and len(set(history)) == 1
        cycling = (
            len(history) == 5
            and history[:3] == history[2:]
            and history[0] != history[1]
        )
        delivering = self.adaptive and goal in self.exits and len(route) <= 2 * speed
        options = []
        for n, q in enumerate(short, 1):
            if q in self.balls and not cap and p not in self.balls:
                # The ball moves after us. Never cross its current sweep
                # just because no alternate corridor exists.
                if n == 1:
                    options.append((0, []))
                break
            if q in self.taken or self.food_claims.get(q, i) != i:
                continue
            if q in self.exits:
                options = [(1000, short[:n])]
                break
            score = (
                n + min(4, self.loot(m, q)) - danger[q] - min(3, self.visits[q]) * 0.3
            )
            if self.adaptive:
                # Ending inside the next sweep means damage before we can
                # leave it. Stop short unless protected or already exiting.
                if not cap and q in self.future:
                    score -= 12
                if cycling and q == history[-2]:
                    score -= 8
                if delivering or i in self.convoy_ids:
                    score += n * 5
            options.append((score, short[:n]))
        for q, d in cost.items():
            if delivering or i in self.convoy_ids:
                break
            if not 0 < d <= speed + 5 or q in self.taken or q in self.balls:
                continue
            val = self.loot(m, q)
            if not val:
                continue
            urgent = (
                (hp <= 75 or (self.rad(p) < 0.55 * self.radius and not cap))
                and not cheese
                and q in self.map.resources["cheese"]
            )
            if urgent:
                val += 13
            extra = min(d + dist(q, z) - n for n, z in enumerate(route[: speed + 5], 1))
            if extra > (18 if urgent else 8) or (extra > 2 and val < 8):
                continue
            detour = path(prev, q)[:speed]
            if detour[-1] in self.taken:
                continue
            options.append(
                (
                    min(d, speed)
                    + val
                    - extra * 1.25
                    - danger[detour[-1]]
                    - self.visits[q] * 4,
                    detour,
                )
            )
        if self.adaptive and stalled and not any(seq for _, seq in options):
            # A bouncing ball may cover a chokepoint every turn. Back out
            # into a different branch instead of waiting indefinitely.
            safe = [
                q
                for q, d in cost.items()
                if 1 <= d <= speed
                and q not in self.taken
                and q not in self.future
                and q not in self.balls
            ]
            if safe:
                q = min(safe, key=lambda z: (self.visits[z] + danger[z], -cost[z]))
                options.append((3, path(prev, q)))
        move = max(options, key=lambda item: item[0])[1] if options else []
        from .lanes import choose, look, reserve

        # Do not sprint past the last unknown side cell of a blind end.
        # Stop one step back, facing across the unseen opening.
        if (
            self.dynamic
            and len(move) > 1
            and not self.exits
            and i not in self.convoy_ids
            and not self.loot(m, move[-1])
        ):
            dx, dy = DIR[m.get("facing", "up")]
            if (p[0] + dx, p[1] + dy) in self.map.walls and move[0] == (
                p[0] - dx,
                p[1] - dy,
            ):
                a = move[0]
                for q in adj(a):
                    if (
                        q not in self.map.cells
                        and q not in self.map.walls
                        and q not in self.block
                        and q not in self.peeked
                        and self.rad(q) < self.rad(a)
                        and self.open_space(q)
                        and a not in self.taken
                        and a not in self.future
                        and not danger[a]
                    ):
                        self.peeked.add(q)
                        move = [a]
                        self.pack.events["peeks"] += 1
                        break
        if self.use_lanes:
            move = choose(self, m, move, route, danger)
            if self.tunnels:
                from .tunnels import separate

                if (
                    not self.relay
                    or self.rad(p) < 0.56 * self.radius
                    or i in self.guides
                ):
                    move = separate(self, m, move)
                self.swept.update(move)
            reserve(self, p, move)
        end = move[-1] if move else p
        if end != p:
            self.claimed.add(end)
        self.taken.add(end)
        self.prev[i] = p, move, self.t
        if not move:
            return {"id": i, "facing": look(self, m)}
        return {"id": i, "path": move}

    def allocate(self):
        if not self.use_sectors:
            return {}
        from .sectors import allocate

        return allocate(self)

    def stranded(self):
        if not self.regroup or not 1 <= len(self.mice) <= 2:
            return False
        # The best scout may be dead. Only the survivors can finish the trip.
        if self.t + 6 + math.ceil(0.95 * self.radius / 5) * 2 >= 900:
            return False
        for m in self.mice:
            p = m["position"]
            r = self.rad(p) / self.radius
            age = self.t - self.progress[m["id"]][1]
            limit = 10 if r >= 0.65 else 20 if r >= 0.50 else 44
            if len(self.mice) == 1:
                limit -= 4
            if m["hp"] <= 50 and not m["pocket"]["cheese"]:
                limit = max(3, limit // 2)
            if self.exits:
                if r < 0.6:
                    return False
                limit = max(limit, 40)
            if m["pocket"]["coins"] >= 2:
                limit += 10
            if r < 0.30 or age < limit or (self.assign_gate(m, p) and age < 55):
                return False
        return True

    def act(self, s):
        self.observe(s)
        self.rings()
        # Healing takes this mouse's entire turn, including at the exit.
        self.healing = {}
        for m in self.mice:
            if m["hp"] < 75 and m["pocket"]["cheese"]:
                i, p = m["id"], tuple(m["position"])
                pieces = min(m["pocket"]["cheese"], 1 + (m["hp"] < 50))
                self.healing[i] = {"id": i, "heal": pieces}
                self.taken.add(p)
                self.prev[i] = p, [], self.t
        # Keep the original pair rule in the other modes.
        recall = len(self.mice) == 2 and all(self.rad(m["position"]) > 50 for m in self.mice)
        if self.mode in ("center", "center_team"):
            from .center import Search, keep_pair

            recall = recall and not keep_pair(self)
        if recall and not self.healing:
            self.convoy_ids.clear()
            self.guides.clear()
            self.shared = None
            return {
                "roundId": s["roundId"],
                "turnNo": self.t,
                "mice": [],
                "recall": True,
            }
        if self.mode in ("center", "center_team"):
            return {"roundId": s["roundId"], "turnNo": self.t, "mice": Search(self).orders()}
        if self.survival:
            from .survival import assign

            assign(self)
        if self.mode in ("hybrid", "wide", "hunt"):
            from .convoy import leave_spawn
            from .hunt import Hunt

            if self.hunt is None:
                self.hunt = Hunt()
            if self.hunt.active(self):
                return {
                    "roundId": s["roundId"],
                    "turnNo": self.t,
                    "mice": leave_spawn(self, self.hunt.orders(self)),
                }
        if self.convoy:
            from .convoy import commands, leave_spawn

            self.convoy_ids.clear()
            self.assignments = {}
        else:
            self.assignments = self.allocate()
        if not self.healing and not self.food and (
            self.stranded()
            or (
                not self.regroup
                and 0 < len(self.mice) <= 2
                and self.t + 6 + math.ceil(0.95 * self.radius / 7) < 900
                and not self.exits
                and min(self.rad(m["position"]) for m in self.mice)
                > 0.375 * self.radius
                and (
                    self.t - self.stale > 55
                    or (
                        self.t - self.stale >= 6
                        and all(
                            m["hp"] <= 50
                            and not m["pocket"]["cheese"]
                            and not m["equipment"]["cap"]
                            for m in self.mice
                        )
                    )
                )
                and self.trip_best > 0.535 * self.radius
                and not any(self.assign_gate(m, m["position"]) for m in self.mice)
            )
        ):
            return {
                "roundId": s["roundId"],
                "turnNo": self.t,
                "mice": [],
                "recall": True,
            }
        if self.convoy:
            return {
                "roundId": s["roundId"],
                "turnNo": self.t,
                "mice": leave_spawn(self, commands(self)),
            }
        commands = [
            self.plan(m)
            for m in sorted(self.mice, key=lambda m: self.rad(m["position"]))
        ]
        return {"roundId": s["roundId"], "turnNo": self.t, "mice": commands}
