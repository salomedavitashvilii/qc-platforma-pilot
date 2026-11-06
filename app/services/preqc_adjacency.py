"""Map v2 neighbours on read: only a parcel that really shares a boundary with the protocol parcel.

The Local Validator sends every parcel within its radius (50 m) as `neighbour`. Hosted keeps one when
  1. it is a candidate: its boundary comes within CANDIDATE_M of the protocol parcel's boundary, and
  2. the common boundary is confirmed: at least SHARED_MIN_M of its edges lie within TOLERANCE_M of the parcel's edges,
A non-adjacent one a finding links to is kept apart as `adjacent: false` (never listed among the neighbours).
Tolerance 0.15 m (= the Validator's SHARED_TOLERANCE_M, final rule 2026-11-06); the stored map is never rewritten (read-time view only, old maps included).
Coordinates are lon/lat (6 decimals ≈ 0.1 m); distances use a local equirectangular projection — at a few hundred
metres its error is far below the tolerance."""
import logging
import math

log = logging.getLogger(__name__)

CANDIDATE_M = 7.0
TOLERANCE_M = 0.15           # final rule (2026-11-06): 7 m candidates, 0.15 m tolerance, >= 1 m shared
SHARED_MIN_M = 1.0
SIN_MAX_ANGLE = math.sin(math.radians(30))      # a common boundary runs along the parcel's edge, not across it
_M_PER_DEG = math.pi / 180 * 6371008.8


def _rings(geometry):
    c = geometry["coordinates"]
    if geometry["type"] == "Polygon":
        return c
    if geometry["type"] == "MultiPolygon":
        return [ring for poly in c for ring in poly]
    return []


def _segments(geometry, project):
    out = []
    for ring in _rings(geometry):
        pts = [project(p) for p in ring]
        out += [(a, b) for a, b in zip(pts, pts[1:]) if a != b]
    return out


def _box(segs, pad=0.0):
    xs = [x for s in segs for x in (s[0][0], s[1][0])]
    ys = [y for s in segs for y in (s[0][1], s[1][1])]
    return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad


def _apart(a, b):
    return a[0] > b[2] or b[0] > a[2] or a[1] > b[3] or b[1] > a[3]


def _point_seg(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _seg_seg(a, b, c, d):
    if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
        return 0.0
    return min(_point_seg(a, c, d), _point_seg(b, c, d), _point_seg(c, a, b), _point_seg(d, a, b))


def _clip(f0, f1, lo, hi, t0, t1):
    """t-range where lo <= f0 + t·f1 <= hi, intersected with [t0, t1]."""
    if abs(f1) < 1e-12:
        return (t0, t1) if lo <= f0 <= hi else None
    u, v = (lo - f0) / f1, (hi - f0) / f1
    t0, t1 = max(t0, min(u, v)), min(t1, max(u, v))
    return (t0, t1) if t0 <= t1 else None


def _near(a, b, c, d, tol):
    """t-interval of segment a→b inside the strip along c→d: its foot falls on c→d and it is within `tol` of it.
    No round caps at c and d: a parcel that only touches at a corner gets nothing (with caps, 2 × tol at every
    corner would already reach SHARED_MIN_M at tol = 0.5 m). Only a roughly parallel edge (<= MAX_ANGLE) counts:
    an edge that merely crosses the strip is not a common boundary."""
    ux, uy = b[0] - a[0], b[1] - a[1]
    ex, ey = d[0] - c[0], d[1] - c[1]
    length = math.hypot(ex, ey)
    ex, ey = ex / length, ey / length                       # c→d's frame
    s0, s1 = (a[0] - c[0]) * ex + (a[1] - c[1]) * ey, ux * ex + uy * ey
    h0, h1 = -(a[0] - c[0]) * ey + (a[1] - c[1]) * ex, -ux * ey + uy * ex
    if abs(h1) > SIN_MAX_ANGLE * math.hypot(ux, uy):
        return None
    span = _clip(s0, s1, 0.0, length, 0.0, 1.0)
    return span and _clip(h0, h1, -tol, tol, *span)


def shared_length(segs, parcel_segs, tol=TOLERANCE_M):
    """Metres of `segs` within `tol` of the parcel's boundary."""
    boxes = [_box([s]) for s in parcel_segs]
    total = 0.0
    for a, b in segs:
        box = _box([(a, b)], tol)
        spans = sorted(s for (c, d), cd in zip(parcel_segs, boxes) if not _apart(box, cd)
                       for s in [_near(a, b, c, d, tol)] if s)
        covered, end = 0.0, -1.0
        for lo, hi in spans:                              # union of the intervals
            if hi > end:
                covered += hi - max(lo, end)
                end = hi
        total += covered * math.hypot(b[0] - a[0], b[1] - a[1])
    return total


def is_adjacent(geometry, parcel_segs, parcel_box, project):
    """1. candidate: within CANDIDATE_M of the parcel (only these edges are measured); 2. >= SHARED_MIN_M in common."""
    segs = _segments(geometry, project)
    if not segs or _apart(_box(segs, CANDIDATE_M), parcel_box):
        return False
    near = [s for s in segs if not _apart(_box([s], CANDIDATE_M), parcel_box)]
    if not near:                                       # e.g. a MultiPolygon around ours: the box reaches, no edge does
        return False
    reach = _box(near, CANDIDATE_M)
    facing = [s for s in parcel_segs if not _apart(_box([s]), reach)]
    if not facing or min(_seg_seg(a, b, c, d) for a, b in near for c, d in facing) > CANDIDATE_M:
        return False
    return shared_length(near, facing) >= SHARED_MIN_M


def neighbours(features, links):
    """(features, not adjacent): a non-adjacent `neighbour` is removed — unless a finding's link points at it; then it
    stays as `adjacent: false` (its own category on the page, never among the neighbours) so the link is not lost.
    `not adjacent` counts both kinds; the adjacency rule itself has no exception."""
    linked = {l["ref"] for l in links if l["role"] == "neighbour"}
    parcel = next((f for f in features if f["properties"]["role"] == "parcel"), None)
    parcel_segs = []
    if parcel is not None:
        lon0, lat0 = _rings(parcel["geometry"])[0][0]
        k = math.cos(math.radians(lat0))

        def project(p):
            return ((p[0] - lon0) * _M_PER_DEG * k, (p[1] - lat0) * _M_PER_DEG)
        parcel_segs = _segments(parcel["geometry"], project)
    parcel_box = _box(parcel_segs) if parcel_segs else None
    kept, apart = [], 0

    def adjacent(geometry):
        """A read-time view never breaks the page: unexpected geometry → not adjacent (logged), never a 500."""
        try:
            return bool(parcel_segs) and is_adjacent(geometry, parcel_segs, parcel_box, project)
        except (ArithmeticError, ValueError, TypeError, IndexError, KeyError):
            log.warning("preqc adjacency: neighbour geometry not measurable; treated as not adjacent", exc_info=True)
            return False

    for f in features:
        p = f["properties"]
        if p["role"] != "neighbour" or adjacent(f["geometry"]):
            kept.append(f)
            continue
        apart += 1
        if p["cadcode"] is not None and p["cadcode"] in linked:
            kept.append({**f, "properties": {**p, "adjacent": False}})
    return kept, apart
