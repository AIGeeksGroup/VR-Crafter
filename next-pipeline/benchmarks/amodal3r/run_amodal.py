"""Run the three Amodal3R v2 cases with configurable model and cache locations."""

import argparse
import json
import math
import os
from pathlib import Path
import sys
from time import perf_counter


MODEL = "Sm0kyWu/Amodal3R"
CASES = ("bottle-neck", "backpack-side", "house-entrance")
SIZE = (512, 512)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--amodal3r-root", type=Path, default=os.environ.get("AMODAL3R_ROOT"))
    parser.add_argument("--dinov2-root", type=Path, default=os.environ.get("DINOV2_ROOT"))
    parser.add_argument("--model", default=os.environ.get("AMODAL3R_MODEL", MODEL),
                        help="Local model directory or Hugging Face repo ID")
    parser.add_argument("--gpu", metavar="DEVICE", help="Override CUDA_VISIBLE_DEVICES")
    parser.add_argument("--offline", action="store_true", help="Require cached HF weights and local DINOv2")
    parser.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--ss-steps", type=int, default=25)
    parser.add_argument("--slat-steps", type=int, default=25)
    parser.add_argument("--ss-cfg", type=float, default=7.5)
    parser.add_argument("--slat-cfg", type=float, default=3.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--simplify", type=float, default=0.92)
    parser.add_argument("--texture-size", type=int, default=1024)
    args = parser.parse_args()
    if min(args.ss_steps, args.slat_steps, args.texture_size) < 1:
        parser.error("Sampler steps and texture size must be positive")
    if not all(math.isfinite(cfg) for cfg in (args.ss_cfg, args.slat_cfg)):
        parser.error("CFG values must be finite")
    if not 0 <= args.simplify < 1:
        parser.error("--simplify must be in [0, 1)")
    if len(set(args.cases)) != len(args.cases):
        parser.error("--cases cannot contain duplicates")
    for root, entry in ((args.amodal3r_root, "amodal3r"), (args.dinov2_root, "hubconf.py")):
        if root is not None and not (root / entry).exists():
            parser.error(f"Expected {entry} in {root}")
    return args


def configure_runtime(args):
    os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    os.environ.setdefault("SPCONV_ALGO", "native")
    if args.gpu is not None:
        os.environ["CUDA_VISIBLE_DEVICES"] = args.gpu
    if args.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    if args.amodal3r_root is not None:
        sys.path.insert(0, str(args.amodal3r_root.resolve()))


def configure_hub(torch, dinov2_root, offline):
    if dinov2_root is None and not offline:
        return
    load = torch.hub.load

    def local_load(repo, model, *args, **kwargs):
        if str(repo).partition(":")[0] == "facebookresearch/dinov2" and dinov2_root is not None:
            repo = str(dinov2_root.resolve())
            kwargs["source"] = "local"
        if offline and kwargs.get("source") != "local":
            raise RuntimeError("Offline Torch Hub requires a local checkout (set DINOV2_ROOT)")
        return load(repo, model, *args, **kwargs)

    torch.hub.load = local_load
    if offline:
        def missing_checkpoint(url, dst, *args, **kwargs):
            raise FileNotFoundError(f"Offline Torch Hub checkpoint missing at {dst}")

        torch.hub.download_url_to_file = missing_checkpoint


def load_inputs(folder):
    from PIL import Image

    with Image.open(folder / "input.png") as source:
        image = source.convert("RGB")
    with Image.open(folder / "mask.png") as source:
        if source.mode != "L":
            raise ValueError(f"{folder}: expected an 8-bit grayscale mask")
        mask = source.copy()
    values = {value for value, count in enumerate(mask.histogram()) if count}
    if image.size != SIZE or mask.size != SIZE or values != {0, 188, 255}:
        raise ValueError(f"{folder}: expected aligned 512x512 inputs with mask values 0, 188, 255")
    return image, mask


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def run_case(pipe, case, args, image, mask, torch):
    import numpy as np
    from PIL import Image
    import trimesh
    from amodal3r.utils import postprocessing_utils, render_utils

    folder = args.out_dir / case
    folder.mkdir(parents=True, exist_ok=True)
    sparse_voxel_count = None
    sample = pipe.sample_sparse_structure

    def capture(*sampler_args, **sampler_kwargs):
        nonlocal sparse_voxel_count
        coords = sample(*sampler_args, **sampler_kwargs)
        sparse_voxel_count = int(coords.shape[0])
        return coords

    pipe.sample_sparse_structure = capture
    try:
        torch.cuda.synchronize()
        started = perf_counter()
        output = pipe.run_multi_image(
            [image], [mask], seed=args.seed,
            sparse_structure_sampler_params={"steps": args.ss_steps, "cfg_strength": args.ss_cfg},
            slat_sampler_params={"steps": args.slat_steps, "cfg_strength": args.slat_cfg},
        )
        torch.cuda.synchronize()
        inference_seconds = perf_counter() - started
    finally:
        pipe.sample_sparse_structure = sample
    if sparse_voxel_count is None:
        raise RuntimeError(f"{case}: Amodal3R returned without calling the sparse sampler")

    gaussian, mesh = output["gaussian"][0], output["mesh"][0]
    vertices = mesh.vertices.detach().cpu().numpy()
    faces = mesh.faces.detach().cpu().numpy()
    # Match the Z-up to glTF Y-up rotation used by upstream to_glb.
    vertices_y_up = np.column_stack((vertices[:, 0], vertices[:, 2], -vertices[:, 1]))
    trimesh.Trimesh(vertices=vertices_y_up, faces=faces, process=False).export(folder / "geometry.glb")
    with torch.enable_grad():
        textured = postprocessing_utils.to_glb(
            gaussian, mesh, simplify=args.simplify, fill_holes=False, texture_size=args.texture_size,
        )
    textured.export(folder / "model.glb")

    with torch.no_grad():
        frames, _, _ = render_utils.render_multiview(gaussian, nviews=4, bg_color=(1, 1, 1))
    views = frames["color"]
    if len(views) != 4:
        raise RuntimeError(f"{case}: expected four Gaussian views, got {len(views)}")
    view_dir = folder / "gs_views"
    view_dir.mkdir(exist_ok=True)
    for index, view in enumerate(views):
        Image.fromarray(view).save(view_dir / f"view_{index:02d}.png")

    metadata = args.in_dir / case / "case.json"
    case_data = json.loads(metadata.read_text(encoding="utf-8")) if metadata.is_file() else {}
    metrics = {
        "case": case, "sparse_voxel_count": sparse_voxel_count,
        "inference_seconds": inference_seconds, "occluded_fraction": case_data.get("occluded_fraction"),
        "raw_vertex_count": len(vertices), "raw_face_count": len(faces),
        "textured_face_count": len(textured.faces), "seed": args.seed,
        "ss_steps": args.ss_steps, "slat_steps": args.slat_steps, "ss_cfg": args.ss_cfg,
        "slat_cfg": args.slat_cfg, "simplify": args.simplify, "texture_size": args.texture_size,
    }
    write_json(folder / "metrics.json", metrics)
    print(f"{case}: {sparse_voxel_count:,} sparse voxels in {inference_seconds:.2f}s", flush=True)
    return metrics


def main():
    args = parse_args()
    inputs = {case: load_inputs(args.in_dir / case) for case in args.cases}
    configure_runtime(args)

    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("No CUDA device is visible to Amodal3R")
    torch.cuda.set_device(0)
    configure_hub(torch, args.dinov2_root, args.offline)

    from amodal3r.pipelines import Amodal3RImageTo3DPipeline

    pipe = Amodal3RImageTo3DPipeline.from_pretrained(args.model)
    pipe.cuda()
    results = []
    for case, (image, mask) in inputs.items():
        print(f"Running Amodal3R for {case}", flush=True)
        results.append(run_case(pipe, case, args, image, mask, torch))
    write_json(args.out_dir / "summary.json", {"model": args.model, "cases": results})


if __name__ == "__main__":
    main()
