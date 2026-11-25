# Meta Quest Pro：Unity VR 体素交互

工程：本仓库根目录（用 Unity 6000.3.15f1 打开）

使用场景：`Assets/Scenes/SampleScene.unity`

## 在 Editor 用鼠标抬高屋顶

任意位置的长方体选区、侧窗再生成、定量位移、多模型实验与干净检出启动方式见[当前桌面交接](HANDOFF.zh-CN.md)。

1. 让场景的服务地址连通 TRELLIS.2。在没有头显的情况下打开 SampleScene，进入 Play Mode，在 **Game** 视图左上角点击 **Get 3D Model**。
2. 在屋顶俯视图上点击一个有体素的位置。亮度表示高度，洋红色表示选中。以落点为中心的 5×5 格内，每列选取距最高体素不超过两格的现有体素。点击另一处可重选，**Clear selection** 清除高亮。
3. 点击 **Raise 1 cell**，整组选中的体素在本地上移一格。再点击 **Submit Edits** 提交。清除选区只取消选择，已经移动的体素保留当前位置。
4. TRELLIS.2 回载完成后，面板显示最后抬高的目标格在两版网格之间的高度变化（单位为格）。它在同一目标格内用 9×9 个垂直采样点，取两版均有屋顶的位置的高度差中位数。点击 **Inspect mesh** 可在 Scene 视图中单独查看生成网格，退出隔离模式即可恢复其他对象。

如需复测，在首次生成前设置场景生成组件的 **Generation Seed**。`-1` 使用服务器默认值，非负整数指定种子。

### 删除屋顶片区并原位修补

使用包含 `/generations/{generation_id}/patches` 接口的 TRELLIS.2 后端，获取初版模型后在俯视图选择屋顶，核对洋红色选区，再点击 **Delete patch**。这个按钮直接提交一次修订。服务端保存被删体素的 ID、位置、父版本及切口；面板用橙色边框标出保存的区域。可以用 **Inspect mesh** 单独查看有缺口的模型。

- **Regenerate here** 在该处修补。后端以原图、原结构和新种子生成候选网格，再把局部高度细节拟合到切口内部。切口边界固定，区外三角面、UV 和材质沿用原模型。原先删除的体素位置会得到新 ID。
- **Keep hole** 保留当前带缺口的 GLB，并结束这一次区块编辑。之后可以再选其他片区。过往版本的 GLB 仍可通过版本地址取回。

一次修订处理一个屋顶选区。若已上移或另行编辑体素，先点 **Submit Edits** 保存那些改动，再重新选择删除范围。删除后，区块修补与普通的整模型重新生成走不同的接口。当前修补沿用原拓扑和贴图，适用于屋顶的局部表面细节。

## 使用

1. 打开电脑上的 Meta Quest Link / Meta Horizon Link，用 USB Link 或 Air Link 连接 Quest Pro，并在头显中进入 Quest Link。
2. 在 Unity 打开上面的项目与 SampleScene，再点击 **Play**。
3. 用任一手柄的射线指向身前面板的 **Get 3D Model**，按一下食指 **Trigger**。
4. 等待体素模型和 GLB 一起出现，状态栏显示 `Revision 0: {体素数} voxels ready.`。只有 `trellis2` 生成器的 GLB 与体素重叠；`fixture` 生成器显示的是与体素无关的演示 GLB，保持原始尺寸，不会重叠。
5. 用下表的操作编辑体素，再点击 **Submit Edits**；后端返回新版本，GLB 与体素都按新版本重建，状态栏显示 `Revision {n}: {体素数} voxels ready.`。再次点击 Get 3D Model 会用新结果替换当前模型。

GLB 加载失败时，状态栏末尾追加 `GLB failed to load; see Console.`，体素照常显示。

请求超过 Request Timeout Seconds（默认 600 秒）时，状态栏显示 `Request timed out after 600 s; the server may still be working. Wait, then retry.`：后端可能仍在计算，提交的版本可能已经保存。稍等后再点一次 **Submit Edits**。如果后端已经保存了那次提交，它会回复 `Revision {n} is stale; latest is {m}.`，Unity 随即从后端载入最新版本并重建，状态栏显示 `Server already had revision {m}; loaded it. Re-apply edits made since then.`，超时之后做的编辑需要重新做。Get 3D Model 超时后再点会生成一个新的模型。连不上后端时仍显示 `Cannot reach generation server. Start the Python server and retry.`。

