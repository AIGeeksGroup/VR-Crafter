"""Compare actual GLBs at matching orthographic rays and verify exterior attributes."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.roof_patch import RoofMesh

from app.orthographic import EDGE, SCALE, N, image_bytes, projection

def box_at(mesh, direction, uv, width, height, thickness):
    depth, _, _ = projection(mesh, direction)
    x, y = uv
    values = depth[y * SCALE : (y + 1) * SCALE, x * SCALE : (x + 1) * SCALE]
    if not np.isfinite(values).any():
        raise ValueError(f"Empty anchor {uv}")
    surface = int(np.rint(np.nanmedian(values) * np.sign(direction)))
    axis = abs(direction) - 1
    u = 2 if axis == 0 else 0
    v = 2 if axis == 1 else 1
    lo, hi = [0] * 3, [0] * 3
    lo[u] = x - width // 2
    hi[u] = lo[u] + width - 1
    lo[v] = y - height // 2
    hi[v] = lo[v] + height - 1
    lo[axis], hi[axis] = sorted(
        (surface + 2 * int(np.sign(direction)), surface - (thickness - 3) * int(np.sign(direction)))
    )
    return [max(0, k) for k in lo] + [min(63, k) for k in hi]


def compare(base, new, bounds, direction, face_mask=None):
    hidden = base.box_faces(bounds) if face_mask is None else face_mask
    outer = base.indices[~hidden]
    mat = base.material_ids[~hidden]
    # Compare each pre-existing primitive's unedited triangles in index order.
    # Generated interior faces use fresh vertex records even in the AI collar.
    old_face = (new.indices < len(base.position)).all(1)
    for m in np.unique(np.r_[mat, new.material_ids[old_face]]):
        np.testing.assert_array_equal(
            outer[mat == m], new.indices[old_face & (new.material_ids == m)]
        )
    outer_ids = np.unique(outer)
    for key, shape, width in [
        ("POSITION", "VEC3", 3),
        ("NORMAL", "VEC3", 3),
        ("TEXCOORD_0", "VEC2", 2),
    ]:

        def get(mesh):
            return mesh.array(mesh.primitive["attributes"][key], shape, {5126: "<f4"}, width)[
                outer_ids
            ]

        np.testing.assert_array_equal(get(base), get(new))
    for key in ("materials", "textures", "samplers", "images"):
        items = base.doc.get(key, [])
        assert new.doc.get(key, [])[: len(items)] == items
    for image in base.doc["images"]:
        assert image_bytes(base, image) == image_bytes(new, image)

    # Geometric seam edges in both regions must still have an interior incident
    # face with the same endpoints after changing topology and materials.
    def edge_set(points):
        points = points.astype("<f4")
        e = np.stack((points, np.roll(points, -1, axis=1)), axis=2).reshape(-1, 2, 3)
        return {tuple(sorted((tuple(a), tuple(b)))) for a, b in e}

    inner_edges = edge_set(base.position[base.indices[hidden]])
    inner_positions = np.unique(base.position[base.indices[hidden]].reshape(-1, 3), axis=0)
    common = np.isin(
        base.position[outer_ids].copy().view("V12").ravel(),
        inner_positions.copy().view("V12").ravel(),
    )
    near = outer[np.isin(outer, outer_ids[common]).sum(1) >= 2]
    seam = inner_edges & edge_set(base.position[near])
    missing = seam - edge_set(new.position[new.indices[~old_face]])
    z0, f0, c0 = projection(base, direction)
    z1, f1, c1 = projection(new, direction)
    region = (f0 >= 0) & hidden[f0]
    paired = region & (f1 >= 0)
    delta = z1[paired] - z0[paired]
    err = np.abs(c1[paired].astype(float) - c0[paired]).mean(1)
    axis = abs(direction) - 1
    u = 2 if axis == 0 else 0
    v = 2 if axis == 1 else 1
    samples = EDGE + (np.arange(N) + 0.5) / SCALE
    outside = ~(
        ((samples >= bounds[u] - 0.5) & (samples <= bounds[u + 3] + 0.5))[None, :]
        & ((samples >= bounds[v] - 0.5) & (samples <= bounds[v + 3] + 0.5))[:, None]
    )
    np.testing.assert_array_equal(np.isfinite(z0[outside]), np.isfinite(z1[outside]))
    np.testing.assert_allclose(z0[outside], z1[outside], equal_nan=True, atol=1e-6)
    np.testing.assert_array_equal(c0[outside], c1[outside])
    generated = new.grid[new.indices[~old_face]]
    assert (generated >= np.array(bounds[:3]) - 0.50001).all() and (
        generated <= np.array(bounds[3:]) + 0.50001
    ).all()
    assert not missing, f"{len(missing)} missing seam edges"
    if not len(delta):
        raise ValueError("No paired visible interior samples")
    return (
        dict(
            outer_faces_exact=len(outer),
            seam_edges=len(seam),
            missing_seam_edges=len(missing),
            original_faces=int(hidden.sum()),
            new_faces=int((~old_face).sum()),
            extra_materials=len(new.doc["materials"]) - len(base.doc["materials"]),
            outside_pixels_exact=int(outside.sum()),
            eligible_pixels=int(region.sum()),
            paired_pixels=len(delta),
            lost_pixels=int((region & (f1 < 0)).sum()),
            median_shift=float(np.median(delta)),
            shift_p10=float(np.percentile(delta, 10)),
            shift_p90=float(np.percentile(delta, 90)),
            mean_rgb_diff=float(err.mean()),
            within_outset_pct=float(100 * np.mean(abs(delta - 1) <= 0.25)),
            within_inset_pct=float(100 * np.mean(abs(delta + 1) <= 0.25)),
        ),
        c0,
        c1,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("result")
    parser.add_argument("--bounds", type=int, nargs=6, required=True)
    parser.add_argument("--direction", type=int, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            compare(RoofMesh(args.base), RoofMesh(args.result), args.bounds, args.direction)[0],
            indent=2,
        )
    )
