using System;
using System.Collections;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using UnityEngine;
using UnityEngine.Networking;

/// <summary>
/// Unity-only Amodal3R stage for the bear + cup image.
/// Calls /amodal3r, rebuilds the returned coords as editable voxels, and points the
/// VoxHammer brush client at the completed bear GLB.
/// </summary>
public class AmodalBearChain : MonoBehaviour
{
    public string amodalUrl = "http://127.0.0.1:18090";
    public string imagePath = "/home/zhanghao/vr-crafter-trellis2/research/Amodal3R/bear2_input.jpg";
    public string maskPath = "/home/zhanghao/vr-crafter-trellis2/research/Amodal3R/bear2_mask.png";
    public string parentGlbPath = "/home/zhanghao/vr-crafter-trellis2/v1-cases-Q98FqA/next-pipeline/demo_assets/bear_amodal.glb";
    public int steps = 8;
    public ModelGenerationServerTest_Voxel generator;
    public VoxHammerBrushClient brushClient;

    [Serializable] private class AmodalMeta { public string session_id; public string model_url; }
    [Serializable] private class AmodalBody
    {
        public string image;
        public string mask;
        public int steps;
        public int ss_steps;
        public int slat_steps;
    }

    private bool running;
    public bool IsRunning => running;

    [ContextMenu("Load Bear Amodal")]
    public void Run()
    {
        if (running) return;
        if (!Application.isPlaying) { Debug.LogWarning("[AmodalBear] Enter Play first."); return; }
        if (generator == null) generator = FindFirstObjectByType<ModelGenerationServerTest_Voxel>();
        if (brushClient == null) brushClient = FindFirstObjectByType<VoxHammerBrushClient>();
        if (brushClient == null && generator != null) brushClient = generator.gameObject.AddComponent<VoxHammerBrushClient>();
        if (generator == null) { Debug.LogError("[AmodalBear] No generator."); return; }
        running = true;
        StartCoroutine(LoadRoutine());
    }

    private IEnumerator LoadRoutine()
    {
        var body = new AmodalBody { image = imagePath, mask = maskPath, steps = steps, ss_steps = steps, slat_steps = Mathf.Max(4, steps - 2) };
        string root = amodalUrl.TrimEnd('/');
        using (var request = new UnityWebRequest(root + "/sessions/amodal", "POST"))
        {
            request.uploadHandler = new UploadHandlerRaw(System.Text.Encoding.UTF8.GetBytes(JsonUtility.ToJson(body)));
            request.downloadHandler = new DownloadHandlerBuffer();
            request.SetRequestHeader("Content-Type", "application/json");
            request.timeout = 300;
            Debug.Log("[AmodalBear] Running Amodal3R...");
            yield return request.SendWebRequest();
            if (request.result != UnityWebRequest.Result.Success)
            {
                Fail("Amodal request failed: " + request.error + " " + request.downloadHandler.text);
                yield break;
            }
            string text = request.downloadHandler.text;
            AmodalMeta meta;
            try { meta = JsonUtility.FromJson<AmodalMeta>(text); }
            catch (Exception e) { Fail("Bad Amodal response: " + e.Message); yield break; }
            var cells = ParseCoords(text);
            if (cells.Count == 0)
            {
                Fail("Amodal response has no coords.");
                yield break;
            }
            Debug.Log($"[AmodalBear] Amodal coords: {cells.Count}, model={meta?.model_url}");
            generator.SetMaxVoxels(Mathf.Max(50000, cells.Count + 100));
            generator.RebuildVoxels(cells, 64);
            float started = Time.realtimeSinceStartup;
            while (QuestVoxelEditor.Active == null && Time.realtimeSinceStartup - started < 60f) yield return null;
            if (QuestVoxelEditor.Active == null) { Fail("Voxel editor did not become active."); yield break; }

            if (brushClient != null)
            {
                brushClient.sessionId = meta?.session_id ?? "";
                brushClient.orchestratorUrl = amodalUrl;
                brushClient.parentGlbPath = parentGlbPath;
                brushClient.prompt = "a bright vibrant ruby crimson red velvet heart-shaped cushion pillow held in the brown teddy bear arms, matching studio lighting, clean white background";
            }
            running = false;
            Debug.Log("[AmodalBear] Bear voxels ready. Select/delete with the brush, then submit to VoxHammer.");
        }
    }

    private static List<Vector3Int> ParseCoords(string json)
    {
        var result = new List<Vector3Int>();
        int key = json.IndexOf("\"coords\"", StringComparison.Ordinal);
        if (key < 0) return result;
        int start = json.IndexOf('[', key);
        if (start < 0) return result;
        int depth = 0;
        int end = -1;
        for (int i = start; i < json.Length; i++)
        {
            if (json[i] == '[') depth++;
            else if (json[i] == ']')
            {
                depth--;
                if (depth == 0) { end = i; break; }
            }
        }
        if (end < 0) return result;
        string inner = json.Substring(start, end - start + 1);
        foreach (Match match in Regex.Matches(inner, @"\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]"))
        {
            result.Add(new Vector3Int(
                int.Parse(match.Groups[1].Value),
                int.Parse(match.Groups[2].Value),
                int.Parse(match.Groups[3].Value)));
        }
        return result;
    }

    private void Fail(string message)
    {
        running = false;
        Debug.LogError("[AmodalBear] " + message);
    }
}
