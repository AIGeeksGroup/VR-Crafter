# VR-Crafter NextPipeline

## 概览 / Overview

**VR-Crafter NextPipeline** 将 Amodal3R 遮挡补全与 VoxHammer 局部编辑打包为独立、零侵入的 3D 推理模块。它可以单独运行，也可以作为 VR-Crafter 的 sidecar 在独立端口提供 HTTP 接口。部署只需启动服务并连接客户端，现有 Unity 工程和后端代码无需改动。

**VR-Crafter NextPipeline** packages Amodal3R occlusion completion and VoxHammer local editing as an independent 3D inference module. Run it standalone or deploy it alongside VR-Crafter as an HTTP sidecar on its own port. The existing Unity project and backend require zero source changes.

两条路径都使用 TRELLIS 的两阶段表示。Amodal3R 以遮挡图和三值掩码补全 3D 资产。图像条件 VoxHammer 将 3D 选区投影至 2D，由 SDXL 生成目标图，再在稀疏结构与结构化潜变量（SLAT）阶段进行局部编辑。ART-DECO 为可选体素细化阶段。

Both paths build on TRELLIS’s two-stage representation. Amodal3R takes an occluded image and a three-value mask. Image-conditioned VoxHammer takes a projected 3D selection and an SDXL edit to guide local changes in sparse structure and structured latents (SLAT). ART-DECO is an optional voxel refinement stage.

![VR-Crafter Next-Pipeline v3 Architecture](docs/architecture-v3.png)

## 双 RTX 3090 实跑结果 / Verified Dual RTX 3090 Results

参考实跑使用双 RTX 3090（每卡 24 GB）。一张卡运行原版 TRELLIS 后端，另一张卡运行基准推理任务。表中数据来自随仓库发布的实跑记录。

The reference setup used two RTX 3090s with 24 GB each. One hosted the original TRELLIS backend while the other handled benchmark inference. Tables report the recorded runs shipped with this repository.

### 1. Amodal3R 3/4 Perspective Occlusion Completion / 斜四分之三视角遮挡补全

Blender 在柔光下生成 512 × 512 透视图与三值掩码，遮挡区域约占原物体轮廓的四分之一。对比图展示无遮挡参考、遮挡输入、掩码及重建的正反斜视图。

Blender renders a 512 × 512 perspective input and a tri-value mask under soft studio lighting. The foreground occluder covers about one quarter of each reference silhouette. The sheet shows the reference, occluded input, mask, and front and back 3/4 views of each reconstruction.

![Amodal3R v2 results for bottle, backpack, and house](docs/amodal3r-v2-results.png)

| 案例 / Case | 遮挡比例 / Occluded | 推理耗时 / Inference | 稀疏体素 / Sparse voxels | 贴图三角面 / Textured faces |
| --- | ---: | ---: | ---: | ---: |
| `bottle-neck` | 25.72% | 25.87 s | 18,527 | 54,834 |
| `backpack-side` | 25.63% | 23.78 s | 19,119 | 65,816 |
| `house-entrance` | 25.63% | 25.62 s | 24,316 | 75,640 |

Input rendering, mesh export and the evaluation sheet are outside the synchronized inference timing. [Amodal3R metrics](benchmarks/amodal3r/summary.json)

### 2. Image-Conditioned VoxHammer 3D Local Editing / 图像条件 3D 局部编辑

同一栋日式木屋由 SDXL 生成两种屋顶目标。纯文本基线可见屋面穿孔和脱节的红棕色阁楼。图像条件结果在五个检查视角中与下檐连续衔接。表中种子为 SDXL 种子，3D 阶段均使用种子 `42`。

Two SDXL roof edits are applied to the same Japanese house. The historical pure-text baseline shows roof holes and a detached red-brown upper roof. The image-conditioned variants show continuous joins to the lower eaves in the five displayed views. Seed labels refer to SDXL, and both image-conditioned 3D runs use seed `42`.

![VoxHammer seed 777 source, text baseline, and image-conditioned comparison](docs/voxhammer-seed777-compare.png)

![VoxHammer seed 123 source, text baseline, and image-conditioned comparison](docs/voxhammer-seed123-compare.png)

