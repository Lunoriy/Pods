"""Turns the motion data of the AirPods into a viewing direction and into nods and shakes."""


class Head:
    WINDOW, REST = 1.3, 1.6          # seconds
    STRENGTH = 450                   # smallest swing that counts

    def __init__(self):
        self.zero, self.first = None, []
        self.moves = []              # (time, side, up)
        self.quiet_until = 0
        self.yaw = 0.0

    def feed(self, now, data):
        """Returns "nod", "shake" or None and keeps self.yaw (degrees) up to date."""
        _a, b, c, side, up = data
        if self.zero is None:
            self.first.append((b, c))
            if len(self.first) < 10:
                return None
            self.zero = [sum(v[i] for v in self.first) / len(self.first) for i in (0, 1)]
        yaw = ((b - self.zero[0]) - (c - self.zero[1])) / 2 / 32000 * 180
        self.yaw += .25 * (max(-90, min(90, yaw)) - self.yaw)
        self.moves = [m for m in self.moves if now - m[0] < self.WINDOW] + [(now, side, up)]
        if now < self.quiet_until or len(self.moves) < 8:
            return None
        sides, ups = (self._swings([m[i] for m in self.moves]) for i in (1, 2))
        found = None
        if ups[0] >= 3 and ups[1] > 1.4 * sides[1]:
            found = "nod"
        elif sides[0] >= 3 and sides[1] > 1.4 * ups[1]:
            found = "shake"
        if found:
            self.quiet_until, self.moves = now + self.REST, []
        return found

    def _swings(self, values):
        """(number of strong turning points, overall range)"""
        mid = sorted(values)[len(values) // 2]
        turns, last = 0, 0
        for v in values:
            sign = 1 if v - mid > self.STRENGTH else -1 if mid - v > self.STRENGTH else 0
            if sign and sign != last:
                turns, last = turns + 1, sign
        return turns, max(values) - min(values)
