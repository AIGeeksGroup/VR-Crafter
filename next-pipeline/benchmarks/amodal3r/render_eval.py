"""Render clean Amodal3R reconstructions and build a five-column comparison.

blender --background --python-exit-code 1 --python render_eval.py -- \
    --in-dir ./inputs --out-dir ./reconstructions \
    --sheet-out ./amodal3r-benchmark-v2-results.png

--out-dir holds the run outputs by default. Use --recon-dir to read meshes
and metrics from a different directory.
"""

import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

# Blender does not consistently put the --python script's directory on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_inputs import (
    CASE_ASSETS, ELEVATION, FRONT_AZIMUTH, TITLES, aim_at,
    blender_args, composite, contact_sheet, image_task, load_asset, position_camera,
    render_rgba, setup_studio,
)


HEADINGS = [
    "1. Reference (3/4)", "2. Occluded Input", "3. Tri-Value Mask",
    "4. Amodal3R Recon (Front 3/4)", "5. Amodal3R Recon (Back 3/4)",
]
INPUT_FILES = ("reference.png", "input.png", "mask_vis.png")
OUTPUT_FILES = ("recon_front34.png", "recon_back34.png")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def configure_recon_lighting(meshes):
    """Soften studio shading over the baked Gaussian colors."""
    import bpy

    scene = bpy.context.scene
    background = scene.world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.95, 0.95, 0.95, 1.0)
    background.inputs["Strength"].default_value = 1.15
    scene.view_settings.exposure = 0.0

    light = bpy.data.lights.new("Bounce Fill", "AREA")
    light.energy = 5.0
    light.shape = "DISK"
    light.size = 4.0
    bounce = bpy.data.objects.new("Bounce Fill", light)
    scene.collection.objects.link(bounce)
    bounce.location = (0.0, -1.5, -2.2)
    aim_at(bounce, (0.0, 0.0, 0.0))

    materials = {slot.material for mesh in meshes for slot in mesh.material_slots}
    for material in materials:
        if material is None or not material.use_nodes:
            continue
        for node in material.node_tree.nodes:
            if node.type != "BSDF_PRINCIPLED":
                continue
            roughness = node.inputs["Roughness"]
            metallic = node.inputs["Metallic"]
            if not roughness.is_linked:
                roughness.default_value = max(roughness.default_value, 0.85)
            if not metallic.is_linked:
                metallic.default_value = 0.0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in-dir", type=Path, required=True, help="Rendered inputs and case metadata")
    parser.add_argument("--out-dir", type=Path, required=True, help="Destination for evaluation views")
    parser.add_argument("--recon-dir", type=Path, help="Inference results if separate from --out-dir")
    parser.add_argument("--sheet-out", type=Path)
    parser.add_argument("--image-python", default=os.environ.get("IMAGE_PYTHON"))
    parser.add_argument("--cases", nargs="+", choices=tuple(CASE_ASSETS), default=list(CASE_ASSETS))
    args = parser.parse_args(blender_args())
    if len(set(args.cases)) != len(args.cases):
        parser.error("--cases cannot contain duplicates")
    out_dir = args.out_dir.resolve()
    recon_dir = (args.recon_dir or out_dir).resolve()
    sheet_out = args.sheet_out or out_dir / "amodal3r-benchmark-v2-results.png"
    jobs = {}
    for case in args.cases:
        input_folder = args.in_dir / case
        recon = recon_dir / case
        model = recon / "model.glb"
        tiles = [input_folder / name for name in INPUT_FILES]
        for path in (model, *tiles, input_folder / "case.json", recon / "metrics.json"):
            if not path.is_file():
                parser.error(f"Missing benchmark result: {path}")
        metadata = read_json(input_folder / "case.json")
        metrics = read_json(recon / "metrics.json")
        jobs[case] = (model, tiles, metadata, metrics)

    rows = []
    with TemporaryDirectory(prefix="amodal-v2-eval-") as temp:
        rgba = Path(temp) / "reconstruction.png"
        for case, (model, tiles, metadata, metrics) in jobs.items():
            print(f"Rendering reconstruction for {case}", flush=True)
            meshes, points, _ = load_asset(model)
            camera = setup_studio()
            configure_recon_lighting(meshes)
            framing = metadata.get("camera", {})
            front = float(framing.get("azimuth", FRONT_AZIMUTH))
            elevation = float(framing.get("elevation", ELEVATION))
            folder = out_dir / case
            folder.mkdir(parents=True, exist_ok=True)
            for azimuth, name in zip((front, (front + 180.0) % 360.0), OUTPUT_FILES):
                position_camera(camera, points, azimuth, elevation)
                render_rgba(rgba)
                destination = folder / name
                image_task(composite, {"source": str(rgba), "destination": str(destination)},
                           args.image_python)
                tiles.append(destination)
            label = (
                f"{TITLES[case]}  |  {metadata['occluded_fraction']:.1%} occluded  |  "
                f"{metrics['sparse_voxel_count']:,} voxels  |  {metrics['inference_seconds']:.2f} s"
            )
            rows.append((label, [str(tile) for tile in tiles]))

    image_task(contact_sheet, {
        "destination": str(sheet_out), "title": "Amodal3R Occlusion Benchmark v2",
        "headings": HEADINGS, "rows": rows, "tile_size": 384,
    }, args.image_python)


if __name__ == "__main__":
    main()
