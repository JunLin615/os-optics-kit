"""Cut a triangle mesh open with a plane and close the cut, for a cutaway view.

The faces kept are the ones on the side the plane's normal points to. A closed solid gets a flat cut face; an open sheet,
which has no inside, is only trimmed.
"""

from __future__ import annotations

import numpy as np

FLAT = 1e-9


def cut_mesh(positions, indices, normals, point, normal):
    """``(positions, indices, normals)`` of the half with ``dot(normal, p - point) >= 0`` and its cut face. ``normals`` may be
    None. All lengths are in the mesh's own unit."""
    xyz = np.asarray(positions, float).reshape(-1, 3)
    faces = np.asarray(indices, int).reshape(-1, 3)
    smooth = None if normals is None else np.asarray(normals, float).reshape(-1, 3)
    normal = np.asarray(normal, float) / np.linalg.norm(normal)
    side = (xyz - np.asarray(point, float)) @ normal
    kept = side[faces] >= 0
    count = kept.sum(1)
    parts = [faces[count == 3]]
    points, turned = [xyz], [smooth]
    size = len(xyz)
    segments = np.zeros((0, 2, 3))
    for alone in (1, 2):  # one corner kept: a triangle is left; one corner lost: a quadrilateral
        chosen = faces[count == alone]
        if not len(chosen):
            continue
        first = np.argmax(kept[count == alone] == (alone == 1), axis=1)
        a, b, c = (chosen[np.arange(len(chosen)), (first + k) % 3] for k in range(3))
        ab, ac = side[a] / (side[a] - side[b]), side[a] / (side[a] - side[c])
        new = [p + t[:, None] * (q - p) for p, q, t in ((xyz[a], xyz[b], ab), (xyz[a], xyz[c], ac))]
        points += new
        if smooth is not None:
            turned += [smooth[a] + t[:, None] * (smooth[q] - smooth[a]) for q, t in ((b, ab), (c, ac))]
        ab_at, ac_at = size + np.arange(len(a)), size + len(a) + np.arange(len(a))
        size += 2 * len(a)
        parts += [np.stack([a, ab_at, ac_at], 1)] if alone == 1 else [
            np.stack([ab_at, b, c], 1), np.stack([ab_at, c, ac_at], 1)]
        segments = np.concatenate([segments, np.stack(new, 1)])
    cap = _cap(segments, normal)
    parts.append(size + np.arange(len(cap)).reshape(-1, 3))
    points.append(cap)
    if smooth is None:
        return np.concatenate(points), np.concatenate(parts), None
    turned.append(np.tile(-normal, (len(cap), 1)))
    return np.concatenate(points), np.concatenate(parts), np.concatenate(turned)


def _cap(segments, normal):
    """Triangles ``(3n, 3)`` that fill the outline ``segments`` draw on the cut plane, facing against ``normal``. The outline
    is filled between its odd and even crossings, strip by strip, so holes stay open and no loop has to be followed."""
    empty = np.zeros((0, 3))
    if not len(segments):
        return empty
    u = np.cross(normal, np.eye(3)[np.argmin(np.abs(normal))])
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    origin = segments[0, 0]
    x, y = (segments - origin) @ u, (segments - origin) @ v
    tiny = FLAT * max(np.ptp(x), np.ptp(y), 1e-12)
    levels = np.unique(y)
    levels = levels[np.concatenate([[True], np.diff(levels) > tiny])]
    out = []
    for low, high in zip(levels[:-1], levels[1:]):
        middle = (low + high) / 2
        across = (y.min(1) < middle) & (y.max(1) > middle)
        if across.sum() % 2:
            return empty  # an open sheet has no inside to fill
        (x0, x1), (y0, y1) = x[across].T, y[across].T

        def at(level):
            return x0 + (level - y0) * (x1 - x0) / (y1 - y0)

        order = np.argsort(at(middle), kind="stable")
        bottom, top = at(low)[order], at(high)[order]
        for k in range(0, len(order), 2):
            corners = [origin + s * u + t * v for s, t in ((bottom[k], low), (bottom[k + 1], low), (top[k + 1], high),
                                                           (top[k], high))]
            out += [corners[0], corners[2], corners[1], corners[0], corners[3], corners[2]]
    return np.array(out) if out else empty
