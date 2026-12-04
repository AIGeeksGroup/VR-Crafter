"""Voxel selection, aligned camera projection and image-conditioned edit previews."""
import json
from itertools import chain
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .config import SDXL_MODEL
from .artdeco import ArtDecoRefiner
from .voxel_mapping import GRID_SIZE, bounds_to_region, trellis_to_unity, unity_to_trellis

NEGATIVE_PROMPT = "distorted geometry, floating parts, extra objects, text, watermark"
DELETE_PROMPT = "clean seamless empty white studio background, neatly finished cut surface"


def _voxelize_parent_trellis(parent_glb, n_samples=60000):
    import numpy as np
    import trimesh

    scene = trimesh.load(parent_glb, force="scene", process=False)
    mesh = scene.to_mesh() if hasattr(scene, "to_mesh") else scene.dump(concatenate=True)
    points, _ = trimesh.sample.sample_surface(mesh, n_samples)
    points = points[:, [0, 2, 1]]
    points[:, 1] *= -1
    cells = np.clip(np.floor((points + 0.5) * GRID_SIZE), 0, GRID_SIZE - 1)
    return set(map(tuple, cells.astype(int).tolist()))


def detailize_voxels_with_artdeco(parent_glb, region_trellis, add_trellis, checkpoint,
                                  threshold=2.0, device="cuda", refiner=None):
    combined = (_voxelize_parent_trellis(parent_glb) - region_trellis) | add_trellis
    refiner = refiner or ArtDecoRefiner(checkpoint, threshold, device)
    refined = refiner.refine(sorted(trellis_to_unity(combined)), surface_only=False)
    return region_trellis.intersection(unity_to_trellis(refined)) or set(add_trellis)


def resolve_voxel_selection(bounds=None, edit_voxels=None, add_voxels=None, dilate_mask=0):
    import numpy as np
    from scipy.ndimage import binary_dilation

    added = set(unity_to_trellis(add_voxels if add_voxels is not None else ()))
    region = added.union(unity_to_trellis(edit_voxels if edit_voxels is not None else ()))
    if bounds is not None:
        region.update(unity_to_trellis(bounds_to_region(bounds)))
    if not region:
        raise ValueError("Supply bounds or a nonempty voxel selection.")
    if type(dilate_mask) is not int or dilate_mask < 0:
        raise ValueError("dilate_mask must be a nonnegative integer.")
    if not dilate_mask:
        return region, added, region.copy()
    grid = np.zeros((GRID_SIZE,) * 3, dtype=bool)
    grid[tuple(zip(*region))] = True
    expanded = binary_dilation(grid, iterations=min(dilate_mask, 3 * (GRID_SIZE - 1)))
    return region, added, set(map(tuple, np.argwhere(expanded).tolist()))


def choose_edit_camera(obj_bounds_min, obj_bounds_max, edit_cells_trellis,
                       azimuth_override=None, elevation_override=None):
    import numpy as np

    center = (np.asarray(obj_bounds_min) + np.asarray(obj_bounds_max)) * 0.5
    cells = edit_cells_trellis if isinstance(edit_cells_trellis, np.ndarray) else list(edit_cells_trellis)
    if not len(cells):
        raise ValueError("An edit camera requires a nonempty selection.")
    edit = (np.mean(cells, axis=0) + 0.5) / GRID_SIZE - 0.5
    dx, dy, dz = edit - center
    horizontal = math.hypot(dx, dy)
    base = math.degrees(math.atan2(dy, dx))
    target = center * 0.75 + edit * 0.25
    azimuth, elevation = base + 28.0, 16.0
    if dz > 0.12 and dz >= 0.75 * horizontal:
        azimuth = base + 30.0 if horizontal > 0.08 else 40.0
        elevation = 18.0
        target = center + [0, 0, 0.06]
    elif dz < -0.15 and -dz >= 0.9 * horizontal:
        elevation = -18.0
    return dict(azimuth_deg=float(azimuth if azimuth_override is None else azimuth_override),
                elevation_deg=float(elevation if elevation_override is None else elevation_override),
                target=target.tolist(), radius=2.05, lens_mm=42.0, resolution=1024)