请先进入 Quest Link，再点击 Play。如果已在没有头显连接的情况下进入 Play，请停止 Play，连接 Link 后再进入。

## 操作一览

| 输入 | 作用 |
|---|---|
| 射线 + Trigger 指向面板按钮 | 按下按钮（优先于其他操作） |
| **按住 Grip** + 射线扫过体素 | 体素加入选区，显示为洋红色 |
| **A / X** | 清空选区 |
| Trigger（Move / Fill / Erase 模式） | 抓住体素拖动；抓的是选区内的体素就整个选区一起拖，否则只拖这一个。Move 只平移（射线橙色）；Fill 平移并在离开的格子留下副本（绿色）；Erase 删除经过的格子里的其他体素（红色） |
| Trigger（Add 模式） | 在预览方块的位置放置新体素（紫色射线）；按住扫动可连续放置 |
| 面板 **Move / Fill / Erase / Add** | 切换模式，当前模式的按钮为橙色 |
| 面板 **Submit Edits** | 把编辑后的全部体素发给后端，生成新版本；拖动或请求进行中不可用 |
| B / Y、左右摇杆 | 菜单回到视线前方、升降、平移 |

生成的模型里的体素只能通过上面的编辑模式移动，不能再自由拖动；超出 64³ 网格的体素在提交时被排除。请求进行中不能开始拖动或放置，但仍可用 Grip 选择。

## 已设置

- Windows 编辑器启用 OpenXR 自动初始化；Windows 和 Android 均启用 Touch Pro 与 Oculus Touch 手柄配置。
- 沿用项目里的 OVRCameraRig 与图片上传接口。
- 改为点击按钮才发起生成，并显示进度、失败提示和重试状态。
- 每个体素都有独立碰撞体与 Trigger 拖拽组件；松开、丢失追踪或输入焦点时释放。
- SampleScene 的体素边长为 0.015 米，生成数量上限为 65,536。
- 在此电脑的 Unity Play 模式中自动启动 `backend/app/main.py`（fixture 生成器），停止 Play 后停止由 Unity 启动的服务。如果端口已被现有服务使用，则沿用它。

## 生成服务

后端是 `backend/app/main.py`（FastAPI），有两种生成器，由环境变量 `VRCRAFTER_GENERATOR` 选择：

- `fixture`（默认）：返回固定的测试房屋体素和 `backend/models/PropertyDemoModel.glb`，**不会根据上传图片重建 3D 模型**。Unity 在 Play 时自动启动的就是它，只需要 `backend/requirements.txt`。
- `trellis2`：在 Linux GPU 机器上运行 TRELLIS.2，同时返回 64³ 网格上的稀疏体素和对应的 GLB。房屋实验已验证 GPU 生成、体素修订和 Unity 回载。安装与启动步骤见 [backend/README.md](backend/README.md)。

自动启动使用 `backend/.venv/Scripts/python.exe`（存在时）。准备方法：

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

换解释器时，用 **Tools → Quest Pro → Select Python for VR-Crafter Backend** 选择；解释器路径保存在 Unity Editor 偏好中。自动启动只用于 Unity Editor；Android 独立安装包不包含 Python 服务。服务日志位于 `Library/QuestProTestServer/server.log`。

后端接口与错误格式见 [backend/README.md](backend/README.md)，Unity 请求流程见 [backend/UNITY_INTEGRATION.md](backend/UNITY_INTEGRATION.md)。

## 连接 Linux 上的 TRELLIS.2

Unity 和 Quest Link 在 Windows 上，TRELLIS.2 在 Linux 机器上（`10.12.65.139` / `10.243.171.47`）。先在 Windows PowerShell 中确认网络可达，两个地址都试一遍：

```powershell
Test-NetConnection 10.12.65.139 -Port 8000
Test-NetConnection 10.12.65.139 -Port 22
```

Linux 上用 `sudo ufw status` 确认 8000 端口没有被挡住。

| 方案 | Linux 启动 | Unity `Generate Url` | 注意 |
|---|---|---|---|
| A 局域网直连（8000 可达时） | `--host 0.0.0.0` | `http://<可达IP>:8000/generate` | 自动启动随之关闭，连不上时直接报错；端口对整个局域网开放，没有鉴权，只在可信网络使用 |
| B SSH 隧道（只有 22 可达时） | `--host 127.0.0.1` | 不变 | 在 Windows 上执行 `ssh -N -L 8000:127.0.0.1:8000 zicheng@<IP>`。**隧道没建好就进入 Play，Unity 会悄悄启动 fixture**；每次都先在浏览器打开 `/status`，确认 `generator` 为 `trellis2` |

