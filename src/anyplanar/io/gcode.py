"""G-code parsing / rewriting for post-processing (warp-unwarp, ZAA, feed limiting).

Design: a program is a list of :class:`Line`. Every line keeps its original text; lines that
are motion commands also carry a parsed :class:`Move` with *absolute* start/end coordinates and
*relative* extrusion. Passes replace moves (often one move by many sub-moves) and the writer
re-emits text only for moves that changed, so everything the slicer/printer cares about
(Bambu header blocks, M73 progress, M991 layer notifications, timelapse, AMS macros) passes
through untouched.

Recognised slicer annotations (Bambu Studio / OrcaSlicer / PrusaSlicer):
    ``; FEATURE: Outer wall``          (Bambu/Orca)    ``;TYPE:External perimeter`` (Prusa)
    ``; CHANGE_LAYER``                 (Bambu/Orca)    ``;LAYER_CHANGE``            (Prusa/Orca)
    ``; Z_HEIGHT: 0.4`` ``;Z:0.4``     ``; LAYER_HEIGHT: 0.2`` ``;HEIGHT:0.2``

A move belongs to the layer it is made at: a layer starts at the first move after its marker
that extrudes or changes Z. Bambu Studio writes ``; CHANGE_LAYER`` (and the new Z_HEIGHT and
LAYER_HEIGHT) first, then wipes back along the layer it has just finished, at that layer's
height, and only then lifts to the new one; the wipe belongs to the finished layer.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable, Iterator

_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")


@dataclass
class Move:
    """One straight motion segment, absolute coordinates, relative extrusion (mm filament)."""

    x0: float
    y0: float
    z0: float
    x1: float
    y1: float
    z1: float
    e: float = 0.0
    f: float = 0.0  # mm/min (modal feedrate in effect for this move)
    cmd: str = "G1"
    feature: str = ""
    layer: int = -1
    layer_z: float = math.nan  # nominal layer Z from slicer comments
    layer_height: float = math.nan
    f_explicit: bool = False  # the source line carried an F word

    @property
    def is_extrusion(self) -> bool:
        return self.e > 0 and (self.x0 != self.x1 or self.y0 != self.y1 or self.z0 != self.z1)

    @property
    def length(self) -> float:
        return math.dist((self.x0, self.y0, self.z0), (self.x1, self.y1, self.z1))

    @property
    def xy_length(self) -> float:
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)


@dataclass
class Line:
    raw: str
    move: Move | None = None
    modified: bool = False
    # A slicer G2/G3 arc is cut into straight pieces; each piece carries its arc's number and the
    # number of pieces. While every piece is still there, unchanged, the arc is written back
    # exactly as the slicer wrote it, and it doesn't count as a move anyplanar bent.
    arc: int = 0
    arc_n: int = 0


@dataclass
class _State:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    e_abs: float = 0.0
    f: float = 0.0
    abs_xyz: bool = True
    abs_e: bool = False  # Bambu/Orca default is relative E (M83)
    feature: str = ""
    layer: int = -1
    layer_z: float = math.nan
    layer_height: float = math.nan
    # layer markers read whose layer hasn't started yet (see the module notes), and its Z and height
    ahead: int = 0
    ahead_z: float = math.nan
    ahead_height: float = math.nan


def _number(comment: str) -> float | None:
    try:
        return float(comment.split(":", 1)[1])
    except ValueError:
        return None


def _words(code: str) -> dict[str, float]:
    return {k.upper(): float(v) for k, v in _WORD.findall(code)}


def _arc_points(x0, y0, x1, y1, i, j, cw: bool, max_seg: float = 0.2) -> list[tuple[float, float, float]]:
    """Linearise a G2/G3 arc in the XY plane. Returns (x, y, t) samples, t in (0, 1]."""
    cx, cy = x0 + i, y0 + j
    r = math.hypot(i, j)
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    sweep = a1 - a0
    if cw and sweep >= 0:
        sweep -= 2 * math.pi
    if not cw and sweep <= 0:
        sweep += 2 * math.pi
    n = max(1, int(math.ceil(abs(sweep) * r / max_seg)))
    pts = []
    for k in range(1, n + 1):
        t = k / n
        if k == n:
            pts.append((x1, y1, 1.0))
        else:
            a = a0 + sweep * t
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a), t))
    return pts


def parse(text: str | Iterable[str], linearize_arcs: bool = True) -> list[Line]:
    lines_in = text.splitlines() if isinstance(text, str) else list(text)
    st = _State()
    out: list[Line] = []
    arc_id = 0
    for raw in lines_in:
        raw = raw.rstrip("\r\n")
        code, _, comment = raw.partition(";")
        code = code.strip()
        c = comment.strip()
        # --- annotations -------------------------------------------------
        if not code and c:
            up = c.upper()
            if up.startswith("FEATURE:") or up.startswith("TYPE:"):
                st.feature = c.split(":", 1)[1].strip()
            elif up in ("CHANGE_LAYER", "LAYER_CHANGE"):
                if not st.ahead:
                    st.ahead_z, st.ahead_height = st.layer_z, st.layer_height
                st.ahead += 1
            elif up.startswith("Z_HEIGHT:") or (up.startswith("Z:") and len(up) > 2):
                if (v := _number(c)) is not None:
                    if st.ahead:
                        st.ahead_z = v
                    else:
                        st.layer_z = v
            elif up.startswith("LAYER_HEIGHT:") or up.startswith("HEIGHT:"):
                if (v := _number(c)) is not None:
                    if st.ahead:
                        st.ahead_height = v
                    else:
                        st.layer_height = v
            out.append(Line(raw))
            continue
        if not code:
            out.append(Line(raw))
            continue
        head = code.split()[0].upper()
        w = _words(code)
        if head in ("G90",):
            st.abs_xyz = True
        elif head == "G91":
            st.abs_xyz = False
        elif head == "M82":
            st.abs_e = True
        elif head == "M83":
            st.abs_e = False
        elif head == "G92":
            if "E" in w:
                st.e_abs = w["E"]
            for ax in "XYZ":
                if ax in w:
                    setattr(st, ax.lower(), w[ax])
        elif head == "G28":
            # homing: position unknown until next absolute move; assume origin for the axes named
            for ax in "XYZ":
                if ax in w or not any(a in w for a in "XYZ"):
                    setattr(st, ax.lower(), 0.0)
        if head in ("G0", "G1", "G2", "G3"):
            if "F" in w:
                st.f = w["F"]
            nx = (w["X"] if st.abs_xyz else st.x + w["X"]) if "X" in w else st.x
            ny = (w["Y"] if st.abs_xyz else st.y + w["Y"]) if "Y" in w else st.y
            nz = (w["Z"] if st.abs_xyz else st.z + w["Z"]) if "Z" in w else st.z
            if "E" in w:
                de = w["E"] - st.e_abs if st.abs_e else w["E"]
                st.e_abs = w["E"] if st.abs_e else st.e_abs + w["E"]
            else:
                de = 0.0
            if st.ahead and (de > 0 or nz != st.z):  # the new layer starts here
                st.layer += st.ahead
                st.layer_z, st.layer_height, st.ahead = st.ahead_z, st.ahead_height, 0
            base = dict(
                f=st.f, feature=st.feature, layer=st.layer, layer_z=st.layer_z,
                layer_height=st.layer_height, f_explicit="F" in w,
            )
            if head in ("G2", "G3") and linearize_arcs and ("I" in w or "J" in w):
                pts = _arc_points(st.x, st.y, nx, ny, w.get("I", 0.0), w.get("J", 0.0), head == "G2")
                px, py, pz, pt = st.x, st.y, st.z, 0.0
                first = True
                arc_id += 1
                for ax_, ay_, t in pts:
                    az = st.z + (nz - st.z) * t
                    mv = Move(px, py, pz, ax_, ay_, az, e=de * (t - pt), cmd="G1", **base)
                    out.append(Line(raw if first else "", mv, modified=True, arc=arc_id, arc_n=len(pts)))
                    first = False
                    px, py, pz, pt = ax_, ay_, az, t
            else:
                mv = Move(st.x, st.y, st.z, nx, ny, nz, e=de, cmd=head, **base)
                out.append(Line(raw, mv))
            st.x, st.y, st.z = nx, ny, nz
            continue
        out.append(Line(raw))
    return out


def load(path: str | Path, **kw) -> list[Line]:
    return parse(Path(path).read_text(encoding="utf-8", errors="replace"), **kw)


def _fmt(v: float, nd: int) -> str:
    s = f"{v:.{nd}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "", "-") else s


def format_move(m: Move, emit_f: bool, e_value: float | None) -> str:
    # Always write all three axes: robust against G28/G92 between moves, and cheap.
    parts = [m.cmd if m.cmd in ("G0", "G1") else "G1"]
    parts += ["X" + _fmt(m.x1, 3), "Y" + _fmt(m.y1, 3), "Z" + _fmt(m.z1, 4)]
    if e_value is not None:
        parts.append("E" + _fmt(e_value, 5))
    if emit_f:
        parts.append("F" + _fmt(m.f, 0))
    return " ".join(parts)


def emit(lines: list[Line], absolute_e: bool | None = None) -> str:
    """Serialise. Unmodified lines are copied verbatim; modified moves are re-formatted.

    With absolute E (M82) every extrusion after the first modification must be re-numbered, so
    the writer tracks E and rewrites moves as needed. Relative E (Bambu default) needs no
    renumbering.
    """
    out: list[str] = []
    abs_e = bool(absolute_e)
    abs_xyz = True
    e_abs = 0.0
    last_f = None
    dirty_e = False  # absolute mode: have we drifted from the source numbering?
    pieces: dict[int, int] = {}
    for ln in lines:
        if ln.arc:
            pieces[ln.arc] = pieces.get(ln.arc, 0) + 1
    for ln in lines:
        m = ln.move
        if m is None:
            code = ln.raw.split(";", 1)[0].strip().upper()
            if code.startswith("M82"):
                abs_e = True
            elif code.startswith("M83"):
                abs_e = False
            elif code.startswith("G90"):
                abs_xyz = True
            elif code.startswith("G91"):
                abs_xyz = False
            elif code.startswith("G92"):
                w = _words(code)
                if "E" in w:
                    e_abs, dirty_e = w["E"], False
            out.append(ln.raw)
            continue
        intact_arc = bool(ln.arc) and pieces.get(ln.arc) == ln.arc_n
        if (not ln.modified or intact_arc) and not (abs_e and dirty_e):
            if not intact_arc or ln.raw:  # an intact arc is written once, as the slicer wrote it
                out.append(ln.raw)
            if abs_e:
                e_abs += m.e
            last_f = m.f
            continue
        if not abs_xyz:
            raise ValueError("cannot emit a modified move while the program is in G91 (relative XYZ)")
        if abs_e:
            e_abs += m.e
            e_val = e_abs if (m.e != 0.0) else None
            dirty_e = True
        else:
            e_val = m.e if m.e != 0.0 else None
        text = format_move(m, emit_f=(m.f != last_f), e_value=e_val)
        comment = ln.raw.partition(";")[2] if ln.raw else ""
        out.append(text + (f" ;{comment}" if comment else ""))
        last_f = m.f
    return "\n".join(out) + "\n"


def rechain(lines: list[Line], tol: float = 1e-6) -> list[Line]:
    """Start every rewritten move where the printer really is.

    A rewritten move is written with all three axes, so the printer goes from wherever the move
    before it ended to (x1, y1, z1), whatever x0, y0, z0 say. A pass that moves one end of a move
    (edge polish, ironing) can leave the next move's start behind; the feed limit and the safety
    check measure moves from their start, so it has to be where the nozzle is. Only rewritten
    moves that follow a rewritten move are joined: after one of the slicer's own lines (or a
    G28/G91/G92) the position is the slicer's to say."""
    out: list[Line] = []
    cur = None
    for ln in lines:
        m = ln.move
        if m is None:
            if ln.raw.split(";", 1)[0].strip().upper().startswith(("G28", "G91", "G92")):
                cur = None
            out.append(ln)
            continue
        if not ln.modified:
            cur = None
            out.append(ln)
            continue
        if cur is not None and max(abs(m.x0 - cur[0]), abs(m.y0 - cur[1]), abs(m.z0 - cur[2])) > tol:
            ln = replace(ln, move=replace(m, x0=cur[0], y0=cur[1], z0=cur[2]))
        out.append(ln)
        cur = (ln.move.x1, ln.move.y1, ln.move.z1)
    return out


def moves(lines: list[Line]) -> Iterator[Move]:
    for ln in lines:
        if ln.move is not None:
            yield ln.move


def split_move(m: Move, max_len: float) -> list[Move]:
    """Subdivide a move into pieces no longer than ``max_len`` (XY+Z length), E split evenly."""
    n = max(1, int(math.ceil(m.length / max_len))) if max_len > 0 else 1
    if n == 1:
        return [m]
    out = []
    for k in range(n):
        t0, t1 = k / n, (k + 1) / n
        out.append(
            replace(
                m,
                x0=m.x0 + (m.x1 - m.x0) * t0, y0=m.y0 + (m.y1 - m.y0) * t0, z0=m.z0 + (m.z1 - m.z0) * t0,
                x1=m.x0 + (m.x1 - m.x0) * t1, y1=m.y0 + (m.y1 - m.y0) * t1, z1=m.z0 + (m.z1 - m.z0) * t1,
                e=m.e / n,
            )
        )
    return out