def choose_delete_camera(obj_bounds_min, obj_bounds_max, parent_cells_trellis,
                         edit_cells_trellis, elevation_override=None):
    import numpy as np

    preserved = parent_cells_trellis - edit_cells_trellis
    if not preserved:
        return choose_edit_camera(obj_bounds_min, obj_bounds_max, edit_cells_trellis,
                                  elevation_override=elevation_override)
    elevation = 12.0 if elevation_override is None else elevation_override
    sin_el, cos_el = math.sin(math.radians(elevation)), math.cos(math.radians(elevation))

    def columns(cells):
        flat = np.fromiter(chain.from_iterable(cells), dtype=np.float64, count=3 * len(cells))
        return flat.reshape(-1, 3).T.copy()

    edit = columns(edit_cells_trellis)
    keep = columns(preserved)
    camera = choose_edit_camera(obj_bounds_min, obj_bounds_max, edit.T)
    # The projected grid spans at most sqrt(3) times the cube edge along
    # either screen axis. Negative flat indices wrap within this map without
    # aliasing because the entire projected footprint is smaller than the map.
    width = math.ceil(math.sqrt(3) * GRID_SIZE) + 1

    def components(coords):
        x, y, z = coords
        return x, y, z * cos_el, z * sin_el

    def depths(coords, sin_az, cos_az):
        x, y, z_up, z_depth = coords
        radial = x * cos_az + y * sin_az
        u = np.rint(y * cos_az - x * sin_az).astype(np.int32)
        v = np.rint(z_up - radial * sin_el).astype(np.int32)
        pixels = u + width * v
        depth = np.full(width * width, -np.inf)
        np.maximum.at(depth, pixels, radial * cos_el + z_depth)
        return depth

    scores, areas = [], []
    edit, keep = components(edit), components(keep)
    for azimuth in range(0, 360, 30):
        angle = math.radians(azimuth)
        direction = math.sin(angle), math.cos(angle)
        front = depths(edit, *direction)
        background = depths(keep, *direction)
        pixels = np.isfinite(front)
        area = np.count_nonzero(pixels)
        clean = np.count_nonzero(pixels & (background == -np.inf))
        visible = np.count_nonzero(pixels & (background <= front))
        scores.append((0.65 * clean + 0.25 * visible) / area)
        areas.append(area)
    best = np.argmax(scores + 0.10 * np.asarray(areas) / max(areas))
    camera.update(azimuth_deg=float(30 * best), elevation_deg=float(elevation))
    return camera


def voxels_to_mesh(cells_trellis, smooth_iters=0):
    import numpy as np
    import trimesh

    cells = np.asarray(list(cells_trellis))
    if not cells.size:
        return trimesh.Trimesh()
    if (cells.ndim != 2 or cells.shape[1] != 3 or cells.dtype.kind not in "iu"
            or cells.min() < 0 or cells.max() >= GRID_SIZE):
        raise ValueError("Expected integer cells inside the voxel grid.")
    grid = np.zeros((GRID_SIZE + 2,) * 3, dtype=bool)
    grid[tuple(cells.T + 1)] = True
    cells = np.argwhere(grid) - 1
    quads = []
    for axis in range(3):
        for sign in (-1, 1):
            normal = np.eye(3, dtype=int)[axis] * sign
            exposed = cells[~grid[tuple((cells + 1 + normal).T)]]
            # The two tangent axes cycle in right-handed order around the normal.
            corners = np.zeros((4, 3), dtype=int)
            corners[:, axis] = int(sign > 0)
            corners[:, (axis + 1) % 3] = [0, 1, 1, 0]
            corners[:, (axis + 2) % 3] = [0, 0, 1, 1]
            quads.append(exposed[:, None, :] + (corners if sign > 0 else corners[::-1]))
    vertices, indices = np.unique(np.concatenate(quads).reshape(-1, 3), axis=0, return_inverse=True)
    faces = indices.reshape(-1, 4)[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    mesh = trimesh.Trimesh(vertices / GRID_SIZE - 0.5, faces, process=False)
    if smooth_iters > 0:
        bounds = mesh.bounds.copy()
        trimesh.smoothing.filter_taubin(mesh, lamb=0.35, nu=0.36, iterations=2 * smooth_iters)
        mesh.vertices = bounds[0] + (mesh.vertices - mesh.bounds[0]) * (
            (bounds[1] - bounds[0]) / mesh.extents)
    return mesh


def _export_y_up(mesh, path):
    mesh.apply_transform([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]])
    mesh.export(path)


def _overlay(source, mask):
    from PIL import Image
    return Image.composite(Image.new("RGB", source.size, "red"), source, mask.point(lambda v: v * 0.4))


def _read_image(path, mode):
    from PIL import Image
    with Image.open(path) as pixels:
        return pixels.convert(mode)


def _parent_trellis_bounds(parent):
    import trimesh

    low, high = trimesh.load(parent, force="scene", process=False).bounds
    return [low[0], -high[2], low[1]], [high[0], -low[2], high[1]]


