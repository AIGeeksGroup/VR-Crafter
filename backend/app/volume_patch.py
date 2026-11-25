"""Rebuild the interior of an axis-aligned selection in Unity grid coordinates."""

from copy import deepcopy

from .generators import GenerationError


def _candidate_material(mesh, candidate):
    """Copy the embedded TRELLIS PBR images and remap their document-local indices."""
    material = deepcopy(candidate.doc["materials"][candidate.primitive["material"]])
    material["name"] = "TRELLIS local candidate"
    pbr = material["pbrMetallicRoughness"]
    for slot in ("baseColorTexture", "metallicRoughnessTexture"):
        if slot not in pbr:
            continue
        texture = deepcopy(candidate.doc["textures"][pbr[slot]["index"]])
        image = deepcopy(candidate.doc["images"][texture["source"]])
        view = candidate.doc["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        mesh.binary.extend(bytes(-len(mesh.binary) % 4))
        image["bufferView"] = len(mesh.doc["bufferViews"])
        mesh.doc["bufferViews"].append(
            dict(buffer=0, byteOffset=len(mesh.binary), byteLength=view["byteLength"])
        )
        mesh.binary.extend(candidate.binary[start : start + view["byteLength"]])
        texture["source"] = len(mesh.doc.setdefault("images", []))
        mesh.doc["images"].append(image)
        if "sampler" in texture:
            sampler = candidate.doc["samplers"][texture["sampler"]]
            texture["sampler"] = len(mesh.doc.setdefault("samplers", []))
            mesh.doc["samplers"].append(deepcopy(sampler))
        pbr[slot]["index"] = len(mesh.doc.setdefault("textures", []))
        mesh.doc["textures"].append(texture)
    return material


def _structure_material(name, rgb, metal, roughness):
    return {
        "name": name,
        "doubleSided": True,
        "pbrMetallicRoughness": {
            "baseColorFactor": [*rgb, 1],
            "metallicFactor": metal,
            "roughnessFactor": roughness,
        },
    }


def _cut_frame_lines(xyz, tex, source_material, exterior, bounds, axes, arch=False):
    """Split triangles at the jambs and rails so the new frame has straight edges."""
    import numpy as np

    fixed = {tuple(p) for p in exterior}
    planes = []
    for axis in axes:
        low, high = bounds[axis] - 0.5, bounds[axis + 3] + 0.5
        mid = (low + high) / 2
        for value in (low + 0.65, low + 1.18, mid - 0.23, mid + 0.23, high - 1.18, high - 0.65):
            if low < value < high:
                planes.append((np.eye(3)[axis], value))
    if arch:
        from .design import arch_planes

        for n, k in arch_planes(bounds, axes):
            normal = np.zeros(3)
            normal[axes] = n
            planes.extend((normal, k - margin) for margin in (0.65, 1.18))
    triangles, material_ids = [], []
    for face, uv, material in zip(xyz, tex, source_material):
        # Barycentric weights let us identify and preserve any original rim
        # edge. Unedited neighboring triangles do not gain a T-junction.
        vertices = np.column_stack((face, uv, np.eye(3)))
        polygons = [list(vertices)]
        for normal, plane in planes:
            projected = face @ normal
            if projected.min() >= plane or projected.max() <= plane:
                continue
            split = []
            for polygon in polygons:
                values = [p[:3] @ normal - plane for p in polygon]
                if min(values) >= -1e-9 or max(values) <= 1e-9:
                    split.append(polygon)
                    continue
                left, right = [], []
                for a, b in zip(polygon, polygon[1:] + polygon[:1]):
                    da, db = a[:3] @ normal - plane, b[:3] @ normal - plane
                    if da <= 0:
                        left.append(a)
                    if da >= 0:
                        right.append(a)
                    if da * db < 0:
                        point = (db * a - da * b) / (db - da)
                        left.append(point)
                        right.append(point)
                split.extend(p for p in (left, right) if len(p) >= 3)
            polygons = split
        for polygon in polygons:
            for j, p in enumerate(polygon):
                on_edge = np.where(p[5:] < 1e-9)[0]
                if len(on_edge) == 1:
                    ends = [k for k in range(3) if k != on_edge[0]]
                    if all(tuple(face[k]) in fixed for k in ends):
                        polygon[j] = vertices[ends[int(p[5 + ends[1]] > p[5 + ends[0]])]]
            for j in range(1, len(polygon) - 1):
                triangles.append((polygon[0], polygon[j], polygon[j + 1]))
                material_ids.append(material)
    data = np.array(triangles)
    # Canonical float32 GLB positions reunite intersections on shared edges.
    positions = ((data[:, :, :3] - 31.5) / [-64, 64, 64]).astype("<f4") * [-64, 64, 64] + 31.5
    area = np.cross(positions[:, 1] - positions[:, 0], positions[:, 2] - positions[:, 0])
    keep = np.linalg.norm(area, axis=1) > 1e-10
    return positions[keep], data[keep, :, 3:5], np.asarray(material_ids)[keep]


def _offset_panel(mesh, inside, bounds, direction, uv):
    """Move the cut surface by one cell, adding reveal faces to its original rim."""
    import numpy as np

    axis = abs(direction) - 1
    sign = 1 if direction > 0 else -1
    lateral = [a for a in range(3) if a != axis]
    limit = bounds[axis] - 0.5 if sign > 0 else bounds[axis + 3] + 0.5
    kink = limit + 1.25 * sign
    center = (np.array(bounds[:3]) + bounds[3:]) / 2
    center[lateral] += [0.03125, -0.046875]

    def move(points):
        result = points.copy()
        room = (points[..., axis] - limit) * sign
        result[..., axis] -= sign * np.clip(0.8 * room, 0, 1)
        # Narrow reveal even where a vertical edge is parallel to the requested
        # translation. This contraction stays within the original selection.
        result[..., lateral] = center[lateral] + 0.996 * (points[..., lateral] - center[lateral])
        return result

    inner = mesh.indices[inside]
    _, weld = np.unique(mesh.position, axis=0, return_inverse=True)
    weld = weld.ravel()
    outer = weld[mesh.indices[~inside]]
    near = outer[np.isin(outer, weld[inner]).sum(1) >= 2]
    ext_edges = {tuple(sorted((a, b))) for face in near for a, b in zip(face, np.roll(face, -1))}
    stitched = set()
    points, coords, mats = [], [], []

    def append(poly, material):
        for j in range(1, len(poly) - 1):
            tri = np.array([poly[0], poly[j], poly[j + 1]])
            points.append(tri[:, :3])
            coords.append(tri[:, 3:])
            mats.append(material)

    for face, material in zip(inner, mesh.material_ids[inside]):
        source = np.column_stack((mesh.grid[face], uv[face]))
        left, right = [], []
        for i, a in enumerate(source):
            j = (i + 1) % 3
            b = source[j]
            da, db = a[axis] - kink, b[axis] - kink
            if da <= 0:
                left.append(a)
            if da >= 0:
                right.append(a)
            cross = None
            if da * db < 0:
                cross = (db * a - da * b) / (db - da)
                cross[axis] = kink
                left.append(cross)
                right.append(cross)
            edge = tuple(sorted((weld[face[i]], weld[face[j]])))
            if edge in ext_edges and edge not in stitched:
                stitched.add(edge)
                lower = np.array([b, cross, a] if cross is not None else [b, a])
                lower[:, :3] = move(lower[:, :3])
                append([a, b, *lower], material)
        # The depth constraint is affine on either side of this plane. Splitting
        # here guarantees that the displacement cannot reverse a surface facet.
        polys = (
            [source]
            if source[:, axis].min() >= kink or source[:, axis].max() <= kink
            else [left, right]
        )
        for poly in polys:
            values = np.array(poly, copy=True)
            values[:, :3] = move(values[:, :3])
            append(values, material)
    return np.asarray(points), np.asarray(coords), np.asarray(mats)


def rebuild_volume(
    mesh,
    bounds,
    direction,
    style,
    destination,
    candidate=None,
    *,
    columns=None,
    design=None,
    image=None,
):
    """Emit new faces, UVs and PBR groups, pinning edges shared with the old exterior."""
    import numpy as np
    from scipy.spatial import cKDTree

    from . import design as designs
    from .contour import axes as view_axes

    inside = mesh.contour_faces(columns, direction) if columns else mesh.box_faces(bounds)
    attrs = mesh.primitive["attributes"]
    if set(attrs) != {"POSITION", "NORMAL", "TEXCOORD_0"}:
        raise GenerationError(
            "Volume variants require the static TRELLIS position, normal and UV streams."
        )
    uv = mesh.array(attrs["TEXCOORD_0"], "VEC2", {5126: "<f4"}, 2)
    normal = mesh.array(attrs["NORMAL"], "VEC3", {5126: "<f4"}, 3)
    if style in ("inset", "outset") and not columns:
        direction = -direction if style == "outset" else direction
        patch, new_uv, new_material = _offset_panel(mesh, inside, bounds, direction, uv)
        return _write_surface(
            mesh, inside, bounds, patch, new_uv, new_material, uv, normal, destination
        )
    old = mesh.indices[inside]
    xyz = mesh.grid[old]
    tex = uv[old]
    axis = abs(direction) - 1
    sign = 1 if direction > 0 else -1
    axes = list(view_axes(direction)[:2])
    if design:
        style = "frame" if design["kind"] == "window" else "grille"
    axis_min, axis_max = bounds[axis] - 0.5, bounds[axis + 3] + 0.5
    exterior = np.unique(mesh.grid[mesh.indices[~inside]].reshape(-1, 3), axis=0)
    rim_tree = cKDTree(exterior)

    # Fan subdivision adds an interior vertex per original triangle. No outer
    # edge is subdivided, including edges shared with a different UV island.
    def fan(values):
        middle = np.repeat(values.mean(axis=1)[:, None, :], 3, axis=1)
        return np.stack((values, np.roll(values, -1, axis=1), middle), axis=2).reshape(
            -1, 3, values.shape[-1]
        )

    base = fan(xyz)
    patch_uv = fan(tex)
    old_material = np.repeat(mesh.material_ids[inside], 3)
    if style in ("frame", "grille"):
        base, patch_uv, old_material = _cut_frame_lines(
            xyz,
            tex,
            mesh.material_ids[inside],
            exterior,
            bounds,
            axes,
            bool(design and design["shape"] == "arched"),
        )
    unique, inverse = np.unique(base.reshape(-1, 3), axis=0, return_inverse=True)
    ids = inverse.reshape(-1, 3)
    rim = rim_tree.query(unique)[0]
    if columns:
        # Keep every deformed vertex within its actual selected depth column.
        limits = {(u, v): (lo - 0.5, hi + 0.5) for u, v, lo, hi in columns}
        sampled = [limits[tuple(p)] for p in np.floor(unique[:, axes] + 0.5).astype(int)]
        axis_min, axis_max = np.array(sampled).T
        for corners in ids:
            uv_cells = np.floor(unique[corners][:, axes] + 0.5).astype(int)
            lo, hi = uv_cells.min(0), uv_cells.max(0)
            span = [limits[x, y] for x in range(lo[0], hi[0] + 1) for y in range(lo[1], hi[1] + 1)]
            axis_min[corners] = np.maximum(axis_min[corners], max(s[0] for s in span))
            axis_max[corners] = np.minimum(axis_max[corners], min(s[1] for s in span))
    if style == "outset":
        sign = -sign
    depth_room = (unique[:, axis] - axis_min) if sign > 0 else (axis_max - unique[:, axis])
    # Monotone depth limit keeps even thin selections inside the specified box.
    inset = np.minimum(np.minimum(1.0, np.maximum(0, depth_room) * 0.8), 1.75 * rim)
    materials = mesh.doc.setdefault("materials", [])
    material = np.empty(len(base), int)
    retained = np.ones(len(base), bool)
    pane = np.zeros(len(base), bool)
    projected_uv = (unique[:, axes] - (np.array(bounds[:3])[axes] - 0.5)) / (
        np.array(bounds[3:])[axes] - np.array(bounds[:3])[axes] + 1
    )
    projected_uv[:, 1] = 1 - projected_uv[:, 1]
    if style == "image_relief":
        if image is None:
            raise GenerationError("Generate and review an image first.")
        values = np.asarray(image.convert("L"), dtype=float) / 255
        pix = (projected_uv.clip(0, 1) * [image.width - 1, image.height - 1]).round().astype(int)
        offset = sign * (values[pix[:, 1], pix[:, 0]] - 0.5) * 0.8
        limit = np.minimum(0.4, 0.35 * rim)
        frame_offset = pane_offset = np.clip(
            np.clip(offset, -limit, limit),
            (axis_min - unique[:, axis]) * 0.8,
            (axis_max - unique[:, axis]) * 0.8,
        )
        inner = rim[ids].mean(1) > 0.18
        if not inner.any():
            raise GenerationError("Select a wider surface for a relief.")
        material[:] = old_material
        material[inner] = len(materials)
        materials.append(designs.texture_material(mesh, "Prompt image relief", image, 0.05, 0.65))
        patch_uv[inner] = projected_uv[ids[inner]]
    elif style == "sample":
        reference = candidate.grid
        distance, near = cKDTree(reference).query(unique, k=min(8, len(reference)))
        weight = 1 / np.maximum(distance, 1e-5) ** 2
        offset = (reference[near, axis] * weight).sum(1) / weight.sum(1) - unique[:, axis]
        limit = np.minimum(0.8, rim * 0.35)
        offset = np.clip(offset, -limit, limit)
        offset = np.clip(
            offset, (axis_min - unique[:, axis]) * 0.8, (axis_max - unique[:, axis]) * 0.8
        )
        # Limit local displacements on steep triangles before projecting the texture.
        e1, e2 = base[:, 1] - base[:, 0], base[:, 2] - base[:, 0]
        orig = np.cross(e1, e2)
        for attempt in range(48):
            fitted = base.copy()
            fitted[:, :, axis] += offset[ids]
            n = np.cross(fitted[:, 1] - fitted[:, 0], fitted[:, 2] - fitted[:, 0])
            bad = (n * orig).sum(1) < 0.05 * (orig * orig).sum(1)
            if not bad.any():
                break
            offset[np.unique(ids[bad])] *= 0.5 if attempt < 24 else 0
        else:
            raise GenerationError("Candidate would fold the edited surface.")
        face_xyz = candidate.grid[candidate.indices]
        nearest = cKDTree(face_xyz.mean(1)).query(fitted.mean(1))[1]
        src = face_xyz[nearest]
        source_uv = candidate.array(
            candidate.primitive["attributes"]["TEXCOORD_0"], "VEC2", {5126: "<f4"}, 2
        )
        # Map each small face into a single candidate triangle's UV island.
        vectors = np.stack((src[:, 1] - src[:, 0], src[:, 2] - src[:, 0]), axis=2)
        coeff = (
            np.linalg.pinv(vectors) @ (fitted - src[:, 0, None, :]).transpose(0, 2, 1)
        ).transpose(0, 2, 1)
        bary = np.concatenate((1 - coeff.sum(2, keepdims=True), coeff), axis=2).clip(0, 1)
        sampled = (bary / bary.sum(2, keepdims=True)) @ source_uv[candidate.indices[nearest]]
        inner = rim[ids].mean(1) > 0.25
        if not inner.any():
            raise GenerationError("Select a wider region for candidate appearance.")
        material[:] = old_material
        material[inner] = len(materials)
        materials.append(_candidate_material(mesh, candidate))
        patch_uv[inner] = sampled[inner]
        frame_offset = pane_offset = offset
    else:
        center = base.mean(1)
        mid = (np.array(bounds[:3]) + bounds[3:]) / 2
        half = (np.array(bounds[3:]) - bounds[:3] + 1) / 2
        margin = (half[axes] - np.abs(center[:, axes] - mid[axes])).min(1)
        if design and design["shape"] == "arched":
            for arc_normal, intercept in designs.arch_planes(bounds, axes):
                margin = np.minimum(margin, intercept - center[:, axes] @ arc_normal)
        # Keep the input finish in the collar around the rectangular insert.
        trim = (margin > 0.65) & (rim[ids].min(1) > 0)
        bars = np.min(np.abs(center[:, axes] - mid[axes]), axis=1) < 0.23
        pane = trim & (margin > 1.18) & ~bars
        if style in ("inset", "outset"):
            pane[:] = True
        if not pane.any():
            raise GenerationError("Select a larger surface to fit the insert.")
        if style == "grille":
            retained = ~pane
        material[:] = old_material
        if style in ("frame", "grille"):
            material[trim] = len(materials)
            mat = design["material"] if design else None
            if mat in ("oak", "walnut"):
                materials.append(
                    designs.texture_material(
                        mesh, mat + " wood frame", designs.grain(mat), 0, designs.MATERIALS[mat][2]
                    )
                )
                patch_uv[trim] = projected_uv[ids[trim]]
            elif mat:
                materials.append(_structure_material(mat + " frame", *designs.MATERIALS[mat]))
            else:
                materials.append(
                    _structure_material("Bronze frame", (0.34, 0.16, 0.055), 0.72, 0.29)
                )
            material[pane] = len(materials)
            materials.append(
                _structure_material(
                    (design["tint"] if design else "Blue") + " glazed panel",
                    designs.TINTS[design["tint"]] if design else (0.14, 0.30, 0.38),
                    0.35,
                    0.16,
                )
            )
        frame_offset = -sign * np.minimum(0.18 * rim, inset * 0.18)
        pane_offset = -sign * inset

    def surface(face_ids, offsets):
        points = unique[face_ids].copy()
        points[..., axis] += offsets[face_ids]
        return points

    # Check orientation in the exact coordinate precision written to the GLB.
    # Reduce offsets only on the vertices of offending faces, including UV duplicates.
    def normals_at_export_precision(points):
        p = ((points - 31.5) / [-64, 64, 64]).astype("<f4").astype(float)
        return np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])

    original_normals = normals_at_export_precision(base)
    threshold = 0.05 * (original_normals**2).sum(1)
    for attempt in range(64):
        output = surface(ids, frame_offset)
        output[pane] = surface(ids[pane], pane_offset)
        bad = retained & (
            (normals_at_export_precision(output) * original_normals).sum(1) < threshold
        )
        if not bad.any():
            break
        affected = np.unique(ids[bad])
        scale = 0.5 if attempt < 28 else 0
        frame_offset[affected] *= scale
        if frame_offset is not pane_offset:
            pane_offset[affected] *= scale
    else:
        raise GenerationError("The requested surface cannot be fitted without a fold.")
    pieces = [output[retained]]
    uvs = [patch_uv[retained]]
    groups = [material[retained]]

    if style in ("frame", "grille"):
        # A riser on each step closes the frame/pane junction. Open grille
        # apertures have reveal walls but no pane. At the outer rim, stitch to
        # the untouched edges of the original mesh.
        edges = {}
        for corners, is_pane in zip(ids, pane):
            for a, b in zip(corners, np.roll(corners, -1)):
                edges.setdefault((min(a, b), max(a, b)), []).append((a, b, bool(is_pane)))
        walls = []
        for adjacent in edges.values():
            a, b, is_pane = adjacent[0]
            if len(adjacent) == 1:
                if style == "grille" and is_pane:
                    continue
                upper = unique[[a, b]]
                lower = surface([a, b], pane_offset if is_pane else frame_offset)
            elif len(adjacent) == 2 and is_pane != adjacent[1][2]:
                a, b, _ = next(e for e in adjacent if not e[2])
                upper = surface([b, a], frame_offset)
                lower = surface([b, a], pane_offset)
            else:
                continue
            walls.extend([[upper[0], upper[1], lower[1]], [upper[0], lower[1], lower[0]]])
        if walls:
            walls = np.array(walls)
            pieces.append(walls)
            uvs.append(np.zeros((len(walls), 3, 2)))
            groups.append(np.full(len(walls), len(materials) - 2))

    patch = np.concatenate(pieces)
    new_uv = np.concatenate(uvs)
    new_material = np.concatenate(groups)
    return _write_surface(
        mesh, inside, bounds, patch, new_uv, new_material, uv, normal, destination
    )


