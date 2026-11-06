"""Map v2 neighbours on read: only a parcel that really shares a boundary with the protocol parcel.

The Local Validator sends every parcel within its radius (50 m) as `neighbour`. Hosted keeps one when
  1. it is a candidate: its boundary comes within CANDIDATE_M of the protocol parcel's boundary, and
  2. the common boundary is confirmed: at least SHARED_MIN_M of its edges lie within TOLERANCE_M of the parcel's edges,
or when a link points at it (the Validator itself tied a finding to that neighbour).
Working parameters, to be confirmed by Luka's GIS check. The stored map is never rewritten (read-time view only).
Coordinates are lon/lat (6 decimals ≈ 0.1 m); distances use a local equirectangular projection — at a few hundred
metres its error is far below the tolerance."""
import math

CANDIDATE_M = 7.0
TOLERANCE_M = 0.15
SHARED_MIN_M = 1.0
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
    """t-interval of segment a→b that lies within `tol` of segment c→d (a capsule — convex, so one interval)."""
    ux, uy = b[0] - a[0], b[1] - a[1]
    parts = []
    for q in (c, d):                                      # the capsule's two end discs
        A = ux * ux + uy * uy
        B = 2 * (ux * (a[0] - q[0]) + uy * (a[1] - q[1]))
        C = (a[0] - q[0]) ** 2 + (a[1] - q[1]) ** 2 - tol * tol
        disc = B * B - 4 * A * C
        if disc >= 0:
            r = math.sqrt(disc)
            lo, hi = max(0.0, (-B - r) / (2 * A)), min(1.0, (-B + r) / (2 * A))
            if lo <= hi:
                parts.append((lo, hi))
    ex, ey = d[0] - c[0], d[1] - c[1]
    length = math.hypot(ex, ey)
    ex, ey = ex / length, ey / length                       # the capsule's rectangle, in c→d's frame
    s0, s1 = (a[0] - c[0]) * ex + (a[1] - c[1]) * ey, ux * ex + uy * ey
    h0, h1 = -(a[0] - c[0]) * ey + (a[1] - c[1]) * ex, -ux * ey + uy * ex
    span = _clip(s0, s1, 0.0, length, 0.0, 1.0)
    span = span and _clip(h0, h1, -tol, tol, *span)
    if span:
        parts.append(span)
    return (min(p[0] for p in parts), max(p[1] for p in parts)) if parts else None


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
    reach = _box(near, CANDIDATE_M)
    facing = [s for s in parcel_segs if not _apart(_box([s]), reach)]
    if not facing or min(_seg_seg(a, b, c, d) for a, b in near for c, d in facing) > CANDIDATE_M:
        return False
    return shared_length(near, facing) >= SHARED_MIN_M


def neighbours(features, links):
    """The features with non-adjacent, unlinked `neighbour`s removed, and how many were removed."""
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
    kept, removed = [], 0
    for f in features:
        p = f["properties"]
        if p["role"] == "neighbour" and not (p["cadcode"] is not None and p["cadcode"] in linked) and \
                not (parcel_segs and is_adjacent(f["geometry"], parcel_segs, parcel_box, project)):
            removed += 1
            continue
        kept.append(f)
    return kept, removed