def render_edit_projection(parent_glb, mask_cells_trellis, add_cells_trellis, out_dir,
                           blender_bin, camera=None, *, edit_cells_trellis=None):
    from PIL import Image

    if not blender_bin:
        raise ValueError("Configure VOXHAMMER_BLENDER for preview rendering.")
    folder = Path(out_dir).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    parent = Path(parent_glb).resolve(strict=True)
    view = {k: v for k, v in (camera or {}).items() if v is not None}
    if not {"azimuth_deg", "elevation_deg", "target", "radius", "lens_mm", "resolution"} <= view.keys():
        cells = mask_cells_trellis if edit_cells_trellis is None else edit_cells_trellis
        view = {**choose_edit_camera(*_parent_trellis_bounds(parent), cells), **view}
    mask_mesh = folder / "mask_volume.glb"
    _export_y_up(voxels_to_mesh(mask_cells_trellis), mask_mesh)
    sculpt = None
    if len(add_cells_trellis):
        sculpt = folder / "sculpt_guide.glb"
        _export_y_up(voxels_to_mesh(add_cells_trellis, smooth_iters=3), sculpt)
    with TemporaryDirectory(dir=folder) as tmp:
        scratch = Path(tmp)
        cfg = scratch / "projection.json"
        cfg.write_text(json.dumps(dict(parent=str(parent), mask=str(mask_mesh),
                                       sculpt=str(sculpt) if sculpt else None, camera=view)), encoding="utf-8")
        env = os.environ.copy()
        for name in ("PYTHONHOME", "PYTHONPATH"):
            env.pop(name, None)
        subprocess.run([str(blender_bin), "--background", "--python-exit-code", "1", "--python",
                        str(Path(__file__).with_name("blender_projection.py").resolve()), "--", str(cfg)],
                       env=env, check=True)

        def on_white(name):
            rgba = _read_image(scratch / name, "RGBA")
            return Image.composite(rgba.convert("RGB"), Image.new("RGB", rgba.size, "white"), rgba.getchannel("A"))

        source = on_white("parent.png")
        mask = _read_image(scratch / "mask.png", "RGBA").getchannel("A").point(lambda a: 255 if a >= 128 else 0)
        source.save(folder / "2d_render.png")
        mask.save(folder / "2d_mask.png")
        _overlay(source, mask).save(folder / "2d_mask_overlay.png")
        if sculpt:
            Image.composite(on_white("clay.png"), source, mask).save(folder / "2d_voxel_guide.png")
    return dict(camera=view, render="2d_render.png", mask="2d_mask.png", mask_overlay="2d_mask_overlay.png",
                guide="2d_voxel_guide.png" if sculpt else None)


