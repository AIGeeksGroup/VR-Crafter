"""Render matched orthographic views and stitch a five-column conditioning comparison."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys

VIEWS = (("Front 3/4", 40, 18), ("Back 3/4", 220, 18), ("Front", 0, 8),
         ("Side", 90, 8), ("Top", 40, 75))


def load_asset(path, reference):
    import bpy
    import numpy as np
    from mathutils import Matrix, Vector

    previous = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(path.resolve()))
    objects = set(bpy.context.scene.objects) - previous
    bpy.context.view_layer.update()
    vertices = []
    for obj in objects:
        if obj.type == "LIGHT":
            obj.hide_render = True
        if obj.type == "MESH" and len(obj.data.vertices):
            local = np.empty(3 * len(obj.data.vertices), dtype=np.float32)
            obj.data.vertices.foreach_get("co", local)
            world = np.asarray(obj.matrix_world)
            vertices.append(local.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3])
    if not vertices:
        raise ValueError(f"No mesh vertices in {path}")
    points = np.concatenate(vertices)
    if reference is None:
        lo, hi = points.min(axis=0), points.max(axis=0)
        reference = (0.5 * (lo + hi), float((hi - lo).max()))
    center, extent = reference
    if not math.isfinite(extent) or extent <= 0:
        raise ValueError(f"Invalid reference extent in {path}")
    root = bpy.data.objects.new(path.stem, None)
    bpy.context.scene.collection.objects.link(root)
    for obj in objects:
        if obj.parent is None:
            obj.parent = root
    root.matrix_world = Matrix.Scale(1 / extent, 4) @ Matrix.Translation(-Vector(center))
    bpy.context.view_layer.update()
    return objects, (points - center) / extent, reference


def studio():
    import bpy

    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 32
    scene.render.resolution_x = scene.render.resolution_y = 512
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    world = bpy.data.worlds.new("StudioWorld")
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (1, 1, 1, 1)
    background.inputs["Strength"].default_value = 1.15
    scene.world = world
    for name, loc, energy, size in (
        ("Key", (-2, -2.5, 3), 12, 3), ("Fill", (2.5, -1, 1.5), 7, 3),
        ("Rim", (0, 2.5, 2.5), 10, 3), ("Bounce", (0, -1, -2), 3, 2),
    ):
        light = bpy.data.lights.new(name, "AREA")
        light.shape, light.size, light.energy = "DISK", size, energy
        obj = bpy.data.objects.new(name, light)
        scene.collection.objects.link(obj)
        obj.location = loc
        obj.rotation_euler = (-obj.location).to_track_quat("-Z", "Y").to_euler()
    for mat in bpy.data.materials:
        if mat.use_nodes:
            for node in mat.node_tree.nodes:
                if node.type == "BSDF_PRINCIPLED":
                    rough = node.inputs["Roughness"]
                    if not rough.is_linked:
                        rough.default_value = max(0.85, rough.default_value)
                    metal = node.inputs["Metallic"]
                    if not metal.is_linked:
                        metal.default_value = 0.0
    lens = bpy.data.cameras.new("Comparison camera")
    lens.type = "ORTHO"
    camera = bpy.data.objects.new(lens.name, lens)
    scene.collection.objects.link(camera)
    scene.camera = camera
    return scene, camera


def render(models, folder):
    import bpy
    import numpy as np
    from mathutils import Vector

    bpy.ops.wm.read_factory_settings(use_empty=True)
    assets = []
    reference = None
    for key, label, path in models:
        objects, points, reference = load_asset(path, reference)
        assets.append((objects, points))
    scene, camera = studio()
    folder.mkdir(parents=True, exist_ok=True)
    rows = [[label, []] for _, label, _ in models]
    for view, azimuth, elevation in VIEWS:
        az, el = map(math.radians, (azimuth, elevation))
        direction = Vector((math.sin(az)*math.cos(el), -math.cos(az)*math.cos(el), math.sin(el)))
        rotation = direction.to_track_quat("Z", "Y")
        camera.rotation_euler = rotation.to_euler()
        # Fit the union about rev0's origin, once per view for every comparison row.
        basis = np.asarray(rotation.to_matrix())
        radius = max(np.abs(points @ basis[:, :2]).max() for _, points in assets)
        camera.data.ortho_scale = 2.18 * float(radius)
        depth = max(np.abs(points @ basis[:, 2]).max() for _, points in assets)
        camera.location = direction * (float(depth) + 3)
        camera.data.clip_end = 2 * float(depth) + 10
        for i, (key, _, _) in enumerate(models):
            for j, (objects, _) in enumerate(assets):
                for obj in objects:
                    if obj.type == "MESH":
                        obj.hide_render = i != j
            image = folder / f"{key}_az{azimuth}_el{elevation}.png"
            scene.render.filepath = str(image)
            bpy.ops.render.render(write_still=True)
            rows[i][1].append(str(image))
    return rows


def stitch(rows, source, mask, target, destination):
    from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

    def read(path, mode):
        with Image.open(path) as image:
            return image.convert(mode)

    def font(size):
        try:
            return ImageFont.truetype("DejaVuSans.ttf", size)
        except OSError:
            return ImageFont.load_default()

    src, edit, region = read(source, "RGB"), read(target, "RGB"), read(mask, "L")
    if src.size != edit.size or src.size != region.size:
        raise ValueError("Conditioning images must have identical dimensions")
    overlay = Image.composite(Image.new("RGB", src.size, "#ef4650"), src, region.point(lambda x: x//2))
    diff = ImageChops.difference(src, edit)
    delta = ImageChops.lighter(ImageChops.lighter(diff.getchannel("R"), diff.getchannel("G")),
                               diff.getchannel("B")).point(lambda x: min(255, 4*x))
    highlight = ImageOps.colorize(delta, "#101621", "#ffcd58")
    headers = ["2D Source Render", "2D Projected Edit Mask", "2D Mask Overlay",
               "2D Target Edit (SDXL)", "2D Diff Highlight"]
    content = [("2D Conditioning", headers, [src, region.convert("RGB"), overlay, edit, highlight])]
    for label, paths in rows:
        content.append((label, [v[0] for v in VIEWS], [read(path, "RGB") for path in paths]))
    tile, gap, margin = 320, 12, 22
    sheet = Image.new("RGB", (2*margin + 5*tile + 4*gap, 2*margin + len(content)*(tile+78)), "white")
    draw = ImageDraw.Draw(sheet)
    title_font, caption_font = font(23), font(17)
    for i, (label, headings, images) in enumerate(content):
        y = margin + i*(tile+78)
        draw.text((margin, y), label, fill="#182633", font=title_font)
        for j, (heading, image) in enumerate(zip(headings, images)):
            x = margin + j*(tile+gap)
            draw.text((x, y+32), heading, fill="#34485b", font=caption_font)
            thumb = ImageOps.contain(image, (tile, tile), Image.Resampling.LANCZOS)
            sheet.paste(thumb, (x+(tile-thumb.width)//2, y+56+(tile-thumb.height)//2))
            draw.rectangle((x, y+56, x+tile-1, y+55+tile), outline="#dce1e6")
    Path(destination).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination)


def main(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rev0-glb", type=Path, required=True)
    p.add_argument("--text-glb", type=Path)
    p.add_argument("--image-python", default=os.environ.get("IMAGE_PYTHON"),
                   help="Python executable with Pillow, for Blender builds without it")
    p.add_argument("--img-glb", type=Path, required=True)
    p.add_argument("--sheet-out", type=Path, required=True)
    p.add_argument("--src-image", type=Path)
    p.add_argument("--mask-image", type=Path)
    p.add_argument("--edit-image", type=Path)
    args = p.parse_args(argv)
    images = args.img_glb.parent / "images"
    inputs = [args.src_image or images / "2d_render.png", args.mask_image or images / "2d_mask.png",
              args.edit_image or images / "2d_edit.png"]
    models = [("original", "Original House (rev0.glb)", args.rev0_glb)]
    if args.text_glb:
        models.append(("text", "Baseline: Pure-Text VoxHammer (rev1.glb)", args.text_glb))
    models.append(("image", "Upgraded: Image-Conditioned VoxHammer", args.img_glb))
    for path in inputs + [model[2] for model in models]:
        if not path.is_file():
            p.error(f"Missing input {path}")
    folder = args.sheet_out.resolve().parent / (args.sheet_out.stem + "_views")
    rows = render(models, folder)
    payload = [rows, *map(str, inputs), str(args.sheet_out)]
    try:
        from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps
    except ImportError:
        if not args.image_python:
            raise RuntimeError("Install Pillow in Blender Python or set --image-python / IMAGE_PYTHON")
        env = os.environ.copy()
        for variable in ("PYTHONHOME", "PYTHONPATH"):
            env.pop(variable, None)
        subprocess.run([args.image_python, str(Path(__file__).resolve()), "--stitch"],
                       input=json.dumps(payload), text=True, check=True, env=env)
    else:
        stitch(*payload)


if __name__ == "__main__":
    if sys.argv[1:] == ["--stitch"]:
        stitch(*json.load(sys.stdin))
    else:
        main(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else sys.argv[1:])
