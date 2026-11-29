"""Run a reconstruction or edit inside the selected research environment."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .artdeco import ArtDecoRefiner
from .config import PipelineConfig
from .voxel_mapping import GRID_SIZE, bounds_to_region, trellis_to_unity, unity_to_trellis


def export_mesh(mesh, path):
    """Bake scene transforms and drop trimesh's redundant identity world node."""
    import trimesh
    from trimesh.exchange.gltf import export_glb

    if isinstance(mesh, trimesh.Scene):
        mesh = mesh.to_mesh() if hasattr(mesh, "to_mesh") else mesh.dump(concatenate=True)

    def flatten(tree):
        nodes = tree["nodes"]
        if (len(nodes) == 2 and nodes[0].get("children") == [1]
                and set(nodes[0]) <= {"name", "children"}):
            tree["nodes"] = [nodes[1]]
            tree["scenes"][0]["nodes"] = [0]

    path.write_bytes(export_glb(mesh, include_normals=True, tree_postprocessor=flatten))


@contextmanager
def _local_dino(root):
    if root is None:
        yield
        return
    import torch

    if not (root / "hubconf.py").is_file():
        raise ValueError("DINOV2_ROOT must point to a local Torch Hub checkout.")
    original = torch.hub.load

    def load(repo_or_dir, model, *args, **kwargs):
        if str(repo_or_dir).partition(":")[0] == "facebookresearch/dinov2":
            repo_or_dir = str(root)
            kwargs["source"] = "local"
        if kwargs.get("source") != "local":
            raise RuntimeError("Local DINOv2 mode requires cached Torch Hub repositories.")
        return original(repo_or_dir, model, *args, **kwargs)

    def missing(url, dst, *args, **kwargs):
        raise FileNotFoundError(f"Missing local Torch Hub checkpoint for {Path(dst).name}")

    with patch.object(torch.hub, "load", load), patch.object(torch.hub, "download_url_to_file", missing):
        yield


def _amodal_inputs(request):
    from PIL import Image

    with Image.open(request["image"]) as source, Image.open(request["mask"]) as mask:
        if mask.size != source.size:
            raise ValueError("Image and mask must have identical dimensions.")
        if mask.mode != "L" or {i for i, count in enumerate(mask.histogram()) if count} != {0, 188, 255}:
            raise ValueError("Expected an 8-bit grayscale mask containing exactly 0, 188 and 255.")
        return source.convert("RGB"), mask.copy()


def amodal(request, folder, config):
    import torch
    from amodal3r.pipelines import Amodal3RImageTo3DPipeline
    from amodal3r.utils.postprocessing_utils import to_glb

    image, mask = _amodal_inputs(request)
    def sampler(stage, default_strength):
        steps = request.get(stage + "_steps", request.get("steps", 25))
        strength = request.get(stage + "_cfg", default_strength)
        if type(steps) is not int or steps < 1 or not math.isfinite(strength):
            raise ValueError(f"{stage} requires positive integer steps and finite CFG.")
        return {"steps": steps, "cfg_strength": strength}

    ss = sampler("ss", 7.5)
    slat = sampler("slat", 3.0)
    simplify = request.get("simplify", 0.92)
    if not 0 <= simplify < 1:
        raise ValueError("simplify must be in [0, 1).")
    pipeline = Amodal3RImageTo3DPipeline.from_pretrained(config.amodal3r_model)
    pipeline.cuda()
    sample = pipeline.sample_sparse_structure
    native = []

    def capture(*args, **kwargs):
        coords = sample(*args, **kwargs)
        native.extend(coords[:, 1:].cpu().tolist())
        return coords

    with patch.object(pipeline, "sample_sparse_structure", capture):
        result = pipeline.run_multi_image(
            [image], [mask], seed=request.get("seed", 42),
            sparse_structure_sampler_params=ss, slat_sampler_params=slat,
        )
    if not native:
        raise RuntimeError("Amodal3R returned no sparse structure.")
    with torch.enable_grad():
        mesh = to_glb(result["gaussian"][0], result["mesh"][0], simplify=simplify)
    export_mesh(mesh, folder / "model.glb")
    return trellis_to_unity(native)

_IMAGE_FILES = {"src_image": "2d_render.png", "edit_image": "2d_edit.png", "mask_image": "2d_mask.png"}
_RENDER_FILES = ("transforms.json", "mesh.ply", "voxels.ply", "features.npz")


