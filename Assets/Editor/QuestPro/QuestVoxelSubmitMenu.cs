#if UNITY_EDITOR
using UnityEditor;
using UnityEngine;

public static class QuestVoxelSubmitMenu
{
    [MenuItem("Tools/Quest Voxel/Submit Edited Voxels")]
    public static void Submit()
    {
        if (!Application.isPlaying)
        {
            Debug.LogWarning("[QuestVoxelSubmit] Enter Play first.");
            return;
        }
        var generator = Object.FindFirstObjectByType<ModelGenerationServerTest_Voxel>();
        if (generator == null)
        {
            Debug.LogError("[QuestVoxelSubmit] No ModelGenerationServerTest_Voxel.");
            return;
        }
        if (!generator.CanSubmitEdits)
        {
            Debug.LogWarning($"[QuestVoxelSubmit] Cannot submit now: running={generator.IsRunning}, voxels={generator.GeneratedVoxelCount}, revisionEndpoint={generator.HasRevisionEndpoint}");
            return;
        }
        Debug.Log($"[QuestVoxelSubmit] Submitting {generator.GeneratedVoxelCount} voxels...");
        generator.SubmitEdits();
    }

    [MenuItem("Tools/Quest Voxel/Load Bear Amodal")]
    public static void LoadBearAmodal()
    {
        if (!Application.isPlaying)
        {
            Debug.LogWarning("[QuestVoxelSubmit] Enter Play first.");
            return;
        }
        var generator = Object.FindFirstObjectByType<ModelGenerationServerTest_Voxel>();
        if (generator == null) return;
        var chain = Object.FindFirstObjectByType<AmodalBearChain>();
        if (chain == null) chain = generator.gameObject.AddComponent<AmodalBearChain>();
        chain.generator = generator;
        chain.Run();
    }

    [MenuItem("Tools/Quest Voxel/Submit Selection to VoxHammer")]
    public static void SubmitSelectionToVoxHammer()
    {
        var client = GetBrushClient();
        if (client != null) client.SubmitSelection();
    }

    [MenuItem("Tools/Quest Voxel/Submit Last Deletion to VoxHammer")]
    public static void SubmitDeletionToVoxHammer()
    {
        var client = GetBrushClient();
        if (client != null) client.SubmitDeletion();
    }

    private static VoxHammerBrushClient GetBrushClient()
    {
        if (!Application.isPlaying)
        {
            Debug.LogWarning("[QuestVoxelSubmit] Enter Play first.");
            return null;
        }
        var client = Object.FindFirstObjectByType<VoxHammerBrushClient>();
        if (client == null)
        {
            var server = Object.FindFirstObjectByType<ModelGenerationServerTest_Voxel>();
            if (server == null) return null;
            client = server.gameObject.AddComponent<VoxHammerBrushClient>();
        }
        return client;
    }
}
#endif
