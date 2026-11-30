"""sim/movement.py  [Claude 1] : déplacements en ligne droite / chemins à waypoints."""
from __future__ import annotations

import math
from typing import List, Sequence, Tuple

Point = Tuple[float, float]


def heading_deg(dx: float, dy: float, default: float = 90.0) -> float:
    """Cap en degrés, 0 = +x, 90 = +y (convention du SPEC : nez vers +y = 90)."""
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return default
    return math.degrees(math.atan2(dy, dx)) % 360.0


def move_toward(x: float, y: float, tx: float, ty: float, dist: float):
    """Avance de `dist` m vers (tx,ty). Renvoie (x, y, arrivé)."""
    dx, dy = tx - x, ty - y
    d = math.hypot(dx, dy)
    if d <= dist or d < 1e-9:
        return tx, ty, True
    k = dist / d
    return x + dx * k, y + dy * k, False


class Path:
    """Chemin polyligne ; position/cap à une distance parcourue."""

    def __init__(self, points: Sequence[Point]) -> None:
        self.points: List[Point] = [(float(x), float(y)) for x, y in points]
        self.cum = [0.0]
        for (x1, y1), (x2, y2) in zip(self.points, self.points[1:]):
            self.cum.append(self.cum[-1] + math.hypot(x2 - x1, y2 - y1))
        self.length = self.cum[-1]

    def at(self, dist: float):
        """(x, y, heading) à la distance `dist` depuis le début (bornée à [0, length])."""
        dist = max(0.0, min(dist, self.length))
        for i in range(1, len(self.points)):
            if dist <= self.cum[i] or i == len(self.points) - 1:
                (x1, y1), (x2, y2) = self.points[i - 1], self.points[i]
                seg = self.cum[i] - self.cum[i - 1]
                k = 0.0 if seg < 1e-9 else (dist - self.cum[i - 1]) / seg
                return (x1 + (x2 - x1) * k, y1 + (y2 - y1) * k,
                        heading_deg(x2 - x1, y2 - y1))
        x, y = self.points[-1]
        return x, y, 90.0
