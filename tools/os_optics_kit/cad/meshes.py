"""Triangle meshes for the CAD importer: welding, shells, orientation, measures, the Engine's facet checks and the
``FACET_SOLID`` optical model a mesh becomes.

A mesh (``model.Mesh``) is a valid Project ``FACET_SOLID`` when its vertices are welded (shared by the triangles that meet
there), every edge belongs to exactly two triangles that run it in opposite directions, the triangles run
counter-clockwise seen from outside (the enclosed volume is positive), no triangle is degenerate, it has 4 ..
``MAX_VERTICES`` vertices and 4 .. ``MAX_TRIANGLES`` triangles (``problems``), and its facets bound solids the trace can
follow: no two cross, every corner is passed once, a cavity's shell faces into the cavity (``solid_problem``).

The Engine finds a solid's faces (planar patches) from its vertices as written and judges coplanarity against the
precision they are written to. ``facet_solid_model`` writes them with a fixed number of decimals (``quantize`` first), so
the tolerance is ``4 sqrt(3)`` half-units of the last decimal and a flat CAD face stays one face.

Pure Python floats. The Engine's checks (``mesh_problem``, ``planar_patches``, ``solid_problem``) are imported inside the
functions that use them, when ``os_optics`` is installed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from decimal import Decimal
from functools import lru_cache
import heapq
import math
import re
from typing import Any

from .. import workflow_common as wc
from .model import Mesh, Vec3

#: The most vertices and triangles of one facet solid (the Engine's ``MAX_MESH_VERTICES`` / ``MAX_MESH_TRIANGLES``).
MAX_VERTICES = 20000
MAX_TRIANGLES = 40000
#: The fewest vertices and triangles of a Project facet solid (a tetrahedron).
MIN_VERTICES = 4
MIN_TRIANGLES = 4
#: A triangle whose doubled area is at most this fraction of the square of its longest edge is degenerate (the Engine's
#: ``DEGENERATE_AREA_FRACTION``).
DEGENERATE_AREA_FRACTION = 1e-12
#: Decimals the vertices of a facet solid are written with (``quantize``, ``facet_solid_model``).
DECIMALS = 6
#: Ray directions tried in turn when testing whether a point lies inside a shell, until one passes clear of every edge and
#: corner (the Engine's inside test uses the same).
_PROBE_DIRECTIONS = ((0.5224, 0.3361, 0.7838), (-0.4119, 0.7547, 0.5107), (0.6893, -0.5531, 0.4679),
                     (0.2917, 0.8846, -0.3638), (-0.7312, -0.2271, 0.6432))
#: Barycentric margin within which a probe ray counts as meeting an edge or corner (the next direction is tried).
_PROBE_EDGE = 1e-9
#: Triangles on one edge whose half-planes around it differ by less than this angle (rad) lie in one half-plane.
_SAME_ANGLE = 1e-9
#: The most facets ``traceable`` collapses.
MAX_REPAIRS = 16
#: Two surfaces that reach no deeper into each other than this (mm) touch (the Engine's overlap tolerance).
TOUCH_MM = 1e-6
#: The most cells of a search grid along each axis (``contact``, ``shared_depth``).
_GRID_CELLS = 128

Triangle = tuple[int, int, int]


def _add(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a: Sequence[float]) -> Vec3:
    length = math.sqrt(_dot(a, a))
    return (a[0] / length, a[1] / length, a[2] / length)


def _area_vector(vertices: Sequence[Vec3], triangle: Sequence[int]) -> Vec3:
    """Twice the triangle's area times its unit normal (toward the side its corners run counter-clockwise from)."""
    a, b, c = (vertices[i] for i in triangle)
    return _cross(_sub(b, a), _sub(c, a))


def degenerate(vertices: Sequence[Vec3], triangle: Sequence[int]) -> bool:
    """Whether a triangle is degenerate by the Engine's rule: ``|cross|^2 <= (DEGENERATE_AREA_FRACTION longest^2)^2``."""
    a, b, c = (vertices[i] for i in triangle)
    u, v, w = _sub(b, a), _sub(c, a), _sub(c, b)
    cross = _cross(u, v)
    longest = max(_dot(u, u), _dot(v, v), _dot(w, w))
    return _dot(cross, cross) <= (DEGENERATE_AREA_FRACTION * longest) ** 2


# ------------------------------------------------------------------------------------------------ welding


def weld(vertices: Sequence[Sequence[float]], triangles: Sequence[Sequence[int]], decimals: int | None = None) -> Mesh:
    """The mesh with equal vertices merged: exactly equal ones (``decimals`` ``None``), or equal once rounded to
    ``decimals`` (the merged vertex is the rounded one). Triangles left with a repeated vertex, and repeats of an earlier
    triangle (the same corners in the same cyclic order), are dropped; so are both triangles of a pair on the same corners
    in opposite orders (a face written on both sides, as where two solids meet face to face: no volume lies between them,
    and without it their surfaces join into the surface of their union); vertices no triangle uses are left out. Vertex
    order: first use."""
    key_of: dict[Vec3, int] = {}
    index: list[int] = []
    for p in vertices:
        if decimals is None:
            key = (float(p[0]) + 0.0, float(p[1]) + 0.0, float(p[2]) + 0.0)  # (+ 0.0: -0.0 becomes 0.0)
        else:
            key = (round(float(p[0]), decimals) + 0.0, round(float(p[1]), decimals) + 0.0, round(float(p[2]), decimals) + 0.0)
        index.append(key_of.setdefault(key, len(key_of)))
    points = list(key_of)
    position: dict[Triangle, int] = {}
    survivors: list[Triangle | None] = []
    for t in triangles:
        a, b, c = index[t[0]], index[t[1]], index[t[2]]
        if a == b or b == c or a == c:
            continue
        canonical = _canonical(a, b, c)
        if canonical in position:
            continue
        opposite = position.get(_canonical(a, c, b))
        if opposite is not None and survivors[opposite] is not None:
            survivors[opposite] = None
            position[canonical] = -1
            continue
        position[canonical] = len(survivors)
        survivors.append((a, b, c))
    kept: list[Triangle] = []
    used: dict[int, int] = {}
    for survivor in survivors:
        if survivor is not None:
            a, b, c = survivor
            kept.append((used.setdefault(a, len(used)), used.setdefault(b, len(used)), used.setdefault(c, len(used))))
    out = [(0.0, 0.0, 0.0)] * len(used)
    for old, new in used.items():
        out[new] = points[old]
    return Mesh(vertices=tuple(out), triangles=tuple(kept))


