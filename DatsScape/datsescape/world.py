"""Observed map memory, scoped to a round; hidden cells are never fabricated."""
from collections import Counter


def resource_counts(rows):
    counts = Counter()
    for row in rows or []:
        if len(row) not in (2, 3):
            raise ValueError('Expected [x,y] or [x,y,amount]')
        counts[tuple(row[:2])] += row[2] if len(row) == 3 else 1
    return counts


class WorldMemory:
    def __init__(self):
        self.round_id = None
        self.cells = set()
        self.walls = set()
        self.resources = {}
        self.bags = {}
        self.size = None
        self.turn = None

    def update(self, arena):
        if arena['roundId'] != self.round_id:
            self.__init__()
            self.round_id = arena['roundId']
        self.turn = arena['turnNo']
        self.size = arena.get('size', self.size)
        visible = {tuple(p) for p in arena.get('cells', [])}
        self.cells.update(visible)
        self.walls.update(tuple(p) for p in arena.get('walls', []))
        for kind in ('coins', 'cheese', 'boots', 'belts', 'armors', 'caps'):
            known = self.resources.setdefault(kind, {})
            for position in visible:
                known.pop(position, None)
            for position, amount in resource_counts(arena.get(kind, [])).items():
                known[position] = (amount, self.turn)
        observed_bags = {tuple(bag['position']):bag for bag in arena.get('bags',[])}
        for position in visible:
            if position not in observed_bags:
                self.bags.pop(position,None)
        own_positions = {tuple(m['position']) for m in arena.get('mice',[])}
        for position,bag in observed_bags.items():
            # The public DTO uses zero-valued fields even when a distant bag's
            # contents are hidden. Zero is not evidence that the bag is empty.
            contents = {k:v for k,v in bag.items() if k!='position'} if position in own_positions else None
            self.bags[position] = dict(last_seen=self.turn,contents=contents)
        return self