def _stage_images(request, images):
    from PIL import Image

    images.mkdir(parents=True, exist_ok=True)
    staged = []
    for key, name in _IMAGE_FILES.items():
        if not request.get(key):
            raise ValueError(f"Image-conditioned VoxHammer requires {key}.")
        with Image.open(request[key]) as image:
            if staged and image.size != staged[0][1].size:
                raise ValueError("Conditioning images must have identical dimensions.")
            staged.append((name, image.copy()))
    for name, pixels in staged:
        pixels.save(images / name)


def _prepare_render(official, parent, render, cache_dir):
    def build(directory):
        # Match Unity's aligned unit cube. Blender's glTF import converts Y-up to Z-up.
        official.run_3d_rendering(str(parent), str(directory), scale=1.0, offset=(0.0, 0.0, 0.0))
        official.run_feature_extraction(str(directory))

    if not cache_dir:
        render.mkdir(parents=True, exist_ok=True)
        build(render)
        return

    from filelock import FileLock

    source = Path(parent).resolve(strict=True)
    stat = source.stat()
    identity = json.dumps([str(source), stat.st_size, stat.st_mtime_ns]).encode()
    entry = Path(cache_dir) / hashlib.sha256(identity).hexdigest()
    entry.mkdir(parents=True, exist_ok=True)

    def complete(directory):
        return all((directory / name).is_file() and (directory / name).stat().st_size
                   for name in _RENDER_FILES)

    with FileLock(str(entry / ".build.lock")):
        ready = entry / ".ready"
        if not ready.is_file() or not complete(entry):
            ready.unlink(missing_ok=True)
            with TemporaryDirectory(dir=entry) as tmp:
                work = Path(tmp)
                build(work)
                if not complete(work):
                    raise RuntimeError("VoxHammer did not produce all render and feature files.")
                for name in _RENDER_FILES:
                    (work / name).replace(entry / name)
                ready.touch()
        # Upstream editing only reads these two files. Edits and deletion masks stay job-local.
        render.mkdir(parents=True, exist_ok=True)
        for name in ("voxels.ply", "features.npz"):
            shutil.copyfile(entry / name, render / name)


def _remove_floating_islands(result, region):
    import numpy as np
    import torch
    from scipy import ndimage

    if not region:
        return
    grid = (result[0, 0] > 0).detach().cpu().numpy()
    labels, _ = ndimage.label(grid)  # Face-connected components of the whole model.
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    inside = np.bincount(labels[tuple(zip(*region))], minlength=len(sizes))
    remove = (sizes > 0) & (100 * sizes < sizes.max()) & (inside == sizes)
    result[0, 0].masked_fill_(torch.from_numpy(remove[labels]).to(result.device), 0)



class TripletTorch:
    """Torch proxy for upstream's elementwise isin(...).all(dim=1) call."""
    def __init__(self):
        import torch
        self.torch = torch

    def __getattr__(self, name):
        return getattr(self.torch, name)

    def isin(self, source, target):
        def key(cells):
            x, y, z = cells.to(self.torch.int64).unbind(dim=1)
            return (x * GRID_SIZE + y) * GRID_SIZE + z

        return self.torch.isin(key(source), key(target))[:, None].expand_as(source)


def _outer_shell(result, region, refiner):
    import numpy as np
    import torch
    from scipy import ndimage

    grid = (result[0, 0] > 0).detach().cpu().numpy()
    indices = tuple(zip(*region))
    if refiner:
        refined = refiner.refine(trellis_to_unity(np.argwhere(grid)))
        cells = region.intersection(unity_to_trellis(refined))
        grid[indices] = False
        if cells:
            grid[tuple(zip(*cells))] = True
    filled = ndimage.binary_fill_holes(grid)
    labels, count = ndimage.label(filled)
    if count > 1:
        largest = np.bincount(labels.ravel())[1:].argmax() + 1
        filled = labels == largest
    outer = filled & ~ndimage.binary_erosion(filled)
    result[0, 0][indices] = torch.as_tensor(outer[indices], device=result.device, dtype=result.dtype)


