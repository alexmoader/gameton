"""Independent explorers until a connected, 35-cell inward advance."""

from .escape import adj, dist
from .pack import frontier_bonus

STRIDE = 35


def network(b, root, limit=None):
    distances = {root: 0}
    toward = {}
    queue = [root]
    for p in queue:
        for q in adj(p):
            if (
                q in distances
                or q not in b.map.cells
                or q in b.block
                or (q, p) in b.spawn_edges
                or q in b.balls
                or b.hatch.get(q, b.t + 1) <= b.t
                or (limit is not None and b.rad(q) > limit)
            ):
                continue
            distances[q] = distances[p] + 1
            toward[q] = p
            queue.append(q)
    return distances, toward


def frontiers(b, region, limit):
    found = {}
    for p in region:
        for q in adj(p):
            if (
                q in b.floor
                or q in b.walls
                or q in b.block
                or q in b.hatch
                or q in b.balls
                or b.rad(q) > limit
                or not b.open_space(q)
            ):
                continue
            found.setdefault(p, []).append(q)
    return found


class Wave:
    def __init__(self):
        self.probing = {}
        self.sprints = {}
        self.followers = {}
        self.arms = 0
        self.origin = None
        self.anchor = None
        self.arrived = set()
        self.region = None
        self.locked = set()
        self.started = 0
        self.last_size = 0
        self.last_change = 0

    def assign(self, b, here):
        pack = b.pack
        best = min(here, key=lambda i: (b.rad(here[i]), i))
        if self.origin is None:
            self.origin = max(b.rad(b.departures.get(i, p)) for i, p in here.items())
        # Measure each new advance from the previous assembly point. Do
        # not count a teleport alone, or a distant unconnected sighting.
        moves = []
        for i, p in here.items():
            ref = min(self.origin, b.rad(b.inward_origin.get(i, p)))
            if ref - b.rad(p) >= STRIDE and (self.anchor is None or i in self.arrived):
                moves.append((b.rad(p), i, p))
        for _, i, p in sorted(moves):
            reach, _ = network(b, p)
            if self.anchor is not None and self.anchor not in reach:
                continue
            if len(here) > 1 and not any(q in reach for j, q in here.items() if j != i):
                continue
            self.probing.clear()
            self.anchor = p
            self.origin = b.rad(p)
            self.arrived = {i}
            self.started = self.last_change = b.t
            self.last_size = 0
            pack.leader = i
            pack.routes.clear()
            pack.events["breakthroughs"] += 1
            break
        self.locked.clear()
        self.region = None
        b.roles.update({i: "explorer" for i in here})
        pack.phase = "spread"
        if self.anchor is None:
            pack.leader = None
            return
        if pack.leader not in here:
            pack.leader = best
        limit = self.origin + 12
        self.region, _ = network(b, self.anchor, limit)
        fronts = frontiers(b, self.region, limit)
        if len(self.region) != self.last_size:
            self.last_size = len(self.region)
            self.last_change = b.t
        # An inaccessible frontier must not trap the squad forever.
        if not fronts or b.t - self.last_change >= 16:
            self.region = None
            self.anchor = None
            self.origin = min(b.rad(q) for q in here.values())
            pack.leader = None
            pack.events["exhausted"] += 1
            return
        reach, toward = network(b, self.anchor)
        # Bring stragglers from the ring through the same known entrance.
        for m in b.mice:
            i = m["id"]
            pos = tuple(m["position"])
            if i in b.convoy_ids and pos in reach:
                here[i] = pos
        # A mouse already farther along an inward route should not walk
        # back to the meeting point just to retrace its own steps.
        queue = [p for p in fronts if b.rad(p) + 8 <= self.origin]
        remaining = {p: 0 for p in queue}
        for u in queue:
            for z in adj(u):
                if (
                    z in self.region
                    and z not in remaining
                    and (z, u) not in b.spawn_edges
                ):
                    remaining[z] = remaining[u] + 1
                    queue.append(z)
        available = []
        for i, p in here.items():
            ahead = b.mode != "wide" and (
                p in remaining
                and remaining[p] + 5 <= remaining.get(self.anchor, 0)
                and b.rad(p) < self.origin
            )
            if p in self.region and (reach[p] <= 7 or i in self.arrived or ahead):
                self.arrived.add(i)
                self.locked.add(i)
                available.append(i)
                continue
            if p not in reach:
                continue
            # Reserve different approach tiles behind the leader.
            goal = p
            while reach[goal] > 2 and reach[p] - reach[goal] < 65:
                goal = toward[goal]
            while goal in b.guides.values() and reach[goal] > 0:
                goal = toward[goal]
            b.guides[i] = goal
            b.roles[i] = "join"
            pack.routes.pop(i, None)
        pack.phase = "gather" if b.guides else "spread"
        # Allocate separate local openings. When only one remains the
        # followers may use it, instead of heading back to the old region.
        allocated = []
        for i in sorted(available, key=lambda j: (b.rad(here[j]), j)):
            p = here[i]
            queue = [p]
            ds = {p: 0}
            choices = []
            for a in queue:
                for q in fronts.get(a, ()):
                    penalty = sum(max(0, 9 - dist(q, g)) * 5 for g in allocated)
                    cost = ds[a] + 3.5 * b.rad(q) + penalty - frontier_bonus(b, a, q)
                    if dist(b.goals.get(i, p), q) < 4:
                        cost -= 5
                    choices.append((cost, q))
                for z in adj(a):
                    if z in ds or z not in self.region or (a, z) in b.spawn_edges:
                        continue
                    ds[z] = ds[a] + 1
                    queue.append(z)
            if choices:
                goal = min(choices)[1]
                b.guides[i] = goal
                allocated.append(goal)
        if self.locked:
            pack.events["local_search"] += 1

    def lanes(self, b, here):
        # A newly seen long straight lane can beat both yesterday's short
        # waypoint and a rally farther from the centre. Send the nearest
        # explorer at the mouth, and retain the job only while advancing.
        bids = []
        mice = {m["id"]: m for m in b.mice}

        def safe(m, q):
            return (
                q in b.map.cells
                and q not in b.block
                and q not in b.balls
                and q not in b.hatch
                and not b.avoid(m, q)
            )

        for i, p in here.items():
            if i in b.convoy_ids:
                continue
            m = mice[i]
            old = self.sprints.get(i)
            if old:
                goal, remaining, until = old
                gap = dist(p, goal)
                if (
                    b.t <= until
                    and 1 < gap < remaining
                    and safe(m, goal)
                    and (self.anchor is None or b.rad(goal) + 2 < b.rad(self.anchor))
                ):
                    bids.append((-1, b.rad(goal), i, goal, until))
            for u in (p, *adj(p)):
                if u != p and not safe(m, u):
                    continue
                for dx, dy in adj((0, 0)):
                    if b.rad((u[0] + dx, u[1] + dy)) >= b.rad(u):
                        continue
                    lane = []
                    for n in range(1, 81):
                        q = u[0] + n * dx, u[1] + n * dy
                        if not safe(m, q):
                            break
                        lane.append(q)
                    if len(lane) < 12:
                        continue
                    if (
                        self.anchor
                        and b.roles[i] == "join"
                        and any(dist(a, self.anchor) <= 7 for a in lane)
                    ):
                        continue
                    goal = lane[-1]
                    gain = b.rad(p) - b.rad(goal)
                    if gain < 7 or any(a in b.walked for a in lane[-4:]):
                        continue
                    if self.anchor is not None and b.rad(goal) + 2 >= b.rad(
                        self.anchor
                    ):
                        continue
                    if not any(
                        z not in b.walls
                        and z not in b.floor
                        and z not in b.block
                        and b.open_space(z)
                        for a in lane[-6:]
                        for z in adj(a)
                    ):
                        continue
                    if i in self.locked and any(a not in self.region for a in lane):
                        continue
                    prior = b.pack.routes.get(i)
                    if prior and b.rad(prior[0]) + 4 < b.rad(goal):
                        continue
                    bids.append((dist(p, u), b.rad(goal), i, goal, b.t + 10))
        self.sprints = {}
        for _, _, i, goal, until in sorted(
            bids, key=lambda row: (row[0], row[1], dist(here[row[2]], row[3]), row[2])
        ):
            if i in self.sprints or any(
                dist(goal, g) < 9 for g, _, _ in self.sprints.values()
            ):
                continue
            self.sprints[i] = goal, dist(here[i], goal), until
            b.guides[i] = goal
            b.pack.routes.pop(i, None)
            b.roles[i] = "explorer"
            b.pack.events["lane_priority"] += 1

    def formation(self, b, here):
        from .pack import branches

        # Count independent openings, not cells or parallel lanes. Use
        # graph distance to avoid merging two mice across a wall.
        group = {i for i in here if i not in b.convoy_ids and b.roles[i] == "explorer"}
        while group:

            def priority(i):
                q = self.sprints.get(i, (here[i],))[0]
                return (i not in self.sprints, b.rad(q), b.rad(here[i]), i)

            lead = min(group, key=priority)
            tip = here[lead]
            paths = {tip: 0}
            queue = [tip]
            for p in queue:
                if paths[p] >= 26:
                    continue
                for q in adj(p):
                    if (
                        q in paths
                        or q not in b.map.cells
                        or q in b.block
                        or q in b.balls
                        or b.hatch.get(q, b.t + 1) <= b.t
                        or (q, p) in b.spawn_edges
                        or (lead in self.locked and q not in self.region)
                    ):
                        continue
                    paths[q] = paths[p] + 1
                    queue.append(q)
            near = {
                i
                for i in group
                if here[i] in paths and (i in self.locked) == (lead in self.locked)
            }
            group -= near
            targets = branches(b, tip, paths)
            # If the vanguard is a few steps past a bend, the junction
            # itself can be beside another member of this column.
            for j in sorted(near):
                if len(targets) >= 3:
                    break
                if j == lead or paths[here[j]] > 8:
                    continue
                local = {here[j]: 0}
                todo = [here[j]]
                for a in todo:
                    if local[a] >= 13:
                        continue
                    for z in adj(a):
                        if z in paths and z not in local:
                            local[z] = local[a] + 1
                            todo.append(z)
                arms = branches(b, here[j], local)
                if len(arms) > len(targets):
                    targets = arms
            self.arms = max(self.arms, len(targets))
            if len(targets) >= 3:
                b.pack.events["multi_fork"] += 1
                for i in near:
                    self.probing[i] = b.t + 5
                continue
            if len(near) >= 2 and all(self.probing.get(i, 0) > b.t for i in near):
                b.pack.events["probe_followthrough"] += 1
                continue
            if len(near) < 2:
                continue
            if b.pack.phase == "spread":
                b.pack.phase = "column"
            if b.pack.leader is None or b.pack.leader in near:
                b.pack.leader = lead
            b.roles[lead] = "lead"
            for i in sorted(near - {lead}):
                self.followers[i] = lead
                b.roles[i] = "column"
                self.sprints.pop(i, None)
                b.pack.routes.pop(i, None)
                b.guides[i] = tip
