# VR-Crafter 桌面版交接

**后续原型已加入套索与中文描述编辑。** 新版接口、局部生成方式、模型配置及验收结果见[轮廓与文字编辑](CONTOUR-TEXT.zh-CN.md)。下文的 52 组对照是长方体版本的基线。

更新于 2026-11-25。项目目标是让创作者从参考图生成三维资产，直接改变局部结构，再检查最终几何是否遵循编辑、区外形状和外观保留多少、每轮需要等多久。桌面鼠标已能完成这一流程。Quest 手柄仍需单独接入三维框选并做真机验收。

## 可运行版本

仓库为 AIGeeksGroup/VR-Crafter，分支为 `feat/trellis2-voxel-editing`。历史分支起点为 `007eb79`，原桌面屋顶、删除、修补的可回退基线为 `ec03552`，新体积编辑及精确位移实现包含在 `7cc8650`。本次提交和实验摘要保存在随交接提供的 Git bundle 中。[项目仓库](https://github.com/AIGeeksGroup/VR-Crafter)

1. 换机时，从收到的 bundle 克隆分支。该文件包含完整 Git 历史。

   ```powershell
   git clone --branch feat/trellis2-voxel-editing .\VR-Crafter-desktop.bundle VR-Crafter
   cd VR-Crafter
   git rev-parse HEAD
   ```

2. 在有权使用的 Linux GPU 机器上按后端说明配置 TRELLIS.2 和权重，从本次版本的 `backend` 启动 FastAPI。实验机器使用 RTX 3090（24 GiB）、本地模型缓存、`TRELLIS2_LOW_VRAM=1`。体积编辑需要 NumPy、SciPy；CPU 本身可以执行窗框、栅格和推拉，但首次图生模型及 AI 候选仍需生成服务。[后端说明](backend/README.md)

3. 使用自己的 SSH 配置转发服务端口。本机交付工程用 8004，服务端监听回环地址 18084。其他机器可自行选择端口，并将同一地址传入下一步。

   ```powershell
   ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8004:127.0.0.1:18084 UCAS_Dual3090
   # 另一个终端
   curl.exe http://127.0.0.1:8004/status
   ```

4. Unity 工程指定 6000.3.15f1。本机实际用 6000.5.2f1、有效的许可证和 PowerShell 7。以下命令从已提交版本创建新的桌面副本，导入依赖，处理已知的 Meta XR 包缓存 API 兼容问题，关闭该副本的 Standalone XR 自动初始化，运行体素编辑回归。目标目录应是新路径。第一次导入的编译失败及修复后的验证日志均保存在副本中。

   ```powershell
   .\tools\Prepare-Desktop.ps1 -Destination E:\UnityDev\VR-Crafter-Delivery -Server http://127.0.0.1:8004
   ```

5. 用 Unity 打开上一步生成的工程和 `Assets/Scenes/SampleScene.unity`，点击 Play。使用场景内的房屋图，或通过 **Choose image** 选 PNG/JPEG。点击 **Get 3D Model**。成功后出现可编辑体素和 GLB。新服务在响应中声明 `volume_patches=true`。本轮未改动公用远端分支。

## 编辑一次侧窗

切换 **View** 到 **Back −Z**。从后方看房屋，在窗户上按住鼠标拖出矩形。**Front slice** 指定切片的绝对网格坐标，**Box depth** 决定从这一层往内选几格。洋红色标出所选体素的投影，包括前表面后方的体素。可从 ±X、±Y、±Z 六个方向操作；每个视图的拖选都定义一个三维轴对齐长方体。旧 **Roof** 工具仍支持一击选取屋顶顶层。

选好后可清除、重选、移动并通过 **Submit Edits** 提交普通结构修订，也可点击 **Delete patch** 直接提交删除。后端保存父版本和三维边界。橙色框表示已保存的缺口。**Keep hole** 结束本次区块操作并保留缺口。要填补时，用样式按钮选下列一项，再点击 **Regenerate here**。

| 样式 | 最终内容与计算方式 |
|---|---|
| AI surface | 用原图、当前体素上下文和新种子调用 TRELLIS.2，细分区内表面并拟合候选的局部几何；从候选 UV 岛移入基础色和金属度/粗糙度贴图。保留原边界和外围材质。这一路仍需要完整候选推理。 |
| Glazed frame | 按选区方向裁切窗框和横竖档，生成接面、金属框及带色釉面板。釉面使用不透明 PBR 材质。 |
| Open grille | 生成框、栅条与孔洞侧壁，移除格内面片，可从孔洞看到下方表面或背景。 |
| Inset 1 cell / Raise 1 cell（样式按钮） | 将切下的表面沿当前视向向内或向外移动一格，保留原材质及 UV，补建连接切口的侧面。靠近选区深度边缘时收限，并有微小的横向收缩给侧壁留出宽度。普通“上移一格 → Submit Edits”仍会做整栋模型的生成式修订。 |

修订返回后，单元中心的面板读数采用 9×9 条沿视向的射线，展示配对位置的深度差中位数。点击 **Inspect mesh** 可在 Scene 视图中隔离新版 GLB。新生成的局部表面会重新采样为可编辑体素，并分配新 ID；后续可在同一 generation 继续编辑。

### 干净检出的侧窗验收

本机交付工程是 `E:/UnityDev/VR-Crafter-Delivery`。测试从新的 Git 检出和空 Library 开始，使用本仓库准备脚本自动导入和运行原有 36 项体素编辑回归。真实服务位于实验服务器的独立目录 `~/vr-crafter-trellis2/volume-desktop-I5WzZ0`。虚拟鼠标在后视图拖选 x=22…29、y=20…27、z=6…15，点击删除再填入新窗框。

| 阶段 | 实测 |
|---|---|
| 图生房屋并回载 | 328.8 秒 |
| 删除并回载 | 14.9 秒，删除 64 个体素 |
| 生成窗框并回载 | 21.8 秒，99 个新体素，区外 20,830 个 ID 和坐标全部保留 |
| 检查最终网格 | Unity 载入 3 个子网格。切口内 443 个原三角面替换成 1,927 个新三角面，新增两种 PBR 材质，95 条接缝边全部匹配 |

该次 generation 为 `70c89286094e4caabdef8e737097e860`。随后以新版窗框所在模型为输入，在其他位置继续编辑并复核区外数据。Unity 编译和鼠标验收使用 6000.5.2f1，6000.3.15f1 是工程指定版本，本机没有单独跑该版本。[实际侧窗修改前后](experiments/desktop-volume/window.png)

同一 generation 的 revision 3–4 又完成一次切除并向外推一格，实测中位移为 +0.995 格，并逐项比对了服务输出和本地算法的索引、材质分组与顶点位置。revision 5–6 在另一侧重新生成 AI 表面与贴图，保留已有窗框；切除和候选生成的接口用时合计 247.1 秒。这两轮通过真实 HTTP 接口执行。[连续修订复核数据](experiments/desktop-volume/continuation.json)

## 实测和限制

四类实际生成的资产是房屋、背包、瓶子和头盔。房屋、背包各测两个种子，共六个初始模型；每个初始模型选择两个部位。48 组可控编辑使用同一套生产几何代码在保存的 GLB 上独立运行，每组都从该模型初版开始。另有 4 组通过真实服务生成 AI 候选，每类物体一组。表内的“位置变化”是从编辑方向观察时，每个选区配对表面采样点的深度差中位数。每格宽度取 8 个像素。[52 组逐项数据](experiments/desktop-volume/measurements.json)

| 条件 | 组数 | 观察结果 |
|---|---:|---|
| 向外一格 | 12 | 各选区中位数 +0.985 至 +1.000 格。各组选区内落在目标 ±0.25 格的采样占比为 67.8%–99.9%。 |
| 向内一格 | 12 | 各选区中位数 −1.008 至 −0.999 格，对应的采样达标率为 80.0%–95.7%。 |
| 换窗框 / 开栅格 | 12 + 12 | 新增框、侧壁和材质组；开孔处会看到后面的几何。因此该处射线深度的大幅变化不能解释为框本身的位移。局部 CPU 计算和写 GLB 约 1–3 秒，不含网络和 Unity 重载。 |
| AI 表面与外观 | 4 | 区内平均 RGB 通道绝对差约 16–77（范围 0–255）。四个成功的服务调用约 205–253 秒，不含最后的 GLB 下载，重试前的失败耗时另计。AI 随机候选适合探索外观和局部细节；精确位移可选择受控样式。 |

所有条件均逐面核对了区外三角形、位置、法线、UV、材质及原有贴图字节；另在编辑视角逐像素对比框外深度、轮廓和基础色。52 组均通过，缺失接缝边数为零。几何测试并不等价于艺术效果评分，也不能证明任意复杂输入均无自交。选区保留跨越边界的三角面，因此粗网格和细碎表面上可能出现不规则边缘。当前支持长方体和列出的生成方式；未实现自由笔刷、文本指令或任意语义替换。

![原始局部、窗框、开孔栅格与 AI 表面对比](experiments/desktop-volume/variants.png)

第一次试用打字机输入时 CuMesh 导出显存不足，该输入未计入 52 组。瓶子生成、头盔 AI 修订和补充种子背包也遇到过显存不足，重试后成功。耗时和精度数据是这些具体资产、部位及机器的结果。旧版整模型修订实验里，“上移一格”曾得到 +0.11、+0.72 和 +1.09 格；它和本轮受控位移使用不同算法。

## 复验命令和代码入口

后端回归在 `backend` 下运行。GPU 单测默认由环境变量控制，实际桌面验收另行连接 TRELLIS.2。完整矩阵会发起真实生成请求；将中间文件保存在参数指定的目录。再次运行时复用已保存的数据。

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
python scripts/run_volume_study.py --server http://127.0.0.1:8004 --out E:/UnityDev/study-replay
```

复验真实鼠标事件路径，在桌面副本关闭时运行以下命令。它用 Unity Input System 的虚拟鼠标驱动真实 UI，打开场景，生成房屋，在后视图框选侧窗、调整深度、清除并重选，删除后生成新窗框并在 Scene 中检查模型。日志结尾应有 `VOLUME_MOUSE PASS`。

```powershell
& 'C:/Program Files/Unity/Hub/Editor/6000.5.2f1/Editor/Unity.exe' -batchmode -projectPath E:/UnityDev/VR-Crafter-Delivery -executeMethod VolumeMouseValidation.Run -logFile E:/UnityDev/volume-mouse.log
```

| 环节 | 入口 |
|---|---|
| 选择视图、框选、切片、样式和按钮 | [RoofPatchDesktopPanel.cs](Assets/Scripts/QuestPro/RoofPatchDesktopPanel.cs) |
| 选区、体素移动及编辑状态 | [QuestVoxelEditor.cs](Assets/Scripts/QuestPro/QuestVoxelEditor.cs) |
| 服务路由、父版本检查、稳定 ID 与修订保存 | [main.py](backend/app/main.py) |
| 区内新结构、候选外观、接面与重新体素化 | [volume_patch.py](backend/app/volume_patch.py) |
| 视向射线、区外精确比较和接缝检查 | [measure_volume.py](backend/scripts/measure_volume.py) |
| 干净检出、编译与鼠标验收 | [Prepare-Desktop.ps1](tools/Prepare-Desktop.ps1) · [VolumeMouseValidation.cs](Assets/Editor/QuestPro/VolumeMouseValidation.cs) |

## 研究依据与仍待验证的部分

TRELLIS 的稀疏结构与细节分阶段生成是项目的主要依据，运行时使用 TRELLIS.2。Amodal3R 是遮挡输入补全的参考；VoxHammer 是局部编辑时保护非编辑区的对照；ART-DECO 提供粗体素交互与细化的参考。后三项均为论文参考，没有作为本轮运行依赖。[TRELLIS](https://arxiv.org/abs/2412.01506) · [TRELLIS.2 代码](https://github.com/microsoft/TRELLIS.2) · [Amodal3R](https://arxiv.org/abs/2503.13439) · [VoxHammer](https://arxiv.org/abs/2508.19247) · [ART-DECO](https://arxiv.org/abs/2505.20431)

本轮未进行 Quest 真机测试。AI 候选推理的延迟和高显存占用仍是交互限制。下一轮研究可比较不同风格目标的语义吻合度、更多图片的成功率、纹理边界观感以及用户完成一次编辑的用时。
