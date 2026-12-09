# Standalone Quest 3S voxel editor

The November 30 demo ran as a native Android app on the Quest 3S. A Windows PC built the Unity project and installed the APK over USB with Android Debug Bridge (ADB). After installation, the headset ran the scene, controller input, and voxel editing independently. The PC was used again to retrieve the saved edits and screen recording.

## What the APK contains

- The Unity XR scene and controller-driven voxel editor.
- The original house voxel fixture, `Assets/Resources/PropertyDemoVoxels.json`.
- The precomputed stage-one umbrella, `Assets/Resources/03_umbrella.json`. TRELLIS.2 generated these voxels before packaging. Loading the demo model makes no remote inference request.

## Build, install, and edit

1. Open this standalone source branch in Unity **6000.3.15f1** with Android Build Support, including the SDK, NDK, and OpenJDK. Switch the active platform to Android.
2. Select **VR-Crafter → Build Quest test APK**. The build script packages `Assets/Scenes/SampleScene.unity` and writes `VR-Crafter-Quest-Standalone.apk` at the project root.
3. With developer mode enabled and the Quest authorizing USB debugging, run `adb devices`, then `adb install -r "VR-Crafter-Quest-Standalone.apk"`. Open **VR Crafter Standalone** from the headset app library.
4. Point the controller at **Load House** or **Load Umbrella**. Choose **Move**, **Fill**, **Erase**, or **Add**. Use the grip to select, A/X to clear, and the trigger to apply the selected mode. In Erase, hold the trigger and sweep across voxels to erase a row.
5. Press **Save Edits**. Unity writes a separate `<model>.edits.json` to the app's persistent data directory and increments the local revision. The bundled original stays intact. Loading the same model again restores its saved edits when the source metadata matches.

## Position the controls and model

- Aim either controller at the **white bar below the controls panel** and hold the **index trigger** to grab it. The bar turns cyan. Move your hand in 3D or move that controller's thumbstick forward and back to adjust distance. Release the trigger to place the panel.
- The panel turns and tilts toward the wearer during the grab and after release. Its position stays fixed after release until it is moved or recentered.
- Loading either bundled model places it in front of your current heading. A manually placed controls panel keeps its position when switching models.
- Press **B** or **Y** to bring the workspace and controls back in front of you. The Android build also recenters the player on the Unity floor when it receives a floor tracking-origin change or regains input focus after the Quest system UI.

The December 8 build was installed and launched on a Quest 3S. Grab, rotation, and boundary reset still need a hands-on verification pass. The local APK was packaged with Android release lint skipped after a Gradle cache error.

## Export and backend handoff

Reconnect the headset over USB to export the saved umbrella edits.

```powershell
adb pull "/sdcard/Android/data/com.vrcrafter.standalonedemo/files/03_umbrella.edits.json" .
```

The backend handoff consisted of the original `03_umbrella.jpg`, the unedited `03_umbrella.json`, and the saved `03_umbrella.edits.json`. One recorded run went from **6,217 to 6,174 voxels**. A later saved export contained **6,047 voxels**. The Quest recording was retrieved separately.

The headset demo verified load → edit → local save → export. Live photo upload, TRELLIS.2 inference from the headset, and server-side mesh reconstruction are outside this demo. A future networked build can stay laptop-independent if the Quest can reach the backend directly over Wi-Fi.

See the [Quest Link PC VR notes](README-Quest3S-PCVR.md) for the earlier tethered workflow.
