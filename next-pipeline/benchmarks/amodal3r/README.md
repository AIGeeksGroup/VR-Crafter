# Amodal3R · 3/4 Perspective Occlusion Completion

Three controlled occlusions test single-image 3D completion of a bottle neck, a backpack side, and a house entrance. Each row shows the clean reference, the occluded RGB input, the mask visualization, and the reconstructed GLB from front and back 3/4 views.

![Amodal3R v2 occlusion completion results](../../docs/amodal3r-v2-results.png)

The recorded occlusion fractions, CUDA inference times, sparse voxel counts, and mesh sizes are in [summary.json](summary.json).

## Setup

Run the examples from the repository root in a POSIX shell. Put the original textured `bottle.glb` and `backpack.glb` in `data/amodal`, and put the house `rev0.glb` in `data`. The original GLBs and model weights are external inputs. Use the original meshes for the published cases, or substitute your own textured GLBs to exercise the workflow.

- Install Blender 3.6.9, the version used for the reference renders. Set `IMAGE_PYTHON` to a Python executable with Pillow and NumPy if Blender’s Python lacks Pillow. The renderer also accepts `--image-python`.
- Install the mesh preparation dependencies into the Python environment used for QEM. Version 0.2.0 of `fast-simplification` provides the border-preserving API used by this benchmark. [fast-simplification 0.2.0](https://pypi.org/project/fast-simplification/0.2.0/)
- Set up the upstream CUDA environment and activate it for inference. Set `AMODAL3R_ROOT` to the absolute checkout path, or pass `--amodal3r-root`. The upstream Linux setup uses PyTorch 2.4.0 and CUDA 11.8. [Amodal3R setup](https://github.com/Sm0kyWu/Amodal3R#setup)

```bash
python -m pip install numpy scipy Pillow 'trimesh==4.6.13' 'fast-simplification==0.2.0'
export AMODAL3R_ROOT="$PWD/external/Amodal3R"
export IMAGE_PYTHON="$(command -v python)"
```

The default inference checkpoint is `Sm0kyWu/Amodal3R`. Use `--model` for a local model directory or an alternate Hugging Face repo. For offline inference, populate `HF_HOME` with the model and its dependencies, set `DINOV2_ROOT` to a local DINOv2 checkout and place its weights under `$TORCH_HOME/hub/checkpoints`. Then add `--offline`. The runner honors `CUDA_VISIBLE_DEVICES`, and `--gpu` overrides it for a single invocation.

## 1. Prepare the bottle and backpack with QEM

```bash
python benchmarks/amodal3r/shrink_assets.py \
  --source-dir data/amodal --out-dir work/amodal/assets_small
```

The script welds coincident geometry for quadric error metric (QEM) simplification, restores UV and normal seams, embeds the textures, and validates surface area, open edges, Y-up bounds and the GLB round trip. It writes `bottle_small.glb` and `backpack_small.glb`. The house uses the original GLB.

## 2. Render the 3/4 perspective inputs

```bash
blender --background --python-exit-code 1 \
  --python benchmarks/amodal3r/render_inputs.py -- \
  --assets-dir work/amodal/assets_small --house-glb data/rev0.glb \
  --out-dir work/amodal/inputs
```

The default 512 × 512 perspective views use 35° azimuth, 20° elevation, and a 40° horizontal field of view with CPU Cycles and soft studio lighting. The occluder is fitted against the reference silhouette. Each case writes `reference.png`, `input.png`, `mask.png`, `mask_vis.png`, and `case.json`. Occlusion fraction measures the hidden share of the reference silhouette.

The 8-bit mask uses **0 for occluded target**, **188 for visible target**, and **255 for background**. Use `--check-orient` for a reference-only preview. Camera overrides accept `CASE=VALUE` with `--azimuth`, `--elevation`, or `--distance`. If `--house-glb` is omitted, the renderer looks for `house-entrance.glb` under `--assets-dir`.

## 3. Run GPU inference

```bash
python benchmarks/amodal3r/run_amodal.py \
  --in-dir work/amodal/inputs --out-dir work/amodal/reconstructions \
  --seed 42 --ss-steps 25 --slat-steps 25 --ss-cfg 7.5 --slat-cfg 3.0 \
  --simplify 0.92 --texture-size 1024
```

Each case emits the undecimated `geometry.glb`, baked `model.glb`, four Gaussian previews, and `metrics.json`. The output directory also gets a `summary.json`. Timings cover synchronized model inference and exclude export and preview rendering.

## 4. Render and stitch the evaluation sheet

```bash
blender --background --python-exit-code 1 \
  --python benchmarks/amodal3r/render_eval.py -- \
  --in-dir work/amodal/inputs --recon-dir work/amodal/reconstructions \
  --out-dir work/amodal/eval --sheet-out work/amodal/eval/results.png
```

Evaluation reuses each case’s azimuth and elevation, adds an opposing view, and frames the reconstructed mesh independently. The reconstruction lighting uses a neutral `(0.95, 0.95, 0.95, 1)` world at strength `1.15`, exposure `0.0`, and a `5.0` bounce fill. Unlinked Principled inputs use a roughness floor of `0.85` and metallic `0.0`. To evaluate a subset, pass the same `--cases` to the inference and evaluation scripts.
