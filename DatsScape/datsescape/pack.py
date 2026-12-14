"""Adaptive team roles. Probe distinct arms of a junction before regrouping."""

from collections import Counter

from .escape import adj, dist
from .tunnels import local_branch, narrow


class Pack:
    def __init__(self):
        from .wave import Wave

        self.wave = Wave()
        self.leader = None
        self.routes = {}
        self.scores = {}
        self.arms = {}
        self.released = set()
        self.until = 0
        self.next_split = 0
        self.last_fork = None
        self.events = Counter()
        self.phase = "travel"

    def reset_trip(self):
        events = self.events
        self.__init__()
        self.events = events

    def assign(self, b):
        b.guides = {}
        self.scores.clear()
        self.wave.locked.clear()
        self.wave.followers.clear()
        self.wave.arms = 0
        live = {m["id"]: tuple(m["position"]) for m in b.mice}
        self.routes = {i: r for i, r in self.routes.items() if i in live}
        here = {i: p for i, p in live.items() if i not in b.convoy_ids}
        b.roles = {i: "ring" for i in b.convoy_ids}
        if not here or b.exits:
            self.phase = "exit" if b.exits else "ring"
            self.leader = None
            self.arms.clear()
            return
        if b.mode in ("wave", "hybrid", "wide"):
            self.wave.assign(b, here)
            self.wave.lanes(b, here)
            if b.mode != "wide":
                self.wave.formation(b, here)
            return
        best = min(here, key=lambda i: (b.rad(here[i]), i))
        completed = bool(self.arms) and (b.t >= self.until or self.leader not in here)
        if completed:
            self.arms.clear()
            self.next_split = b.t + 3
            self.events["regroups"] += 1
        if (
            self.leader not in here
            or completed
            or (not self.arms and b.rad(here[best]) + 6 < b.rad(here[self.leader]))
        ):
            if self.leader and self.leader != best:
                self.events["lead_changes"] += 1
            self.leader = best
        leader = self.leader
        tip = here[leader]
        paths, toward = network(b, tip)
        # Fill vacancies from the nearest reachable survivors on every tick.
        support = sorted(
            (i for i in here if i != leader and here[i] in paths),
            key=lambda i: (paths[here[i]], i),
        )
        group = support[:2]
        long_push = b.rad(b.inward_origin.get(leader, tip)) - b.rad(tip) >= 30
        if long_push:
            extra = []
            for i in support[2:]:
                p = here[i]
                idle = not local_branch(b, p, toward.get(p), paths)
                if idle or b.rad(p) - b.rad(tip) >= 30:
                    extra.append((not idle, -b.rad(p), i))
            group.extend(i for _, _, i in sorted(extra)[:2])
        for i in here:
            b.roles[i] = "scout"
        b.roles[leader] = "leader"
        for i in group:
            b.roles[i] = "support"
        near = [leader] + [i for i in group if paths[here[i]] <= 12]
        if (
            not self.arms
            and b.t >= self.next_split
            and len(near) >= 2
            and (not self.last_fork or dist(self.last_fork, tip) >= 8)
        ):
            targets = branches(b, tip, paths)
            if len(targets) >= 2:
                self.released.clear()
                self.arms = dict(zip(near, targets))
                self.last_fork = tip
                self.until = b.t + 4
                self.events["forks"] += 1
        if self.arms:
            vacancies = [self.arms.pop(i) for i in list(self.arms) if i not in here]
            for i, goal in zip([i for i in near if i not in self.arms], vacancies):
                self.arms[i] = goal
            for i, goal in self.arms.items():
                b.roles[i] = "probe"
                if i in self.released:
                    continue
                if goal in b.walls or goal in b.block or dist(here[i], goal) <= 1:
                    # Continue beyond the original frontier, without returning
                    # to it on the next tick.
                    self.released.add(i)
                    continue
                b.guides[i] = goal
        self.phase = (
            "probe" if self.arms else "regroup" if b.t < self.next_split else "travel"
        )
        # Stagger the gathering points on the shortest safe path, allowing
        # stragglers from a losing branch to walk back through the junction.
        positions = set()
        for j, i in enumerate(group):
            if i in self.arms:
                continue
            p = here[i]
            offset = 2 + j * 2
            if paths[p] <= offset + 1:
                continue
            while paths[p] > offset:
                p = toward[p]
            if p not in positions:
                b.guides[i] = p
                positions.add(p)


