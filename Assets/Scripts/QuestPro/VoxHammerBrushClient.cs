using System;
using System.Collections;
using System.Collections.Generic;
using GLTFast;
using UnityEngine;
using UnityEngine.Networking;

/// <summary>
/// Sends the current voxel selection (or the last erased cells) through
/// /jobs/voxhammer/preview -> /jobs/voxhammer/edit, then loads the edited GLB.
/// parentGlbPath must point to the same base model on the next-pipeline server.
/// </summary>
public class VoxHammerBrushClient : MonoBehaviour
{
    [Header("Service")]
    public string baseUrl = "http://127.0.0.1:18088";
    public string orchestratorUrl = "http://127.0.0.1:18090";
    [Tooltip("When set, submit through /sessions/{id}/edit instead of direct VoxHammer.")]
    public string sessionId = "";
    public string parentGlbPath = "/home/zhanghao/vr-crafter-trellis2/v1-cases-Q98FqA/next-pipeline/demo_assets/house_base.glb";

    [Header("Edit")]
    [TextArea] public string prompt = "a detailed architectural edit matching the surrounding structure, clean studio lighting, white background";
    [Range(1, 50)] public int previewSteps = 12;
    [Range(1, 50)] public int editSteps = 12;
    public int seed = 42;
    public bool fastPreview = true;
    public bool useArtDeco = false;

    [Header("Result")]
    public Transform modelParent;
    public GameObject voxelRootToHide;

    [Serializable] private class Cell { public int x, y, z; }
    [Serializable] private class PreviewBody
    {
        public string parent_glb;
        public Cell[] edit_voxels;
        public string prompt;
        public string edit_operation;
        public int[] seeds;
        public int steps;
        public int dilate_mask;
        public bool artdeco_detailize;
    }
    [Serializable] private class EditBody
    {
        public string parent_glb;
        public string preview_id;
        public int candidate_index;
        public string mode;
        public string voxel_guidance_mode;
        public int steps;
        public bool fast_preview;
    }
    [Serializable] private class JobCreate { public string job_id; public string status_url; }
    [Serializable] private class Candidate { public int seed; }
    [Serializable] private class JobResult
    {
        public string preview_id;
        public Candidate[] candidates;
        public string model_url;
        public int voxel_count;
    }
    [Serializable] private class JobStatus
    {
        public string status;
        public string error;
        public JobResult result;
    }
    [Serializable] private class SessionResult
    {
        public string session_id;
        public string preview_id;
        public string model_url;
        public int voxel_count;
    }

    private bool running;
    private GameObject loadedModel;

    public bool IsRunning => running;

    [ContextMenu("Submit Selection to VoxHammer")]
    public void SubmitSelection()
    {
        QuestVoxelEditor editor = QuestVoxelEditor.Active;
        if (editor == null || editor.SelectionCount == 0)
        {
            Debug.LogWarning("[VoxHammerBrush] No active selection.");
            return;
        }
        StartFlow(editor.SelectedCells, false);
    }

    [ContextMenu("Submit Last Deletion to VoxHammer")]
    public void SubmitDeletion()
    {
        QuestVoxelEditor editor = QuestVoxelEditor.Active;
        if (editor == null || editor.LastErasedCells.Count == 0)
        {
            Debug.LogWarning("[VoxHammerBrush] No erased cells to submit.");
            return;
        }
        StartFlow(editor.LastErasedCells, true);
    }

    private void StartFlow(IEnumerable<Vector3Int> cells, bool delete)
    {
        if (running)
        {
            Debug.LogWarning("[VoxHammerBrush] A job is already running.");
            return;
        }
        if (string.IsNullOrWhiteSpace(parentGlbPath))
        {
            Debug.LogWarning("[VoxHammerBrush] parentGlbPath is empty.");
            return;
        }
        var list = new List<Cell>();
        foreach (Vector3Int cell in cells) list.Add(new Cell { x = cell.x, y = cell.y, z = cell.z });
        if (list.Count == 0) return;
        running = true;
        if (!string.IsNullOrEmpty(sessionId)) StartCoroutine(SessionFlow(list.ToArray(), delete));
        else StartCoroutine(Flow(list.ToArray(), delete));
    }

