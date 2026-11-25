"""Compare actual GLBs at matching orthographic rays and verify exterior attributes."""

import argparse
import io
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.roof_patch import RoofMesh

EDGE = -0.5
SCALE = 8
N = 64 * SCALE


def rasterize(tri, axes):
    # For each projected triangle, test pixel centers in its integer bounding box.
    # Use a z-buffer in each direction and retain barycentric UV lookup information.
    depth = np.full((2, N * N), -np.inf)
    face = np.full((2, N * N), -1, np.int32)
    bary = np.zeros((2, N * N, 2), np.float32)
    for start in range(0, len(tri), 4096):
        batch = tri[start : start + 4096]
        px = (batch[:, :, axes[0]] - EDGE) * SCALE - 0.5
        py = (batch[:, :, axes[1]] - EDGE) * SCALE - 0.5
        lo = np.maximum(0, np.ceil(np.column_stack((px.min(1), py.min(1)))).astype(int))
        hi = np.minimum(N - 1, np.floor(np.column_stack((px.max(1), py.max(1)))).astype(int))
        span = (hi - lo + 1).clip(min=0)
        counts = span.prod(1)
        f = np.repeat(np.arange(len(batch)), counts)
        local = np.arange(len(f)) - np.repeat(counts.cumsum() - counts, counts)
        ix = lo[f, 0] + local % span[f, 0]
        iy = lo[f, 1] + local // span[f, 0]
        ax, bx, cx = px.T
        ay, by, cy = py.T
        den = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
        den[np.abs(den) < 1e-11] = np.nan
        dx, dy = ix - ax[f], iy - ay[f]
        u = (dx * (cy - ay)[f] - dy * (cx - ax)[f]) / den[f]
        v = ((bx - ax)[f] * dy - (by - ay)[f] * dx) / den[f]
        inside = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
        indices = (iy * N + ix)[inside]
        f, u, v = f[inside], u[inside], v[inside]
        a, b, c = batch[:, :, axes[2]].T
        h = a[f] + u * (b - a)[f] + v * (c - a)[f]
        for side, sign in enumerate([1, -1]):
            z = sign * h
            np.maximum.at(depth[side], indices, z)
            win = z == depth[side, indices]
            where = indices[win]
            face[side, where] = start + f[win]
            bary[side, where, 0] = u[win]
            bary[side, where, 1] = v[win]
    return depth, face, bary


def base_color(texture, points):
    h, w = texture.shape[:2]
    p = points * [w, h] - 0.5
    i = np.floor(p).astype(int)
    fx, fy = (p - i).T
    out = np.zeros((len(p), 3))
    for y in (0, 1):
        for x in (0, 1):
            weight = (fx if x else 1 - fx) * (fy if y else 1 - fy)
            out += weight[:, None] * texture[(i[:, 1] + y) % h, (i[:, 0] + x) % w]
    return np.rint(out).astype(np.uint8)


def image_bytes(mesh, image):
    view = mesh.doc["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    return bytes(mesh.binary[start : start + view["byteLength"]])


def projection(mesh, direction):
    axis = abs(direction) - 1
    u = 2 if axis == 0 else 0
    v = 2 if axis == 1 else 1
    d, f, b = rasterize(mesh.grid[mesh.indices], (u, v, axis))
    side = int(direction < 0)
    depth, face, bary = d[side], f[side], b[side]
    hit = face >= 0
    depth[~hit] = np.nan
    rgb = np.full((N * N, 3), 235, np.uint8)
    uv = mesh.array(mesh.primitive["attributes"]["TEXCOORD_0"], "VEC2", {5126: "<f4"}, 2)
    for material in np.unique(mesh.material_ids):
        pixels = hit & (mesh.material_ids[face] == material)
        if not pixels.any():
            continue
        pbr = mesh.doc["materials"][material]["pbrMetallicRoughness"]
        factor = np.array(pbr.get("baseColorFactor", [1, 1, 1, 1])[:3])
        if "baseColorTexture" in pbr:
            a, b, c = uv[mesh.indices[face[pixels]]].transpose(1, 0, 2)
            s, t = bary[pixels].T
            tex = mesh.doc["textures"][pbr["baseColorTexture"]["index"]]
            raw = image_bytes(mesh, mesh.doc["images"][tex["source"]])
            texture = np.asarray(Image.open(io.BytesIO(raw)).convert("RGB"))
            rgb[pixels] = (
                base_color(texture, a + (b - a) * s[:, None] + (c - a) * t[:, None]) * factor
            ).round()
        else:
            srgb = np.where(
                factor <= 0.0031308, 12.92 * factor, 1.055 * factor ** (1 / 2.4) - 0.055
            )
            rgb[pixels] = np.rint(255 * srgb)
    return depth.reshape(N, N), face.reshape(N, N), rgb.reshape(N, N, 3)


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


def compare(base, new, bounds, direction):
    hidden = base.box_faces(bounds)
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
