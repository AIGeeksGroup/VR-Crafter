# 第一阶段体素集（简化版 5 例）

这个压缩包是 5 张**更简单的示例图**经过 TRELLIS.2 **第一阶段（Structure Generation）** 得到的 sparse structures，供 VR team 加载、编辑后返还给 backend team。**不包含 GLB / 第二阶段结果。**

| # | 图片 | 体素数 | 文件 |
|---|---|---|---|
| 1 | 带盖马克杯 | 27,316 | `voxels/01_mug.json` |
| 2 | 车顶放自行车的轿车 | 14,056 | `voxels/02_car_bike.json` |
| 3 | 红色雨伞 | 6,217 | `voxels/03_umbrella.json` |
| 4 | 圣诞树（挂袜子） | 7,490 | `voxels/04_christmas_tree.json` |
| 5 | 木椅 + 泰迪熊 | 8,490 | `voxels/05_chair_bear.json` |

![原图与第一阶段体素](overview.png)

- 网格：**64 × 64 × 64**
- seed：**42**
- type：`occupied`
- color：`#C8C8C8`
- 生成环境：**2× RTX 3090**，只跑 TRELLIS.2 的 sparse-structure 阶段
- 体素 id 唯一，范围 `0..N-1`；坐标是 Unity 网格索引（`x/y/z` 在 `0..63`，Y 轴朝上）

## JSON 格式

每个文件与 `POST /generate` 的 `response_mode=voxels` 响应结构一致：

```json
{
  "status": "done",
  "response_mode": "voxels",
  "source": "trellis2",
  "stage": 1,
  "seed": 42,
  "grid_size": 64,
  "voxel_count": 27316,
  "image": "01_mug.jpg",
  "voxels": [
    {"x": 32, "y": 0, "z": 30, "type": "occupied", "color": "#C8C8C8", "id": 0}
  ]
}
```

`voxels` 可以直接喂给 Unity 里现有的 `ModelGenerationServerTest_Voxel.CreateVoxel` 数据路径，不需要坐标转换。

## 在 Unity 中加载

1. 把 **Max Voxels** 调到至少 **30,000**（马克杯 27,316；默认 12,000 会截断）。
2. 创建与生成场景一致的 voxel root，然后对每个体素调用：

   ```csharp
   CreateVoxel(id, new Vector3Int(x, y, z), type, color);
   ```

3. 这次只做第一阶段，不要请求 GLB。

## 返还给 backend team

请返还：

- **完整的编辑后体素列表**（同样的 JSON 结构；`id = -1` 表示新增，未出现的已有 id 视为删除）；
- 对应的**原图**和 **seed = 42**；
- **grid size 64**。

backend team 可以调用 `mesh(image, seed, coords)` 为编辑后的体素生成 GLB。这 5 个例子是独立第一阶段脚本生成的，**没有 `generation_id`**；backend team 需要新建 generation 记录，或直接用“原图 + seed”处理。

## 已做的校验

- 每个文件的 `voxel_count` 等于 `voxels` 数组长度；
- 没有重复的 `(x, y, z)` 格子；
- 没有重复 id；
- 所有坐标都在 `[0, 63]` 内。

## 目录结构

```
README.md
overview.png
manifest.json
inputs/          5 张原图
voxels/          5 个 JSON
previews/        每张图的体素预览
```