    private IEnumerator SessionFlow(Cell[] cells, bool delete)
    {
        string url = orchestratorUrl.TrimEnd('/') + "/sessions/" + sessionId + "/edit";
        string json = "{\"edit_voxels\":" + BuildCellsJson(cells) +
                      ",\"prompt\":\"" + Escape(delete ? "" : prompt) +
                      "\",\"edit_operation\":\"" + (delete ? "delete" : "replace") +
                      "\",\"seed\":" + seed +
                      ",\"preview_steps\":" + previewSteps +
                      ",\"edit_steps\":" + editSteps +
                      ",\"fast_preview\":" + (fastPreview ? "true" : "false") + "}";
        Debug.Log("[VoxHammerBrush] Session edit: " + cells.Length + " cells, delete=" + delete);
        using (var request = new UnityWebRequest(url, "POST"))
        {
            request.uploadHandler = new UploadHandlerRaw(System.Text.Encoding.UTF8.GetBytes(json));
            request.downloadHandler = new DownloadHandlerBuffer();
            request.SetRequestHeader("Content-Type", "application/json");
            request.timeout = 900;
            yield return request.SendWebRequest();
            if (request.result != UnityWebRequest.Result.Success)
            {
                Fail("Session edit failed: " + request.error + " " + request.downloadHandler.text);
                yield break;
            }
            SessionResult result;
            try { result = JsonUtility.FromJson<SessionResult>(request.downloadHandler.text); }
            catch (Exception e) { Fail("Bad session response: " + e.Message); yield break; }
            if (result == null || string.IsNullOrEmpty(result.model_url))
            {
                Fail("Session has no model_url: " + request.downloadHandler.text);
                yield break;
            }
            Debug.Log("[VoxHammerBrush] Session result: " + result.voxel_count + " voxels.");
            using (var download = UnityWebRequest.Get(Url(orchestratorUrl.TrimEnd('/'), result.model_url)))
            {
                yield return download.SendWebRequest();
                if (download.result != UnityWebRequest.Result.Success)
                {
                    Fail("GLB download failed: " + download.error);
                    yield break;
                }
                yield return LoadGlb(download.downloadHandler.data);
            }
        }
    }

    private static string BuildCellsJson(Cell[] cells)
    {
        var sb = new System.Text.StringBuilder("[");
        for (int i = 0; i < cells.Length; i++)
        {
            if (i > 0) sb.Append(',');
            sb.Append('[').Append(cells[i].x).Append(',').Append(cells[i].y).Append(',').Append(cells[i].z).Append(']');
        }
        sb.Append(']');
        return sb.ToString();
    }

    private IEnumerator Flow(Cell[] cells, bool delete)
    {
        string root = baseUrl.TrimEnd('/');
        var preview = new PreviewBody
        {
            parent_glb = parentGlbPath,
            edit_voxels = cells,
            prompt = delete ? "" : prompt,
            edit_operation = delete ? "delete" : "replace",
            seeds = new[] { seed },
            steps = previewSteps,
            dilate_mask = 1,
            artdeco_detailize = useArtDeco,
        };

        Debug.Log($"[VoxHammerBrush] Preview: {cells.Length} cells, delete={delete}");
        string previewText = null;
        yield return PostAndPoll(root + "/jobs/voxhammer/preview", BuildPreviewJson(cells, delete), root, r => previewText = r);
        if (string.IsNullOrEmpty(previewText))
        {
            Fail("Preview failed.");
            yield break;
        }
        JobStatus previewStatus;
        try { previewStatus = JsonUtility.FromJson<JobStatus>(previewText); }
        catch (Exception e) { Fail("Bad preview response: " + e.Message); yield break; }
        if (previewStatus?.result == null || string.IsNullOrEmpty(previewStatus.result.preview_id))
        {
            Fail("Preview has no preview_id: " + previewText);
            yield break;
        }

        string previewId = previewStatus.result.preview_id;
        Debug.Log("[VoxHammerBrush] preview_id=" + previewId + ", starting edit.");
        var edit = new EditBody
        {
            parent_glb = parentGlbPath,
            preview_id = previewId,
            candidate_index = 0,
            mode = "image",
            voxel_guidance_mode = "2d_only",
            steps = editSteps,
            fast_preview = fastPreview,
        };
        string editText = null;
        yield return PostAndPoll(root + "/jobs/voxhammer/edit", JsonUtility.ToJson(edit), root, r => editText = r);
        if (string.IsNullOrEmpty(editText))
        {
            Fail("Edit failed.");
            yield break;
        }
        JobStatus editStatus;
        try { editStatus = JsonUtility.FromJson<JobStatus>(editText); }
        catch (Exception e) { Fail("Bad edit response: " + e.Message); yield break; }
        if (editStatus?.result == null || string.IsNullOrEmpty(editStatus.result.model_url))
        {
            Fail("Edit has no model_url: " + editText);
            yield break;
        }
        Debug.Log($"[VoxHammerBrush] Edit succeeded: {editStatus.result.voxel_count} voxels.");
        using (var download = UnityWebRequest.Get(Url(root, editStatus.result.model_url)))
        {
            yield return download.SendWebRequest();
            if (download.result != UnityWebRequest.Result.Success)
            {
                Fail("GLB download failed: " + download.error);
                yield break;
            }
            yield return LoadGlb(download.downloadHandler.data);
        }
    }