def generate_2d_candidates(src_image, mask_image, out_dir, prompt, negative_prompt=NEGATIVE_PROMPT,
                           guide_image=None, seeds=(42, 123, 777), strength=None, guidance_scale=8.5,
                           steps=35, blur_mask=4, inpaint_model=SDXL_MODEL, edit_operation="replace",
                           sdxl_cache=None):
    import torch
    from diffusers import StableDiffusionXLInpaintPipeline
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

    source = _read_image(src_image, "RGB")
    hard = _read_image(mask_image, "L").point(lambda v: 255 if v else 0)
    initial = _read_image(guide_image, "RGB") if guide_image else source
    if source.size != hard.size or initial.size != source.size or not hard.getbbox():
        raise ValueError("Preview images require matching dimensions and a nonempty mask.")
    if edit_operation not in ("replace", "delete"):
        raise ValueError("Unknown edit operation.")
    if edit_operation == "delete" and guide_image is None:
        initial = Image.composite(Image.new("RGB", source.size, "white"), source, hard)
        if strength is None:
            strength = 0.98
    if strength is None:
        strength = 0.82 if guide_image else 0.95
    if not 0 < strength <= 1 or int(steps * strength) < 1:
        raise ValueError("strength and steps must yield at least one denoising step.")
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("Supply at least one seed and use distinct candidate seeds.")
    soft = hard.filter(ImageFilter.GaussianBlur(blur_mask))
    alpha = ImageChops.multiply(soft, hard)
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    load_kwargs = {
        "local_files_only": os.getenv("HF_HUB_OFFLINE") == "1",
        "torch_dtype": torch.float16 if device == "cuda" else torch.float32,
    }
    pipe = None if sdxl_cache is None else sdxl_cache.get(inpaint_model)
    if pipe is None and device == "cuda":
        try:
            pipe = StableDiffusionXLInpaintPipeline.from_pretrained(
                inpaint_model, variant="fp16", **load_kwargs)
        except (OSError, ValueError):
            pipe = StableDiffusionXLInpaintPipeline.from_pretrained(inpaint_model, **load_kwargs)
    elif pipe is None:
        pipe = StableDiffusionXLInpaintPipeline.from_pretrained(inpaint_model, **load_kwargs)
    pipe = pipe.to(device)
    if sdxl_cache is not None:
        sdxl_cache[inpaint_model] = pipe
    panels = []

    def panel(label, pixels):
        panels.append((label, ImageOps.contain(pixels, (256, 256), Image.Resampling.LANCZOS)))

    panel("Source", source)
    panel("Mask Overlay", _overlay(source, hard))
    if guide_image:
        panel("Voxel Guide", initial)
    candidates = []
    with torch.inference_mode():
        for seed in seeds:
            result = pipe(prompt=prompt, negative_prompt=negative_prompt, image=initial, mask_image=soft,
                          strength=strength, guidance_scale=guidance_scale, num_inference_steps=steps,
                          width=source.width, height=source.height,
                          generator=torch.Generator(device=device).manual_seed(seed))
            edited = Image.composite(result.images[0].convert("RGB"), source, alpha)
            filename = f"2d_edit_seed{seed}.png"
            edited.save(folder / filename)
            candidates.append(dict(seed=seed, filename=filename))
            panel(f"Seed {seed}", edited)
    cols = min(4, len(panels))
    grid = Image.new("RGB", (cols * 256, math.ceil(len(panels) / cols) * 284), "white")
    draw = ImageDraw.Draw(grid)
    for i, (label, tile) in enumerate(panels):
        x, y = i % cols * 256, i // cols * 284
        grid.paste(tile, (x + (256 - tile.width) // 2, y))
        draw.text((x + 8, y + 260), label, fill="black")
    grid.save(folder / "candidates_grid.png")
    return candidates


def run_preview_2d(request, folder, config, *, sdxl_cache=None, artdeco_cache=None, progress=None):
    folder = Path(folder)
    operation = request.get("edit_operation", "replace")
    if operation not in ("replace", "delete"):
        raise ValueError("Unknown edit operation.")
    if operation == "delete" and request.get("add_voxels"):
        raise ValueError("Delete operation does not accept add_voxels.")
    prompt = request.get("prompt", DELETE_PROMPT if operation == "delete" else None)
    if not prompt:
        raise ValueError("Supply a preview prompt.")
    region, added, mask = resolve_voxel_selection(request.get("bounds"), request.get("edit_voxels"),
                                                  request.get("add_voxels"), request.get("dilate_mask", 1))
    metadata = {}
    if progress:
        progress("projecting", 0.2)
    if request.get("artdeco_detailize"):
        checkpoint = request.get("artdeco_checkpoint") or config.artdeco_checkpoint
        if not added or not checkpoint or not Path(checkpoint).is_file():
            raise ValueError("ART-DECO detailization requires added voxels and an existing checkpoint.")
        threshold = request.get("artdeco_threshold")
        threshold = config.artdeco_threshold if threshold is None else threshold
        key = (Path(checkpoint).resolve(), threshold)
        device = config.artdeco_device
        refiner = None
        if artdeco_cache is not None:
            if key not in artdeco_cache:
                artdeco_cache[key] = ArtDecoRefiner(*key, device)
            refiner = artdeco_cache[key].to(device)
        metadata.update(raw_add_trellis=sorted(added), artdeco_detailized=True,
                        artdeco_checkpoint=Path(checkpoint).name)
        added = detailize_voxels_with_artdeco(request["parent_glb"], region, added, checkpoint,
                                              threshold, device, refiner)
    camera = dict(azimuth_deg=request.get("camera_azimuth"), elevation_deg=request.get("camera_elevation"))
    if operation == "delete" and camera["azimuth_deg"] is None:
        parent = _voxelize_parent_trellis(request["parent_glb"])
        camera = choose_delete_camera(*_parent_trellis_bounds(request["parent_glb"]), parent, region,
                                      camera["elevation_deg"])
    summary = render_edit_projection(request["parent_glb"], mask, added, folder, config.voxhammer_blender,
                                     camera, edit_cells_trellis=region)
    if progress:
        progress("inpainting", 0.5)
    options = {key: request[key] for key in ("negative_prompt", "seeds", "guidance_scale", "steps") if key in request}
    candidates = generate_2d_candidates(folder / summary["render"], folder / summary["mask"], folder, prompt,
                                        guide_image=folder / summary["guide"] if summary["guide"] else None,
                                        strength=request.get("guide_strength"), inpaint_model=config.sdxl_inpaint_model,
                                        edit_operation=operation, sdxl_cache=sdxl_cache, **options)
    summary.update(metadata)
    summary.update(region_trellis=sorted(region), add_trellis=sorted(added), candidates=candidates,
                   grid="candidates_grid.png", parent_glb=str(Path(request["parent_glb"]).resolve()))
    pending = folder / "preview_meta.tmp"
    pending.write_text(json.dumps(summary), encoding="utf-8")
    pending.replace(folder / "preview_meta.json")
    return summary
