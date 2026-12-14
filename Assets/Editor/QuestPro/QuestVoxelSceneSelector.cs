#if UNITY_EDITOR
using UnityEditor;
using UnityEngine;

/// <summary>
/// Scene-view mouse editing for generated voxels while Play Mode is running.
/// Left click toggles, left drag paints the selection brush, Shift+left drag erases.
/// </summary>
[InitializeOnLoad]
public static class QuestVoxelSceneSelector
{
    private static bool enabled = true;
    private static bool dragging;
    private static bool brushed;
    private static GeneratedVoxel pressedVoxel;
    private static Vector2 pressPosition;
    private static float brushRadius = 0.04f;

    static QuestVoxelSceneSelector()
    {
        SceneView.duringSceneGui += OnSceneGui;
    }

    [MenuItem("Tools/Quest Voxel/Enable Scene Mouse Editing")]
    private static void Enable()
    {
        enabled = true;
        SceneView.RepaintAll();
        Debug.Log("[QuestVoxelScene] Scene mouse editing enabled");
    }

    [MenuItem("Tools/Quest Voxel/Disable Scene Mouse Editing")]
    private static void Disable()
    {
        enabled = false;
        SceneView.RepaintAll();
        Debug.Log("[QuestVoxelScene] Scene mouse editing disabled");
    }

    [MenuItem("Tools/Quest Voxel/Toggle Center Voxel")]
    private static void ToggleCenterVoxel()
    {
        QuestVoxelEditor editor = QuestVoxelEditor.Active;
        if (editor == null)
        {
            Debug.LogWarning("[QuestVoxelScene] No active voxel editor. Enter Play first.");
            return;
        }
        GeneratedVoxel voxel = CenterVoxel(SceneView.lastActiveSceneView, editor);
        if (voxel == null)
        {
            Debug.LogWarning("[QuestVoxelScene] No voxel under Scene view center.");
            return;
        }
        editor.BeginSelectionStroke();
        editor.ToggleSelection(voxel);
        editor.EndSelectionStroke();
        Debug.Log("[QuestVoxelScene] menu toggled " + voxel.name);
    }

    [MenuItem("Tools/Quest Voxel/Brush Center Voxel")]
    private static void BrushCenterVoxel()
    {
        QuestVoxelEditor editor = QuestVoxelEditor.Active;
        if (editor == null)
        {
            Debug.LogWarning("[QuestVoxelScene] No active voxel editor. Enter Play first.");
            return;
        }
        GeneratedVoxel voxel = CenterVoxel(SceneView.lastActiveSceneView, editor);
        if (voxel == null)
        {
            Debug.LogWarning("[QuestVoxelScene] No voxel under Scene view center.");
            return;
        }
        editor.BeginSelectionStroke();
        editor.BrushSelect(voxel.transform.position, brushRadius, true);
        editor.EndSelectionStroke();
        Debug.Log("[QuestVoxelScene] menu brushed " + voxel.name);
    }

    [MenuItem("Tools/Quest Voxel/Brush Size +")]
    private static void BrushSizeUp()
    {
        brushRadius = Mathf.Min(0.15f, brushRadius + 0.005f);
        Debug.Log("[QuestVoxelScene] brush radius=" + brushRadius.ToString("0.000"));
    }

    [MenuItem("Tools/Quest Voxel/Brush Size -")]
    private static void BrushSizeDown()
    {
        brushRadius = Mathf.Max(0.01f, brushRadius - 0.005f);
        Debug.Log("[QuestVoxelScene] brush radius=" + brushRadius.ToString("0.000"));
    }

    [MenuItem("Tools/Quest Voxel/Erase Selected Voxels")]
    private static void EraseSelectedVoxels()
    {
        QuestVoxelEditor editor = QuestVoxelEditor.Active;
        if (editor == null)
        {
            Debug.LogWarning("[QuestVoxelScene] No active voxel editor. Enter Play first.");
            return;
        }
        int erased = editor.EraseSelected();
        Debug.Log("[QuestVoxelScene] erased selected=" + erased);
    }

