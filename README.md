# VR-Crafter: An Artistic 3D Editing Workflow in Virtual Reality

紫色暗夜风格的静态研究项目页，无需 npm 或构建步骤，直接打开 `index.html` 即可。

也可以启动本地预览：

```sh
cd /Users/zeyuzhang/VR-Crafter
python3 -m http.server 8000
```

然后访问 <http://localhost:8000>。

## 页面内容

- 首页：居中标题 VR-Crafter 和副标题。
- `video/VR-Crafter_Demo_Videos_1080p/`：House 与 Umbrella 两段完整 demo，可切换。
- 3D 结果查看器（`viewer.js`，three.js r170 本地放在 `assets/vendor/three/`）：可旋转缩放，加载房屋编辑前后的 GLB 及其体素 GLB，以及 stage-1 / stage-1b 的 10 组体素 JSON（附输入图）。

- 研究动机：平面操作 3D 的局限，以及 VR 空间交互的研究方向。
- ART-DECO 桌面交互视频与三组案例（包含来源链接）。
- `video/img-3d-vr.mp4`：image → 3D → AR/VR 编辑 → 再生成的早期原型。
- `video/vr-demo.mp4`：头显内交互录像，以及配套第三人称拍摄方案。

第三人称区域是明确标注的拍摄示意，后续可替换为真实录像。

## 文件

- `index.html`：内容和结构。
- `styles.css`：响应式布局与配色。
- `script.js`：demo 视频切换、案例切换、图片放大、章节导航。
- `viewer.js`：three.js 3D 查看器（GLB 与体素）。
- `assets/`：本地校徽、字体、ART-DECO 素材与视频封面。
- `SOURCES.md`：外部素材来源。

页面不依赖 CDN，素材均通过相对路径引用，可作为静态网站部署。
