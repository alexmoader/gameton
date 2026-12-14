"""Local changes of lane preserve the global plan and the speed limit."""

from collections import Counter

from .escape import DIR, adj, dist


def shift(p, delta):
    return p[0] + delta[0], p[1] + delta[1]


def axis(a, b):
    return int(a[0] == b[0])


def reserve(bot, p, move):
    for q in move:
        bot.traffic[q, axis(p, q)] += 1
        p = q


def choose(bot, m, move, route, danger):
    """Try other paths to the same endpoint, then nearby safe endpoints."""
    p = tuple(m["position"])
    if not move:
        return move
    cap = m["equipment"]["cap"]
    end = move[-1]
    direction = axis(p, move[0])
    straight = (
        len(move) >= 4
        and dist(p, end) == len(move)
        and (p[0] == end[0] or p[1] == end[1])
    )
    if end not in bot.future and not danger[end]:
        if not straight or sum(bot.traffic[q, direction] > 0 for q in move) < 2:
            return move
        # A visible bend rather than a long channel makes changing lanes
        # counterproductive. Keep the original turn through the junction.
        if len(route) > len(move) and axis(end, route[len(move)]) != direction:
            return move
    fixed = end in bot.exits or bot.loot(m, end) > 0 or end in bot.tele

    def allowed(q):
        return (
            q in bot.floor
            and q not in bot.block
            and q not in bot.walls
            and q not in bot.hatch
            and q not in bot.balls
            and not bot.avoid(m, q)
        )

    def cost(seq):
        q = seq[-1]
        loss = danger[q] + (18 if q in bot.future and not cap else 0)
        a = p
        for b in seq:
            loss += 1.4 * bot.traffic[b, axis(a, b)]
            if b in bot.balls and not cap:
                loss += 100
            a = b
        return loss

    base = cost(move)
    if base == 0:
        return move
    best, choice = base, move

    def consider(seq):
        nonlocal best, choice
        q = seq[-1]
        if bot.food_claims.get(q, m.get("id")) != m.get("id"):
            return
        if q in bot.taken or len(set(seq)) != len(seq) or p in seq:
            return
        if q != end and fixed:
            return
        if not all(allowed(z) for z in seq):
            return
        penalty = 0
        if q != end:
            # At most one extra step along a parallel corridor. Near a wall
            # require a way to rejoin the path, not just geometric proximity.
            if dist(q, end) > 2 or not any(
                z in adj(end) and allowed(z) for z in adj(q)
            ):
                return
            penalty = 2.2
        score = cost(seq) + penalty
        if score < best:
            best, choice = score, seq

    for j in range(len(move) - 1):
        a = move[j - 1] if j else p
        c = move[j + 1]
        if a[0] != c[0] and a[1] != c[1]:
            b = move[j]
            consider(
                move[:j] + [(a[0] + c[0] - b[0], a[1] + c[1] - b[1])] + move[j + 1 :]
            )
    for delta in DIR.values():
        other = [shift(z, delta) for z in [p] + move]
        consider(other[: len(move)])
        if len(move) + 2 <= m["speed"]:
            consider(other + [end])
    return choice


def look(bot, m):
    """Look along the most informative unobserved half-plane while waiting."""
    p = tuple(m["position"])
    score = Counter()
    for name, d in DIR.items():
        q = p
        for _ in range(10):
            q = shift(q, d)
            if q in bot.walls:
                break
            score[name] += 3 if q not in bot.floor else 0.05 + int(q not in bot.visible)
    return max(DIR, key=lambda k: (score[k], k != m.get("facing")))
