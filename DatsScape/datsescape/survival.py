"""Shared healing assignments and cautious handling of unknown loot."""

from collections import deque

from .escape import adj, dist, path


def watch(bot, s):
    # A distant bag full of zeroes hides its contents. Remember inspection,
    # and invalidate both inspection and provenance after visible removal.
    present = {tuple(b["position"]): b for b in s.get("bags", [])}
    enemy = {e["id"] for e in s.get("enemy", [])}
    moves = {a["mouseId"]: a for a in s.get("moves", [])}
    for q in list(bot.inspected):
        if q not in bot.map.bags or bot.t - bot.inspected[q][0] > 20:
            bot.inspected.pop(q)
    for q, row in present.items():
        seen = {
            k: row[k]
            for k in ("cheese", "coins", "belt", "boots", "cap", "armor")
            if row.get(k, 0) > 0
        }
        if seen:
            bot.inspected[q] = (bot.t, seen)
    for i, (turn, q, hp, armor, orders) in bot.finishes.items():
        if turn + 1 != bot.t or q not in present or i in enemy:
            continue
        damage = sorted(
            [
                d
                for a, (d, n) in orders.items()
                if a in moves
                and moves[a].get("steps") == n
                and not moves[a].get("reason")
            ],
            reverse=True,
        )
        if sum(damage[int(armor) :]) >= hp:
            bot.inspected.setdefault(q, (bot.t, {}))
    bot.finishes = {}
    bot.bag_orders = {}
    bot.checked_bags = {
        k: t
        for k, t in bot.checked_bags.items()
        if k[1] in bot.map.bags and bot.t - t < 15
    }
    for m in bot.mice:
        p = tuple(m["position"])
        if p in present:
            bot.checked_bags[m["id"], p] = bot.t
    bot.unsafe_bags = bot.map.bags.keys() - bot.inspected.keys()
    bot.food = {}
    bot.food_claims = {}


def remember_attack(bot, attacks):
    for e in bot.enemies:
        q = tuple(e["position"])
        if q in bot.map.bags or e.get("immunityTurns"):
            continue
        hits = {}
        for i, a in attacks.items():
            if a["target"] != e["id"]:
                continue
            m = next(m for m in bot.mice if m["id"] == i)
            from .escape import DIR

            dx, dy = DIR[m["facing"]]
            v = DIR[e["facing"]]
            hits[i] = (
                50 if v == (dx, dy) else 20 if v == (-dx, -dy) else 30,
                len(a["path"]) - 1,
            )
        if hits:
            bot.finishes[e["id"]] = (
                bot.t,
                q,
                e["hp"],
                bool(e["equipment"]["armor"]),
                hits,
            )


def avoid(bot, m, q):
    if not bot.survival or q not in bot.map.bags:
        return False
    if m.get("hp", 100) <= 50 and q in bot.unsafe_bags:
        return True
    return bool(
        q in bot.map.bags and (q in bot.balls or bot.hatch.get(q, bot.t + 1) <= bot.t)
    )


def assign(bot):
    food = {p for p, (_, t) in bot.map.resources["cheese"].items() if bot.t - t <= 12}
    food.update(p for p, (_, items) in bot.inspected.items() if items.get("cheese"))
    bags = {p for p, bag in bot.map.bags.items() if bag["last_seen"] == bot.t}
    if not food and not bags:
        return
    occupied = {tuple(m["position"]) for m in bot.mice + bot.enemies}
    offers = []
    bag_offers = []
    for m in bot.mice:
        start = tuple(m["position"])
        hungry = m["hp"] < 100 and not m["pocket"]["cheese"]
        collect = (
            bool(bags)
            and m["hp"] > 50
            and not (m["hp"] <= 90 and m["pocket"]["cheese"])
        )
        if not (hungry or collect) or start in bot.exits:
            continue
        limit = 14 if m["hp"] <= 50 else 9 if m["hp"] <= 75 else m["speed"]
        if not bot.wide_food or bot.rad(start) > 0.94 * bot.radius:
            limit = min(limit, m["speed"])
        if not (hungry and any(dist(start, q) <= limit for q in food)) and not (
            collect and any(dist(start, q) <= m["speed"] for q in bags)
        ):
            continue
        prev = {start: None}
        todo = deque([(start, 0)])
        candidates = []
        loot = []
        while todo:
            p, d = todo.popleft()
            if d and p in bot.exits and d <= m["speed"]:
                candidates = []
                loot = []
                break
            if (
                collect
                and d <= m["speed"]
                and p in bags
                and p not in occupied
                and p not in bot.future
                and (m["id"], p) not in bot.checked_bags
            ):
                loot.append((d, -m["hp"], m["id"], p, path(prev, p)))
            if hungry and p in food and p not in occupied and p not in bot.future:
                seq = path(prev, p)
                if seq[min(d, m["speed"]) - 1] not in bot.future:
                    candidates.append(
                        (m["hp"] > 50, d + int(m["hp"] / 25), m["hp"], m["id"], p, seq)
                    )
            if d >= limit:
                continue
            for q in adj(p):
                if (
                    (p, q) in bot.spawn_edges
                    or q in prev
                    or q not in bot.map.cells
                    or q in bot.walls
                    or q in bot.block
                ):
                    continue
                if q in bot.hatch or q in bot.balls or avoid(bot, m, q):
                    continue
                prev[q] = p
                todo.append((q, d + 1))
        offers.extend(candidates)
        bag_offers.extend(loot)
    for _, _, _, i, q, seq in sorted(offers):
        if i not in bot.food and q not in bot.food_claims:
            bot.food[i] = seq
            bot.food_claims[q] = i
    for _, _, i, q, seq in sorted(bag_offers):
        if i not in bot.food and i not in bot.bag_orders and q not in bot.food_claims:
            bot.bag_orders[i] = seq
            bot.food_claims[q] = i


def pickup(bot, m, danger):
    i = m["id"]
    seq = bot.food.get(i) or bot.bag_orders.get(i)
    if not seq:
        return
    move = seq[: m["speed"]]
    if danger[move[-1]] or move[-1] in bot.taken:
        return
    if (
        i not in bot.bag_orders
        and i in bot.convoy_ids
        and bot.shared
        and dist(move[-1], bot.shared) > dist(m["position"], bot.shared) + 1
    ):
        return
    if bot.tunnels and any(q in bot.swept for q in move):
        return
    from .lanes import reserve

    p = tuple(m["position"])
    reserve(bot, p, move)
    bot.swept.update(move)
    bot.taken.add(move[-1])
    bot.claimed.add(move[-1])
    bot.prev[i] = p, move, bot.t
    bot.goals[i] = seq[-1]
    bot.log[i[:4]] = [seq[-1], len(seq)]
    return {"id": i, "path": move}