    private string BuildPreviewJson(Cell[] cells, bool delete)
    {
        var sb = new System.Text.StringBuilder();
        sb.Append("{\"parent_glb\":\"").Append(Escape(parentGlbPath));
        sb.Append("\",\"edit_voxels\":[");
        for (int i = 0; i < cells.Length; i++)
        {
            if (i > 0) sb.Append(',');
            sb.Append('[').Append(cells[i].x).Append(',').Append(cells[i].y).Append(',').Append(cells[i].z).Append(']');
        }
        sb.Append("],\"prompt\":\"").Append(Escape(delete ? "remove the selected geometry" : prompt));
        sb.Append("\",\"edit_operation\":\"").Append(delete ? "delete" : "replace");
        sb.Append("\",\"seeds\":[").Append(seed).Append(']');
        sb.Append(",\"steps\":").Append(previewSteps);
        sb.Append(",\"dilate_mask\":1");
        sb.Append(",\"artdeco_detailize\":").Append(useArtDeco ? "true" : "false");
        sb.Append('}');
        return sb.ToString();
    }

    private static string Escape(string value)
    {
        return (value ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"");
    }

    private IEnumerator PostAndPoll(string url, string json, string root, Action<string> result)
    {
        using (var request = new UnityWebRequest(url, "POST"))
        {
            request.uploadHandler = new UploadHandlerRaw(System.Text.Encoding.UTF8.GetBytes(json));
            request.downloadHandler = new DownloadHandlerBuffer();
            request.SetRequestHeader("Content-Type", "application/json");
            yield return request.SendWebRequest();
            if (request.result != UnityWebRequest.Result.Success)
            {
                Debug.LogError("[VoxHammerBrush] submit " + request.responseCode + ": " + request.downloadHandler.text);
                yield break;
            }
            JobCreate job;
            try { job = JsonUtility.FromJson<JobCreate>(request.downloadHandler.text); }
            catch { yield break; }
            if (job == null || string.IsNullOrEmpty(job.status_url)) yield break;

            float started = Time.realtimeSinceStartup;
            while (Time.realtimeSinceStartup - started < 900f)
            {
                yield return new WaitForSecondsRealtime(2f);
                using (var poll = UnityWebRequest.Get(Url(root, job.status_url)))
                {
                    yield return poll.SendWebRequest();
                    if (poll.result != UnityWebRequest.Result.Success) continue;
                    JobStatus status;
                    try { status = JsonUtility.FromJson<JobStatus>(poll.downloadHandler.text); }
                    catch { continue; }
                    if (status == null) continue;
                    if (status.status == "failed")
                    {
                        Debug.LogError("[VoxHammerBrush] job failed: " + status.error);
                        yield break;
                    }
                    if (status.status == "succeeded" && status.result != null)
                    {
                        result(poll.downloadHandler.text);
                        yield break;
                    }
                }
            }
            Debug.LogError("[VoxHammerBrush] job timed out.");
        }
    }

    private IEnumerator LoadGlb(byte[] data)
    {
        if (loadedModel != null) Destroy(loadedModel);
        var gltf = new GltfImport();
        var load = gltf.Load(data);
        while (!load.IsCompleted) yield return null;
        if (load.IsFaulted || load.IsCanceled || !load.Result)
        {
            Fail("glTFast failed to load result.");
            yield break;
        }
        loadedModel = new GameObject("VoxHammer_EditedModel");
        loadedModel.transform.SetParent(modelParent != null ? modelParent : transform, false);
        var instantiate = gltf.InstantiateMainSceneAsync(loadedModel.transform);
        while (!instantiate.IsCompleted) yield return null;
        if (instantiate.IsFaulted || instantiate.IsCanceled || !instantiate.Result)
        {
            Fail("glTFast failed to instantiate result.");
            yield break;
        }
        if (voxelRootToHide != null) voxelRootToHide.SetActive(false);
        running = false;
        Debug.Log("[VoxHammerBrush] Edited model loaded.");
    }

    private void Fail(string message)
    {
        running = false;
        Debug.LogError("[VoxHammerBrush] " + message);
    }

    private static string Url(string root, string path)
    {
        return path.StartsWith("http", StringComparison.OrdinalIgnoreCase) ? path : root + "/" + path.TrimStart('/');
    }
}
