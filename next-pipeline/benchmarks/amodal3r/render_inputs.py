"""Render 512px Amodal3R inputs with Blender 3.6 and a three-light studio.

blender --background --python-exit-code 1 --python render_inputs.py -- \
    --assets-dir ./assets_small --out-dir ./inputs

Use --check-orient for a reference-only sheet. Camera overrides take the form
--azimuth house-entrance=125 (likewise --elevation and --distance).
"""

import argparse
import importlib.util
from itertools import product
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

try:
    import bpy
    from mathutils import Matrix, Vector
except ModuleNotFoundError:
    # Pillow operations can run under the benchmark Python outside Blender.
    bpy = None


CASE_ASSETS = {
    "bottle-neck": "bottle_small.glb",
    "backpack-side": "backpack_small.glb",
    "house-entrance": "house-entrance.glb",
}
TITLES = {
    "bottle-neck": "Bottle neck",
    "backpack-side": "Backpack side",
    "house-entrance": "House entrance",
}
SIZE = 512
BACKGROUND = "#f4f5f7"
FOV = 40.0
FRONT_AZIMUTH = 35.0
ELEVATION = 20.0
COVERAGE = 0.75
MASK_PALETTE = {255: (237, 240, 244), 188: (65, 151, 128), 0: (228, 144, 86)}

# Center, width range and height range as fractions of the object silhouette box.
# The final screen-space box is fit against the actual alpha silhouette.
OCCLUDERS = {
    "bottle-neck": ((0.50, 0.16), (0.40, 1.00), (0.24, 0.46), (0.43, 0.30, 0.20)),
    "backpack-side": ((0.80, 0.50), (0.23, 0.52), (0.43, 0.84), (0.35, 0.27, 0.21)),
    "house-entrance": ((0.30, 0.73), (0.26, 0.58), (0.27, 0.49), (0.42, 0.32, 0.23)),
}


def blender_args():
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def image_task(function, payload, python):
    """Fall back to the benchmark environment if Blender lacks Pillow."""
    if importlib.util.find_spec("PIL") is not None:
        return function(**payload)
    if not python:
        raise RuntimeError("Install Pillow in Blender Python or set --image-python / IMAGE_PYTHON")
    env = os.environ.copy()
    for variable in ("PYTHONHOME", "PYTHONPATH"):
        env.pop(variable, None)
    completed = subprocess.run(
        [str(python), function.__code__.co_filename, "--image-task", function.__name__],
        input=json.dumps(payload), text=True, stdout=subprocess.PIPE, check=True, env=env,
    )
    return json.loads(completed.stdout)


def aim_at(obj, point):
    obj.rotation_euler = (obj.location - Vector(point)).to_track_quat("Z", "Y").to_euler()


def setup_studio():
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 32
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.filter_width = 1.0
    scene.render.resolution_x = scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1.0
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0

    world = bpy.data.worlds.new("StudioWorld")
    world.use_nodes = True
    # A neutral linear gray leaves headroom for the area lights under Standard.
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.64, 0.64, 0.64, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 1.2
    scene.world = world
    # Scale is in normalized object units. Large sources keep directional
    # cues soft, with white world light providing fill from all directions.
    for name, position, power, size in (
        ("Key", (-2.0, -2.5, 3.0), 12.0, 3.0),
        ("Fill", (2.5, -1.0, 1.5), 9.0, 3.0),
        ("Rim", (0.0, 2.5, 2.5), 10.0, 3.0),
    ):
        light = bpy.data.lights.new(name, "AREA")
        light.energy = power
        light.shape = "DISK"
        light.size = size
        obj = bpy.data.objects.new(name, light)
        scene.collection.objects.link(obj)
        obj.location = position
        aim_at(obj, (0, 0, 0))

    lens = bpy.data.cameras.new("Perspective")
    lens.sensor_fit = "HORIZONTAL"
    lens.angle = math.radians(FOV)
    lens.clip_start = 0.01
    camera = bpy.data.objects.new("Perspective", lens)
    scene.collection.objects.link(camera)
    scene.camera = camera
    return camera