def _canonical(a: int, b: int, c: int) -> Triangle:
    """The triangle's corners in their cyclic order from the least."""
    low = min(a, b, c)
    return (a, b, c) if a == low else (b, c, a) if b == low else (c, a, b)


def drop_degenerate(mesh: Mesh) -> tuple[Mesh, int]:
    """The mesh without its degenerate triangles, and how many were removed.

    A degenerate triangle ``(a, b, c)`` whose longest edge is ``a b`` has its corner ``c`` on that edge (within the
    Engine's rule): it is removed by splitting the triangle across ``a b`` at ``c``, so the surface stays closed and
    unchanged. A degenerate triangle that cannot be removed that way (no single oppositely running neighbour across its
    longest edge, or a split that would leave another degenerate triangle or a repeated edge) is kept, for ``problems`` to
    report."""
    vertices = mesh.vertices
    triangles = list(mesh.triangles)
    removed = 0
    while True:
        bad = [k for k, t in enumerate(triangles) if degenerate(vertices, t)]
        if not bad:
            break
        directed = {(t[i], t[(i + 1) % 3]): k for k, t in enumerate(triangles) for i in range(3)}
        touched: set[int] = set()
        progress = False
        for k in bad:
            if k in touched:
                continue
            t = triangles[k]
            lengths = [_dot(d, d) for d in (_sub(vertices[t[(i + 1) % 3]], vertices[t[i]]) for i in range(3))]
            i = lengths.index(max(lengths))
            a, b, c = t[i], t[(i + 1) % 3], t[(i + 2) % 3]
            n = directed.get((b, a))
            if n is None or n in touched or n == k:
                continue
            other = triangles[n]
            j = other.index(b)
            d = other[(j + 2) % 3]
            first, second = (b, c, d), (c, a, d)
            if (c == d or (c, d) in directed or (d, c) in directed
                    or degenerate(vertices, first) or degenerate(vertices, second)):
                continue
            triangles[k], triangles[n] = first, second
            del directed[(a, b)], directed[(b, a)]
            directed.update({(b, c): k, (c, d): k, (d, b): k, (c, a): n, (a, d): n, (d, c): n})
            touched.update((k, n))
            removed += 1
            progress = True
        if not progress:
            break
    return Mesh(vertices=vertices, triangles=tuple(triangles)), removed


# ------------------------------------------------------------------------------------------------ topology


def shells(mesh: Mesh) -> list[list[int]]:
    """The triangles in groups connected through shared edges (whatever their direction), each ascending, ordered by their
    first triangle (the Engine's ``facet_topology.shells``)."""
    parent = list(range(len(mesh.triangles)))

    def find(k: int) -> int:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    first_on: dict[tuple[int, int], int] = {}
    for k, t in enumerate(mesh.triangles):
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            other = first_on.setdefault(_edge(a, b), k)
            ra, rb = find(k), find(other)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
    groups: dict[int, list[int]] = {}
    for k in range(len(mesh.triangles)):
        groups.setdefault(find(k), []).append(k)
    return sorted(groups.values(), key=lambda g: g[0])


