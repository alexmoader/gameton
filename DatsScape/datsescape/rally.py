"""Catch up along known passages, with a separate fallback for disconnected teams."""
from collections import deque

from .escape import adj
from .formation import position


class Rally:
    def __init__(self, search):
        self.search = search
        b = self.b = search.b
        self.front = None
        self.slow = False
        self.behind = set()
        self.routes = {}
        self.portals = set()
        self.reserved = set()
        b.shared = None
        if b.mode != "center_team" or len(b.mice) < 2:
            return
        leader = min(b.mice, key=lambda m: (b.rad(position(m)), m["id"]))
        front = position(leader)
        if b.rad(front) > 0.94 * b.radius:
            return
        # Do not change the exploration policy while the pack is compact.
        # Two thresholds avoid toggling on small detours.
        for m in b.mice:
            gap = b.rad(position(m)) - b.rad(front)
            if gap >= (12 if m["id"] in b.regroup_ids else 24):
                self.behind.add(m["id"])
        b.regroup_ids = self.behind
        if not self.behind:
            return
        self.front = b.shared = front
        # Determine connectivity without temporary obstacles. Never use this
        # field for issuing a step. Only approach a portal that has actually
        # landed somebody in the leading component in this round.
        linked = self.field([front], b.block)
        self.portals = {q for q, ends in b.portal_destinations.items()
                        if q not in linked and not ends.isdisjoint(linked)
                        and b.tele_tries[q] < 4 and q not in b.balls}
        self.linked = linked
        # Keep exploring, but shorten the front steps for a trailing group.
        self.slow = len(self.behind) >= 2 and len(b.mice) >= 4
        self.front_radius = b.rad(front)

    def field(self, goals, closed):
        b = self.b
        queue = deque(sorted(goals))
        steps = dict.fromkeys(queue, 0)
        while queue:
            p = queue.popleft()
            for q in adj(p):
                if (q in steps or q not in b.map.cells or q in closed
                        or (q, p) in b.spawn_edges):
                    continue
                steps[q] = steps[p] + 1
                queue.append(q)
        return steps

    def route(self, m):
        b = self.b
        start = position(m)
        if m["id"] not in self.behind:
            return
        portal = start not in self.linked
        if portal and (not self.portals or m["pocket"]["coins"]):
            return
        avoid = m["hp"] <= 50 and bool(b.unsafe_bags)
        key = portal, avoid
        if key not in self.routes:
            closed = self.search.closed
            if avoid:
                closed = closed | b.unsafe_bags
            goals = self.portals - b.unsafe_bags if portal else {self.front} - closed
            self.routes[key] = self.field(goals, closed)
        field = self.routes[key]
        if start not in field or not field[start]:
            return
        p = start
        path = []
        while field[p] and len(path) < m["speed"]:
            candidates = [q for q in adj(p) if field.get(q) == field[p] - 1
                          and (p, q) not in b.spawn_edges]
            if not candidates:
                break
            q = min(candidates, key=lambda x: (x in b.taken, x in self.search.unsafe,
                                               x not in b.walked, x in b.swept))
            if portal and field[q] == 0:
                # The landing point is random. Replan on receipt of the actual
                # result. Only one attempt at an entrance per turn.
                if q in self.reserved or b.t - b.tele[q] < 5:
                    break
                self.reserved.add(q)
            path.append(q)
            p = q
        if not path:
            if portal and start not in self.search.unsafe and not self.search.danger.now[m["id"]]:
                b.roles[m["id"]] = "wait"
                return [], start
            return
        b.roles[m["id"]] = "portal" if portal else "regroup"
        return path, p if portal else self.front