| 方案 / Variant | 屋顶结果 / Roof result | 源 → 保留 / 输出体素 / Source → kept / output voxels | 编辑及导出 / Edit & export | 总耗时 / Total |
| --- | --- | ---: | ---: | ---: |
| 升级前 / Pure-text + ART-DECO | 屋面穿孔、阁楼脱节 / Holes and a detached upper roof | — | — | — |
| 升级后 / Image-conditioned `seed777` | 双层飞檐 / Double-tiered roof | 15,855 → 12,056 / 17,132 | 321.477 s | 703.588 s |
| 升级后 / Image-conditioned `seed123` | 单层翘角 / Single tier with upturned corners | 15,855 → 12,056 / 17,517 | 301.132 s | 407.505 s |

The text baseline used a different 3D edit box and included ART-DECO. Seed 777 built the render and feature cache, and seed 123 reused it. The preserved count is the source voxel count outside the edit box. [Seed 777 metrics](benchmarks/voxhammer_img/metrics_seed777.json), [seed 123 metrics](benchmarks/voxhammer_img/metrics_seed123.json)

**3D/2D 掩码配准 / 3D/2D mask co-registration.** 消融实验沿用 seed 777 的投影掩码和目标图，将 3D 编辑盒从 `[6, 10, 37]–[57, 55, 60]` 改为 `[8, 12, 35]–[55, 53, 60]`，山墙与侧檐出现小缺口。调整编辑盒或相机后，应重新投影掩码并生成目标图。

