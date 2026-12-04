"""Run a reconstruction or edit inside the selected research environment."""
import argparse
from contextlib import ExitStack, contextmanager, redirect_stdout, redirect_stderr
from functools import partial
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil
import sys
import time
import traceback
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .artdeco import ArtDecoRefiner
from .config import PipelineConfig
from .voxel_edit import resolve_voxel_selection, run_preview_2d
from .voxel_mapping import GRID_SIZE, trellis_to_unity, unity_to_trellis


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


def _load_pipeline(factory, model, key, cache):
    pipeline = cache.get(key) if cache is not None else None
    if pipeline is None:
        pipeline = factory.from_pretrained(model)
        if cache is not None:
            cache[key] = pipeline
    pipeline.cuda()
    return pipeline


def amodal(request, folder, config, *, pipeline_cache=None):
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
    pipeline = _load_pipeline(Amodal3RImageTo3DPipeline, config.amodal3r_model,
                              ("amodal3r", config.amodal3r_model), pipeline_cache)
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


def _region_ss_mask(region, device, cross_kv_mask):
    import torch

    voxel_mask = torch.zeros(1, 1, GRID_SIZE, GRID_SIZE, GRID_SIZE, dtype=torch.float32, device=device)
    if region:
        voxel_mask[0, 0][tuple(zip(*region))] = 1.0

    side = GRID_SIZE // 4
    blocks = voxel_mask.reshape(1, 1, side, 4, side, 4, side, 4)
    blocks = blocks.permute(0, 1, 3, 5, 7, 2, 4, 6).reshape(1, 64, side, side, side)
    ss_latent_mask = blocks.any(dim=1, keepdim=True).repeat(1, 8, 1, 1, 1).float()
    ss_self_kv_mask = (ss_latent_mask.reshape(1, 8, -1).permute(0, 2, 1).all(dim=2, keepdim=True)
                       .repeat(1, 1, 1024).reshape(1, 4096, 16, 64).permute(0, 2, 1, 3).contiguous().float())
    return voxel_mask, ss_latent_mask, ss_self_kv_mask, cross_kv_mask


def _edit_inputs(request):
    if not request.get("preview_dir"):
        region, added, _ = resolve_voxel_selection(request.get("bounds"), request.get("edit_voxels"),
                                                    request.get("add_voxels"))
        return request, region, added
    folder = Path(request["preview_dir"])
    meta = json.loads((folder / "preview_meta.json").read_bytes())
    if meta.get("parent_glb") and Path(meta["parent_glb"]).resolve() != Path(request["parent_glb"]).resolve():
        raise ValueError("Preview belongs to a different parent GLB.")
    index = request.get("candidate_index", 0)
    if not 0 <= index < len(meta["candidates"]):
        raise ValueError("candidate_index outside preview candidates.")
    seed = int(meta["candidates"][index]["seed"])
    request = dict(request, src_image=folder / "2d_render.png", mask_image=folder / "2d_mask.png",
                   edit_image=folder / f"2d_edit_seed{seed}.png")
    return request, set(map(tuple, meta["region_trellis"])), set(map(tuple, meta["add_trellis"]))


def _fast_to_glb(app_rep, mesh, simplify=0.95, postprocess_mesh=None):
    import numpy as np
    import trimesh
    from scipy.spatial import cKDTree

    def array(value):
        return value.detach().cpu().numpy() if hasattr(value, "detach") else np.asarray(value)

    vertices, faces = array(mesh.vertices), array(mesh.faces)
    if postprocess_mesh is not None:
        vertices, faces = postprocess_mesh(vertices, faces, simplify=simplify > 0, simplify_ratio=simplify,
                                           fill_holes=False, verbose=False)
    colors = np.tile(np.uint8([180, 180, 180, 255]), (len(vertices), 1))
    xyz = getattr(app_rep, "get_xyz", None)
    features = getattr(app_rep, "get_features", None)
    if xyz is not None and features is not None and len(xyz):
        _, nearest = cKDTree(array(xyz)).query(vertices)
        rgb = array(features[:, 0, :]) * 0.28209479177387814 + 0.5
        rgb = np.clip(rgb[nearest], 0, 1)
        linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
        colors[:, :3] = np.rint(np.clip(linear, 0, 1) * 255).astype(np.uint8)
    vertices = vertices @ np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]])
    return trimesh.Trimesh(vertices, faces, vertex_colors=colors, process=False)


