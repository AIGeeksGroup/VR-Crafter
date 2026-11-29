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

## 仓库结构 / Repository Structure

```text
VR-Crafter-NextPipeline/
├── pipeline/                  FastAPI sidecar and model adapters
├── benchmarks/
│   ├── amodal3r/              QEM, render, inference, and evaluation
│   └── voxhammer_img/         SDXL inpainting, local editing, and comparison
├── docs/                      Architecture diagram and benchmark sheets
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
| `ARTDECO_CHECKPOINT` | 可选 ART-DECO 权重 / Optional ART-DECO checkpoint |
| `DINOV2_ROOT` | 本地 DINOv2 源码目录 / Local DINOv2 checkout |
| `HF_HOME` | Hugging Face 缓存根目录 / Hugging Face cache root |
| `TORCH_HOME` | PyTorch Hub 缓存根目录 / PyTorch Hub cache root |
| `U2NET_HOME` | 背景移除模型缓存 / Background removal model cache |
| `CUDA_VISIBLE_DEVICES` | 推理进程可见的 GPU / GPUs visible to inference processes |
| `IMAGE_PYTHON` | 为 Blender 图像处理提供 Pillow 的解释器 / Python with Pillow for Blender image processing |

### 启动 FastAPI sidecar / Start the FastAPI sidecar

为所需模型设置源码目录和对应的 CUDA Python 解释器。以下示例假定源码位于 `external/`，两个运行环境位于 `envs/`。 / Configure the checkout and CUDA Python executable for each model you need. These shell examples assume checkouts under `external/` and environments under `envs/`.

```bash
export AMODAL3R_ROOT="$PWD/external/Amodal3R"
export AMODAL3R_PYTHON="$PWD/envs/amodal3r/bin/python"
export VOXHAMMER_ROOT="$PWD/external/VoxHammer"
export VOXHAMMER_PYTHON="$PWD/envs/voxhammer/bin/python"
uvicorn pipeline.server:app --host 127.0.0.1 --port 18088
```

在另一个终端检查状态并提交请求。Amodal3R 示例上传输入文件，VoxHammer 示例使用服务端文件路径。相对路径以 sidecar 的启动目录为准。 / From another terminal, check status and submit requests. The Amodal3R example uploads its inputs. The VoxHammer example uses server-local paths, resolved relative to the sidecar’s startup directory.

```bash
curl -fsS http://127.0.0.1:18088/status

curl -fsS http://127.0.0.1:18088/amodal3r \
  -F 'image=@work/amodal/inputs/house-entrance/input.png' \
  -F 'mask=@work/amodal/inputs/house-entrance/mask.png'

curl -fsS http://127.0.0.1:18088/voxhammer/edit \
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

### 复现实验与运行测试 / Reproduce benchmarks and run tests

- **Amodal3R** · QEM 网格准备、Blender 透视遮挡、CUDA 补全与拼图 / QEM, perspective occlusion, CUDA inference and evaluation. [Amodal3R benchmark](benchmarks/amodal3r/)
- **VoxHammer** · 三维选区投影、SDXL 重绘、局部 3D 编辑与拼图 / Mask projection, SDXL inpainting, local 3D editing and comparison. [VoxHammer benchmark](benchmarks/voxhammer_img/)

```bash
pytest tests -v
```