The ablation reused the seed-777 image and original 2D mask with the adjusted box above. Small gaps appeared near the gable and side eaves. Reproject the mask and regenerate the target image whenever the edit box or camera changes. [Ablation commands](benchmarks/voxhammer_img/#co-registration-ablation)

### 3. Voxel-Based Edit v2: Adaptive Projection, Voxel-Shape Guidance & Strict Region Mask / 体素形状引导编辑与严选区掩码

自适应相机（`pipeline/voxel_edit.py` 与 `pipeline/blender_projection.py`）为顶面或任意侧面选区自动选取无遮挡的朝向，由无界面 Blender 生成配准的 `2d_render.png`、`2d_mask.png`、`2d_mask_overlay.png` 和可选的 `2d_voxel_guide.png`。

The adaptive camera (`pipeline/voxel_edit.py` and `pipeline/blender_projection.py`) automatically chooses an unobstructed azimuth and elevation facing the top or arbitrary side selection. Headless Blender renders co-registered `2d_render.png`, `2d_mask.png`, `2d_mask_overlay.png`, and optional `2d_voxel_guide.png`.

编辑支持 64³ 网格中的 `bounds`、任意非矩形 `edit_voxels` 和用户塑形的 `add_voxels`。系统将 `add_voxels` 转为经 Taubin 平滑的泥模引导图，并仅在 2D 掩码内渲染该引导。离线 SDXL-Inpainting 通过 `POST /voxhammer/preview` 生成多种子候选图，经 `GET /jobs/{job_id}/files/{filename}` 查看后，将 `preview_id` 和 `candidate_index` 提交给 `POST /voxhammer/edit`。

Editing accepts `bounds`, arbitrary non-rectangular `edit_voxels`, and user-sculpted `add_voxels` on a 64³ grid. The pipeline converts `add_voxels` to a Taubin-smoothed clay guide rendered within the 2D mask. `POST /voxhammer/preview` generates multi-seed previews with offline SDXL Inpainting. Retrieve the images with `GET /jobs/{job_id}/files/{filename}` and pass `preview_id` and `candidate_index` to `POST /voxhammer/edit`.

严格体积选区掩码 `_region_ss_mask` 封装上游 VoxHammer 的 `ply_to_ss_mask`。`voxel_mask` 将 3D `region` 外的源体素和空白体素都锁为 `0`，`ss_latent_mask`（16³）与 `ss_self_kv_mask` 则将完全位于选区外的块锁为 `0`。在对称背包的单侧水瓶编辑中，上游掩码未锁定的空白区域在对侧生成了 1,184 个体素的伪水瓶，选区外共新增 3,061 个体素。启用严格掩码后，选区外新增与删除降为 **0 / 0**，选区内新增水瓶体素由 **566 增至 1,047**。

The strict volumetric region mask `_region_ss_mask` wraps upstream VoxHammer’s `ply_to_ss_mask`. It locks both preserved source voxels and empty air outside the 3D `region` to `0` in `voxel_mask`, and locks blocks wholly outside the region to `0` in `ss_latent_mask` (16³) and `ss_self_kv_mask`. When adding a bottle to one side of a symmetric backpack, the upstream mask left empty air editable and produced a 1,184-voxel ghost bottle on the opposite side, with 3,061 out-of-region additions in total. The strict mask reduced out-of-region additions and deletions to **0 / 0** and increased in-region bottle additions from **566 to 1,047**.

第一阶段引导消融中，默认的 `2d_only` 得到更干净的建筑轮廓和屋檐。可选的 `2d_plus_soft_init`（`skip_step=4`）使输出体积更贴合原始塑形体素。

In the stage-1 guidance ablation, the default `2d_only` produced cleaner architectural silhouettes and eaves. The opt-in `2d_plus_soft_init` mode (`skip_step=4`) adhered more closely to the raw sculpted volume.

![Exp A: Voxel-Shape-Guided 2-Story Pagoda Watchtower Roof Edit](docs/voxel-edit-v2-house-watchtower.png)

![Exp B: Cross-Asset Non-Rectangular Side Voxel Edit on Backpack (Strict Region Mask)](docs/voxel-edit-v2-backpack-bottle.png)

| 实验 / Experiment | 方案 / Variant | RTX 3090 实跑结果 / Verified RTX 3090 result |
| --- | --- | --- |
| A · `rev0.glb` 屋顶 → 双层日式瞭望塔 / roof → 2-story Japanese watchtower<br>`add_voxels=17,598` · 自适应相机 / Adaptive camera `(40°, 18°)` · SDXL Seed 777 | `2d_only`（默认 / default） | 21,916 顶点 / verts · 43,928 面 / faces。轮廓更干净 / Cleaner silhouette |
| A | `2d_plus_soft_init` (`skip_step=4`) | 24,894 顶点 / verts · 49,979 面 / faces。上层体积更密实 / Denser upper volume |
| B · `backpack_small.glb` 侧面 → 圆柱形保温水瓶 / side → cylindrical thermos bottle<br>`edit_voxels=3,927` · `add_voxels=2,793` · 自适应相机 / Adaptive camera `(-151.6°, 16°)` · SDXL Seed 42 | 上游掩码 / Upstream mask (`2d_only`) | 选区外新增 3,061 个体素，对侧出现伪水瓶 / 3,061 hallucinated out-of-region voxels, including an opposite-side ghost bottle |
| B | 严格选区掩码 / Strict region mask (`2d_only`) | 19,130 → 19,592 体素 / voxels。选区内新增 1,047，选区外新增 0、删除 0 / 1,047 added inside, 0 added outside, 0 removed outside |
| B | 严格选区掩码 / Strict region mask (`2d_plus_soft_init`) | 19,130 → 19,761 体素 / voxels。选区内新增 1,072，选区外新增 0、删除 0 / 1,072 added inside, 0 added outside, 0 removed outside |

### 4. T1 v2.1: Pre-Edit ART-DECO Detailization, Pure Deletion, Fast Preview & Resident Worker / 前置 ART-DECO 细节化、纯删除、快速预览与常驻显存服务

**前置 ART-DECO 粗体素细节化（`artdeco_detailize=true`）。** 泥模引导投影前，按 ART-DECO 论文的方法，将完整物体的粗体素上下文 `(parent - region) | add_voxels` 以 32³ 网格送入 3D CNN（`a_Japanese_palace.ckpt`），将 128³ 输出转回 64³ 后严格裁回 `region`。在 `rev0.glb` 屋顶上，仅用两个粗略的 VR 长方体即可塑出外挑翘檐。SDXL 种子 777 与 T1 VoxHammer 的输出由浅色帐篷状屋顶变为轮廓清晰的三层深灰瓦日式宫殿屋顶。

**Pre-Edit ART-DECO Coarse Voxel Detailizer (`artdeco_detailize=true`).** Following the ART-DECO paper, the pipeline feeds the full-object coarse context `(parent - region) | add_voxels` into the 3D CNN (`a_Japanese_palace.ckpt`) on a 32³ grid. It converts the 128³ output back to 64³ and crops it strictly to `region` before projecting the clay guide. From just two crude rectangular VR boxes on the `rev0.glb` roof, ART-DECO sculpts overhanging, upturned eaves. With SDXL seed 777 and T1 VoxHammer, the edit goes from a pale tent-like roof to a crisp three-tier, dark-gray tiled Japanese palace roof. [ART-DECO paper](https://doi.org/10.1145/3757377.3763877)

**纯删除模式（`edit_operation="delete"`）。** 在 SDXL 重绘前将掩码内像素置为纯白（`strength=0.98`，提示词可选），并用 `_region_ss_mask` 约束 3D 编辑。SDXL 种子 42 移除了 `backpack_small.glb` 侧面突出的卷垫，五个视角均显示切口完整封合。

**Pure Deletion Mode (`edit_operation="delete"`).** The pipeline erases masked pixels to pure white before SDXL inpainting (`strength=0.98`, optional prompt) and constrains the 3D edit with `_region_ss_mask`. The edit with SDXL seed 42 removes the protruding side rolled mat from `backpack_small.glb` and cleanly seals the cut side in all five views.

**常驻 GPU 工作进程（`VRCRAFTER_RESIDENT_WORKER=1`）与快速顶点色预览（`fast_preview=true`）。** 常驻进程跨 HTTP 请求缓存模型，在 `preview2d` 与 `voxhammer` 之间自动将模型卸载到 CPU，并隔离原生 stdout/stderr 日志。每个任务重置 autograd，并调用 `gc.collect()` 与 `torch.cuda.empty_cache()`，消除上游 VoxHammer 的跨任务 autograd 泄漏。

**Resident GPU Worker (`VRCRAFTER_RESIDENT_WORKER=1`) & Fast Vertex-Color Preview (`fast_preview=true`).** The worker keeps models warm across HTTP requests, automatically offloads models to the CPU between `preview2d` and `voxhammer`, and isolates native stdout/stderr logs. Per-job autograd reset, `gc.collect()`, and `torch.cuda.empty_cache()` eliminate upstream VoxHammer’s inter-job autograd leak.

![Exp C: Pre-Edit ART-DECO Coarse Box Detailization & Fast Preview Comparison](docs/voxel-edit-v21-artdeco-palace.png)

![Exp D: Pure Deletion Mode on Backpack Side Rolled Mat](docs/voxel-edit-v21-pure-delete.png)

| 实验 / Experiment | 方案 / Variant | RTX 3090 实跑结果 / Verified RTX 3090 result |
| --- | --- | --- |
| C · SDXL Seed 777 | 原始长方体 / Raw boxes · `expC_raw_3d` | 两个长方体共 20,768 个体素，输出 18,102 个体素 / 20,768 voxels across two boxes, 18,102 output voxels |
| C · SDXL Seed 777 | 前置 ART-DECO / Pre-edit ART-DECO · `expC_artdeco_3d` | 翘檐引导 20,853 个体素，输出 17,608 个体素 / 20,853 guide voxels with upturned eaves, 17,608 output voxels · 前向推理 / Forward pass **<0.1 s** |
| D · SDXL Seed 42 | 纯删除 / Pure deletion · `expD_delete_3d` | 19,130 → 17,944 体素 / voxels。选区内删除 **1,316**，选区外新增 **0**、删除 **0** / **1,316** deleted inside, **0** added and **0** deleted outside |
| HTTP 1 | 冷启动，完整 GLB / Cold start, full GLB | **417.58 s** · **2.74 MB** |
| HTTP 2 | 常驻热运行，完整 GLB / Warm resident, full GLB · `expD_delete_3d` | **290.46 s** · 比冷启动快约 127 s / ~127 s faster than cold |
| HTTP 3 | 常驻热运行，快速预览 / Warm resident, `fast_preview=true` · `expC_artdeco_fast` | **260.17 s** · **1.13 MB** · 比冷启动快 **38%**，保留相同的 **17,608** 个体素并使用高斯 DC 顶点色 / **38%** faster than cold, identical **17,608** voxels with Gaussian DC vertex colors |
| HTTP 1–3 | 每次任务结束后 / After each consecutive job | 显存均为 **7,244 MiB**，泄漏 **0 MiB** / **7,244 MiB** VRAM each, **0 MiB** leak |

### 5. T1 v2.2: Async Progress API, Step Speedup, Auto Delete Camera, Linear Fast Preview & Unity Bridge / 异步进度队列、步数提速、删除自动切线机位、线性快览色彩与 Unity 联调

**轮廓感知的删除自动机位（`choose_delete_camera`）。** 当 `edit_operation="delete"` 且未指定 `camera_azimuth` 时，算法仅用 NumPy 在 360° 范围内评估 12 个方位角，最大化待删除体素在背景前的可见面积，同时避免与保留几何重叠。背包侧面卷垫实验未手动指定角度，也未提供提示词。系统自动选取 `az=90.0°, el=12.0°`，三个种子均完整移除卷垫，包体保持完整。

**Silhouette-Aware Auto Delete Camera (`choose_delete_camera`).** When `edit_operation="delete"` and `camera_azimuth` is omitted, the pure NumPy selector evaluates 12 azimuths around 360° to maximize the deleted voxels’ exposure against the background while avoiding overlap with preserved geometry. With zero manual angle and zero prompt, the backpack rolled-mat preview automatically selected `az=90.0°, el=12.0°`. All three seeds cleanly erased the attachment and left the backpack body intact.

**可配置采样步数（`steps=1..50`，默认 `25`）与实时进度。** 封装 VoxHammer 采样器后，`steps=12` 将第一、第二阶段的去噪耗时各从约 59 s 降至 22 s，三层塔在五个检查视角中的质量几乎一致。任务通过原子更新的 `progress.json` 报告进度（`preparing -> stage1_inverse -> stage1_sample -> stage2_inverse -> stage2_sample -> export -> done`）。

**Configurable Sampling Steps (`steps=1..50`, default `25`) & Live Progress.** The VoxHammer sampler wrapper supports `steps=12`, cutting denoising in each of Stage 1 and Stage 2 from about 59 s to 22 s while preserving virtually identical three-tier pagoda quality across five views. The job atomically updates `progress.json` through `preparing -> stage1_inverse -> stage1_sample -> stage2_inverse -> stage2_sample -> export -> done`.

**线性 `COLOR_0` 快速预览修正。** 在量化为 glTF 2.0 的 `COLOR_0` 顶点色前，按 IEC 61966-2-1 将 TRELLIS 高斯 DC 颜色从 sRGB 转为线性 RGB，消除 Unity `GLTFast` 和 Blender 中预览颜色发白的问题，同时缩短导出时间并减小 GLB 文件。

**Linear `COLOR_0` Fast Preview Fix.** The exporter converts TRELLIS Gaussian DC colors from sRGB to IEC 61966-2-1 linear RGB before glTF 2.0 `COLOR_0` quantization. This removes the washed-out pastel appearance in Unity `GLTFast` and Blender while reducing export time and GLB size.

![Exp E: T1 v2.2 Sampling Step Speedup (25 vs 12) and Linear COLOR_0 Fast Preview Fix](docs/voxel-edit-v22-speed-color.png)

![Exp D Auto-Camera: Zero-Prompt Silhouette-Aware Delete Preview](docs/voxel-edit-v22-auto-delete-cam.png)

| 实验 / Experiment | 方案 / Variant | RTX 3090 实跑结果 / Verified RTX 3090 result |
| --- | --- | --- |
| D · 背包卷垫 / Backpack rolled mat | 自动机位，零手动角度、零提示词 / Auto-camera, zero manual angle and zero prompt | 23,816 个体素，机位选择中位耗时 / voxels, median camera selection **4.74 ms** · `az=90.0°, el=12.0°` · 异步预览 / async preview **57.37 s** · 三个种子均移除卷垫，包体完整 / clean removal with body intact across all 3 seeds |
| E · 三层塔 / Three-tier pagoda | `steps=25` 冷启动 → `steps=12` 热运行，完整 GLB / cold → warm, full GLB | 两阶段去噪各 / denoising per stage **~59 s → 22 s** · 全流程 / total **417.58 s → 299.97 s** · `steps=12` 完整 1024px GLB，**19,277** 个体素，五视角质量几乎一致 / full 1024px GLB, **19,277** voxels, virtually identical quality across five views |
| E · 线性顶点色 / Linear vertex color | `steps=12`，快速预览热运行 / warm fast preview | 导出 / export **~60 s → ~18 s** · GLB **2.74 MB → 1.13–1.18 MB** · 全流程 / total **289.92 s** |
| 连续异步任务 / Consecutive async jobs | 4 次任务 / 4 jobs | 稳定显存 / steady VRAM **7,246 MiB** · 显存泄漏 / VRAM leak **0 MiB** |

## 仓库结构 / Repository Structure

```text
VR-Crafter-NextPipeline/
├── pipeline/                  FastAPI sidecar and model adapters
│   ├── voxel_edit.py          自适应选区投影与预览 / Adaptive selection projection and previews
│   └── blender_projection.py  无界面 Blender 配准渲染 / Headless Blender co-registered rendering
├── benchmarks/
│   ├── amodal3r/              QEM, render, inference, and evaluation
│   └── voxhammer_img/         SDXL inpainting, local editing, and comparison
├── docs/                      Architecture diagram and benchmark sheets
├── unity/
│   └── NextPipelineClient.cs  独立 Unity 异步联调客户端 / Standalone Unity async bridge client (UnityWebRequest + GLTFast)
└── tests/                     Sidecar and pipeline unit tests
```

## 快速开始 / Quick Start

### 安装与环境 / Installation and environment

在仓库根目录执行命令。先安装 sidecar 依赖，再按对应基准文档配置模型运行环境与权重。 / Run commands from the repository root. Install the sidecar dependencies, then configure the model environments and weights using the benchmark guides below.

```bash
python -m pip install -r requirements.txt
```

| 变量 / Variable | 用途 / Purpose |
| --- | --- |
| `AMODAL3R_ROOT` | Amodal3R 源码目录 / Amodal3R checkout |
| `AMODAL3R_PYTHON` | Amodal3R CUDA 环境的解释器 / Python executable in the Amodal3R CUDA environment |
| `VOXHAMMER_ROOT` | VoxHammer 源码目录 / VoxHammer checkout |
| `VOXHAMMER_PYTHON` | VoxHammer CUDA 环境的解释器 / Python executable in the VoxHammer CUDA environment |
| `VOXHAMMER_IMAGE_MODEL` | 本地模型目录或 Hugging Face 模型 ID / Image model directory or Hugging Face repo ID |
| `VOXHAMMER_RENDER_CACHE` | 父版渲染及特征缓存 / Parent render and feature cache directory |
| `VOXHAMMER_BLENDER` | Blender 可执行文件 / Blender executable |
| `SDXL_INPAINT_MODEL` | SDXL 重绘模型的本地目录或 Hugging Face 模型 ID / SDXL Inpainting model directory or Hugging Face repo ID |
| `ARTDECO_CHECKPOINT` | 可选 ART-DECO 权重 / Optional ART-DECO checkpoint |
| `DINOV2_ROOT` | 本地 DINOv2 源码目录 / Local DINOv2 checkout |
| `HF_HOME` | Hugging Face 缓存根目录 / Hugging Face cache root |
| `TORCH_HOME` | PyTorch Hub 缓存根目录 / PyTorch Hub cache root |
| `U2NET_HOME` | 背景移除模型缓存 / Background removal model cache |
| `CUDA_VISIBLE_DEVICES` | 推理进程可见的 GPU / GPUs visible to inference processes |
| `VRCRAFTER_RESIDENT_WORKER` | `1` 启用跨 HTTP 请求的常驻模型缓存，默认 `0` / `1` enables resident model caching across HTTP requests, defaults to `0` |
| `IMAGE_PYTHON` | 为 Blender 图像处理提供 Pillow 的解释器 / Python with Pillow for Blender image processing |

### 启动 FastAPI sidecar / Start the FastAPI sidecar

为所需模型设置源码目录和对应的 CUDA Python 解释器。以下示例假定源码位于 `external/`，两个运行环境位于 `envs/`。 / Configure the checkout and CUDA Python executable for each model you need. These shell examples assume checkouts under `external/` and environments under `envs/`.

```bash
export AMODAL3R_ROOT="$PWD/external/Amodal3R"
export AMODAL3R_PYTHON="$PWD/envs/amodal3r/bin/python"
export VOXHAMMER_ROOT="$PWD/external/VoxHammer"
export VOXHAMMER_PYTHON="$PWD/envs/voxhammer/bin/python"
uvicorn pipeline.server:app --host localhost --port 18088
```

在另一个终端检查状态并提交请求。Amodal3R 示例上传输入文件，VoxHammer 示例使用服务端文件路径。相对路径以 sidecar 的启动目录为准。 / From another terminal, check status and submit requests. The Amodal3R example uploads its inputs. The VoxHammer example uses server-local paths, resolved relative to the sidecar’s startup directory.

```bash
curl -fsS http://localhost:18088/status

curl -fsS http://localhost:18088/amodal3r \
  -F 'image=@work/amodal/inputs/house-entrance/input.png' \
  -F 'mask=@work/amodal/inputs/house-entrance/mask.png'

curl -fsS http://localhost:18088/voxhammer/edit \
  -H 'Content-Type: application/json' \
  -d '{
    "mode": "image",
    "parent_glb": "data/rev0.glb",
    "bounds": [6, 37, 8, 57, 60, 53],
    "src_image": "data/roof/2d_render.png",
    "edit_image": "work/voxhammer/images/2d_edit_seed777.png",
    "mask_image": "data/roof/2d_mask.png"
  }'
```

`bounds` 使用 64³ Unity Y-up 网格中的闭区间 `[xmin, ymin, zmin, xmax, ymax, zmax]`。成功响应包含模型下载路径 `model_url` 和 Unity 体素坐标 `coords`。

`bounds` uses inclusive `[xmin, ymin, zmin, xmax, ymax, zmax]` indices in the 64³ Unity Y-up grid. A successful response includes the GLB download path in `model_url` and Unity voxel coordinates in `coords`.

### 体素编辑预览与提交 / Preview and commit a voxel edit

在 `VOXHAMMER_PYTHON` 对应环境中安装 Diffusers、Transformers、Accelerate 和 PyTorch，并设置 `VOXHAMMER_BLENDER` 与 `SDXL_INPAINT_MODEL`。启用 `HF_HUB_OFFLINE=1` 前需在本地准备模型权重。

Install Diffusers, Transformers, Accelerate, and PyTorch in the environment used by `VOXHAMMER_PYTHON` and configure `VOXHAMMER_BLENDER` and `SDXL_INPAINT_MODEL`. Make the model weights available locally before enabling `HF_HUB_OFFLINE=1`.

向 `/voxhammer/preview` 提交 `parent_glb`、`prompt` 和 Unity 选区。可组合闭区间 `bounds`、`edit_voxels` 和 `add_voxels`，每个体素用整数 XYZ 三元组表示。响应返回投影、掩码、可选泥模引导图、对比拼图和候选图的下载路径。查看候选图后，向 `/voxhammer/edit` 提交相同的 `parent_glb`、返回的 `preview_id` 和从零开始的 `candidate_index`，以复用保存的选区。设置 `voxel_guidance_mode` 为 `2d_plus_soft_init` 可用塑形体素初始化 3D 编辑，该模式的 `skip_step` 默认为 `4`。

Send `parent_glb`, `prompt`, and a Unity selection to `/voxhammer/preview`. Combine inclusive `bounds`, `edit_voxels`, and `add_voxels` as needed, using integer XYZ triples for individual voxels. The response provides download paths for the projection, mask, optional clay guide, comparison grid, and candidate images. After inspecting the candidates, send the same `parent_glb`, the returned `preview_id`, and a zero-based `candidate_index` to `/voxhammer/edit` to reuse the saved selection. Set `voxel_guidance_mode` to `2d_plus_soft_init` to initialize the 3D edit with the sculpted voxels. Its default `skip_step` is `4`.

预览时设置 `artdeco_detailize=true` 可在泥模投影前细化 `add_voxels`，或设置 `edit_operation="delete"` 进行纯删除（`prompt` 可选）。提交编辑时设置 `fast_preview=true` 可快速导出带顶点色的 GLB。

Set `artdeco_detailize=true` in the preview request to refine `add_voxels` before clay guide projection, or set `edit_operation="delete"` for pure deletion (`prompt` is optional). Set `fast_preview=true` in the edit request to export a fast vertex-color GLB.

```bash
base_url=http://localhost:18088
curl -fsS "$base_url/voxhammer/preview" \
  -H 'Content-Type: application/json' \
  -d '{
    "parent_glb": "data/rev0.glb",
    "prompt": "A two-story Japanese watchtower roof with upturned eaves",
    "bounds": [6, 37, 8, 57, 60, 53],
    "seeds": [777, 123]
  }' -o preview.json

grid_url=$(python -c 'import json; print(json.load(open("preview.json"))["grid_url"])')
curl -fsS "$base_url$grid_url" -o candidates_grid.png

preview_id=$(python -c 'import json; print(json.load(open("preview.json"))["preview_id"])')
candidate_index=0
curl -fsS "$base_url/voxhammer/edit" \
  -H 'Content-Type: application/json' \
  -d @- <<JSON
{
  "parent_glb": "data/rev0.glb",
  "preview_id": "$preview_id",
  "candidate_index": $candidate_index,
  "voxel_guidance_mode": "2d_only"
}
JSON
```

### 异步任务与 Unity 联调 / Async Jobs and Unity Integration

`POST /jobs/voxhammer/preview` 与 `POST /jobs/voxhammer/edit` 均返回 `202 Accepted`、`job_id` 和 `status_url`。编辑请求接受 `steps` 和 `fast_preview`。轮询 `GET /jobs/{job_id}/status` 可读取 `queued`、`running`、`succeeded` 或 `failed` 状态，以及 `stage`、`progress` 和 `elapsed_seconds`。成功后从 `result` 获取结果。

`POST /jobs/voxhammer/preview` and `POST /jobs/voxhammer/edit` both return `202 Accepted` with a `job_id` and `status_url`. The edit request accepts `steps` and `fast_preview`. Poll `GET /jobs/{job_id}/status` for `queued`, `running`, `succeeded`, or `failed`, along with `stage`, `progress`, and `elapsed_seconds`. Read `result` once the job succeeds.

将独立客户端复制或引用到已安装 `GLTFast` 的 Unity 工程，在场景中将组件挂到一个 GameObject 上，现有脚本无需改动。设置 `serverUrl` 为 `http://localhost:18088` 并指定 `target`。若 GPU sidecar 运行在远端，使用 SSH 本地端口转发，例如 `ssh -N -L 18088:localhost:18088 gpu-host`，其中 `gpu-host` 为 SSH 主机别名。调用 `CheckStatus` 检查连接，调用 `SubmitPreviewAsync` 获取候选图，再调用 `SubmitEditAsync`，传入同一父模型、`preview_id`、从零开始的候选索引及步数和快速预览选项。`GLTFast` 会将返回的贴图或线性顶点色 GLB 直接加载到 `target` 下。 [unity/NextPipelineClient.cs](unity/NextPipelineClient.cs)

Copy or reference the standalone client in your Unity project with `GLTFast` installed, then attach it to a GameObject in the scene. Existing scripts require no edits. Set `serverUrl` to `http://localhost:18088` and assign `target`. If the GPU sidecar runs remotely, use standard SSH local port forwarding with `ssh -N -L 18088:localhost:18088 gpu-host`, where `gpu-host` is your SSH host alias. Call `CheckStatus` to verify the connection, `SubmitPreviewAsync` to get candidates, and `SubmitEditAsync` with the same parent model, the `preview_id`, the zero-based candidate index, and your sampling step and fast-preview settings. `GLTFast` loads the returned textured or linear vertex-color GLB directly under `target`. [unity/NextPipelineClient.cs](unity/NextPipelineClient.cs)

### 复现实验与运行测试 / Reproduce benchmarks and run tests

- **Amodal3R** · QEM 网格准备、Blender 透视遮挡、CUDA 补全与拼图 / QEM, perspective occlusion, CUDA inference and evaluation. [Amodal3R benchmark](benchmarks/amodal3r/)
- **VoxHammer** · 三维选区投影、SDXL 重绘、局部 3D 编辑与拼图 / Mask projection, SDXL inpainting, local 3D editing and comparison. [VoxHammer benchmark](benchmarks/voxhammer_img/)

```bash
pytest tests -v
```