def _write_progress(folder, stage, progress, detail=None):
    pending = folder / "progress.tmp"
    pending.write_text(json.dumps(dict(stage=stage, progress=round(float(progress), 4),
                                       detail=detail)), encoding="utf-8")
    # A simultaneous status read may briefly deny a rename on Windows.
    for attempt in range(6):
        try:
            pending.replace(folder / "progress.json")
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32) or attempt == 5:
                raise
            time.sleep(0.005 * (attempt + 1))


def _configurable_sample(steps, progress):
    import numpy as np
    import torch

    @torch.no_grad()
    def sample(self, model, stage, noise, cond, cfg_strength, latent=None, latent_mask=None,
               kv=None, self_kv_mask=None, cross_kv_mask=None, skip_step=None, noise_init=None,
               is_text=False):
        times = np.linspace(1, 0, steps + 1)
        times = (3 * times / (1 + 2 * times))[skip_step:]
        current = noise
        if noise_init is not None:
            current = noise_init * (1 - times[0]) + torch.randn_like(noise) * times[0]
        inverse = latent_mask is None
        if inverse:
            times = times[::-1]
            latent, kv = {}, {}
        phase = f"stage{stage}_{'inverse' if inverse else 'sample'}"
        start = 0.1 + (stage - 1) * 0.4 + (0 if inverse else 0.2)
        progress(phase, start)
        total = len(times) - 1
        for index, (t_curr, t_prev) in enumerate(zip(times, times[1:]), 1):
            t_latent = t_prev if inverse else t_curr
            if not inverse:
                saved = latent[str(t_latent)]
                if stage == 1:
                    current = current * latent_mask + saved.to(current.device) * (1 - latent_mask)
                else:
                    def rows(coords):
                        matches = (coords[:, None] == latent_mask[None]).all(dim=-1)
                        return matches.float().argmax(0)

                    device = current.coords.device
                    feats = current.feats.clone()
                    feats[rows(current.coords)] = saved.feats.to(device)[rows(saved.coords.to(device))]
                    current = current.replace(feats)
            current = self.sample_once(model, current, t_curr, t_prev, cond, cfg_strength,
                                       kv, self_kv_mask, cross_kv_mask, t_latent, is_text)
            if inverse:
                latent[str(t_latent)] = current.cpu()
            progress(phase, start + 0.2 * index / total, f"{index}/{total}")
        if stage == 2 and not inverse:
            progress("export", 0.9)
        return current, latent, kv

    return sample


