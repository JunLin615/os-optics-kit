"""Cutaway of a mesh: the half kept, its cut face, and an open sheet, which has none."""
from __future__ import annotations

import pytest

np = pytest.importorskip("numpy")  # installed with os-optics; the no-engine unit job has none

from os_optics_kit.mesh_cut import cut_mesh  # noqa: E402


def volume(points, faces):
    """Volume inside an outward-facing closed mesh."""
    a, b, c = np.moveaxis(points[faces], 1, 0)
    return float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6)


def area(points, faces):
    a, b, c = np.moveaxis(points[faces], 1, 0)
    return np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2


def tube(inner=6.0, outer=8.0, length=30.0, count=48):
    """A barrel along Z, closed at its ends by rings."""
    angle = 2 * np.pi * np.arange(count) / count
    ring = np.stack([np.cos(angle), np.sin(angle), 0 * angle], 1)
    up = np.array([0, 0, length])
    points = np.concatenate([outer * ring, outer * ring + up, inner * ring, inner * ring + up])
    faces = []
    for i in range(count):
        j = (i + 1) % count
        o0, o1, O0, O1, i0, i1, I0, I1 = (k + m * count for m in range(4) for k in (i, j))
        for a, b, c, d in ((o0, o1, O1, O0), (i1, i0, I0, I1), (O0, O1, I1, I0), (o1, o0, i0, i1)):
            faces += [(a, b, c), (a, c, d)]
    return points, np.array(faces)


@pytest.mark.parametrize("normal", [(1, 0, 0), (-1, 0, 0), (.3, 1, 0), (0, 0, 2), (.2, -.5, 1)])
def test_a_closed_part_is_halved_and_stays_closed(normal):
    points, faces = tube()
    centre = [0, 0, 15]
    cut, kept, normals = cut_mesh(points, faces, None, centre, normal)
    assert normals is None
    assert np.min((cut[kept.ravel()] - centre) @ np.array(normal)) >= -1e-9
    assert volume(cut, kept) == pytest.approx(volume(points, faces) / 2, rel=1e-6)


def test_the_cut_face_leaves_the_bore_open_and_faces_the_viewer():
    points, faces = tube()
    smooth = points * [1, 1, 0] / np.linalg.norm(points[:, :2], axis=1)[:, None]
    cut, kept, normals = cut_mesh(points, faces, smooth, [0, 0, 15], [1, 0, 0])
    face = np.all(np.abs(cut[kept][:, :, 0]) < 1e-9, axis=1) & (area(cut, kept) > 1e-9)
    assert area(cut, kept[face]).sum() == pytest.approx(2 * (8 - 6) * 30, rel=1e-6)
    assert np.allclose(normals[kept[face]], [-1, 0, 0])
    assert len(normals) == len(cut)


def test_an_open_sheet_is_trimmed_and_nothing_is_filled_in():
    grid = [(x, y, .01 * x * x) for y in (-1, 1) for x in range(-3, 4)]
    faces = [f for i in range(6) for f in ((i, i + 1, i + 8), (i, i + 8, i + 7))]
    cut, kept, _ = cut_mesh(np.array(grid, float), np.array(faces), None, [.5, 0, 0], [1, 0, 0])
    whole = area(np.array(grid, float), np.array(faces)).sum()
    assert cut[kept.ravel()][:, 0].min() == pytest.approx(.5)
    assert 0 < area(cut, kept).sum() < whole / 2


def test_a_part_on_one_side_is_kept_or_removed_whole():
    points, faces = tube()
    assert len(cut_mesh(points, faces, None, [-20, 0, 0], [1, 0, 0])[1]) == len(faces)
    assert len(cut_mesh(points, faces, None, [20, 0, 0], [1, 0, 0])[1]) == 0
