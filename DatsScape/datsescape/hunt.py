"""Ring patrol and coordinated dash orders using only the arena observation."""

import math
from collections import Counter

from .balance import BOOTS, BOOST, DASH
from .escape import DIR, adj, dist, path
from .formation import (
    MAX_SPAN, TRIP_INTERVAL, TRIP_STEPS, blocked, formation, on_ring, position, return_field, ring_radius,
    ring_supply, scout, sortie, supplies,
)
from .tactics import Threats, combat_power, damage, strength, volleys


def field(b, goals):
    """One reverse search for all returning mice. Unknown portals are not edges."""
    queue = list(goals)
    costs = {q: 0 for q in queue}
    for p in queue:
        for q in adj(p):
            if (
                (q, p) in b.spawn_edges
                or q in costs
                or q not in b.map.cells
                or q in b.block
                or b.hatch.get(q, b.t + 1) <= b.t
                or q in b.balls
            ):
                continue
            costs[q] = costs[p] + 1
            queue.append(q)
    return costs


def angle(p, q):
    dx, dy = q[0] - p[0], q[1] - p[1]
    return (
        ("right" if dx > 0 else "left")
        if abs(dx) >= abs(dy)
        else ("down" if dy > 0 else "up")
    )


class Hunt:
    def __init__(self):
        self.outside = set()
        self.started = False
        self.last_contact = None
        self.sign = 1
        self.cooldown = 0
        self.next_trip = 0
        self.probe = None

    def active(self, b):
        if self.started or b.mode == "hunt":
            return True
        left = 900 - b.t
        if left > 155 or not b.mice:
            return False
        if b.exits:
            reach = field(b, b.exits)
            if any(
                reach.get(position(m), math.inf) <= left * m["speed"] for m in b.mice
            ):
                return False
        # A known route to the exit takes precedence. For unknown terrain
        # reserve a detour budget for turns, backtracking and pickups.
        for m in b.mice:
            p = position(m)
            direct = max(0, dist(p, b.center) - 6) / m["speed"]
            if b.rad(p) <= 55 and direct <= left:
                return False
            if 2.15 * direct + 9 <= left or (
                b.rad(p) < 0.44 * b.radius and 1.45 * direct + 4 <= left
            ):
                return False
        self.started = True
        b.pack.events["switch_turn"] = b.t
        return True

    def contact(self, b, center):
        """Decide whether to engage BEFORE allocating any dashes."""
        doors = {q for _, q in b.spawn_edges}
        nearby = [e for e in b.enemies if dist(position(e), center) <= 19]
        targets = [e for e in nearby if on_ring(b, position(e))
                   and position(e) not in doors and not blocked(b, position(e))
                   and e.get("immunityTurns", 0) <= 2]
        if not targets:
            if self.last_contact and b.t - self.last_contact[0] <= 2:
                q = self.last_contact[1]
                if not nearby and q not in b.visible and dist(center, q) <= 16:
                    b.pack.phase = "intercept"
                    return {}, q
            return {}, None

        def priority(e):
            return (e.get("immunityTurns", 0) * 30 + dist(center, position(e)) * 4
                    + strength(e) * 0.35 - 18 * bool(e.get("dashCooldown")))

        primary = min(targets, key=priority)
        focus = position(primary)
        threats = [e for e in b.enemies if dist(position(e), focus) <= 13
                   or dist(position(e), center) <= 12]
        supported = [e for e in targets if all(
            dist(position(m), position(e)) <= DASH + BOOTS + BOOST + 1 for m in b.mice)]
        available = [m for m in b.mice if m["id"] not in b.healing]
        ready = sum(not m.get("dashCooldown") for m in available)
        hostile = [e for e in threats if not e.get("dashCooldown")
                   and dist(position(e), center) <= DASH + 1]
        exposed = sum(bool(s) for s in self.danger.now.values())
        outgunned = exposed >= 2 and len(hostile) >= ready + 3
        if combat_power(available) < combat_power(threats) * 0.95 or outgunned:
            x, y = center[0] - b.center[0], center[1] - b.center[1]
            if b.t >= self.cooldown:
                if hostile:
                    focus = tuple(sum(position(e)[k] for e in hostile) / len(hostile)
                                  for k in (0, 1))
                self.sign = -1 if x * (focus[1] - center[1]) > y * (focus[0] - center[0]) else 1
                self.cooldown = b.t + 4
            self.last_contact = None
            b.pack.phase = "evade"
            return volleys(b, available, supported, self.danger, withdrawing=True), None

        orders = volleys(b, available, supported, self.danger)
        if orders:
            victims = {a["target"] for a in orders.values()}
            primary = min((e for e in supported if e["id"] in victims), key=priority)
            focus = position(primary)
            b.pack.phase = "strike"
        else:
            b.pack.phase = "intercept"
        predicted = focus
        track = primary.get("walked") or []
        if len(track) >= 2:
            dx = track[-1][0] - track[-2][0]
            dy = track[-1][1] - track[-2][1]
            ahead = focus[0] + 2 * dx, focus[1] + 2 * dy
            if (abs(dx) + abs(dy) == 1 and ahead in b.floor
                    and on_ring(b, ahead) and not blocked(b, ahead)):
                predicted = ahead
        self.last_contact = b.t, predicted
        return orders, focus

    def orders(self, b):
        b.guides.clear()
        b.shared = None
        b.roles = {}
        b.pack.leader = None
        b.pack.phase = "patrol"
        if not b.mice:
            self.outside.clear()
            self.last_contact = None
            self.next_trip = 0
            self.probe = None
            self.cooldown = 0
            b.convoy_ids.clear()
            return []

        self.outside.intersection_update(m["id"] for m in b.mice)
        self.outside.update(m["id"] for m in b.mice if m.get("immunityTurns"))
        self.danger = Threats(b)
        center, ready = formation(b)
        occupied = {position(a) for a in b.mice + b.enemies}
        orders, reach, focus = {}, {}, None
        safe = center is not None and not any(
            dist(position(e), center) <= 22 for e in b.enemies
        )
        probe, self.probe = self.probe, None
        if not ready:
            self.last_contact = None
            b.pack.phase = "regroup" if center else "return"
            reach = return_field(b, center)
            b.shared = center
            if (safe and probe and probe[0] == b.t - 1
                    and len(b.convoy_ids) == len(b.mice) - 1):
                _, i, route = probe
                collector = next((m for m in b.mice if m["id"] == i), None)
                if collector and position(collector) == route[-1]:
                    trip = sortie(b, center, occupied, collector, len(route))
                    if trip:
                        self.collect(b, orders, trip, center)
        else:
            orders, focus = self.contact(b, center)
            b.shared = focus
            if (b.survival and not focus and b.pack.phase == "patrol"
                    and safe):
                trip = ring_supply(b, center, occupied)
                if not trip and b.t >= self.next_trip:
                    trip = sortie(b, center, occupied)
                if trip:
                    self.collect(b, orders, trip, center)
                elif b.t >= self.next_trip:
                    trip = scout(b, occupied)
                    if trip:
                        self.probe = b.t, *trip
                        self.collect(b, orders, trip, center)
                        b.roles[trip[0]] = "scout"
                        b.pack.events["probes"] += 1

        orders.update(b.healing)
        for i in b.healing:
            b.roles[i] = "heal"
            b.pack.events["heal"] += 1
        b.pack.events["turns_" + b.pack.phase] += 1
        sides = Counter()
        for m in b.mice:
            if orders.get(m["id"], {}).get("target"):
                b.roles[m["id"]] = "strike"
                sides[m["facing"]] += 1
        for j, m in enumerate(sorted(b.mice, key=lambda a: (a["hp"], a["id"]))):
            i = m["id"]
            if i in orders:
                continue
            p = position(m)
            b.roles[i] = "intercept" if focus else b.pack.phase
            action = self.danger.defense(m)
            if action:
                orders[i] = action
                b.prev[i] = p, [], b.t
                b.roles[i] = "heal" if "heal" in action else "guard"
                b.pack.events[b.roles[i]] += 1
                b.taken.add(p)
                continue
            orders[i] = self.move(b, m, j, reach, occupied, center, focus, sides)
        return list(orders.values())

    def collect(self, b, orders, trip, center):
        i, route = trip
        if i in b.healing:
            return
        start = next(position(m) for m in b.mice if m["id"] == i)
        orders[i] = {"id": i, "path": route}
        b.prev[i] = start, route, b.t
        b.taken.add(route[-1])
        b.goals[i] = route[-1]
        b.log[i[:4]] = [route[-1], len(route)]
        b.roles[i] = "collect"
        b.shared = center
        b.pack.phase = "supply"
        b.pack.events["supply_moves"] += 1
        self.next_trip = b.t + TRIP_INTERVAL

    def move(self, b, m, index, reach, occupied, center, target, sides):
        p = position(m)
        i = m["id"]
        r = ring_radius(b)
        returning = b.pack.phase in ("return", "regroup", "supply")
        retreat = b.pack.phase == "evade"
        in_lane = on_ring(b, p)
        inner_limit = min(b.rad(p), r - 3.5 - TRIP_STEPS)
        x, y = p[0] - b.center[0], p[1] - b.center[1]
        scale = max(1, b.rad(p))
        tangent = (-self.sign * y / scale, self.sign * x / scale)

        def advance(q):
            return (q[0] - p[0]) * tangent[0] + (q[1] - p[1]) * tangent[1]

        lane = (0, 1, -1, 2, -2, 1, -1)[index % 7]
        queue = [(p, 0)]
        prev = {p: None}
        for u, d in queue:
            if d >= m["speed"]:
                continue
            for q in adj(u):
                if ((u, q) in b.spawn_edges or q in prev or blocked(b, q)
                        or b.avoid(m, q) or in_lane and not on_ring(b, q)):
                    continue
                if not in_lane and b.rad(q) < inner_limit and (
                    b.rad(p) >= r - 3.5 - TRIP_STEPS or p not in reach or q not in reach
                ):
                    continue
                if q not in b.map.cells:
                    if returning and p in reach:
                        continue
                    if not in_lane and u not in b.map.cells:
                        continue
                    if in_lane and abs(b.rad(q) - r) > 1.65:
                        continue
                prev[q] = u
                queue.append((q, d + 1))
        best = -math.inf
        end = p
        face = m["facing"]
        for q, d in queue:
            if q != p and (q in occupied or q in b.taken):
                continue
            if not returning and not retreat and b.food_claims.get(q, i) != i:
                continue
            if q != p:
                direction = angle(prev[q], q)
            else:
                direction = angle(p, target or (p[0] + tangent[0], p[1] + tangent[1]))
            if returning:
                if p in reach:
                    score = -5 * reach.get(q, math.inf)
                elif center and in_lane:
                    score = -4 * dist(q, center) - min(8, b.visits[q])
                else:
                    score = -3 * abs(b.rad(q) - r) - min(10, b.visits[q])
                    if q not in b.map.cells:
                        score += 3
            elif target:
                gap = dist(q, target)
                dx, dy = DIR[direction]
                dot = (target[0] - q[0]) * dx + (target[1] - q[1]) * dy
                score = -2 * abs(gap - (4 if m.get("dashCooldown", 0) <= 1 and m["hp"] > 50 else 7))
                score += 7 if dot > 0 else 2 if dot == 0 else -8
                score -= 4 * sides[direction]
                if m["hp"] <= 50 and not m.get("immunityTurns"):
                    score -= max(0, 6 - gap) * 2
            else:
                score = 3 * advance(q) - 1.4 * abs(b.rad(q) - r - lane * 0.72)
                score -= min(6, b.visits[q] * 0.7)
                if center:
                    score -= max(0, advance(q) - advance(center) - 6) * 5
            if target and b.taken:
                span = max(dist(q, end) for end in b.taken)
                score -= 4 * max(0, span - MAX_SPAN + 2)
            if self.danger.ready:
                score -= self.danger.risk(m, q, direction)
                if q == p and self.danger.now[i]:
                    # A turn happens before the strike. Never volunteer a lethal flank.
                    loss = damage(self.danger.now[i], direction, m["equipment"]["armor"], True)
                    if loss >= m["hp"]:
                        score -= 40
            if q in b.future:
                score -= 40
            if blocked(b, q):
                score -= 100
            score -= 0.14 * d
            if q != p and not returning and not retreat:
                loot = max(b.loot(m, q), supplies(b, m, q))
                score += min(loot, 12) * (0.55 if target else 1.1)
                if b.food.get(i) and q == b.food[i][-1]:
                    score += 24
                if b.bag_orders.get(i) and q == b.bag_orders[i][-1]:
                    score += 36
            if score > best:
                best, end, face = score, q, direction
        if target:
            sides[face] += 1
        route = path(prev, end)
        b.goals[i] = target or end
        b.log[i[:4]] = [target or end, len(route)]
        b.prev[i] = p, route, b.t
        b.taken.add(end)
        b.claimed.add(end)
        return {"id": i, "path": route} if route else {"id": i, "facing": face}