def network(b, tip):
    paths = {tip: 0}
    toward = {}
    queue = [tip]
    for p in queue:
        if paths[p] >= min(144, (900 - b.t) * 5):
            continue
        for q in adj(p):
            if q in paths or q not in b.map.cells or q in b.block or q in b.hatch:
                continue
            paths[q] = paths[p] + 1
            toward[q] = p
            queue.append(q)
    return paths, toward


def frontier_bonus(b, u, q):
    """Distinguish a corridor mouth from the edge of a known open room."""
    key = u, q
    if key in b.pack.scores:
        return b.pack.scores[key]
    dx, dy = q[0] - u[0], q[1] - u[1]
    widths = []
    tight = 0
    for step in range(8):
        x, y = u[0] - step * dx, u[1] - step * dy
        if (x, y) not in b.map.cells:
            break
        width = 1
        for sign in (-1, 1):
            for j in (1, 2, 3):
                if (x + sign * j * dy, y - sign * j * dx) not in b.map.cells:
                    break
                width += 1
        widths.append(width)
        tight += narrow(b.map.walls, (x, y), (dx, dy))
    if sum(w >= 4 for w in widths[:4]) >= 3:
        value = -6
    elif tight >= 2 or (len(widths) >= 6 and sum(w <= 3 for w in widths) >= 5):
        value = 10
    else:
        value = 0
    b.pack.scores[key] = value
    return value


def branches(b, tip, paths):
    # Cut out the junction itself. Two lanes of the same corridor are
    # connected outside that cut and therefore form a single arm.
    rest = {q for q, d in paths.items() if 3 <= d <= 13}
    options = []
    while rest:
        start = min(rest)
        rest.remove(start)
        region = [start]
        for p in region:
            for q in adj(p):
                if q in rest:
                    rest.remove(q)
                    region.append(q)
        if not any(paths[p] == 3 for p in region):
            continue
        candidates = []
        for p in region:
            if paths[p] < 4:
                continue
            for q in adj(p):
                if (
                    q in b.floor
                    or q in b.walls
                    or q in b.block
                    or q in b.balls
                    or not b.open_space(q)
                ):
                    continue
                if b.rad(q) > b.rad(tip) + 5:
                    continue
                candidates.append(
                    (b.rad(q) - 0.3 * paths[p] - frontier_bonus(b, p, q) / 3, q)
                )
        if candidates:
            options.append(min(candidates))
    targets = []
    for _, q in sorted(options):
        if all(dist(q, t) >= 6 for t in targets):
            targets.append(q)
    return targets


