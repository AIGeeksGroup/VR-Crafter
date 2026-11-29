"""Run image-conditioned VoxHammer on the aligned TRELLIS unit cube."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import random
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-glb", type=Path, required=True)
    parser.add_argument("--render-dir", type=Path, default=os.environ.get("VOXHAMMER_RENDER_CACHE"))
    parser.add_argument("--out-dir", type=Path, required=True)
    for arg in ("src", "edit", "mask"):
        parser.add_argument(f"--{arg}-image", type=Path, required=True)
    parser.add_argument("--voxhammer-root", type=Path, default=os.environ.get("VOXHAMMER_ROOT"))
    parser.add_argument("--image-model",
                        default=os.environ.get("VOXHAMMER_IMAGE_MODEL", "microsoft/TRELLIS-image-large"),
                        help="Local model directory or Hugging Face repo ID")
    parser.add_argument("--blender", default=os.environ.get("VOXHAMMER_BLENDER"),
                        help="Blender executable (defaults to blender on PATH)")
    parser.add_argument("--dinov2-root", type=Path, default=os.environ.get("DINOV2_ROOT"))
    parser.add_argument("--gpu", metavar="DEVICE", help="Override CUDA_VISIBLE_DEVICES")
    parser.add_argument("--offline", action="store_true", help="Require cached HF weights and local DINOv2")
    parser.add_argument("--box-min", nargs=3, type=int, default=[6, 10, 37])
    parser.add_argument("--box-max", nargs=3, type=int, default=[57, 55, 60])
    parser.add_argument("--cfg", nargs=4, type=float, default=[5., 6., 0., 3.])
    parser.add_argument("--skip-step", type=int, default=0)
    parser.add_argument("--re-init", action="store_true")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--clean-floating", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    if any(not 0 <= lo <= hi < 64 for lo, hi in zip(args.box_min, args.box_max)):
        parser.error("box endpoints must be ordered inclusive indices in [0, 63]")
    if args.render_dir is None:
        parser.error("set --render-dir or VOXHAMMER_RENDER_CACHE")
    if args.voxhammer_root is None or not (args.voxhammer_root / "inference.py").is_file():
        parser.error("set --voxhammer-root or VOXHAMMER_ROOT to a checkout containing inference.py")
    if not args.image_model:
        parser.error("set --image-model or VOXHAMMER_IMAGE_MODEL")
    if args.dinov2_root is not None and not (args.dinov2_root / "hubconf.py").is_file():
        parser.error("DINOV2_ROOT must point to a checkout containing hubconf.py")
    return args


def configure_runtime(args):
    for key, value in (("CUDA_DEVICE_ORDER", "PCI_BUS_ID"), ("SPCONV_ALGO", "native"),
                       ("ATTN_BACKEND", "sdpa")):
        os.environ.setdefault(key, value)
    if args.gpu is not None:
        os.environ["CUDA_VISIBLE_DEVICES"] = args.gpu
    if args.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    blender = shutil.which(args.blender or "blender")
    if args.blender and blender is None:
        raise FileNotFoundError("Set --blender or VOXHAMMER_BLENDER to the Blender executable")
    if blender is not None:
        os.environ["VOXHAMMER_BLENDER"] = str(Path(blender).resolve())
    sys.path.insert(0, str(args.voxhammer_root.resolve()))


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


def patch_triplets(edit_pipeline, torch):
    class TripletTorch:
        def __getattr__(self, name):
            return getattr(torch, name)

        @staticmethod
        def isin(source, target):
            def key(cells):
                x, y, z = cells.to(torch.int64).unbind(dim=1)
                return x * 4096 + y * 64 + z

            return torch.isin(key(source), key(target))[:, None].expand_as(source)

    edit_pipeline.torch = TripletTorch()


@contextmanager
def stage(timings, name):
    start = perf_counter()
    yield
    timings[name] = round(perf_counter() - start, 3)


def prepare_cache(args, official, timings):
    from filelock import FileLock

    cache = args.render_dir.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    source = args.input_glb.resolve(strict=True)
    identity = [str(source), source.stat().st_size, source.stat().st_mtime_ns]
    render_files = ("transforms.json", "mesh.ply")
    feature_files = ("voxels.ply", "features.npz")

    def ready(folder, names):
        return all((folder / n).is_file() and (folder / n).stat().st_size for n in names)

    def render_frames(folder):
        if not ready(folder, render_files):
            return []
        transforms = json.loads((folder / "transforms.json").read_text(encoding="utf-8"))
        frames = [frame["file_path"] for frame in transforms["frames"]]
        return frames if ready(folder, frames) else []

    with FileLock(str(cache / ".build.lock")):
        marker = cache / "source.json"
        if marker.exists() and json.loads(marker.read_text(encoding="utf-8")) != identity:
            raise ValueError("Input GLB differs from cached source. Select another --render-dir.")
        frames = render_frames(cache)
        reused_render = bool(frames)
        reused_features = reused_render and ready(cache, feature_files)
        with TemporaryDirectory(dir=cache) as temp:
            work = Path(temp)
            with stage(timings, "render"):
                if not reused_render:
                    official.run_3d_rendering(str(source), temp, scale=1.0, offset=(0.0, 0.0, 0.0))
                    if not render_frames(work):
                        raise RuntimeError("Rendering did not produce transforms.json, mesh.ply and frame images")
            with stage(timings, "features"):
                if not reused_features:
                    if reused_render:
                        for name in (*render_files, *frames):
                            target = work / name
                            target.parent.mkdir(parents=True, exist_ok=True)
                            if not target.exists():
                                shutil.copy2(cache / name, target)
                    official.run_feature_extraction(temp)
                    if not ready(work, feature_files):
                        raise RuntimeError("Extraction did not produce voxels.ply and features.npz")
                    # Publish metadata last so an interrupted fresh render is retried.
                    files = ([work / name for name in feature_files] if reused_render
                             else sorted(work.rglob("*"), key=lambda p: p.name == "transforms.json"))
                    for file in files:
                        if file.is_file():
                            dest = cache / file.relative_to(work)
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            file.replace(dest)
            pending_marker = work / "source.json"
            pending_marker.write_text(json.dumps(identity), encoding="utf-8")
            pending_marker.replace(marker)
    return {"render": reused_render, "features": reused_features}


def floating_mask(grid, box):
    """Remove only sub-1% islands entirely contained within the inclusive edit box."""
    import numpy as np
    from scipy import ndimage

    labels, _ = ndimage.label(grid, structure=ndimage.generate_binary_structure(3, 1))
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    tiny = (sizes > 0) & (100 * sizes < sizes.max())
    inside = np.bincount(labels[box].ravel(), minlength=len(sizes))
    return (tiny & (inside == sizes))[labels]


def main():
    args = arguments()
    start = perf_counter()
    configure_runtime(args)
    import numpy as np
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("No CUDA device is visible to VoxHammer")
    torch.cuda.set_device(0)
    configure_hub(torch, args.dinov2_root, args.offline)
    import inference as official
    import utils3d
    from PIL import Image
    from trellis.pipelines import TrellisImageTo3DPipeline
    from voxhammer import edit_pipeline

    patch_triplets(edit_pipeline, torch)
    timings = {}
    output = args.out_dir.resolve()
    images = output / "images"
    images.mkdir(parents=True, exist_ok=True)
    with stage(timings, "conditioning"):
        size = None
        for path, name in ((args.src_image, "2d_render"), (args.edit_image, "2d_edit"),
                           (args.mask_image, "2d_mask")):
            with Image.open(path) as im:
                if size and im.size != size:
                    raise ValueError("Conditioning images must have identical dimensions")
                size = im.size
                pixels = im.copy()
            pixels.save(images / f"{name}.png")

    np.random.seed(args.seed % 2**32)
    reused = prepare_cache(args, official, timings)
    with TemporaryDirectory(dir=output) as temp:
        work = Path(temp)
        with stage(timings, "voxel_mask"):
            for name in ("voxels.ply", "features.npz"):
                shutil.copy2(args.render_dir / name, work / name)
            coords = edit_pipeline.ply_to_coords(str(work / "voxels.ply")).cpu().numpy()
            deleted = coords[((coords >= args.box_min) & (coords <= args.box_max)).all(axis=1)]
            if not 0 < len(deleted) < len(coords):
                raise ValueError("The edit box must select part of the source surface")
            utils3d.io.write_ply(str(work / "voxels_delete.ply"), (deleted + 0.5) / 64 - 0.5)
            counts = dict(source=len(coords), deleted=len(deleted), preserved=len(coords)-len(deleted))
        if args.clean_floating:
            denoise = edit_pipeline.sample_sparse_structure_denoise
            box = tuple(slice(lo, hi + 1) for lo, hi in zip(args.box_min, args.box_max))

            def clean(*inputs, **kwargs):
                voxel = denoise(*inputs, **kwargs)
                grid = (voxel[0, 0] > 0).detach().cpu().numpy()
                remove = floating_mask(grid, box)
                voxel[0, 0].masked_fill_(torch.from_numpy(remove).to(voxel.device), 0)
                counts.update(floating_removed=int(remove.sum()), output=int(grid.sum()-remove.sum()))
                return voxel

            edit_pipeline.sample_sparse_structure_denoise = clean
        with stage(timings, "load_model"):
            pipeline = TrellisImageTo3DPipeline.from_pretrained(args.image_model)
            pipeline.cuda()
        random.seed(args.seed)
        np.random.seed(args.seed % 2**32)
        torch.manual_seed(args.seed)
        with stage(timings, "edit_and_export"):
            official.run_3d_editing(pipeline, temp, str(work / "output.glb"), str(images),
                                    is_text=False, source_prompt="", target_prompt="",
                                    skip_step=args.skip_step, re_init=args.re_init, cfg=args.cfg)
            (work / "output.glb").replace(output / "output.glb")
        metrics = dict(args=vars(args), voxel_counts=counts, cache_reused=reused,
                       elapsed_seconds=round(perf_counter()-start, 3), stage_seconds=timings)
        (work / "metrics.json").write_text(json.dumps(metrics, default=str, indent=2) + "\n")
        (work / "metrics.json").replace(output / "metrics.json")


if __name__ == "__main__":
    main()