def _edge(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _edge_uses(triangles: Sequence[Triangle]) -> dict[tuple[int, int], list[tuple[int, bool]]]:
    """Each undirected edge ``(low, high)``: the triangles on it and whether each runs it from low to high."""
    uses: dict[tuple[int, int], list[tuple[int, bool]]] = {}
    for k, t in enumerate(triangles):
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            uses.setdefault(_edge(a, b), []).append((k, a < b))
    return uses


def _inside(point: Vec3, vertices: Sequence[Vec3], triangles: Sequence[Triangle], members: Sequence[int]) -> bool | None:
    """Whether ``point`` lies inside the closed shell ``members`` (ray crossings counted; ``None``: every probe direction
    met an edge or a corner)."""
    for direction in _PROBE_DIRECTIONS:
        crossings, clear = 0, True
        for k in members:
            a, b, c = (vertices[i] for i in triangles[k])
            e1, e2 = _sub(b, a), _sub(c, a)
            h = _cross(direction, e2)
            det = _dot(e1, h)
            if det == 0.0:
                continue
            s = _sub(point, a)
            u = _dot(s, h) / det
            q = _cross(s, e1)
            v = _dot(direction, q) / det
            t = _dot(e2, q) / det
            if t <= 0.0 or u < -_PROBE_EDGE or v < -_PROBE_EDGE or u + v > 1.0 + _PROBE_EDGE:
                continue
            if u < _PROBE_EDGE or v < _PROBE_EDGE or u + v > 1.0 - _PROBE_EDGE:
                clear = False
                break
            crossings += 1
        if clear:
            return crossings % 2 == 1
    return None


def _box_of(vertices: Sequence[Vec3], indices: Sequence[int]) -> tuple[Vec3, Vec3]:
    xs, ys, zs = zip(*(vertices[i] for i in indices))
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _consistent(triangles: Sequence[Triangle], uses: dict[tuple[int, int], list[tuple[int, bool]]],
                members: Sequence[int]) -> dict[int, bool] | None:
    """Which triangles of a shell to reverse so that every edge on two of them is run in opposite directions (in each part
    connected through such edges, the smaller set), or ``None`` when the shell is one-sided."""
    flip: dict[int, bool] = {}
    for seed in members:
        if seed in flip:
            continue
        flip[seed] = False
        part, stack = [seed], [seed]
        while stack:
            k = stack.pop()
            t = triangles[k]
            for i in range(3):
                on = uses[_edge(t[i], t[(i + 1) % 3])]
                if len(on) != 2:
                    continue
                (k1, run1), (k2, run2) = on
                other, run_k, run_other = (k2, run1, run2) if k1 == k else (k1, run2, run1)
                wanted = flip[k] ^ (run_k == run_other)
                if other in flip:
                    if flip[other] != wanted:
                        return None
                    continue
                flip[other] = wanted
                part.append(other)
                stack.append(other)
        if 2 * sum(flip[k] for k in part) > len(part):
            for k in part:
                flip[k] = not flip[k]
    return flip


def orient(mesh: Mesh) -> tuple[Mesh, list[str]]:
    """The mesh with every shell oriented consistently and facing the way its nesting asks, and notes on what was reversed.

    Within a shell, triangles are reversed so that every edge on two triangles is run in opposite directions. A closed shell
    then faces outward (positive volume) when an even number of other closed shells contain it (a solid, or a solid inside
    a cavity) and inward when an odd number do (a cavity): the parity rule of the Engine's ``solid_problem``. An open shell
    keeps the orientation most of its triangles had. Edges on three or more triangles carry no orientation; a one-sided
    shell (a Moebius strip) is left as written."""
    vertices, triangles = mesh.vertices, mesh.triangles
    uses = _edge_uses(triangles)
    groups = shells(mesh)
    flip = [False] * len(triangles)
    closed: list[bool] = []
    notes: list[str] = []
    for g, members in enumerate(groups):
        consistent = _consistent(triangles, uses, members)
        if consistent is None:
            notes.append(f"shell {g + 1} is one-sided (it cannot be oriented consistently): left as written")
        else:
            for k, value in consistent.items():
                flip[k] = value
        closed.append(consistent is not None and all(len(uses[_edge(t[i], t[(i + 1) % 3])]) == 2
                                                     for t in (triangles[k] for k in members) for i in range(3)))
    oriented = [(t[0], t[2], t[1]) if flip[k] else t for k, t in enumerate(triangles)]
    boxes = [_box_of(vertices, [i for k in members for i in triangles[k]]) for members in groups]
    facing: dict[int, str] = {}
    for g, members in enumerate(groups):
        if not closed[g]:
            continue
        a, b, c = (vertices[i] for i in triangles[members[0]])
        probe = ((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, (a[2] + b[2] + c[2]) / 3.0)
        depth = sum(1 for h, other in enumerate(groups)
                    if h != g and closed[h] and all(boxes[h][0][i] <= probe[i] <= boxes[h][1][i] for i in range(3))
                    and _inside(probe, vertices, oriented, other))
        facing[g] = "into its cavity" if depth % 2 else "outward"
        signed = _signed_volume(vertices, (oriented[k] for k in members))
        if signed != 0.0 and (signed > 0.0) != (depth % 2 == 0):
            for k in members:
                flip[k] = not flip[k]
                t = oriented[k]
                oriented[k] = (t[0], t[2], t[1])
    for g, members in enumerate(groups):
        count = sum(flip[k] for k in members)
        if count:
            why = f"to face {facing[g]}" if g in facing else "to run every shared edge in opposite directions"
            notes.append(f"shell {g + 1}: {count} of {len(members)} triangles reversed {why}")
    return Mesh(vertices=vertices, triangles=tuple(oriented)), notes


def _partners(vertices: Sequence[Vec3], triangles: Sequence[Triangle], edge: tuple[int, int],
              on: list[tuple[int, bool]]) -> list[tuple[int, int]] | None:
    """The triangles on an edge ``(low, high)`` in pairs, each bounding one wedge of solid around the edge, or ``None``
    when they do not alternate in direction around it (the surface crosses itself there, or is not oriented consistently).

    Seen along the edge from ``low`` to ``high``, a triangle running it from ``low`` to ``high`` has its solid on its
    clockwise side and one running it back on its counter-clockwise side: each of the first kind pairs with the next
    triangle clockwise, which must be of the second."""
    if len(on) == 2:
        (k1, run1), (k2, run2) = on
        return [(k1, k2)] if run1 != run2 else None
    if len(on) % 2 or 2 * sum(run for _k, run in on) != len(on):
        return None
    low, high = edge
    origin = vertices[low]
    axis = _unit(_sub(vertices[high], origin))
    first = (1.0, 0.0, 0.0) if abs(axis[0]) < 0.9 else (0.0, 1.0, 0.0)
    e1 = _unit(_sub(first, tuple(_dot(first, axis) * x for x in axis)))
    e2 = _cross(axis, e1)
    angles = []
    for k, run in on:
        third = next(i for i in triangles[k] if i != low and i != high)
        w = _sub(vertices[third], origin)
        angles.append((math.atan2(_dot(w, e2), _dot(w, e1)), 0 if run else 1, k))
    angles.sort()
    # (triangles in one half-plane, within ``_SAME_ANGLE``, take its first angle; there the triangle running the edge
    # forward comes first: it pairs clockwise, away from the other)
    around: list[tuple[float, int, int]] = []
    for angle, kind, k in angles:
        if around and angle - around[-1][0] <= _SAME_ANGLE:
            angle = around[-1][0]
        elif angles[0][0] + 2.0 * math.pi - angle <= _SAME_ANGLE:
            angle = angles[0][0]
        around.append((angle, kind, k))
    around.sort()
    pairs = []
    for position, (_angle, kind, k) in enumerate(around):
        before = around[position - 1]
        if kind == before[1]:
            return None
        if kind == 0:
            pairs.append((k, before[2]))
    return pairs


def unpinch(mesh: Mesh) -> tuple[Mesh, int]:
    """The consistently oriented mesh with the solids that meet along an edge (more than two triangles on it) or at a
    corner (its triangles in more than one fan) given their own copies of the vertices there, and how many copies were
    added. The triangles on such an edge are paired around it (``_partners``); a mesh whose triangles cannot all be paired
    is returned as it is. Each sheet is then a closed surface of its own, touching the others."""
    vertices, triangles = mesh.vertices, mesh.triangles
    uses = _edge_uses(triangles)
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def find(key: tuple[int, int]) -> tuple[int, int]:
        root = parent.setdefault(key, key)
        while root != parent[root]:
            root = parent[root]
        while parent[key] != root:
            parent[key], key = root, parent[key]
        return root

    for edge, on in uses.items():
        pairs = _partners(vertices, triangles, edge, on)
        if pairs is None:
            return mesh, 0
        for k1, k2 in pairs:
            for v in edge:
                a, b = find((v, k1)), find((v, k2))
                if a != b:
                    parent[max(a, b)] = min(a, b)
    out = list(vertices)
    copy_of: dict[tuple[int, int], int] = {}
    first_fan: dict[int, tuple[int, int]] = {}
    rebuilt = []
    for k, t in enumerate(triangles):
        corners = []
        for v in t:
            fan = find((v, k))
            if first_fan.setdefault(v, fan) == fan:
                corners.append(v)
                continue
            if fan not in copy_of:
                copy_of[fan] = len(out)
                out.append(vertices[v])
            corners.append(copy_of[fan])
        rebuilt.append((corners[0], corners[1], corners[2]))
    if not copy_of:
        return mesh, 0
    return Mesh(vertices=tuple(out), triangles=tuple(rebuilt)), len(copy_of)


def solids(mesh: Mesh) -> list[list[int]]:
    """The triangles of a closed, oriented mesh in solids: each outward shell (``shells``) with the shells of the
    cavities directly inside it, ascending, ordered by their first triangle. A shell's nesting depth is the number of other
    shells around it; one of odd depth is a cavity of the shell around it one level up."""
    groups = shells(mesh)
    if len(groups) == 1:
        return groups
    vertices, triangles = mesh.vertices, mesh.triangles
    boxes = [_box_of(vertices, [i for k in members for i in triangles[k]]) for members in groups]
    around: list[list[int]] = []
    for members in groups:
        a, b, c = (vertices[i] for i in triangles[members[0]])
        probe = ((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, (a[2] + b[2] + c[2]) / 3.0)
        around.append([h for h, other in enumerate(groups)
                       if other is not members and all(boxes[h][0][i] <= probe[i] <= boxes[h][1][i] for i in range(3))
                       and _inside(probe, vertices, triangles, other) is True])
    depth = [len(a) for a in around]
    solid: dict[int, list[int]] = {g: list(groups[g]) for g in range(len(groups)) if depth[g] % 2 == 0}
    for g in range(len(groups)):
        if depth[g] % 2:
            home = next((h for h in around[g] if depth[h] == depth[g] - 1), None)
            solid.setdefault(g if home is None else home, []).extend(groups[g])
    return sorted((sorted(members) for members in solid.values()), key=lambda m: m[0])


def subset(mesh: Mesh, members: Sequence[int]) -> Mesh:
    """The mesh of the triangles ``members`` alone (its vertices those they use, in first use)."""
    used: dict[int, int] = {}
    triangles = [(used.setdefault(a, len(used)), used.setdefault(b, len(used)), used.setdefault(c, len(used)))
                 for a, b, c in (mesh.triangles[k] for k in members)]
    vertices = [(0.0, 0.0, 0.0)] * len(used)
    for old, new in used.items():
        vertices[new] = mesh.vertices[old]
    return Mesh(vertices=tuple(vertices), triangles=tuple(triangles))


# ------------------------------------------------------------------------------------------------ checks


def _mesh_problem(vertices: Sequence[Sequence[float]], triangles: Sequence[Sequence[int]], closed: bool) -> str | None:
    """A copy of the Engine's ``meshes.mesh_problem`` (used when the Engine is not installed)."""
    count = len(vertices)
    directed: dict[tuple[int, int], int] = {}
    volume = 0.0
    for k, (a, b, c) in enumerate(triangles):
        if not (0 <= a < count and 0 <= b < count and 0 <= c < count):
            return f"triangle {k} names a vertex outside 0 .. {count - 1}"
        if a == b or b == c or a == c:
            return f"triangle {k} repeats a vertex"
        pa, pb, pc = vertices[a], vertices[b], vertices[c]
        u = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
        v = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
        w = (pc[0] - pb[0], pc[1] - pb[1], pc[2] - pb[2])
        cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        area2 = cross[0] * cross[0] + cross[1] * cross[1] + cross[2] * cross[2]
        longest = max(u[0] * u[0] + u[1] * u[1] + u[2] * u[2], v[0] * v[0] + v[1] * v[1] + v[2] * v[2],
                      w[0] * w[0] + w[1] * w[1] + w[2] * w[2])
        if area2 <= (DEGENERATE_AREA_FRACTION * longest) ** 2:
            return f"triangle {k} is degenerate (no area)"
        for edge in ((a, b), (b, c), (c, a)):
            if edge in directed:
                return (f"edge {edge[0]}-{edge[1]} is run in the same direction by triangles {directed[edge]} and {k}: the "
                        "facets are not oriented consistently, or more than two facets share the edge")
            directed[edge] = k
        volume += pa[0] * cross[0] + pa[1] * cross[1] + pa[2] * cross[2]
    for a, b in directed:
        if closed and (b, a) not in directed:
            return f"edge {a}-{b} belongs to one facet only: a closed facet surface has no open edge"
    if closed and not volume > 0.0:
        return ("the facets of a closed surface face inward (the enclosed volume is not positive): list each triangle "
                "counter-clockwise seen from outside")
    return None


def _engine_mesh_problem() -> Callable[[Any, Any, bool], str | None]:
    try:
        from os_optics._vendor.shared_contracts.common.meshes import mesh_problem
    except ImportError:
        return _mesh_problem
    return mesh_problem


def problems(mesh: Mesh, closed: bool = True) -> str | None:
    """Why the mesh is not a valid facet surface (``None``: it is one): more vertices or triangles than a facet solid takes
    (fewer, for a closed one), then the Engine's ``mesh_problem`` (its copy without the Engine): indices, repeated or
    degenerate triangles, edges run twice the same way, and for ``closed`` open edges and a volume that is not positive."""
    vertices, triangles = len(mesh.vertices), len(mesh.triangles)
    if vertices > MAX_VERTICES:
        return f"{vertices} vertices, more than the {MAX_VERTICES} a facet solid takes"
    if triangles > MAX_TRIANGLES:
        return f"{triangles} triangles, more than the {MAX_TRIANGLES} a facet solid takes"
    if closed and (vertices < MIN_VERTICES or triangles < MIN_TRIANGLES):
        return (f"{vertices} vertices and {triangles} triangles: a closed facet solid has at least {MIN_VERTICES} vertices and "
                f"{MIN_TRIANGLES} triangles")
    return _engine_mesh_problem()(mesh.vertices, mesh.triangles, closed)


# ------------------------------------------------------------------------------------------------ measures


def _signed_volume(vertices: Sequence[Vec3], triangles: Any) -> float:
    total = 0.0
    for t in triangles:
        a = vertices[t[0]]
        total += _dot(a, _area_vector(vertices, t))
    return total / 6.0


def volume(mesh: Mesh) -> float:
    """The signed volume the triangles enclose (mm^3): positive when a closed mesh faces outward."""
    return _signed_volume(mesh.vertices, mesh.triangles)


def area(mesh: Mesh) -> float:
    """The total area of the triangles (mm^2)."""
    return sum(math.sqrt(_dot(n, n)) for n in (_area_vector(mesh.vertices, t) for t in mesh.triangles)) / 2.0


def box(mesh: Mesh) -> tuple[Vec3, Vec3]:
    """The axis-aligned box ``(low, high)`` around the vertices the triangles use."""
    return _box_of(mesh.vertices, sorted({i for t in mesh.triangles for i in t}))


def _closed_oriented(triangles: Sequence[Triangle]) -> bool:
    """Whether every edge is run once in each direction (a closed, consistently oriented surface)."""
    directed = [(t[i], t[(i + 1) % 3]) for t in triangles for i in range(3)]
    runs = set(directed)
    return len(runs) == len(directed) and all((b, a) in runs for a, b in runs)


def centroid(mesh: Mesh) -> Vec3:
    """The centroid of the enclosed solid (closed mesh with a volume), else of the triangles' area."""
    low, high = box(mesh)
    o = ((low[0] + high[0]) / 2.0, (low[1] + high[1]) / 2.0, (low[2] + high[2]) / 2.0)  # (about the box centre: less cancellation)
    six_volume, moment, surface, weighted = 0.0, [0.0, 0.0, 0.0], 0.0, [0.0, 0.0, 0.0]
    for t in mesh.triangles:
        a, b, c = (_sub(mesh.vertices[i], o) for i in t)
        n = _cross(_sub(b, a), _sub(c, a))
        tetra = _dot(a, n)
        size = math.sqrt(_dot(n, n))
        six_volume += tetra
        surface += size
        for i in range(3):
            moment[i] += tetra * (a[i] + b[i] + c[i]) / 4.0
            weighted[i] += size * (a[i] + b[i] + c[i]) / 3.0
    if six_volume != 0.0 and _closed_oriented(mesh.triangles):
        return (o[0] + moment[0] / six_volume, o[1] + moment[1] / six_volume, o[2] + moment[2] / six_volume)
    if surface == 0.0:
        return o
    return (o[0] + weighted[0] / surface, o[1] + weighted[1] / surface, o[2] + weighted[2] / surface)


def transformed(mesh: Mesh, rotation: Sequence[Sequence[float]], translation: Sequence[float]) -> Mesh:
    """The mesh moved by ``x -> rotation x + translation`` (a 3 x 3 matrix, rows first). A matrix with a negative
    determinant (a mirror image) reverses every triangle, so a solid still faces outward."""
    r = [[float(v) for v in row] for row in rotation]
    if len(r) != 3 or any(len(row) != 3 for row in r) or len(translation) != 3:
        raise ValueError("rotation is a 3 x 3 matrix and translation a 3-vector")
    tx, ty, tz = (float(v) for v in translation)
    moved = tuple((r[0][0] * x + r[0][1] * y + r[0][2] * z + tx, r[1][0] * x + r[1][1] * y + r[1][2] * z + ty,
                   r[2][0] * x + r[2][1] * y + r[2][2] * z + tz) for x, y, z in mesh.vertices)
    det = _dot(r[0], _cross(r[1], r[2]))
    triangles = tuple((t[0], t[2], t[1]) for t in mesh.triangles) if det < 0.0 else mesh.triangles
    return Mesh(vertices=moved, triangles=triangles)


# ------------------------------------------------------------------------------------------------ written form


def _fixed(x: float, decimals: int) -> str:
    return format(round(x, decimals) + 0.0, f".{decimals}f")


def _written(mesh: Mesh, decimals: int) -> tuple[Vec3, ...]:
    """The vertices as the Engine reads them back from ``decimals`` fixed decimals."""
    return tuple((float(_fixed(x, decimals)), float(_fixed(y, decimals)), float(_fixed(z, decimals)))
                 for x, y, z in mesh.vertices)


def quantize(mesh: Mesh, decimals: int = DECIMALS) -> tuple[Mesh, list[str]]:
    """The mesh with its vertices rounded to ``decimals`` (as ``facet_solid_model`` writes them), re-welded, without the
    triangles that collapsed and the degenerate ones (``drop_degenerate``), and notes on what changed, including a problem
    (``problems``) the rounding introduced."""
    before = problems(mesh, closed=True)
    welded = weld(mesh.vertices, mesh.triangles, decimals)
    cleaned, removed = drop_degenerate(welded)
    notes: list[str] = []
    merged = len(mesh.vertices) - len(welded.vertices)
    dropped = len(mesh.triangles) - len(welded.triangles)
    if merged or dropped:
        notes.append(f"vertices rounded to {decimals} decimals: {merged} vertices merged, {dropped} triangles collapsed and "
                     "dropped")
    if removed:
        notes.append(f"{removed} degenerate triangles removed (split into their neighbours)")
    after = problems(cleaned, closed=True)
    if after is not None and before is None:
        notes.append(f"rounding to {decimals} decimals left the facets invalid: {after}")
    return cleaned, notes


# ------------------------------------------------------------------------------------------------ Engine checks


def _facet_api() -> tuple[Callable[..., Any], Callable[..., Any]] | None:
    try:
        from os_optics.optics.surfaces.facet_topology import solid_problem as engine_solid_problem
        from os_optics.optics.surfaces.facets import planar_patches
    except ImportError:
        return None
    return planar_patches, engine_solid_problem


@lru_cache(maxsize=2)
def _patches(vertices: tuple[Vec3, ...], triangles: tuple[Triangle, ...],
             groups: tuple[int, ...] | None) -> tuple[tuple[int, ...], ...] | None:
    api = _facet_api()
    if api is None:
        return None
    return tuple(tuple(p.triangles) for p in api[0](vertices, triangles, groups))


def patch_count(mesh: Mesh, groups: Sequence[int] | None = None, *, decimals: int = DECIMALS) -> int | None:
    """How many planar patches (traced faces) the Engine makes of the mesh written with ``decimals`` decimals; ``groups``:
    each triangle's facet group (``0``: none, ``g + 1``: ``facet_groups[g]``). ``None`` without the Engine."""
    patches = _patches(_written(mesh, decimals), mesh.triangles, None if groups is None else tuple(groups))
    return None if patches is None else len(patches)


def solid_problem(mesh: Mesh, groups: Sequence[int] | None = None, *, decimals: int = DECIMALS) -> str | None:
    """Why the closed mesh (``problems`` holds for it), written with ``decimals`` decimals, does not bound solids the trace can
    follow (the Engine's run-time ``solid_problem``: crossing facets, a corner passed twice, a shell facing the wrong way),
    or ``None``. Needs the Engine."""
    patches = _patches(_written(mesh, decimals), mesh.triangles, None if groups is None else tuple(groups))
    api = _facet_api()
    if patches is None or api is None:
        from .._engine import require_engine

        installed = require_engine()
        raise wc.WorkflowError("ENGINE_FEATURE_UNAVAILABLE", "the installed Engine has no facet solid checks",
                               installed=installed)
    return api[1](_written(mesh, decimals), mesh.triangles, list(patches))


def traceable(mesh: Mesh, repairs: int = MAX_REPAIRS) -> tuple[Mesh, float, str | None]:
    """``(mesh, moved_mm, problem)``: the closed mesh with the facets the Engine cannot outline as faces removed, and its
    ``solid_problem``. Fitting faces to the rounded vertices moves the corners of a thin facet between nearly parallel
    faces, which may turn it over (``planar_patches``: "facet k has no simple outline"); such a facet is collapsed
    (``collapse``), one at a time, at most ``repairs`` of them. ``moved_mm``: the farthest a point of the surface moved
    (a collapse moves the facets around the collapsed corner by at most the edge's length, added to what they had moved
    before). ``ValueError`` (the Engine's) when a facet cannot be collapsed or more remain."""
    moved: dict[Vec3, float] = {}
    for _ in range(repairs):
        try:
            return mesh, max(moved.values(), default=0.0), solid_problem(mesh)
        except ValueError as exc:
            found = re.fullmatch(r"facet (\d+) has no simple outline", str(exc))
            collapsed = None if found is None else collapse(mesh, int(found.group(1)))
            if collapsed is None:
                raise
            gone, kept = (mesh.vertices[i] for i in collapsed[1])
            far = moved.get(gone, 0.0) + math.dist(gone, kept)
            ring = {mesh.vertices[i] for t in mesh.triangles if collapsed[1][0] in t for i in t}
            for p in ring:
                moved[p] = max(moved.get(p, 0.0), far)
            mesh = collapsed[0]
    return mesh, max(moved.values(), default=0.0), solid_problem(mesh)


def collapse(mesh: Mesh, k: int) -> tuple[Mesh, tuple[int, int]] | None:
    """The closed, manifold mesh without triangle ``k`` and its neighbour across one of its edges, the edge collapsed into
    one of its ends (the shortest edge first), and the edge's ends ``(gone, kept)``: no point of the surface moves farther
    than the edge's length. ``None`` when no edge of ``k`` collapses with the surface still closed and manifold (the two
    ends share no neighbour but the two triangles' third corners) and no remaining triangle turned over or degenerate."""
    vertices, triangles = mesh.vertices, mesh.triangles
    t = triangles[k]
    edges = sorted(((t[i], t[(i + 1) % 3]) for i in range(3)), key=lambda e: math.dist(vertices[e[0]], vertices[e[1]]))
    around: dict[int, list[int]] = {}
    for j, tri in enumerate(triangles):
        for i in tri:
            around.setdefault(i, []).append(j)
    for u, v in edges:
        on = [j for j in around[u] if v in triangles[j]]
        if len(on) != 2:
            continue
        thirds = {next(i for i in triangles[j] if i != u and i != v) for j in on}
        ring_u = {i for j in around[u] for i in triangles[j]} - {u}
        ring_v = {i for j in around[v] for i in triangles[j]} - {v}
        if ring_u & ring_v != thirds:
            continue
        for gone, kept in ((u, v), (v, u)):
            moved = {j: tuple(kept if i == gone else i for i in triangles[j]) for j in around[gone] if j not in on}
            if all(not degenerate(vertices, new) and _dot(_area_vector(vertices, new), _area_vector(vertices, triangles[j])) > 0.0
                   for j, new in moved.items()):
                rest = [moved.get(j, tri) for j, tri in enumerate(triangles) if j not in on]
                return subset(Mesh(vertices=vertices, triangles=tuple(rest)), range(len(rest))), (gone, kept)  # type: ignore[arg-type]
    return None


def contact(a: Mesh, b: Mesh) -> tuple[set[int], set[int]]:
    """The triangles of ``a`` and of ``b`` that cross or overlap a triangle of the other (the Engine's ``facets_cross`` at
    its contact distance for the extent of both meshes): two separate solids that touch along a line or a face, or overlap.
    Only triangles whose boxes meet are compared (on a grid over the boxes' common part). Needs the Engine."""
    try:
        from os_optics.optics.surfaces.facet_topology import CONTACT_FRACTION, facets_cross
    except ImportError:
        from .._engine import require_engine

        raise wc.WorkflowError("ENGINE_FEATURE_UNAVAILABLE", "the installed Engine has no facet solid checks",
                               installed=require_engine()) from None
    (alow, ahigh), (blow, bhigh) = box(a), box(b)
    low = tuple(min(alow[i], blow[i]) for i in range(3))
    high = tuple(max(ahigh[i], bhigh[i]) for i in range(3))
    reach = CONTACT_FRACTION * math.dist(low, high)
    common = (tuple(max(alow[i], blow[i]) - reach for i in range(3)), tuple(min(ahigh[i], bhigh[i]) + reach for i in range(3)))
    if any(common[0][i] > common[1][i] for i in range(3)):
        return set(), set()
    near_a, near_b = _near(a, common, reach), _near(b, common, reach)
    if not near_a or not near_b:
        return set(), set()
    sizes = sorted(max(hi[i] - lo[i] for i in range(3)) for lo, hi in near_b.values())
    cell = max(sizes[len(sizes) // 2], max(common[1][i] - common[0][i] for i in range(3)) / _GRID_CELLS, 1e-9)
    grid: dict[tuple[int, int, int], list[int]] = {}
    for j, (lo, hi) in near_b.items():
        for key in _cells(lo, hi, cell):
            grid.setdefault(key, []).append(j)
    found_a: set[int] = set()
    found_b: set[int] = set()
    for i, (lo, hi) in near_a.items():
        p = [a.vertices[v] for v in a.triangles[i]]
        tested: set[int] = set()
        for key in _cells(lo, hi, cell):
            for j in grid.get(key, ()):
                if j in tested:
                    continue
                tested.add(j)
                blo, bhi = near_b[j]
                if all(lo[r] <= bhi[r] and blo[r] <= hi[r] for r in range(3)) and \
                        facets_cross(p, [b.vertices[v] for v in b.triangles[j]], reach):
                    found_a.add(i)
                    found_b.add(j)
    return found_a, found_b


def _near(mesh: Mesh, region: tuple[Sequence[float], Sequence[float]], reach: float) -> dict[int, tuple[Vec3, Vec3]]:
    """The boxes (grown by ``reach``) of the triangles whose boxes meet ``region``, by triangle."""
    out = {}
    for k, t in enumerate(mesh.triangles):
        xs, ys, zs = zip(*(mesh.vertices[i] for i in t))
        lo = (min(xs) - reach, min(ys) - reach, min(zs) - reach)
        hi = (max(xs) + reach, max(ys) + reach, max(zs) + reach)
        if all(lo[r] <= region[1][r] and region[0][r] <= hi[r] for r in range(3)):
            out[k] = (lo, hi)
    return out


def _cells(low: Sequence[float], high: Sequence[float], cell: float):
    """The grid cells a box meets."""
    span = [range(math.floor(low[r] / cell), math.floor(high[r] / cell) + 1) for r in range(3)]
    return ((i, j, k) for i in span[0] for j in span[1] for k in span[2])


def shared_depth(a: Mesh, b: Mesh, crossing: tuple[set[int], set[int]], beyond: float = math.inf) -> float:
    """How deep two closed meshes reach into each other (mm): the deepest point of either surface inside the other (its
    distance from the other's surface), sampled at the corners, edge midpoints and centroids of its triangles (the samples
    of the Engine's check of overlapping bodies), searched from the ``crossing`` triangles (``contact``) through
    neighbours with a sample deeper than ``TOUCH_MM`` inside; ``inf`` when one lies wholly inside the other. The search
    stops once deeper than ``beyond`` (the depth then is a depth found beyond it, not the deepest). At most ``TOUCH_MM``:
    they touch only."""
    deepest = 0.0
    for inner, outer, seeds in ((a, b, crossing[0]), (b, a, crossing[1])):
        if not seeds:
            continue
        signed = _SignedDistance(outer)
        uses = _edge_uses(inner.triangles)
        # (deepest first: the search reaches the deepest region before the shallow ones)
        queue, seen = [(-math.inf, k) for k in seeds], set(seeds)
        while queue and deepest <= beyond:
            _, k = heapq.heappop(queue)
            corners = [inner.vertices[i] for i in inner.triangles[k]]
            samples = corners + [_mid(corners[i], corners[(i + 1) % 3]) for i in range(3)] + [_mid(*corners)]
            depth = max(signed(p, beyond) for p in samples)
            deepest = max(deepest, depth)
            if depth <= TOUCH_MM and k not in seeds:
                continue
            t = inner.triangles[k]
            for i in range(3):
                for j, _run in uses[_edge(t[i], t[(i + 1) % 3])]:
                    if j not in seen:
                        seen.add(j)
                        heapq.heappush(queue, (-depth, j))
    if not crossing[0] and not crossing[1]:
        for inner, outer in ((a, b), (b, a)):
            if _inside(inner.vertices[0], outer.vertices, outer.triangles, range(len(outer.triangles))) is True:
                return math.inf
    return deepest


def _mid(*points: Vec3) -> Vec3:
    n = len(points)
    return (sum(p[0] for p in points) / n, sum(p[1] for p in points) / n, sum(p[2] for p in points) / n)


class _SignedDistance:
    """The signed distance from a closed, oriented mesh's surface (positive inside): the distance to the nearest
    triangle, its sign from the pseudonormal of the nearest point's feature (the triangle's normal inside it, the sum of
    the two triangles' normals on an edge, the angle-weighted sum at a corner: exact for a closed surface). The nearest
    triangle is searched on a grid, in rings of cells around the point."""

    def __init__(self, mesh: Mesh) -> None:
        self.mesh = mesh
        vertices, triangles = mesh.vertices, mesh.triangles
        self.normals = [_unit(_area_vector(vertices, t)) for t in triangles]
        self.edge_normals: dict[tuple[int, int], Vec3] = {}
        self.corner_normals: dict[int, Vec3] = {}
        for t, n in zip(triangles, self.normals):
            for i in range(3):
                a, b, c = t[i], t[(i + 1) % 3], t[(i + 2) % 3]
                self.edge_normals[_edge(a, b)] = _add(self.edge_normals.get(_edge(a, b), (0.0, 0.0, 0.0)), n)
                u, v = _unit(_sub(vertices[b], vertices[a])), _unit(_sub(vertices[c], vertices[a]))
                angle = math.acos(max(-1.0, min(1.0, _dot(u, v))))
                self.corner_normals[a] = _add(self.corner_normals.get(a, (0.0, 0.0, 0.0)), tuple(angle * x for x in n))
        self.low, high = box(mesh)
        lengths = [math.dist(vertices[t[0]], vertices[t[1]]) for t in triangles]
        self.cell = max(sum(lengths) / len(lengths), max(high[i] - self.low[i] for i in range(3)) / _GRID_CELLS, 1e-9)
        self.grid: dict[tuple[int, int, int], list[int]] = {}
        self.boxes: list[tuple[Vec3, Vec3]] = []
        for k, t in enumerate(triangles):
            xs, ys, zs = zip(*(vertices[i] for i in t))
            self.boxes.append(((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))))
            for key in _cells(*self.boxes[-1], self.cell):
                self.grid.setdefault(key, []).append(k)
        self.span = (tuple(min(key[r] for key in self.grid) for r in range(3)),
                     tuple(max(key[r] for key in self.grid) for r in range(3)))

    def __call__(self, p: Vec3, cap: float = math.inf) -> float:
        """The signed distance of ``p``; when no triangle lies within ``cap`` (nor within a cell), a bound: as far as
        searched, signed by a ray test (``_inside``)."""
        vertices, triangles = self.mesh.vertices, self.mesh.triangles
        home = tuple(math.floor(p[r] / self.cell) for r in range(3))
        best, sign = math.inf, 0.0
        tested: set[int] = set()
        reach = max(max(home[r] - self.span[0][r], self.span[1][r] - home[r]) for r in range(3))
        for ring in range(reach + 1):
            if best <= (ring - 1) * self.cell:
                break
            if (ring - 1) * self.cell > cap:
                inside = _inside(p, vertices, triangles, range(len(triangles)))
                if inside is not None:
                    return (ring - 1) * self.cell * (1.0 if inside else -1.0)
                cap = math.inf
            for key in _ring(home, ring, self.span):
                for k in self.grid.get(key, ()):
                    if k in tested:
                        continue
                    tested.add(k)
                    low, high = self.boxes[k]
                    gap = [max(low[r] - p[r], 0.0, p[r] - high[r]) for r in range(3)]
                    if gap[0] * gap[0] + gap[1] * gap[1] + gap[2] * gap[2] >= best * best:
                        continue
                    t = triangles[k]
                    q, feature = _closest(p, *(vertices[i] for i in t))
                    d = math.dist(p, q)
                    if d < best:
                        corners = [t[i] for i in feature]
                        normal = (self.normals[k] if len(corners) == 3 else self.edge_normals[_edge(*corners)]
                                  if len(corners) == 2 else self.corner_normals[corners[0]])
                        best, sign = d, -1.0 if _dot(_sub(p, q), normal) > 0.0 else 1.0
        return sign * best


def _ring(home: tuple[int, ...], ring: int, span: tuple[tuple[int, ...], tuple[int, ...]]):
    """The grid cells at Chebyshev distance ``ring`` from ``home`` within the cells ``span`` (lowest, highest)."""
    low = [max(home[r] - ring, span[0][r]) for r in range(3)]
    high = [min(home[r] + ring, span[1][r]) for r in range(3)]
    for i in range(low[0], high[0] + 1):
        for j in range(low[1], high[1] + 1):
            if max(abs(i - home[0]), abs(j - home[1])) == ring:
                ks: Iterable[int] = range(low[2], high[2] + 1)
            else:
                ks = [k for k in (home[2] - ring, home[2] + ring) if low[2] <= k <= high[2]]
            for k in ks:
                yield (i, j, k)


def _closest(p: Vec3, a: Vec3, b: Vec3, c: Vec3) -> tuple[Vec3, tuple[int, ...]]:
    """The point of triangle ``a b c`` nearest ``p`` and the corners (0, 1, 2) of the feature it lies on: one corner, the
    two of an edge, or all three (inside) (Ericson, Real-Time Collision Detection, 5.1.5)."""
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a)
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return a, (0,)
    bp = _sub(p, b)
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0.0 and d4 <= d3:
        return b, (1,)
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        return _add(a, tuple(d1 / (d1 - d3) * x for x in ab)), (0, 1)
    cp = _sub(p, c)
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0.0 and d5 <= d6:
        return c, (2,)
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        return _add(a, tuple(d2 / (d2 - d6) * x for x in ac)), (0, 2)
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and d4 - d3 >= 0.0 and d5 - d6 >= 0.0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return _add(b, tuple(w * x for x in _sub(c, b))), (1, 2)
    v, w = vb / (va + vb + vc), vc / (va + vb + vc)
    return _add(a, _add(tuple(v * x for x in ab), tuple(w * x for x in ac))), (0, 1, 2)


# ------------------------------------------------------------------------------------------------ Project models


def _decimal(value: float) -> str:
    """A number as a plain decimal string (no exponent)."""
    text = format(Decimal(repr(float(value))), "f")
    return text[:-2] if text.endswith(".0") else text


def _band(band_nm: Sequence[float]) -> dict[str, str]:
    low, high = band_nm
    return {"min_nm": _decimal(low), "max_nm": _decimal(high), "status": "DECLARED"}


def facet_solid_model(model_id: str, mesh: Mesh, *, approximation: str, max_chord_deviation_mm: float | None = None,
                      source: str, medium: str, traced: str = "ABSORBED", reflected: Sequence[int] | None = None,
                      band_nm: Sequence[float], display_name: str | None = None, decimals: int = DECIMALS) -> dict[str, Any]:
    """The Project optical model (``ProjectOpticalModelV1``) of a ``FACET_SOLID`` of ``medium`` bounded by the mesh.

    ``approximation``: ``FACETED_EXACT`` or ``TESSELLATED_FROM_CAD`` (with ``max_chord_deviation_mm``). ``traced``:
    ``ABSORBED`` (an opaque part: every facet absorbs) or ``TRANSMITTED`` (a solid of glass: every facet refracts, except the
    ``reflected`` triangle indices, a mirrored face). The vertices are written with ``decimals`` fixed decimals and must
    already be rounded to them (``quantize``); the valid band and status are declared by the importer."""
    if traced not in ("ABSORBED", "TRANSMITTED"):
        raise ValueError(f"traced is ABSORBED or TRANSMITTED, not {traced!r}")
    if reflected and traced != "TRANSMITTED":
        raise ValueError("reflected facets belong to a transmitting solid")
    if _written(mesh, decimals) != tuple(tuple(map(float, v)) for v in mesh.vertices):
        raise ValueError(f"the mesh is not rounded to {decimals} decimals: quantize it first")
    model: dict[str, Any] = {
        "model_kind": "FACET_SOLID", "model_version": "1",
        "vertices_mm": [[_fixed(x, decimals) for x in v] for v in mesh.vertices],
        "triangles": [list(t) for t in mesh.triangles],
        "approximation": approximation,
    }
    if max_chord_deviation_mm is not None:
        model["max_chord_deviation_mm"] = _decimal(max_chord_deviation_mm)
    model.update({"source": source, "medium": medium})
    if traced == "ABSORBED":
        model["facet_groups"] = [{"triangles": list(range(len(mesh.triangles))), "traced": "ABSORBED"}]
    elif reflected:
        model["facet_groups"] = [{"triangles": sorted(set(reflected)), "traced": "REFLECTED"}]
    model.update({"valid_band_nm": _band(band_nm), "status": "DECLARED"})
    document: dict[str, Any] = {"model_id": model_id}
    if display_name is not None:
        document["display_name"] = display_name
    document["model"] = model
    return document


def opaque_material(material_id: str = "CAD_OPAQUE", band_nm: Sequence[float] = (100, 100000)) -> dict[str, Any]:
    """The Project model material (``ProjectModelMaterialV1``) of an opaque part: every facet of a solid of it absorbs, so
    light never enters it and its constant index (1.5) is never used."""
    return {"material_id": material_id,
            "display_name": "Opaque CAD part: every face absorbs, so this placeholder index is never used",
            "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": "1.5"},
            "valid_band_nm": _band(band_nm)}
