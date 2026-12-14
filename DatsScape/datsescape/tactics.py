"""One-turn combat estimates. Enemy vision and future positions are uncertain."""

from itertools import combinations

from .balance import BOOTS, BOOST, DASH, dash_limit
from .convoy import dash
from .escape import DIR, dist
from .formation import MAX_SPAN, blocked, on_ring, position
from .survival import remember_attack
from .vision import in_front, predict, supercover


def strength(m):
    return m["hp"] + 30 * bool(m["equipment"]["armor"]) + 15 * bool(m["pocket"]["cheese"])


def combat_power(group):
    return sum(strength(m) * (0.65 if m.get("dashCooldown", 0) > 1 else 1)
               for m in group)


def damage(directions, facing, armor, defending=False):
    """Model the worst armor allocation for our side, in either role."""
    dx, dy = DIR[facing]
    hits = [50 if side == facing else 20 if DIR[side] == (-dx, -dy) else 30
            for side in directions]
    if armor and hits:
        hits.remove(min(hits) if defending else max(hits))
    return sum(hits)


class Threats:
    def __init__(self, b):
        self.b = b
        self.occupied = {position(a) for a in b.mice + b.enemies}
        self.ready = [e for e in b.enemies if e.get("dashCooldown", 0) <= 1
                      and any(dist(position(e), position(m)) <= m["speed"] + DASH + BOOTS + BOOST + 1
                              for m in b.mice)]
        self.cache = {}
        self.now = {m["id"]: self.directions(position(m), True)
                    if not m.get("immunityTurns") else set() for m in b.mice}

    def directions(self, q, current=False):
        # Equal approach directions compete for the same landing square.
        # For next turn only static walls are reliable occluders.
        if not current and q in self.cache:
            return self.cache[q]
        b = self.b
        sides = set()
        for e in self.ready:
            face = e["facing"]
            if face in sides or current and e.get("dashCooldown"):
                continue
            p = position(e)
            if p == q or not in_front(p, q, face):
                continue
            dx, dy = DIR[face]
            end = q[0] - dx, q[1] - dy
            reach = dash_limit(e, e["pocket"]["cheese"])
            if dist(p, end) > reach or blocked(b, end):
                continue
            if current:
                if end != p and end in self.occupied:
                    continue
                if predict(p, q, face, b.floor, b.walls, self.occupied,
                           lookahead="wall_edge") is False:
                    continue
            elif any(x in b.walls for x in supercover(p, q)[1:-1]):
                continue
            sides.add(face)
        if not current:
            self.cache[q] = sides
        return sides

    def risk(self, m, q, face, attacking=False):
        if not self.ready or (not attacking and m.get("immunityTurns", 0) > 1):
            return 0
        sides = self.directions(q)
        if not sides:
            return 0
        loss = damage(sides, face, m["equipment"]["armor"], defending=True)
        rear = m.get("dashCooldown", 0) > 1 or attacking or m["hp"] <= 50
        return loss * (0.15 if rear else 0.06) + 15 * (loss >= m["hp"])

    def defense(self, m):
        """Return a protective action if staying on this tile needs one."""
        p, i = position(m), m["id"]
        if blocked(self.b, p):
            return
        sides = self.now[i]
        armor = m["equipment"]["armor"]
        incoming = damage(sides, m["facing"], armor, defending=True)
        hp, cheese = m["hp"], m["pocket"]["cheese"]
        if cheese and (hp <= 75 or hp <= 90 and incoming):
            pieces = min(cheese, 1 + (hp < 50))
            if min(100, hp + 50 * pieces) > incoming:
                return {"id": i, "heal": pieces}
        if incoming >= hp:
            best = min(DIR, key=lambda face: damage(sides, face, armor, True))
            if damage(sides, best, armor, True) < hp:
                return {"id": i, "facing": best}