## Inspector 设置

菜单 **Configure VR Voxel Scene** 会把 `Server` 的 Output Mode 重置为 `Both`，把 Request Timeout Seconds 重置为 `600`。TRELLIS.2 的耗时尚未测量，实测之后请重新设置 Request Timeout Seconds（建议取实测最大值的 2 倍），并按需要调整 `Max Voxels`。每次运行 Configure 之后都要检查这两项。

## 验证与限制

已用 Unity 6000.3.15f1 完成编译、真实 Play 模式按钮到 HTTP 服务的生成、失败后重试、旧体素清理，以及自动化拖拽测试。旁边的验证文本记录了具体结果。这些结果早于新增的编辑与版本（revision）代码，不涵盖它们；新代码尚未在 Unity 中运行，见下文校验命令。

头显尚未连接，因此尚未验证真实 Quest Pro 双眼画面、手柄追踪和佩戴时帧率。预览图片来自 Unity 场景渲染，不是头显截图。

## Windows 校验命令

新增的编辑器代码还没有在 Unity 中运行过。在 PowerShell 中把 `$U` 设为 6000.3.15f1 的 `Unity.exe`，`$P` 设为项目路径，并确认 127.0.0.1:8000 上没有别的服务（或者只有 fixture 后端）：

```powershell
& $U -batchmode -quit -projectPath $P -executeMethod QuestProProjectSetup.ConfigureAndValidate -questReport $P\Logs\setup.txt -logFile $P\Logs\setup.log
& $U -batchmode -quit -projectPath $P -executeMethod QuestProPerformanceValidation.RunBatch -questPerformanceReport $P\Logs\perf.txt -logFile $P\Logs\perf.log
& $U -batchmode -quit -projectPath $P -executeMethod QuestProHighlightValidation.RunBatch -questHighlightReport $P\Logs\highlight.txt -logFile $P\Logs\highlight.log
& $U -batchmode -quit -projectPath $P -executeMethod QuestProInputValidation.RunBatch -questInputReport $P\Logs\input.txt -logFile $P\Logs\input.log
& $U -batchmode -quit -projectPath $P -executeMethod QuestVoxelEditorValidation.RunBatch -questEditorReport $P\Logs\editor.txt -logFile $P\Logs\editor.log
& $U -batchmode -projectPath $P -executeMethod QuestProPlayModeValidation.Run -questPlayReport $P\Logs\play.txt -logFile $P\Logs\play.log
```

最后一条没有 `-quit`，会自行退出。预期结果：

- 每个报告只含 `PASS:` 行，每条命令退出码为 0。
- `input.txt` 增加 4 行 `Grip and A/X read correctly for …`。
- `editor.txt` 有 32 行 PASS，最后一行是 `Submit Edits waits for the finished build's own editor`。
- `play.txt` 有 34 行 PASS，以 `The reloaded model submits as revision 3: Revision 3: …` 结尾；倒数第三行是 `A stale submit reloads the server's latest revision: Server already had revision 2; loaded it. …`。
- 失败时把 `Logs\*.log` 和报告文件一并保留。

## 头显中还需确认

- 使用 `trellis2` 时 GLB 和体素重叠，不是镜像；模型正面朝向用户（如果不是，需整体绕 Y 轴旋转映射和 GLB 根节点，见 [backend/UNITY_INTEGRATION.md](backend/UNITY_INTEGRATION.md)）。
- Grip 刷选和 A/X 清空正常；四种模式的射线颜色和按钮高亮正确；Add 的预览方块与实际落点一致。
- Submit Edits 之后 GLB 更新，状态栏显示 `Revision n: … voxels ready.`。
- 把 `Max Voxels` 调小，确认超限提示能显示。
- 大选区连续 Fill 和 Erase 约 20 秒，查看 `Library/QuestProInputDiagnostics.log` 中的平均帧时间和最大帧时间。

若 Play 后没有进入 VR：先检查头显已进入 Quest Link、电脑 Link 应用能识别设备，并确认其为活动 OpenXR 运行时。本次检查时电脑运行时已指向 Meta。

Meta 官方 Link 开发说明：https://developers.meta.com/horizon/documentation/unity/unity-link/