def load_asset(source):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Blender's glTF importer takes care of the Y-up to Z-up conversion.
    bpy.ops.import_scene.gltf(filepath=str(source))
    imported = tuple(bpy.context.scene.objects)
    meshes = [obj for obj in imported if obj.type == "MESH" and len(obj.data.vertices)]
    if not meshes:
        raise ValueError(f"No mesh geometry in {source}")
    for obj in imported:
        if obj.type == "LIGHT":
            obj.hide_render = True
    points = []
    bpy.context.view_layer.update()
    for obj in meshes:
        coordinates = np.empty(3 * len(obj.data.vertices), dtype=np.float32)
        obj.data.vertices.foreach_get("co", coordinates)
        matrix = np.asarray(obj.matrix_world, dtype=np.float64)
        points.append(coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3])
    points = np.concatenate(points)
    lower, upper = points.min(axis=0), points.max(axis=0)
    center = (lower + upper) / 2.0
    extent = float((upper - lower).max())
    if not math.isfinite(extent) or extent <= 0:
        raise ValueError(f"Degenerate world bounds in {source}")
    root = bpy.data.objects.new("Normalized asset", None)
    bpy.context.scene.collection.objects.link(root)
    for obj in imported:
        if obj.parent is None:
            transform = obj.matrix_world.copy()
            obj.parent = root
            obj.matrix_world = transform
    root.matrix_world = Matrix.Scale(1.0 / extent, 4) @ Matrix.Translation(-Vector(center))
    bpy.context.view_layer.update()
    return meshes, (points - center) / extent, [lower.tolist(), upper.tolist()]


def position_camera(camera, points, azimuth=FRONT_AZIMUTH, elevation=ELEVATION, distance=None):
    """Fit the actual projected mesh vertices within the square image."""
    az, el = map(math.radians, (azimuth, elevation))
    direction = Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))
    rotation = direction.to_track_quat("Z", "Y")
    coordinates = points @ np.asarray(rotation.to_matrix())
    xy = coordinates[:, :2]
    z = coordinates[:, 2]
    tan_fov = math.tan(math.radians(FOV / 2.0))

    def projected_bounds(radius):
        projected = xy / (2 * tan_fov * (radius - z[:, None]))
        return projected.min(axis=0), projected.max(axis=0)

    minimum = float(z.max()) + 0.025
    if distance is None:
        low, high = minimum, minimum + 4.0
        for _ in range(21):
            middle = (low + high) / 2.0
            lower, upper = projected_bounds(middle)
            if (upper - lower).max() > COVERAGE:
                low = middle
            else:
                high = middle
        distance = high
    if distance <= minimum:
        raise ValueError(f"Camera distance must exceed {minimum:.3f} for this angle")
    lower, upper = projected_bounds(distance)
    shift_x, shift_y = (lower + upper) / 2.0
    camera.location = direction * distance
    camera.rotation_euler = rotation.to_euler()
    camera.data.shift_x = float(shift_x)
    camera.data.shift_y = float(shift_y)
    bpy.context.view_layer.update()
    return {
        "azimuth": float(azimuth), "elevation": float(elevation), "distance": float(distance),
        "fov": FOV, "shift_x": float(shift_x), "shift_y": float(shift_y),
        "location": list(camera.location), "projected_frame_span": (upper - lower).tolist(),
        "nearest_object_depth": float(distance - z.max()),
    }


def render_rgba(path):
    scene = bpy.context.scene
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def composite(source, destination):
    from PIL import Image

    with Image.open(source) as image:
        rgba = image.convert("RGBA")
        studio = Image.new("RGBA", rgba.size, BACKGROUND)
        Image.alpha_composite(studio, rgba).convert("RGB").save(destination)


def alpha_mask(path):
    from PIL import Image

    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA").getchannel("A")) >= 128


