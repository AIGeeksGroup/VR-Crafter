# 沿轮廓选择与描述生成

桌面原型沿用同一 generation 的修订机制。鼠标画出的轮廓、视向和深度带随删除修订保存。可以保留缺口，也可以预览一个文字方案，再将该方案写入保存的缺口。

## 在 Unity 中试用

1. 打开桌面工程的 SampleScene，进入 Play，点击 **Get 3D Model**。本机交付工程使用 `http://127.0.0.1:8005/generate`。新后端在响应中声明 `contour_design`。
2. 将 **View** 切换到一个正交方向，例如 **Back −Z**，再点击 **Tool: Box** 切换至 **Tool: Lasso**。面板载入当前修订的模型基础色正交图。在图上按住鼠标画轮廓，松手后闭合。青线表示边界，洋红表示选中的体素。每个被圈住的网格列从自身可见层向内取 **Box depth** 格；**Front slice** 可相对调整整条深度带。**Clear selection** 或重新描画均可更改选区。
3. 点 **Describe edit** 输入文字。**Structure** 可试“换成拱形胡桃木窗，配琥珀色玻璃”。点 **Preview** 查看解释与形状示意。规则能识别明确的中英文；更口语的请求会交给配置好的本机 Qwen，只有可验证的结构参数能进入生成。可执行几何包括矩形或拱形的窗与开孔栅格，可指定胡桃木、橡木、黄铜、钢和面板颜色。木框带独立木纹贴图。窗格采用有色釉面材质。
4. 点击 **Structure** 可切换 **Image relief**。输入“象牙白的瓷砖上，一条钴蓝色的锦鲤绕着荷叶游动，传统青花瓷花纹”等图像描述，再点 **Preview**。中文通过本机 Qwen 翻译，SDXL 生成实际图案。英文直接进入图像生成。预览显示用于采样的描述，供用户检查。这个模式将确认的 RGB 图案投射到选区内部，亮度控制有界的浅浮雕。画面中的物体仍是图案，独立实体、动画和任意三维拓扑属于后续能力。
5. 核对选区和预览，点 **Delete patch** 保存缺口，再点 **Apply preview**。改动输入或切换模式后需要重新预览。**Regenerate here** 仍是旧的样式按钮路径。**Inspect mesh** 可查看新版模型。

套索使用 64³ 体素网格上的手绘多边形；它支持凹形和随表面起伏的逐列深度。轮廓边缘会量化到网格，跨过掩码的原三角面留在边界；遮挡物或过浅的深度会使部分图案被遮住。实际形状预览是示意，图案预览则直接作为生成材质使用。

![同一表面的结构与图案编辑](experiments/contour-text/overview.png)

## 服务与复现

TRELLIS.2 的配置沿用[原桌面交接](HANDOFF.zh-CN.md)。本次隔离后端在远端回环端口 18085 监听，本机通过 SSH 转发 8005。GPU 负责初版生成；带参数的拱窗和图案浮雕使用 CPU 将局部结果写回 GLB。`POST /design/preview` 提供结构示意，已提交修订的 `views/{direction}.png` 提供纹理描边底图。

图像预览和口语意图解释使用两个本机回环服务，权重不包含在代码仓库或 Git bundle 中。本机测试使用 RTX 5080、ComfyUI 0.7.0、SDXL checkpoint `waiIllustriousSDXL_v170.safetensors` 和 `Qwen2.5-1.5B-Instruct`。使用自己的 ComfyUI Python 环境、已有权重目录，在两个终端运行：

```powershell
# 终端一，在 ComfyUI 根目录
& $python main.py --listen 127.0.0.1 --port 8190 --disable-all-custom-nodes --disable-api-nodes --disable-auto-launch

# 终端二，在 VR-Crafter/backend（同一 Python 需有 torch、transformers、Pillow、FastAPI 和 uvicorn）
$env:VRCRAFTER_SDXL_CHECKPOINT = 'waiIllustriousSDXL_v170.safetensors'
$env:VRCRAFTER_LANGUAGE_MODEL = 'E:/UnityDev/tmp/vr-contour-qwen15'
$env:OMP_NUM_THREADS = '4'
& $python -m uvicorn prompt_image_service:app --app-dir scripts --host 127.0.0.1 --port 8191
```

`$python` 指向 ComfyUI 所用的 Python 可执行文件。Qwen 权重按本地路径、safetensors 格式加载，其作用是解释结构意图或翻译图案提示。模型可能误解修饰词，请以预览为准。明确结构指令仍可只用 TRELLIS 后端的规则解释器完成。

## 已验收

在 Unity 6000.5.2f1 中通过虚拟鼠标描画带凹口的轮廓，依次完成中文拱窗和自由图案预览、删除与回载，另验证了拒绝无法表示的动画请求。第一块套索选中 145 个体素，同一包围盒中 63 个体素被排除；第二块选中 185 个，排除 75 个。两次修订分别保留了 481,415 和 487,401 个区外三角面，395 和 626 条接缝边均完整。按像素解码比对，第二次嵌入 GLB 的基础色纹理与 Unity 中确认的图案一致。[复核数据](experiments/contour-text/verification.json)

复验鼠标路径使用 `-executeMethod VolumeMouseValidation.Run -contourText`。加 `-interpretBrief` 会改用口语中文及中文图案描述，需要启动本地语言模型和 SDXL。真实服务耗时包括模型加载和网络传输，首张预览通常慢于随后的预览。舍弃方案、重新预览均不递增修订版本。

第二轮也已通过 Unity 回载。用户式描述“想要一扇老教堂那样的窗：顶部是半圆，深褐色的木边，透出蜂蜜一样暖的光”被本地 Qwen 解释为拱形橡木窗、琥珀色面板。这里的橡木是模型提出的具体选择，预览中可见，用户也可改成明确的胡桃木后再试。随后输入中文青花瓷、锦鲤与荷叶描述，确认的图像回载成了新的浮雕材质。本轮输出突出了瓷盘和荷叶，锦鲤主体并不明显；开放式文本的语义命中仍需要人看图确认。
