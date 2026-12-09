# VR-Crafter: Artistic 3D Generation Workflow with Virtual Reality

## Standalone Quest 3S

The native Android build runs on the Quest 3S after a one-time USB install using Android Debug Bridge (ADB). The APK bundles the original house voxel fixture and a precomputed TRELLIS.2 umbrella. Load either model, edit it with the Quest controllers, and save a separate voxel JSON on the headset. The demo runs without a connected PC, Quest Link, or a live inference server.

The November 30 umbrella demo verified loading, editing, saving, and exporting. The backend handoff included the input photo and the original and edited voxel JSON. See the [standalone source and build guide](https://github.com/AIGeeksGroup/VR-Crafter/blob/codex/quest3s-standalone/README-Quest3S-Standalone.md) for setup, controls, and export details.

The December 8 update adds a white grab bar below the controls. Hold the index trigger on the bar to move the panel in 3D. The panel faces the wearer during and after the grab, and bundled models load in front of the wearer. The APK was installed and launched on a Quest 3S. Hands-on testing of the new panel and recenter behavior is pending.

## Quest 3S PC VR

See [Quest 3S + Quest Link: Windows PC VR voxel editing](README-Quest3S-PCVR.md) for the offline house workflow, controls, verification status, and the 2026-11-05 session update.
