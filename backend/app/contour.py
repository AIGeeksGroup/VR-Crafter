"""Rasterize a closed freehand path, following the visible depth in each column."""

from .generators import GenerationError


def axes(direction):
    if abs(direction) not in (1, 2, 3):
        raise GenerationError("Invalid view direction.")
    a = abs(direction) - 1
    return (2 if a == 0 else 0), (2 if a == 1 else 1), a


def contains(points, x, y):
    inside = False
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        cross = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
        if cross == 0 and min(ax, bx) <= x <= max(ax, bx) and min(ay, by) <= y <= max(ay, by):
            return True
        if (ay > y) != (by > y) and (cross > 0) == (by > ay):
            inside = not inside
    return inside


def selection(voxels, raw_path, direction, depth, offset):
    if (
        not 6 <= len(raw_path) <= 2048
        or len(raw_path) % 2
        or not all(0 <= p < 64 for p in raw_path)
        or not 1 <= depth <= 64
        or abs(offset) > 63
    ):
        raise GenerationError("Invalid contour or depth.")
    polygon = list(zip(raw_path[::2], raw_path[1::2]))
    if len(set(polygon)) < 3 or not any(
        (b[0] - polygon[0][0]) * (c[1] - polygon[0][1])
        != (c[0] - polygon[0][0]) * (b[1] - polygon[0][1])
        for b, c in zip(polygon[1:], polygon[2:])
    ):
        raise GenerationError("Draw a closed outline enclosing an area.")
    u, v, a = axes(direction)
    sign = 1 if direction > 0 else -1
    groups = {}
    for voxel in voxels:
        cell = (voxel["x"], voxel["y"], voxel["z"])
        groups.setdefault((cell[u], cell[v]), []).append((cell[a], voxel))
    removed, columns = [], []
    for (x, y), entries in groups.items():
        if not contains(polygon, x, y):
            continue
        front = max(d * sign for d, _ in entries) * sign + offset
        lo, hi = sorted((front, front - sign * (depth - 1)))
        lo, hi = max(0, lo), min(63, hi)
        if lo > hi:
            continue
        columns.append([x, y, lo, hi])
        removed.extend(o for d, o in entries if lo <= d <= hi)
    if not removed:
        raise GenerationError("The contour has no voxels at this depth.")
    low, high = [0] * 3, [0] * 3
    for axis, slot in ((u, 0), (v, 1)):
        low[axis] = min(c[slot] for c in columns)
        high[axis] = max(c[slot] for c in columns)
    low[a] = min(c[2] for c in columns)
    high[a] = max(c[3] for c in columns)
    return removed, columns, low + high
