"""Combat balance from 12 December. Original 5/7-speed fixtures stay replayable."""

SPEED = 8
DASH = 11
BOOTS = 2
BOOST = 3


def dash_limit(mouse, boost=False):
    boots = BOOTS if mouse["equipment"]["boots"] else 0
    base = 8 if mouse.get("speed", SPEED) - boots == 5 else DASH
    return base + boots + (BOOST if boost else 0)