def choose_occluder(case, reference, camera):
    """Fit the perspective silhouette of a camera-facing cuboid on the object."""
    from PIL import Image, ImageDraw

    mask = alpha_mask(reference)
    yy, xx = np.nonzero(mask)
    if not len(xx):
        raise ValueError(f"{case}: reference render contains no target pixels")
    left, top = int(xx.min()), int(yy.min())
    width, height = int(xx.max()) - left + 1, int(yy.max()) - top + 1
    table = np.pad(mask.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    position, widths, heights, _ = OCCLUDERS[case]
    nearest = camera["nearest_object_depth"]
    far = nearest - min(0.055, nearest * 0.12)
    front = far - min(0.09, far * 0.17)
    optical = np.tile([0.5 - camera["shift_x"], 0.5 + camera["shift_y"]], 2) * SIZE
    perspective = front / far

    def separation(cx, cy, rect):
        x0, y0, x1, y1 = rect
        penalty = 0.30 * (abs(cx - position[0]) + abs(cy - position[1]))
        if case == "house-entrance":
            penalty += 1.25 * max(0.0, 0.50 - (y0 - top) / height)
            penalty += 0.60 * max(0.0, (x1 - left) / width - 0.66)
        elif case == "bottle-neck":
            penalty += 0.65 * max(0.0, (y1 - top) / height - 0.38)
        else:
            penalty += 0.65 * max(0.0, 0.52 - (x0 - left) / width)
        return penalty

    def score(hidden, footprint):
        fraction = hidden / len(xx)
        return 3.0 * abs(fraction - 0.26) + 0.65 * (footprint - hidden) / len(xx)

    candidates = []
    for cx, cy, w, h in product(
        position[0] + np.linspace(-0.14, 0.14, 9),
        position[1] + np.linspace(-0.13, 0.13, 9),
        np.linspace(*widths, 11), np.linspace(*heights, 11),
    ):
        rect = np.array([left + (cx - w / 2) * width, top + (cy - h / 2) * height,
                         left + (cx + w / 2) * width, top + (cy + h / 2) * height])
        rear = optical + (rect - optical) * perspective
        full = np.r_[np.minimum(rect[:2], rear[:2]), np.maximum(rect[2:], rear[2:])]
        if full.min() < 3 or full.max() > SIZE - 3:
            continue
        x0, y0, x1, y1 = np.rint(full).astype(int)
        overlap = int(table[y1, x1] - table[y0, x1] - table[y1, x0] + table[y0, x0])
        penalty = separation(cx, cy, full)
        candidates.append((score(overlap, (x1 - x0) * (y1 - y0)) + penalty, rect, rear, penalty))
    if not candidates:
        raise ValueError(f"{case}: no feasible compact occluder at this framing")

    def corners(rect):
        x0, y0, x1, y1 = rect
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

    best = None
    for _, rect, rear, penalty in sorted(candidates, key=lambda entry: entry[0])[:48]:
        silhouette = Image.new("1", (SIZE, SIZE))
        draw = ImageDraw.Draw(silhouette)
        a, b = corners(rect), corners(rear)
        for face in (a, b, *[(a[i - 1], a[i], b[i], b[i - 1]) for i in range(4)]):
            draw.polygon(face, fill=1)
        cover = np.asarray(silhouette)
        cost = score(int((mask & cover).sum()), int(cover.sum())) + penalty
        if best is None or cost < best[0]:
            best = cost, rect
    return {"front_pixels": best[1].tolist(), "front_depth": front, "back_depth": far}


def add_occluder(case, camera, design):
    x0, y0, x1, y1 = design["front_pixels"]
    near, far = design["front_depth"], design["back_depth"]
    side = 2 * near * math.tan(camera.data.angle / 2)
    x = ((x0 + x1) / (2 * SIZE) - 0.5 + camera.data.shift_x) * side
    y = (0.5 - (y0 + y1) / (2 * SIZE) + camera.data.shift_y) * side
    matrix = camera.matrix_world
    bpy.ops.mesh.primitive_cube_add(size=1, location=matrix @ Vector((x, y, -(near + far) / 2)))
    box = bpy.context.object
    box.name = "Matte foreground box"
    box.visible_shadow = False
    box.rotation_euler = camera.rotation_euler
    box.scale = ((x1 - x0) / SIZE * side, (y1 - y0) / SIZE * side, far - near)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bevel = box.modifiers.new("Soft box edges", "BEVEL")
    bevel.width = min(box.dimensions) * 0.075
    bevel.segments = 3
    material = bpy.data.materials.new("Matte cardboard")
    material.use_nodes = True
    shader = material.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (*OCCLUDERS[case][3], 1.0)
    shader.inputs["Roughness"].default_value = 0.9
    box.data.materials.append(material)
    return box


def finish_case(folder, reference, combined, occluder):
    from PIL import Image

    folder = Path(folder)
    composite(reference, folder / "reference.png")
    composite(combined, folder / "input.png")
    obj_mask, occ_mask = map(alpha_mask, (reference, occluder))
    object_pixels = int(obj_mask.sum())
    if not object_pixels:
        raise ValueError(f"{folder.name}: reference render contains no target pixels")
    mask = np.full(obj_mask.shape, 255, dtype=np.uint8)
    mask[obj_mask] = 188
    mask[occ_mask] = 0
    unique = np.unique(mask).tolist()
    assert set(unique).issubset({0, 188, 255}), unique
    Image.fromarray(mask).save(folder / "mask.png")
    preview = np.empty((*mask.shape, 3), dtype=np.uint8)
    for value, rgb in MASK_PALETTE.items():
        preview[mask == value] = rgb
    Image.fromarray(preview).save(folder / "mask_vis.png")
    hidden = int((obj_mask & occ_mask).sum())
    return {
        "object_pixels": object_pixels, "occluder_pixels": int(occ_mask.sum()),
        "occluded_pixels": hidden, "visible_object_pixels": object_pixels - hidden,
        "occluder_outside_object_pixels": int((occ_mask & ~obj_mask).sum()),
        "occluded_fraction": hidden / object_pixels, "unique_mask_values": unique,
    }


def font(size, bold=False):
    from PIL import ImageFont

    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for candidate in (name, "arial.ttf"):
        try:
            return ImageFont.truetype(str(candidate), size)
        except OSError:
            continue
    return ImageFont.load_default()


def contact_sheet(destination, title, headings, rows, tile_size):
    from PIL import Image, ImageDraw

    margin = 24
    gap = 12
    row_height = tile_size + 52
    width = 2 * margin + len(headings) * tile_size + (len(headings) - 1) * gap
    sheet = Image.new("RGB", (width, 110 + len(rows) * row_height), "#ffffff")
    draw = ImageDraw.Draw(sheet)
    draw.text((margin, 19), title, font=font(27, True), fill="#172536")
    heading_font = font(16, True)
    for index, heading in enumerate(headings):
        x = margin + index * (tile_size + gap) + tile_size // 2
        draw.text((x, 72), heading, anchor="mm", font=heading_font, fill="#25364a")
    for index, (label, sources) in enumerate(rows):
        y = 98 + index * row_height
        draw.text((margin, y), label, font=font(17, True), fill="#25364a")
        for column, source in enumerate(sources):
            with Image.open(source) as image:
                tile = image.convert("RGB").resize(
                    (tile_size, tile_size), Image.Resampling.LANCZOS,
                )
            x = margin + column * (tile_size + gap)
            sheet.paste(tile, (x, y + 27))
            draw.rectangle((x, y + 27, x + tile_size - 1, y + 26 + tile_size), outline="#dbe1e8")
    Path(destination).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination)


