"""The reference model of the scoring in lua/ge/extensions/lhr_orion/course.lua, so tests can check the rules without
the game. The numbers here go to the game through rules_code(). FSAE counts a cone as down or out when it is knocked
over or moved out of its box; the game counts a hit at 0.1 m of travel or 30 deg of tilt from the settled pose."""
import math
from dataclasses import dataclass, field

HIT_MOVE_M = 0.1
HIT_TILT_DEG = 30.0
SETTLE_S = 2.0
UPRIGHT = (0.0, 0.0, 1.0)


def is_hit(rest, now, up, rest_up=UPRIGHT, move_m=HIT_MOVE_M, tilt_deg=HIT_TILT_DEG):
    """A cone is hit when its centre moved more than move_m from rest, it is gone (now is None), or its axis turned
    more than tilt_deg from the way it settled. up and rest_up are its unit up vectors now and when it settled. A cone
    that settled on its side, as a pointer does, is not hit for lying there."""
    if now is None:
        return True
    moved = sum((a - b) ** 2 for a, b in zip(now, rest, strict=True)) > move_m ** 2
    return moved or sum(a * b for a, b in zip(up, rest_up, strict=True)) < math.cos(math.radians(tilt_deg))


@dataclass
class Gate:
    """The start and finish line from a to b. f is the driving direction through it."""
    ax: float
    ay: float
    bx: float
    by: float
    fx: float
    fy: float

    def side(self, x, y):
        return (x - self.ax) * self.fx + (y - self.ay) * self.fy

    def within(self, x, y):
        length = math.hypot(self.bx - self.ax, self.by - self.ay)
        along = ((x - self.ax) * (self.bx - self.ax) + (y - self.ay) * (self.by - self.ay)) / length
        return -1.0 <= along <= length + 1.0

    def crossing(self, x0, y0, x1, y1):
        """The fraction of the move from (x0, y0) to (x1, y1) at which it crosses the line forward between the
        ends of the gate, or None. The end of the move can be beside the gate after a diagonal crossing, so within()
        takes the point on the line."""
        s0, s1 = self.side(x0, y0), self.side(x1, y1)
        if not s0 < 0 <= s1:
            return None
        f = -s0 / (s1 - s0)
        return f if self.within(x0 + f * (x1 - x0), y0 + f * (y1 - y0)) else None


@dataclass
class Score:
    """Hits and lap times. A lap runs from one forward crossing of the gate to the next."""
    gate: Gate
    clock: float = 0.0
    hits: int = 0
    laps: list = field(default_factory=list)
    lap_start: float = None
    lap_hits: int = 0
    last: tuple = None

    def step(self, dt, x, y, new_hits=0):
        self.clock += dt
        self.hits += new_hits
        if self.last is not None and self.gate.crossing(*self.last, x, y) is not None:
            if self.lap_start is not None:
                self.laps.append({"t": self.clock - self.lap_start, "hits": self.hits - self.lap_hits})
            self.lap_start, self.lap_hits = self.clock, self.hits
        self.last = (x, y)

    def text(self):
        parts = [f"Cones hit: {self.hits}"]
        if self.lap_start is not None:
            parts.append(f"Lap: {self.clock - self.lap_start:.2f} s")
        if self.laps:
            parts.append(f"Last: {self.laps[-1]['t']:.2f} s, {self.laps[-1]['hits']} cones")
            parts.append(f"Best: {min(lap['t'] for lap in self.laps):.2f} s")
        return "  |  ".join(parts)
