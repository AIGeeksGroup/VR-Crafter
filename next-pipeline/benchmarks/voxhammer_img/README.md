# VoxHammer · Image-Conditioned Roof Editing

The benchmark starts with a TRELLIS-generated Japanese house (`rev0.glb`). A 3/4 source render and a projected mask guide SDXL inpainting. VoxHammer then uses the original render, edited image, and mask to guide sparse-structure and structured-latent (SLAT) editing inside a 3D roof box. The seed labels below are **SDXL seeds**. VoxHammer uses seed `42` in both runs.

![VoxHammer comparison for SDXL seed 777](../../docs/voxhammer-seed777-compare.png)

![VoxHammer comparison for SDXL seed 123](../../docs/voxhammer-seed123-compare.png)

Seed 777 produces a double-tiered roof and seed 123 produces a single-tiered roof with upturned corners. The published pure-text comparison used TRELLIS-text-large with ART-DECO and a different 3D box. Its detached red-brown upper roof and roof holes are visible in the comparison sheets. The image-conditioned results show continuous roof joins in the displayed views.

## Setup

Run the commands from the repository root in a POSIX shell. Prepare a CUDA Python environment for the upstream VoxHammer/TRELLIS inference dependencies. Install SciPy, Pillow and `filelock` there for the benchmark wrapper. The SDXL step needs a CUDA environment with PyTorch, Pillow, Diffusers, Transformers and Accelerate. The comparison sheets use Blender 3.6.9. [VoxHammer installation](https://github.com/Nelipot-Lee/VoxHammer#installation)

```bash
export VOXHAMMER_ROOT="$PWD/external/VoxHammer"
export VOXHAMMER_IMAGE_MODEL="$PWD/models/voxhammer-trellis-image-large"
export VOXHAMMER_RENDER_CACHE="$PWD/work/voxhammer/render_cache"
export VOXHAMMER_BLENDER="$(command -v blender)"
export IMAGE_PYTHON="$(command -v python)"
```

Use a local checkpoint directory or a compatible Hugging Face repo ID for `VOXHAMMER_IMAGE_MODEL`. An upstream checkout with an in-process `bpy` renderer uses its installed `bpy`, while a renderer that invokes Blender externally can use `VOXHAMMER_BLENDER`. The inpainting and editing commands inherit `CUDA_VISIBLE_DEVICES`. An explicit `--gpu` overrides it for that command.

For offline runs, cache SDXL, TRELLIS and their dependencies in `HF_HOME`, point `DINOV2_ROOT` to a local DINOv2 checkout, and populate `$TORCH_HOME/hub/checkpoints` with the required DINOv2 weights. Cache the background-removal weights in `U2NET_HOME` if your checkout uses them. Pass `--offline` to both GPU scripts.

## 1. Supply a co-registered render and mask

Provide these external inputs to reproduce the recorded asset and camera framing.

| Path | Input |
| --- | --- |
| `data/rev0.glb` | Original, pre-aligned house in the TRELLIS unit cube |
| `data/rev1.glb` | Optional historical pure-text baseline GLB for comparison |
| `data/roof/2d_render.png` | Source RGB render from the original 3/4 camera |
| `data/roof/2d_mask.png` | Grayscale roof mask projected from the same 3D selection and camera |

To prepare a new conditioning pair, use the inclusive TRELLIS `64³` selection from `[6, 10, 37]` through `[57, 55, 60]` for the reference house, or choose a new box for your own asset. In the Z-up TRELLIS frame, each voxel index `i` has center `(i + 0.5) / 64 - 0.5`. For a mesh representing the full box, use `lo / 64 - 0.5` and `(hi + 1) / 64 - 0.5` as the minimum and maximum boundaries on each axis. Export the box in the same asset coordinate convention as the parent GLB.

Render the source and project the box with the same object transform, camera, lens, resolution and crop. Save a matching RGB and grayscale pair with white for the editable region and black elsewhere. For new inputs, the upstream renderer can generate matching `render_XXXX.png` and `mask_XXXX.png` pairs from the source and mask meshes. Select the same frame for both files and copy them to the paths above. The original GLBs and conditioning inputs are external to this repository. [Upstream render and mask workflow](https://github.com/Nelipot-Lee/VoxHammer#step-3--render-and-inpaint-image-condition-pipeline-only)

```bash
# Optional for new inputs. Supply roof_box.glb in the same frame as rev0.glb.
repo="$PWD"
(
  cd "$VOXHAMMER_ROOT"
  python utils/render_rgb_and_mask.py \
    --source_model "$repo/data/rev0.glb" --mask_model "$repo/data/roof_box.glb" \
    --output_dir "$repo/work/voxhammer/projected"
)
```

## 2. Inpaint the roof with SDXL

```bash
python benchmarks/voxhammer_img/gen_2d_edits.py \
  --src-image data/roof/2d_render.png --mask-image data/roof/2d_mask.png \
  --out-dir work/voxhammer/images --seeds 777 123
```

The reference settings use 35 steps, strength 0.95, guidance 8.5, a 4-pixel feather, and the built-in raised tiled roof prompt. The exported image copies the source pixels outside the original mask.

## 3. Run the 3D edit and render the comparison

```bash
run_roof_edit() {
  run_name="$1"
  edit_seed="$2"
  shift 2
  python benchmarks/voxhammer_img/run_voxhammer_img.py \
    --input-glb data/rev0.glb --out-dir "work/voxhammer/$run_name" \
    --src-image data/roof/2d_render.png --mask-image data/roof/2d_mask.png \
    --edit-image "work/voxhammer/images/2d_edit_seed$edit_seed.png" \
    --seed 42 --cfg 5.0 6.0 0.0 3.0 "$@"
}
run_roof_edit run_seed777 777 --box-min 6 10 37 --box-max 57 55 60
run_roof_edit run_seed123 123 --box-min 6 10 37 --box-max 57 55 60

for seed in 777 123; do
  "$VOXHAMMER_BLENDER" --background --python-exit-code 1 \
    --python benchmarks/voxhammer_img/render_compare.py -- \
    --rev0-glb data/rev0.glb --text-glb data/rev1.glb \
    --img-glb "work/voxhammer/run_seed$seed/output.glb" \
    --sheet-out "work/voxhammer/seed$seed-compare.png"
done
```

Omit `--text-glb` if the historical baseline is unavailable. Each edit writes `output.glb`, the conditioning triplet, and `metrics.json`. The first run populates the cache with the 150 parent views and DINOv2 features. The second run can reuse both, as recorded in the checked-in metrics. Use a separate cache directory when the parent GLB changes. [Seed 777 metrics](metrics_seed777.json), [seed 123 metrics](metrics_seed123.json)

## Co-registration ablation

The aligned run used `[6, 10, 37]` through `[57, 55, 60]`. The ablation tightened the box in X/Y and lowered its minimum Z by two cells, using `[8, 12, 35]` through `[55, 53, 60]` with the same seed-777 image and original projected mask. Small gaps appeared near the gable and side eaves. Regenerate the projected mask and the SDXL target whenever the 3D box or conditioning camera changes.

```bash
# Intentionally reuse the original 2D mask and seed-777 edit.
run_roof_edit run_seed777_misaligned 777 --box-min 8 12 35 --box-max 55 53 60
```