def overrides(parser, assignments, option):
    result = {}
    for assignment in assignments:
        case, separator, raw = assignment.partition("=")
        try:
            value = float(raw)
        except ValueError:
            parser.error(f"{option} requires CASE=NUMBER, got {assignment!r}")
        if not separator or case not in CASE_ASSETS or not math.isfinite(value):
            parser.error(f"{option} requires a known CASE and finite NUMBER, got {assignment!r}")
        result[case] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--house-glb", type=Path)
    parser.add_argument("--image-python", default=os.environ.get("IMAGE_PYTHON"))
    parser.add_argument("--azimuth", action="append", default=[], metavar="CASE=DEGREES")
    parser.add_argument("--elevation", action="append", default=[], metavar="CASE=DEGREES")
    parser.add_argument("--distance", action="append", default=[], metavar="CASE=DISTANCE")
    parser.add_argument("--check-orient", action="store_true")
    args = parser.parse_args(blender_args())
    azimuths = overrides(parser, args.azimuth, "--azimuth")
    elevations = overrides(parser, args.elevation, "--elevation")
    distances = overrides(parser, args.distance, "--distance")
    if any(abs(value) >= 90 for value in elevations.values()):
        parser.error("--elevation must be between -90 and 90 degrees")
    assets = {case: args.assets_dir / filename for case, filename in CASE_ASSETS.items()}
    if args.house_glb is not None:
        assets["house-entrance"] = args.house_glb
    for asset in assets.values():
        if not asset.is_file():
            parser.error(f"Missing source GLB: {asset}")
    out_dir = args.out_dir.resolve()
    rows = []
    with TemporaryDirectory(prefix="amodal-v2-inputs-") as temp:
        reference, combined, occluder = (Path(temp) / f"{name}.png" for name in
                                        ("reference", "combined", "occluder"))
        for case, asset in assets.items():
            print(f"Rendering {case} from {asset}", flush=True)
            meshes, points, bounds = load_asset(asset.resolve())
            camera = setup_studio()
            framing = position_camera(camera, points, azimuths.get(case, FRONT_AZIMUTH),
                                      elevations.get(case, ELEVATION), distances.get(case))
            folder = out_dir / case
            folder.mkdir(parents=True, exist_ok=True)
            render_rgba(reference)
            if args.check_orient:
                image_task(composite, {"source": str(reference),
                                       "destination": str(folder / "orientation.png")}, args.image_python)
                rows.append((TITLES[case], [str(folder / "orientation.png")]))
                continue

            design = image_task(choose_occluder, {
                "case": case, "reference": str(reference), "camera": framing,
            }, args.image_python)
            add_occluder(case, camera, design)
            render_rgba(combined)
            for mesh in meshes:
                mesh.hide_render = True
            render_rgba(occluder)
            metrics = image_task(finish_case, {
                "folder": str(folder), "reference": str(reference),
                "combined": str(combined), "occluder": str(occluder),
            }, args.image_python)
            fraction = metrics["occluded_fraction"]
            if not 0.18 <= fraction <= 0.38:
                print(f"WARNING: {case} occludes {fraction:.1%}, outside the allowed 18%-38%. "
                      "Inspect the preview and adjust the camera or occluder.", file=sys.stderr)
            elif not 0.22 <= fraction <= 0.32:
                print(f"WARNING: {case} occludes {fraction:.1%}, outside the preferred 22%-32%.",
                      file=sys.stderr)
            write_json(folder / "case.json", {
                "case": case, "source_glb": asset.name, "source_world_bounds": bounds,
                "camera": framing, "occluder": design, **metrics,
            })
            rows.append((f"{TITLES[case]}  |  {fraction:.1%} occluded",
                         [str(folder / name) for name in ("reference.png", "input.png", "mask_vis.png")]))

    headings = ["Reference"] if args.check_orient else ["Reference", "Occluded Input", "Tri-Value Mask"]
    filename = "orientation_preview.png" if args.check_orient else "inputs_preview.png"
    image_task(contact_sheet, {
        "destination": str(out_dir / filename), "title": "Amodal3R Benchmark v2",
        "headings": headings, "rows": rows, "tile_size": 340,
    }, args.image_python)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--image-task"]:
        tasks = (choose_occluder, composite, finish_case, contact_sheet)
        task = {function.__name__: function for function in tasks}[sys.argv[2]]
        print(json.dumps(task(**json.load(sys.stdin))))
    else:
        main()
