"""Orthographic depth, triangle IDs and base color in the Unity voxel grid."""

import io
import numpy as np
from PIL import Image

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