def voxhammer(request, folder, config, *, steps: int = 25, fast_preview=False, pipeline_cache=None, artdeco_cache=None):
    steps = request.get("steps", steps)
    if type(steps) is not int or not 1 <= steps <= 50:
        raise ValueError("steps must be an integer from 1 to 50.")
    guidance = request.get("voxel_guidance_mode", "2d_only")
    skip_step = request.get("skip_step", 4 if guidance == "2d_plus_soft_init" else 0)
    if type(skip_step) is not int or not 0 <= skip_step < steps:
        raise ValueError("skip_step must be a nonnegative integer smaller than steps.")
    progress = partial(_write_progress, folder)
    progress("preparing", 0.05)
    import inference as official
    import numpy as np
    import torch
    import trimesh
    import utils3d
    from voxhammer import edit_pipeline

    request, region, added = _edit_inputs(request)
    if guidance not in ("2d_only", "2d_plus_soft_init"):
        raise ValueError("Unknown voxel guidance mode.")
    soft_init = guidance == "2d_plus_soft_init" and bool(added)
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
        key = (config.artdeco_checkpoint, config.artdeco_threshold)
        if artdeco_cache is not None and key in artdeco_cache:
            refiner = artdeco_cache[key].to(config.artdeco_device)
        else:
            refiner = ArtDecoRefiner(*key, config.artdeco_device)
            if artdeco_cache is not None:
                artdeco_cache[key] = refiner
    render = folder / "render"
    _prepare_render(official, request["parent_glb"], render,
                    request.get("render_cache_dir") or config.voxhammer_render_cache)
    native = edit_pipeline.ply_to_coords(str(render / "voxels.ply")).cpu().tolist()
    occupied = set(map(tuple, native))
    if not occupied.difference(region) or not (added or occupied.intersection(region)):
        raise ValueError("Select part of the rendered surface or add voxels while retaining source geometry.")
    utils3d.io.write_ply(str(render / "voxels_delete.ply"), (np.asarray(sorted(region)) + 0.5) / GRID_SIZE - 0.5)

    denoise = edit_pipeline.sample_sparse_structure_denoise
    orig_ply_to_ss_mask = edit_pipeline.ply_to_ss_mask
    actual = []

    def region_mask(coords_preserve, pre_mask):
        orig_voxel_mask, _, _, cross_kv_mask = orig_ply_to_ss_mask(coords_preserve, pre_mask)
        return _region_ss_mask(region, orig_voxel_mask.device, cross_kv_mask)

    def guide_encoder_input(module, inputs):
        guide = inputs[0].clone()
        guide[0, 0][tuple(zip(*region))] = 0
        guide[0, 0][tuple(zip(*added))] = 1
        return (guide, *inputs[1:])

    def sparse_target(*args, **kwargs):
        with ExitStack() as hooks:
            if soft_init:
                encoder = pipeline.models["sparse_structure_encoder"]
                hooks.enter_context(encoder.register_forward_pre_hook(guide_encoder_input))
            result = denoise(*args, **kwargs)
        if is_text or override:
            _outer_shell(result, region, refiner)
        else:
            _remove_floating_islands(result, region)
        actual[:] = torch.nonzero(result[0, 0] > 0).cpu().tolist()
        return result

    seed = request.get("seed", 42)
    _seed_job(seed)
    pipeline = _load_pipeline(Pipeline, model, (mode, model), pipeline_cache)
    if pipeline_cache is not None:
        # Loading weights can consume RNG state on the first use of a resident model.
        _seed_job(seed)
    with TemporaryDirectory(dir=folder) as tmp, ExitStack() as stack:
        stack.enter_context(patch.object(edit_pipeline.InversionFlowEulerGuidanceIntervalSampler,
                                         "sample", _configurable_sample(steps, progress)))
        if request.get("fast_preview", fast_preview) is True:
            post = edit_pipeline.postprocessing_utils
            simplify_mesh = post.postprocess_mesh

            def fast_glb(app_rep, mesh, simplify=0.95, **kwargs):
                return _fast_to_glb(app_rep, mesh, simplify, simplify_mesh)

            stack.enter_context(patch.object(post, "to_glb", fast_glb))
        stack.enter_context(patch.object(edit_pipeline, "torch", TripletTorch()))
        stack.enter_context(patch.object(edit_pipeline, "ply_to_ss_mask", region_mask))
        stack.enter_context(patch.object(edit_pipeline, "sample_sparse_structure_denoise", sparse_target))
        raw = Path(tmp) / "edited.glb"
        grad_enabled = torch.is_grad_enabled()
        stack.callback(torch.set_grad_enabled, grad_enabled)
        torch.set_grad_enabled(False)
        official.run_3d_editing(
            pipeline, str(render), str(raw), str(conditioning), is_text=is_text,
            source_prompt=request["source_prompt"] if is_text else "",
            target_prompt=request["target_prompt"] if is_text else "",
            cfg=cfg, re_init=soft_init, skip_step=skip_step if soft_init or "skip_step" in request else 0,
        )
        if not actual:
            raise RuntimeError("VoxHammer returned no edited sparse structure.")
        export_mesh(trimesh.load(raw, force="scene", process=False), folder / "model.glb")
        progress("export", 0.98)
    return trellis_to_unity(actual)


def _seed_job(seed):
    import numpy as np
    import torch

    random.seed(seed)
    np.random.seed(seed % 2**32)
    torch.manual_seed(seed)


def _resident_options(kind, request, config, cache):
    """Evict inactive weights before the handler loads or activates its models."""
    import torch

    pipelines = cache.setdefault("pipelines", {})
    sdxl = cache.setdefault("sdxl", {})
    artdeco = cache.setdefault("artdeco", {})
    mode = request.get("mode", "image")
    active_pipeline = None
    if kind == "voxhammer":
        active_pipeline = (mode, getattr(config, f"voxhammer_{mode}_model"))
    elif kind == "amodal3r":
        active_pipeline = (kind, config.amodal3r_model)
    active_sdxl = config.sdxl_inpaint_model if kind == "preview2d" else None
    checkpoint = config.artdeco_checkpoint
    threshold = config.artdeco_threshold
    if kind == "preview2d":
        checkpoint = (request.get("artdeco_checkpoint") or checkpoint) if request.get("artdeco_detailize") else None
        if request.get("artdeco_threshold") is not None:
            threshold = request["artdeco_threshold"]
    elif mode != "text" and not request.get("use_artdeco_override"):
        checkpoint = None
    active_refiner = (Path(checkpoint).resolve(), threshold) if checkpoint else None
    for models, active in ((pipelines, active_pipeline), (sdxl, active_sdxl), (artdeco, active_refiner)):
        for key, model in models.items():
            if key != active:
                model.to("cpu")
    torch.cuda.empty_cache()
    if kind == "preview2d":
        return dict(sdxl_cache=sdxl, artdeco_cache=artdeco)
    if kind == "voxhammer":
        return dict(pipeline_cache=pipelines, artdeco_cache=artdeco)
    return dict(pipeline_cache=pipelines)


