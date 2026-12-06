# NextPipeline Tilt-Brush Voxel Edit Demo (Unity)

Standalone Tilt-Brush-style 3D brush prototype connected to `next-pipeline/` (`POST /jobs/voxhammer/preview` and `POST /jobs/voxhammer/edit`).

## Quick Start (for Demo / Screen Recording)

1. Checkout branch `feat/trellis2-voxel-editing`.
2. Copy `Assets/StreamingAssets/NextPipelineDemo/presets.example.json` to `Assets/StreamingAssets/NextPipelineDemo/presets.json` and fill in the `remote_glb` paths on your `next-pipeline` GPU server (and ensure port `18088` is reachable or forwarded to `http://127.0.0.1:18088`).
3. Open the project in Unity (`6000.3.15f1`), then click the menu:
   **`VR-Crafter → Open Tilt-Brush Demo Scene`**
4. Enter **Play Mode**:
   - **Left-drag**: paint glowing 3D brush strokes (cyan = Add Brush, rose = Erase Brush). Raw voxels are hidden by default.
   - **Right-drag**: orbit camera; **Scroll**: zoom; **Shift + Scroll**: resize brush; **Ctrl+Z**: undo.
   - **Show Hidden 64^3 Voxels (Debug)**: optional toggle to reveal the exact 64³ voxel grid cells rasterized underneath the brush strokes.
   - **1. Generate 2D Preview**: sends the brush's `edit_voxels` / `add_voxels` to headless Blender + SDXL and displays the automatic 3D→2D mask, clay guide, and 3 candidates inside the right drawer.
   - **2. Run 3D Edit**: runs image-conditioned VoxHammer on the chosen seed and automatically loads the edited GLB into the scene (with a live Original / Edited toggle).

## VR Controller Integration

`TiltBrushVoxelPainter` exposes `vrBrushTip` (`Transform`) and public `BeginVrStroke()`, `UpdateVrStroke(Vector3 worldPos)`, and `EndVrStroke()` methods so Quest Pro controller trigger input can drive the exact same glowing brush and hidden 64³ voxelizer without displaying raw voxel cubes.
