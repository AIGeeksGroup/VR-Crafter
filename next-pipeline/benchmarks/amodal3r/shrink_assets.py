"""Build compact, embedded-texture GLBs for the two local benchmark assets."""

import argparse
from functools import partial
from io import BytesIO
from pathlib import Path

import numpy as np
import trimesh
from fast_simplification import replay_simplification, simplify
from PIL import Image
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from trimesh.exchange.gltf import export_glb


TARGET_FACES = (45_000, 35_000, 28_000, 22_000, 18_000, 14_000)
TARGET_BYTES = 2_500_000
MAX_BYTES = 3_000_000
BOUNDS_ATOL = 1e-5
MAX_OPEN_EDGE_RATIO = 1.25
TRIANGLE_EDGES = (0, 1, 1, 2, 2, 0)
TEXTURE_SLOTS = (
    "baseColorTexture", "metallicRoughnessTexture", "normalTexture",
    "occlusionTexture", "emissiveTexture",
)


def resize_material(material):
    material = material.copy()
    for slot in TEXTURE_SLOTS:
        source = getattr(material, slot, None)
        if source is None:
            continue
        alpha = "A" in source.getbands() or "transparency" in source.info
        keep_alpha = slot == "baseColorTexture" and alpha and material.alphaMode != "OPAQUE"
        texture = source.convert("RGBA" if keep_alpha else "RGB")
        # Keep the color atlas at full budget and allow more room for geometry
        # by reducing the lower-frequency material response map.
        limit = 768 if slot == "metallicRoughnessTexture" else 1024
        texture.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        # Full chroma sampling preserves the packed G/B material channels.
        # Keep normals, opacity and occlusion lossless.
        texture.format = "JPEG" if not keep_alpha and slot in (
            "baseColorTexture", "emissiveTexture", "metallicRoughnessTexture",
        ) else "PNG"
        if texture.format == "JPEG":
            quality = 91 if slot == "metallicRoughnessTexture" else 88
            texture.save = partial(texture.save, quality=quality, subsampling=0)
        setattr(material, slot, texture)
    return material


def compact_buffers(buffers, tree):
    """Use standard glTF 16-bit indices where possible."""
    accessors = list(tree["accessors"].values())
    keys = list(buffers)
    for mesh in tree["meshes"]:
        for primitive in mesh["primitives"]:
            indices = accessors[primitive["indices"]]
            if indices["componentType"] == 5125 and indices["max"][0] < 65535:
                key = keys[indices["bufferView"]]
                data = np.frombuffer(buffers[key], dtype="<u4").astype("<u2").tobytes()
                buffers[key] = data + bytes(-len(data) % 4)
                indices["componentType"] = 5123


def load_mesh(glb):
    """Load scene instances without losing the normals stored in the GLB."""
    scene = trimesh.load_scene(glb, file_type="glb", process=False)
    meshes = []
    for node in scene.graph.nodes_geometry:
        transform, name = scene.graph[node]
        mesh = scene.geometry[name].copy(include_cache=True)
        mesh.apply_transform(transform)
        meshes.append(mesh)
    return meshes[0] if len(meshes) == 1 else trimesh.util.concatenate(meshes)


def undirected_edges(faces):
    return np.sort(faces[:, TRIANGLE_EDGES].reshape(-1, 2), axis=1)


def welded_open_edges(faces):
    edges = undirected_edges(faces)
    _, counts = np.unique(edges[edges[:, 0] != edges[:, 1]], axis=0, return_counts=True)
    return int(np.count_nonzero(counts == 1))


def attribute_charts(source, welded):
    """Connect source faces across edges with matching UVs and shading normals."""
    attributes = np.column_stack((welded, source.visual.uv, source.vertex_normals))
    _, indices = np.unique(attributes, axis=0, return_inverse=True)
    edges = undirected_edges(indices[source.faces])
    order = np.lexsort(edges.T)
    shared = np.all(edges[order[:-1]] == edges[order[1:]], axis=1)
    left = order[:-1][shared] // 3
    right = order[1:][shared] // 3
    adjacency = coo_matrix(
        (np.ones(len(left), dtype=bool), (left, right)),
        shape=(len(source.faces), len(source.faces)),
    )
    _, charts = connected_components(adjacency, directed=False)
    return charts


