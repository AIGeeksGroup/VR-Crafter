using UnityEngine;
using UnityEngine.InputSystem;

/// <summary>
/// Desktop-only fallback for the Quest voxel editor: mouse click toggles a voxel,
/// mouse drag paints a spherical selection brush. Automatically added when no HMD is present.
/// </summary>
[DefaultExecutionOrder(110)]
public sealed class QuestVoxelDesktopSelector : MonoBehaviour
{
    [SerializeField, Min(0.005f)] private float brushRadius = 0.04f;
    [SerializeField, Min(1f)] private float dragThresholdPixels = 5f;

    private QuestVoxelEditor editor;
    private Camera viewCamera;
    private bool leftHeld;
    private bool rightHeld;
    private bool brushed;
    private GeneratedVoxel pressedVoxel;
    private Vector2 pressPosition;

    private void Update()
    {
        if (editor == null) editor = QuestVoxelEditor.Active;
        if (editor == null || editor.IsBusy) return;
        if (viewCamera == null)
        {
            viewCamera = Camera.main;
            if (viewCamera == null)
            {
                foreach (Camera camera in FindObjectsByType<Camera>(FindObjectsSortMode.None))
                {
                    if (camera.name == "QuickTest Camera") { viewCamera = camera; break; }
                }
            }
            if (viewCamera == null)
            {
                Camera[] cameras = FindObjectsByType<Camera>(FindObjectsSortMode.None);
                if (cameras.Length > 0) viewCamera = cameras[0];
            }
        }
        if (viewCamera == null) return;

        Mouse mouse = Mouse.current;
        if (mouse == null) return;
        Vector2 pointer = mouse.position.ReadValue();
        float wheel = mouse.scroll.ReadValue().y;
        if (Mathf.Abs(wheel) > 0.01f)
            brushRadius = Mathf.Clamp(brushRadius + Mathf.Sign(wheel) * 0.004f, 0.01f, 0.12f);

        if (mouse.leftButton.wasPressedThisFrame) BeginStroke(pointer);
        if (mouse.rightButton.wasPressedThisFrame) BeginStroke(pointer);

        if (leftHeld)
        {
            if (mouse.leftButton.isPressed) UpdateStroke(pointer, true);
            else EndStroke(true);
        }
        if (rightHeld)
        {
            if (mouse.rightButton.isPressed) UpdateStroke(pointer, false);
            else EndStroke(false);
        }

        if (Keyboard.current != null && Keyboard.current.xKey.wasPressedThisFrame) editor.ClearSelection();
        if (Keyboard.current != null && Keyboard.current.zKey.wasPressedThisFrame &&
            (Keyboard.current.leftCtrlKey.isPressed || Keyboard.current.rightCtrlKey.isPressed))
            editor.UndoSelection();
    }

    private void BeginStroke(Vector2 pointer)
    {
        leftHeld = !leftHeld && Mouse.current.leftButton.isPressed;
        rightHeld = !rightHeld && Mouse.current.rightButton.isPressed;
        if (!leftHeld && !rightHeld) return;
        editor.BeginSelectionStroke();
        brushed = false;
        pressedVoxel = FindVoxel(pointer);
        pressPosition = pointer;
    }

    private void UpdateStroke(Vector2 pointer, bool additive)
    {
        if (brushed == false && (pointer - pressPosition).sqrMagnitude > dragThresholdPixels * dragThresholdPixels)
            brushed = true;
        if (!brushed) return;
        GeneratedVoxel voxel = FindVoxel(pointer);
        if (voxel != null) editor.BrushSelect(voxel.transform.position, brushRadius, additive);
    }

    private void EndStroke(bool toggle)
    {
        if (toggle && !brushed && pressedVoxel != null) editor.ToggleSelection(pressedVoxel);
        editor.EndSelectionStroke();
        leftHeld = false;
        rightHeld = false;
        pressedVoxel = null;
    }

    private GeneratedVoxel FindVoxel(Vector2 screenPoint)
    {
        Ray ray = viewCamera.ScreenPointToRay(screenPoint);
        return editor.FindRayVoxel(ray.origin, ray.direction, 20f);
    }

    private void OnGUI()
    {
        if (GUI.Button(new Rect(16f, 16f, 240f, 46f), "Generate 3D Model")) 
        {
            var generator = FindFirstObjectByType<ModelGenerationServerTest_Voxel>();
            if (generator != null) generator.UploadImageAndGenerate();
        }
        if (GUI.Button(new Rect(264f, 16f, 240f, 46f), "Submit Edited Voxels"))
        {
            var generator = FindFirstObjectByType<ModelGenerationServerTest_Voxel>();
            if (generator != null && generator.CanSubmitEdits) generator.SubmitEdits();
        }
        GUI.Label(new Rect(16f, 68f, 520f, 44f),
            "LMB click: toggle  |  LMB drag: brush add\nRMB drag: brush erase  |  Wheel: size  |  Ctrl+Z: undo");
    }
}