def compatible(groups, max_span=None):
    """One offer per target, one action per mouse and one dash per endpoint."""
    # State stores used attackers, used squares and whether a speculative
    # volley has been chosen. Bound the frontier in crowded encounters.
    plans = {(frozenset(), frozenset(), False): (0, ())}
    for options in groups:
        updated = plans.copy()
        for score, hits, ids, ends, speculative in options:
            for (actors, occupied, spent), (value, chosen) in plans.items():
                if (spent and speculative or not actors.isdisjoint(ids)
                        or not occupied.isdisjoint(ends)):
                    continue
                if max_span and any(dist(p, q) > max_span for p in occupied for q in ends):
                    continue
                key = actors | ids, occupied | ends, spent or speculative
                if value + score > updated.get(key, (0,))[0]:
                    updated[key] = value + score, chosen + hits
        if len(updated) > 128:
            updated = dict(sorted(updated.items(), key=lambda x: -x[1][0])[:128])
        plans = updated
    return max(plans.values(), key=lambda item: item[0])[1]


def volleys(b, group, enemies, danger, withdrawing=False):
    groups = []
    for e in enemies:
        if e.get("immunityTurns"):
            continue
        pos = position(e)
        nearby = [m for m in group if dist(position(m), pos) <= DASH + BOOTS + BOOST + 1]
        ours = sum(map(strength, nearby))
        theirs = sum(strength(x) for x in b.enemies if dist(position(x), pos) <= 12)
        hits = []
        for m in nearby:
            attack = dash(b, m, e, spend_shield=True)
            if attack and all(on_ring(b, q) for q in attack[2]["path"]):
                _, end, order = attack
                if end in b.future:
                    continue
                sides = danger.now[m["id"]]
                incoming = damage(sides, m["facing"], m["equipment"]["armor"], True)
                escape = incoming >= m["hp"] and position(m) != end
                if withdrawing and not escape:
                    continue
                if incoming >= m["hp"] and not escape and danger.defense(m):
                    continue
                risk = danger.risk(m, end, m["facing"], attacking=True)
                if withdrawing and risk >= 15:
                    continue
                hits.append((end, order, m, escape, risk))
        options = []
        armor = e["equipment"]["armor"]
        hp = e["hp"]
        healed = min(100, hp + 50 * e["pocket"]["cheese"])
        cooling = bool(e.get("dashCooldown"))
        for n in range(1, min(4, len(hits)) + 1):
            for combo in combinations(hits, n):
                ends = frozenset(a[0] for a in combo)
                if len(ends) != n:
                    continue
                directions = [a[2]["facing"] for a in combo]
                power = damage(directions, e["facing"], armor)
                lethal = power >= hp
                worst = min(damage(directions, f, armor) for f in DIR)
                secure = worst >= hp and power >= healed
                shields = sum(bool(a[2].get("immunityTurns")) for a in combo)
                escapes = sum(a[3] for a in combo)
                if shields and not (secure and ours >= theirs):
                    continue
                if not escapes:
                    if not lethal and (ours < theirs * 1.12 or (power < 30 and not armor and not cooling)):
                        continue
                    if not secure and ours < theirs * 0.8:
                        continue
                    if not lethal and n == 1 and healed > hp and not armor and len(nearby) < 2:
                        continue
                # One target can either turn or heal. Neither prevents a
                # sufficiently strong volley, but a counter-dash can still evade it.
                expense = sum(len(a[1]["path"]) * 0.5 + 6 * a[1].get("boost", False)
                              + a[4] for a in combo)
                value = (500 * lethal + 160 * secure + min(power, hp) + 24 * armor
                         + 90 * cooling + 110 * escapes - 12 * shields - 10 * n - expense)
                if value > 0:
                    ids = frozenset(a[2]["id"] for a in combo)
                    options.append((value, combo, ids, ends, not lethal))
        if options:
            groups.append(options)
    orders = {}
    for end, cmd, m, _, _ in compatible(groups, MAX_SPAN):
        orders[m["id"]] = cmd
        b.taken.add(end)
        b.prev[m["id"]] = position(m), cmd["path"][:-1], b.t
    if orders:
        remember_attack(b, orders)
        b.pack.events["hunt_dashes"] += len(orders)
    return orders
