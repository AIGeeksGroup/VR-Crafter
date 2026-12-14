#if UNITY_EDITOR
using System;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// One-click smoke test: enter Play, request a fresh TRELLIS2 model, wait for the
/// voxel editor, then toggle one voxel and brush-select a patch.
/// </summary>
[InitializeOnLoad]
public static class QuestVoxelAutoTest
{
    private const string ScenePath = "Assets/Scenes/SampleScene.unity";
    private static int stage;
    private static double started;
    private static bool subscribed;

    [MenuItem("Tools/Quest Voxel/Run Auto Test")]
    private static void Run()
    {
        if (!subscribed)
        {
            EditorApplication.update += Tick;
            subscribed = true;
        }
        if (!EditorApplication.isPlaying)
        {
            EditorSceneManager.OpenScene(ScenePath);
            stage = 1;
            started = EditorApplication.timeSinceStartup;
            EditorApplication.isPlaying = true;
            Debug.Log("[AutoTest] Entering Play mode...");
        }
        else
        {
            stage = 2;
            started = EditorApplication.timeSinceStartup;
            Debug.Log("[AutoTest] Already in Play mode; starting generation step.");
        }
    }

    private static void Tick()
    {
        if (stage == 1)
        {
            if (!EditorApplication.isPlaying) return;
            stage = 2;
            started = EditorApplication.timeSinceStartup;
            return;
        }

        if (stage == 2)
        {
            var generator = UnityEngine.Object.FindFirstObjectByType<ModelGenerationServerTest_Voxel>();
            if (generator == null) return;
            if (generator.IsRunning) return;
            var data = new SerializedObject(generator);
            data.FindProperty("generateUrl").stringValue = "http://127.0.0.1:8000/generate";
            data.FindProperty("maxVoxels").intValue = 30000;
            data.ApplyModifiedPropertiesWithoutUndo();
            generator.UploadImageAndGenerate();
            Debug.Log("[AutoTest] Generation requested.");
            stage = 3;
            started = EditorApplication.timeSinceStartup;
            return;
        }

        if (stage == 3)
        {
            var editor = QuestVoxelEditor.Active;
            if (editor == null || editor.SelectionCount == 0 && Time.realtimeSinceStartup < 1f) return;
            if (editor == null) return;
            if (QuestVoxelEditor.Active == null) return;
            var voxels = UnityEngine.Object.FindObjectsByType<GeneratedVoxel>(FindObjectsSortMode.None);
            if (voxels == null || voxels.Length == 0)
            {
                if (EditorApplication.timeSinceStartup - started > 240d)
                {
                    Finish("FAIL no voxels after 240s", false);
                }
                return;
            }

            var target = voxels[voxels.Length / 2];
            QuestVoxelEditor.Active.BeginSelectionStroke();
            QuestVoxelEditor.Active.ToggleSelection(target);
            QuestVoxelEditor.Active.EndSelectionStroke();
            int single = QuestVoxelEditor.Active.SelectionCount;
            QuestVoxelEditor.Active.BeginSelectionStroke();
            QuestVoxelEditor.Active.BrushSelect(target.transform.position, 0.09f, true);
            QuestVoxelEditor.Active.EndSelectionStroke();
            int brush = QuestVoxelEditor.Active.SelectionCount;
            bool pass = single > 0 && brush > single;
            Finish($"{(pass ? "PASS" : "FAIL")} single={single} brush={brush} target={target.name}", pass);
            return;
        }

        if (stage > 0 && EditorApplication.timeSinceStartup - started > 260d)
        {
            Finish("FAIL timeout", false);
        }
    }

    private static void Finish(string message, bool pass)
    {
        stage = 0;
        Debug.Log("[AutoTest] " + message);
        try
        {
            string root = Directory.GetParent(Application.dataPath).FullName;
            File.WriteAllText(Path.Combine(root, "quest-voxel-autotest.log"),
                DateTime.Now.ToString("s") + " " + message + "\n");
        }
        catch (Exception e)
        {
            Debug.LogWarning("[AutoTest] Could not write log: " + e.Message);
        }
        if (subscribed)
        {
            EditorApplication.update -= Tick;
            subscribed = false;
        }
        if (!pass) Debug.LogError("[AutoTest] " + message);
    }
}
#endif