def corridor(b, m):
    """Choose one scout for a long inward lane with an unexamined end."""
    i = m["id"]
    if (
        i in b.convoy_ids
        or b.exits
        or i in b.pack.wave.sprints
        or i in b.pack.arms
        or b.roles.get(i) in ("join", "column")
    ):
        b.pack.routes.pop(i, None)
        return
    start = tuple(m["position"])
    candidates = []
    # Inspect straight rows within a short approach, including
    # a parallel lane if our row is interrupted by a known trap.
    near = [(start, 0)]
    visited = {start}

    def clear(q):
        return (
            q in b.map.cells
            and (i not in b.pack.wave.locked or q in b.pack.wave.region)
            and q not in b.block
            and q not in b.hatch
            and not b.avoid(m, q)
        )

    pending = b.pack.routes.pop(i, None)
    if pending:
        goal, remaining, until = pending
        gap = dist(start, goal)
        if (
            b.t <= until
            and 1 < gap < remaining
            and clear(goal)
            and all(dist(a, goal) >= 5 for a in b.targets)
        ):
            b.pack.routes[i] = goal, gap, until
            return goal

    def unseen(q):
        return (
            q not in b.floor
            and q not in b.walls
            and q not in b.block
            and q not in b.balls
            and q not in b.hatch
        )

    checked = set()
    for p, d in near:
        if d >= 12:
            continue
        for q in adj(p):
            if q not in visited and clear(q):
                visited.add(q)
                near.append((q, d + 1))
    covered = set()
    for p, d in near:
        for x, y in adj((0, 0)):
            if b.rad((p[0] + x, p[1] + y)) >= b.rad(p):
                continue
            if (p, x, y) in covered:
                continue
            lane = []
            for n in range(1, 42):
                q = p[0] + x * n, p[1] + y * n
                if not clear(q):
                    break
                lane.append(q)
                covered.add((q, x, y))
            if len(lane) < 8:
                continue
            tip = lane[-1]
            gain = b.rad(start) - b.rad(tip)
            if gain < 5 or b.rad(p) - b.rad(tip) < 3:
                continue
            # Leave a lane to a teammate already at its mouth.
            if d > 3 and any(
                other["id"] != i
                and other["id"] not in b.convoy_ids
                and other["id"] not in b.pack.arms
                and dist(other["position"], p) + 3 <= d
                for other in b.mice
            ):
                continue
            # A wall at the far end says nothing about side passages.
            # Scan perpendicular openings along the entire run. A second
            # parallel row alone is not evidence of a separate branch.
            for a in lane:
                for dx, dy in ((y, x), (-y, -x)):
                    if (a, dx, dy) in checked:
                        continue
                    checked.add((a, dx, dy))
                    for shift in range(1, 13):
                        side = (a[0] + dx * shift, a[1] + dy * shift)
                        if not clear(side):
                            break
                        if shift < 2:
                            continue
                        advance = b.rad(start) - b.rad(side)
                        if advance < 4 or any(dist(side, g) < 5 for g in b.targets):
                            continue
                        if any(unseen(z) and b.open_space(z) for z in adj(side)):
                            candidates.append((2 * advance - d + 12, side))
            if any(dist(a, tip) < 5 for a in b.targets):
                continue
            unexplored = [
                q
                for u in lane[-5:]
                for q in adj(u)
                if q not in b.map.cells and q not in b.map.walls and q not in b.block
            ]
            onward = any(q not in b.walls and b.open_space(q) for q in unexplored)
            # If only small blind corners remain, send one scout once.
            probe = (
                unexplored
                and not any(q in b.walked for q in lane[-5:])
                and not b.visits[tip]
            )
            # Even in a mapped corridor an unwalked stretch can hide
            # a side turn. Inspect it once if the side is still unseen.
            if not onward and not probe:
                for k in range(len(lane) - 3, 6, -1):
                    a = lane[k]
                    if any(z in b.walked for z in lane[k - 2 : k + 3]):
                        continue
                    if any(
                        unseen((a[0] + y * h, a[1] + x * h))
                        or (
                            clear((a[0] + y * h, a[1] + x * h))
                            and unseen((a[0] + 2 * y * h, a[1] + 2 * x * h))
                        )
                        for h in (-1, 1)
                    ):
                        if not any(dist(a, g) < 5 for g in b.targets):
                            candidates.append((2 * (b.rad(start) - b.rad(a)) - d, a))
                        break
            if onward or probe:
                candidates.append(
                    (2 * gain - d + 10 * onward + min(6, len(lane) / 4), tip)
                )
    if candidates:
        # Break away from the escort only to overtake the current leader.
        if i in b.guides:
            leader_r = min(b.rad(a["position"]) for a in b.mice)
            candidates = [(v, q) for v, q in candidates if b.rad(q) + 3 < leader_r]
            if not candidates:
                return
        goal = max(candidates)[1]
        b.pack.routes[i] = goal, dist(start, goal), b.t + 10
        return goal