def run_job(kind, request, folder, config=None, *, model_cache=None):
    """Scope upstream imports, relative paths and patches to this job."""
    config = config or PipelineConfig.from_env()
    handlers = {"amodal3r": (config.amodal3r_root, amodal), "voxhammer": (config.voxhammer_root, voxhammer),
                "preview2d": (None, run_preview_2d)}
    root, handler = handlers[kind]
    if kind != "preview2d" and (not root or not root.is_dir()):
        raise ValueError(f"Set {kind.upper()}_ROOT to the runtime checkout.")
    request = dict(request)
    for key in ("image", "mask", "parent_glb", "preview_dir", "render_cache_dir", *_IMAGE_FILES):
        if request.get(key):
            request[key] = str(Path(request[key]).expanduser().resolve())
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    environment = {name.upper(): str(value) for name in ("hf_home", "torch_home", "u2net_home", "voxhammer_blender")
                   if (value := getattr(config, name))}
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, environment))
        options = {}
        if model_cache is not None:
            _seed_job(request.get("seed", 42))
            options = _resident_options(kind, request, config, model_cache)
        if kind == "preview2d":
            result = handler(request, folder, config, progress=partial(_write_progress, folder), **options)
            _write_progress(folder, "done", 1)
            return result
        stack.enter_context(patch.object(sys, "path", [str(root), *sys.path]))
        stack.callback(os.chdir, Path.cwd())
        os.chdir(root)
        stack.enter_context(_local_dino(config.dinov2_root))
        coords = handler(request, folder, config, **options)
    (folder / "coords.json").write_text(json.dumps(coords), encoding="utf-8")
    if kind == "voxhammer":
        _write_progress(folder, "done", 1)
    return coords


def _serve_loop(runtime, jobs, protocol):
    model_cache = {}
    for line in jobs:
        try:
            job = json.loads(line)
            request_file = Path(job["request_file"])
            kind = job["kind"]
            if kind != runtime and not (runtime == "voxhammer" and kind == "preview2d"):
                raise ValueError(f"Unexpected job kind for {runtime}.")
            with (request_file.parent / "worker.log").open("a", encoding="utf-8") as log:
                with redirect_stdout(log), redirect_stderr(log):
                    try:
                        with _native_log(log):
                            request = json.loads(request_file.read_bytes().decode("utf-8-sig"))
                            run_job(kind, request, request_file.parent, model_cache=model_cache)
                    except Exception:
                        traceback.print_exc(file=log)
                        raise
            result = {"ok": True}
        except Exception as exc:
            result = {"ok": False, "error": str(exc)}
        finally:
            gc.collect()
            torch = sys.modules.get("torch")
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
        protocol.write(json.dumps(result) + "\n")
        protocol.flush()


@contextmanager
def _native_log(log):
    # Native extensions use CRT descriptors. Windows subprocesses inherit Win32 handles.
    with ExitStack() as stack:
        if os.name == "nt":
            stack.callback(_sync_windows_std_handles)
        for fd in (1, 2):
            saved = os.dup(fd)
            stack.callback(os.close, saved)
            stack.callback(os.dup2, saved, fd)
            os.dup2(log.fileno(), fd)
        if os.name == "nt":
            _sync_windows_std_handles()
        yield


def _sync_windows_std_handles():
    import ctypes
    import msvcrt
    from ctypes import wintypes

    set_handle = ctypes.windll.kernel32.SetStdHandle
    set_handle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
    for fd, stream in ((1, -11), (2, -12)):
        if not set_handle(stream, msvcrt.get_osfhandle(fd)):
            raise ctypes.WinError()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", choices=("amodal3r", "voxhammer", "preview2d", "serve"))
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    if args.runtime == "serve":
        runtime = str(args.request)
        if runtime not in ("voxhammer", "amodal3r"):
            parser.error("serve requires voxhammer or amodal3r")
        # Keep the protocol pipe private, including between jobs and at interpreter shutdown.
        with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as protocol:
            os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
            if os.name == "nt":
                _sync_windows_std_handles()
            _serve_loop(runtime, sys.stdin, protocol)
        return
    run_job(args.runtime, json.loads(args.request.read_text(encoding="utf-8-sig")), args.request.parent)


if __name__ == "__main__":
    main()