def build_mesh(source, material, charts, centers, replay_faces, mapped_source_faces):
    a, b, c = mapped_source_faces.T
    surviving = (a != b) & (b != c) & (c != a)
    # Replay retains the source order and winding of surviving triangles. Verify
    # that correspondence before using the original corners as attribute donors.
    if not np.array_equal(replay_faces, mapped_source_faces[surviving]):
        raise RuntimeError("Cannot match replayed faces to their oriented source corners")
    source_corners = source.faces[surviving].ravel()
    destinations = replay_faces.ravel()
    keys = np.column_stack((destinations, np.repeat(charts[surviving], 3)))
    groups, indices = np.unique(keys, axis=0, return_inverse=True)

    # Use the closest surviving source corner in each chart at the new position.
    # A shared vertex stays continuous inside its chart and splits at seams.
    offsets = source.vertices[source_corners] - centers[destinations]
    distance_sq = np.einsum("ij,ij->i", offsets, offsets)
    invalid_normal = ~np.any(source.vertex_normals[source_corners], axis=1)
    ranked = np.lexsort((distance_sq, invalid_normal, indices))
    first = np.r_[True, np.diff(indices[ranked]) != 0]
    donors = source_corners[ranked[first]]
    normals = source.vertex_normals[donors].copy()
    vertices = centers[groups[:, 0]]
    faces = indices.reshape(replay_faces.shape)
    missing = ~np.any(normals, axis=1)
    if np.any(missing):
        geometry = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
        normals[missing] = geometry.vertex_normals[missing]
    visual = trimesh.visual.TextureVisuals(uv=source.visual.uv[donors], material=material)
    return trimesh.Trimesh(
        vertices=vertices, faces=faces, vertex_normals=normals, visual=visual, process=False,
    )


def shrink_asset(path):
    source = load_mesh(path)
    if source.visual.kind != "texture" or source.visual.uv is None or not len(source.faces):
        raise ValueError(f"Expected a nonempty textured triangle mesh in {path}")
    material = resize_material(source.visual.material)
    vertices, welded = np.unique(source.vertices, axis=0, return_inverse=True)
    faces = welded[source.faces].astype(np.int32)
    source_open = welded_open_edges(faces)
    charts = attribute_charts(source, welded)
    replay_vertices = vertices.astype(np.float32)
    best = None
    for count in dict.fromkeys(min(target, len(faces)) for target in TARGET_FACES):
        # A lower aggressiveness preserves more of the backpack's thin details.
        _, _, collapses = simplify(
            vertices, faces, target_count=count, agg=3, preserve_border=True,
            return_collapses=True,
        )
        centers, replay_faces, mapping = replay_simplification(replay_vertices, faces, collapses)
        if not len(replay_faces):
            continue
        # Restore the original Y-up bounds using only the replayed surface.
        active = centers[np.unique(replay_faces)].astype(np.float64)
        extent = np.ptp(active, axis=0)
        scale = np.divide(np.ptp(source.bounds, axis=0), extent,
                          out=np.ones(3), where=extent > 0)
        centers = (centers - active.min(axis=0)) * scale + source.bounds[0]
        mesh = build_mesh(source, material, charts, centers, replay_faces, mapping[faces])
        glb = export_glb(mesh, include_normals=True, buffer_postprocessor=compact_buffers)
        if len(glb) > MAX_BYTES:
            continue
        reloaded = load_mesh(BytesIO(glb))
        area_retained = reloaded.area / source.area
        _, output_welded = np.unique(reloaded.vertices, axis=0, return_inverse=True)
        output_open = welded_open_edges(output_welded[reloaded.faces])
        bounds_error = np.max(np.abs(reloaded.bounds - source.bounds))
        if not (0.97 <= area_retained <= 1.03
                and output_open <= source_open * MAX_OPEN_EDGE_RATIO
                and bounds_error <= BOUNDS_ATOL):
            print(f"{path.name}: rejected QEM target {count:,} "
                  f"(area {area_retained:.2%}, welded open edges {source_open} -> {output_open}, "
                  f"bounds error {bounds_error:.2g})")
            continue
        if best is None or len(mesh.faces) > len(best[1].faces):
            best = count, mesh, glb, reloaded, area_retained, output_open, bounds_error
        if len(glb) <= TARGET_BYTES:
            best = count, mesh, glb, reloaded, area_retained, output_open, bounds_error
            break
    if best is None:
        raise RuntimeError(f"{path.name}: no QEM candidate met the size and geometry limits")
    count, mesh, glb, reloaded, area_retained, output_open, bounds_error = best
    if (reloaded.visual.kind != "texture"
            or not np.array_equal(reloaded.faces, mesh.faces)
            or not np.array_equal(reloaded.vertices, mesh.vertices.astype(np.float32))
            or not np.allclose(reloaded.visual.uv, mesh.visual.uv, atol=1e-6, rtol=0)
            or not np.allclose(reloaded.vertex_normals, mesh.vertex_normals, atol=1e-6, rtol=0)):
        raise RuntimeError(f"{path.name}: GLB round-trip validation failed")
    for slot in TEXTURE_SLOTS:
        image = getattr(reloaded.visual.material, slot, None)
        expected = getattr(material, slot, None)
        if expected is not None and (image is None or image.size != expected.size):
            raise RuntimeError(f"{path.name}: embedded texture validation failed for {slot}")
    print(f"{path.name}: QEM replay (target {count:,}), "
          f"{len(source.faces):,} -> {len(mesh.faces):,} faces, area {area_retained:.2%}, "
          f"welded open edges {source_open} -> {output_open}, "
          f"{len(glb):,} bytes ({len(glb) / 1e6:.3f} MB), "
          f"Y-up bounds max error {bounds_error:.2g}")
    return glb


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    for name in ("bottle", "backpack"):
        glb = shrink_asset(args.source_dir / f"{name}.glb")
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / f"{name}_small.glb").write_bytes(glb)


if __name__ == "__main__":
    main()