def _write_surface(mesh, inside, bounds, patch, new_uv, new_material, uv, normal, destination):
    import numpy as np

    attrs = mesh.primitive["attributes"]
    gltf = ((patch - 31.5) / [-64, 64, 64]).astype("<f4")
    normals = np.cross(gltf[:, 1] - gltf[:, 0], gltf[:, 2] - gltf[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 1e-13
    if not valid.any():
        raise GenerationError("Selected region has no output triangles.")
    new_pos = gltf[valid].reshape(-1, 3)
    new_norm = np.repeat(normals[valid] / lengths[valid, None], 3, axis=0)
    start = len(mesh.position)
    indices = np.arange(start, start + len(new_pos), dtype="<u4").reshape(-1, 3)
    mesh.replace(attrs["POSITION"], np.concatenate((mesh.position, new_pos)))
    mesh.replace(attrs["NORMAL"], np.concatenate((normal, new_norm.astype("<f4"))))
    mesh.replace(
        attrs["TEXCOORD_0"], np.concatenate((uv, new_uv[valid].reshape(-1, 2).astype("<f4")))
    )
    mesh.face_groups(
        np.concatenate((mesh.indices[~inside], indices)),
        np.concatenate((mesh.material_ids[~inside], new_material[valid])),
    )
    mesh.write(destination)

    # Resample the new surface for the editable sparse structure. Outside voxel
    # IDs are merged by the caller; they are never reassigned here.
    cells = set()
    for tri in patch[valid]:
        steps = max(
            1, int(np.ceil(np.linalg.norm(tri - np.roll(tri, 1, axis=0), axis=1).max() * 3))
        )
        for i in range(steps + 1):
            points = (
                tri[0]
                + (tri[1] - tri[0]) * i / steps
                + (tri[2] - tri[0]) * np.arange(steps - i + 1)[:, None] / steps
            )
            for cell in np.floor(points + 0.5).astype(int):
                cells.add(tuple(np.clip(cell, bounds[:3], bounds[3:]).tolist()))
    return sorted(cells)