def voxhammer(request, folder, config):
    import inference as official
    import numpy as np
    import torch
    import trimesh
    import utils3d
    from voxhammer import edit_pipeline

    mode = request.get("mode", "image")
    cfg = request.get("cfg", [5.0, 6.0, 0.0, 3.0])
    if len(cfg) != 4 or not all(math.isfinite(value) for value in cfg):
        raise ValueError("cfg must contain four finite values.")
    if mode not in ("image", "text"):
        raise ValueError("mode must be image or text.")
    is_text = mode == "text"
    conditioning = folder if is_text else folder / "images"
    if is_text:
        if not all(request.get(key, "").strip() for key in ("source_prompt", "target_prompt")):
            raise ValueError("Text editing requires source_prompt and target_prompt.")
        from trellis.pipelines import TrellisTextTo3DPipeline as Pipeline
        model = config.voxhammer_text_model
    else:
        _stage_images(request, conditioning)
        from trellis.pipelines import TrellisImageTo3DPipeline as Pipeline
        model = config.voxhammer_image_model

    override = request.get("use_artdeco_override") is True
    refiner = None
    if override and not config.artdeco_checkpoint:
        raise ValueError("Set ARTDECO_CHECKPOINT for an explicit ART-DECO override.")
    if (is_text or override) and config.artdeco_checkpoint:
        refiner = ArtDecoRefiner(config.artdeco_checkpoint, config.artdeco_threshold, config.artdeco_device)
    region = set(unity_to_trellis(bounds_to_region(request["bounds"])))
    render = folder / "render"
    _prepare_render(official, request["parent_glb"], render,
                    request.get("render_cache_dir") or config.voxhammer_render_cache)
    native = edit_pipeline.ply_to_coords(str(render / "voxels.ply")).cpu().tolist()
    deleted = [cell for cell in native if tuple(cell) in region]
    if not 0 < len(deleted) < len(native):
        raise ValueError("The edit box must select part of the rendered surface.")
    utils3d.io.write_ply(str(render / "voxels_delete.ply"), (np.asarray(deleted) + 0.5) / GRID_SIZE - 0.5)

    denoise = edit_pipeline.sample_sparse_structure_denoise
    actual = []

    def sparse_target(*args, **kwargs):
        result = denoise(*args, **kwargs)
        if is_text or override:
            _outer_shell(result, region, refiner)
        else:
            _remove_floating_islands(result, region)
        actual[:] = torch.nonzero(result[0, 0] > 0).cpu().tolist()
        return result

    seed = request.get("seed", 42)
    random.seed(seed)
    np.random.seed(seed % 2**32)
    torch.manual_seed(seed)
    pipeline = Pipeline.from_pretrained(model)
    pipeline.cuda()
    with TemporaryDirectory(dir=folder) as tmp, ExitStack() as stack:
        stack.enter_context(patch.object(edit_pipeline, "torch", TripletTorch()))
        stack.enter_context(patch.object(edit_pipeline, "sample_sparse_structure_denoise", sparse_target))
        raw = Path(tmp) / "edited.glb"
        official.run_3d_editing(
            pipeline, str(render), str(raw), str(conditioning), is_text=is_text,
            source_prompt=request["source_prompt"] if is_text else "",
            target_prompt=request["target_prompt"] if is_text else "",
            cfg=cfg,
        )
        if not actual:
            raise RuntimeError("VoxHammer returned no edited sparse structure.")
        export_mesh(trimesh.load(raw, force="scene", process=False), folder / "model.glb")
    return trellis_to_unity(actual)


def run_job(kind, request, folder, config=None):
    """Run one job per process. Upstream tools resolve helper scripts against cwd."""
    config = config or PipelineConfig.from_env()
    handlers = {"amodal3r": (config.amodal3r_root, amodal), "voxhammer": (config.voxhammer_root, voxhammer)}
    root, handler = handlers[kind]
    if not root or not root.is_dir():
        raise ValueError(f"Set {kind.upper()}_ROOT to the runtime checkout.")
    request = dict(request)
    for key in ("image", "mask", "parent_glb", "render_cache_dir", *_IMAGE_FILES):
        if request.get(key):
            request[key] = str(Path(request[key]).expanduser().resolve())
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    environment = {name.upper(): str(value) for name in ("hf_home", "torch_home", "u2net_home", "voxhammer_blender")
                   if (value := getattr(config, name))}
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, environment))
        stack.enter_context(patch.object(sys, "path", [str(root), *sys.path]))
        stack.callback(os.chdir, Path.cwd())
        os.chdir(root)
        stack.enter_context(_local_dino(config.dinov2_root))
        coords = handler(request, folder, config)
    (folder / "coords.json").write_text(json.dumps(coords), encoding="utf-8")
    return coords


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", choices=("amodal3r", "voxhammer"))
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    run_job(args.runtime, json.loads(args.request.read_text(encoding="utf-8-sig")), args.request.parent)


if __name__ == "__main__":
    main()