    private static void OnSceneGui(SceneView view)
    {
        Handles.BeginGUI();
        GUI.Label(new Rect(8f, 8f, 420f, 22f),
            enabled ? $"Scene voxel edit: ON | K toggle  L brush  size={brushRadius:0.000}" : "Scene voxel edit: OFF",
            EditorStyles.helpBox);
        Handles.EndGUI();
        if (!enabled) return;
        QuestVoxelEditor editor = QuestVoxelEditor.Active;
        if (editor == null || editor.IsBusy) return;
        Event e = Event.current;
        if (e == null) return;
        // Keep Alt+left / Alt+right available for Scene navigation.
        if (e.alt) return;

        if (e.type == EventType.MouseDown && (e.button == 0 || e.button == 1 || e.button == 2))
        {
            Ray ray = HandleUtility.GUIPointToWorldRay(e.mousePosition);
            pressedVoxel = editor.FindRayVoxel(ray.origin, ray.direction, 50f);
            if (pressedVoxel == null) return;
            Debug.Log("[QuestVoxelScene] hit " + pressedVoxel.name);
            if (e.shift)
            {
                editor.EraseVoxel(pressedVoxel);
                Debug.Log("[QuestVoxelScene] erased " + pressedVoxel.name + ", selected=" + editor.SelectionCount);
                e.Use();
                return;
            }
            editor.BeginSelectionStroke();
            dragging = true;
            brushed = false;
            pressPosition = e.mousePosition;
            e.Use();
            return;
        }

        if (e.type == EventType.MouseDrag && dragging)
        {
            if (!brushed && (e.mousePosition - pressPosition).sqrMagnitude > 16f) brushed = true;
            if (brushed)
            {
                Ray ray = HandleUtility.GUIPointToWorldRay(e.mousePosition);
                GeneratedVoxel voxel = editor.FindRayVoxel(ray.origin, ray.direction, 50f);
                if (voxel != null) editor.BrushSelect(voxel.transform.position, brushRadius, !e.shift);
            }
            e.Use();
            return;
        }

        if (e.type == EventType.MouseUp && dragging)
        {
            if (!brushed && pressedVoxel != null)
            {
                editor.ToggleSelection(pressedVoxel);
                Debug.Log($"[QuestVoxelScene] toggled {pressedVoxel.name}, selected={editor.SelectionCount}");
            }
            else if (brushed)
            {
                Debug.Log($"[QuestVoxelScene] brushed, selected={editor.SelectionCount}");
            }
            editor.EndSelectionStroke();
            dragging = false;
            pressedVoxel = null;
            e.Use();
            return;
        }

        if (e.type == EventType.KeyDown)
        {
            if (e.keyCode == KeyCode.K || e.keyCode == KeyCode.E)
            {
                GeneratedVoxel voxel = CenterVoxel(view, editor);
                if (voxel != null)
                {
                    editor.BeginSelectionStroke();
                    editor.ToggleSelection(voxel);
                    editor.EndSelectionStroke();
                    Debug.Log("[QuestVoxelScene] key K toggled " + voxel.name);
                }
                e.Use();
            }
            else if (e.keyCode == KeyCode.L || e.keyCode == KeyCode.B)
            {
                GeneratedVoxel voxel = CenterVoxel(view, editor);
                if (voxel != null)
                {
                    editor.BeginSelectionStroke();
                    editor.BrushSelect(voxel.transform.position, brushRadius, true);
                    editor.EndSelectionStroke();
                    Debug.Log("[QuestVoxelScene] key L brushed " + voxel.name);
                }
                e.Use();
            }
            else if (e.keyCode == KeyCode.X) { editor.ClearSelection(); e.Use(); }
            else if (e.keyCode == KeyCode.Delete || e.keyCode == KeyCode.Backspace)
            {
                int erased = editor.EraseSelected();
                Debug.Log("[QuestVoxelScene] erased selected=" + erased);
                e.Use();
            }
            else if (e.keyCode == KeyCode.Z && (e.modifiers & EventModifiers.Control) != 0)
            {
                editor.UndoSelection();
                e.Use();
            }
            else if (e.keyCode == KeyCode.LeftBracket) { brushRadius = Mathf.Max(0.01f, brushRadius - 0.005f); e.Use(); }
            else if (e.keyCode == KeyCode.RightBracket) { brushRadius = Mathf.Min(0.15f, brushRadius + 0.005f); e.Use(); }
        }
    }

    private static GeneratedVoxel CenterVoxel(SceneView view, QuestVoxelEditor editor)
    {
        if (view == null || view.camera == null) return null;
        Ray ray = view.camera.ViewportPointToRay(new Vector3(0.5f, 0.5f));
        return editor.FindRayVoxel(ray.origin, ray.direction, 50f);
    }
}
#endif
