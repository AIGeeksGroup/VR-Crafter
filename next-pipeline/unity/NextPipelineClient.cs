using System;
using System.Collections.Generic;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using GLTFast;
using UnityEngine;
using UnityEngine.Networking;

public sealed class NextPipelineClient : MonoBehaviour
{
    [SerializeField] private string serverUrl;
    [SerializeField] private Transform target;
    [SerializeField, Min(0.1f)] private float pollSeconds = 0.5f;
    private readonly List<GltfImport> imports = new List<GltfImport>();

    [Serializable] public class Candidate { public int seed; public string filename, url; }
    [Serializable] public class PreviewResult
    {
        public string preview_id, grid_url;
        public Candidate[] candidates;
        [NonSerialized] public Texture2D gridTexture;
    }
    // Bounds are inclusive Unity XYZ minima followed by XYZ maxima.
    [Serializable] public class BoundsSelection
    {
        public string parent_glb, edit_operation = "replace";
        public int[] bounds;
    }
    [Serializable] public class PreviewRequest : BoundsSelection { public string prompt; }
    [Serializable] private class EditRequest
    {
        public string parent_glb, preview_id;
        public int candidate_index, steps;
        public bool fast_preview;
    }
    [Serializable] private class Ticket { public string status_url; }
    [Serializable] private class Status { public string status, stage, error; public float progress; }
    [Serializable] private class PreviewEnvelope { public PreviewResult result; }
    [Serializable] private class EditEnvelope { public EditResult result; }
    [Serializable] public class EditResult
    {
        public string model_url;
        public int voxel_count;
        [NonSerialized] public Vector3Int[] coords;
    }

    private string Url(string path)
    {
        return serverUrl.TrimEnd('/') + "/" + path.TrimStart('/');
    }

    private async Task Send(UnityWebRequest request)
    {
        request.timeout = 60;
        var operation = request.SendWebRequest();
        while (!operation.isDone)
        {
            if (!this) throw new OperationCanceledException();
            await Task.Yield();
        }
        if (request.result != UnityWebRequest.Result.Success)
            throw new InvalidOperationException(request.error + " " + request.downloadHandler.text);
    }

    private async Task<string> JsonRequest(string path, string body = null)
    {
        using (var req = UnityWebRequest.Get(Url(path)))
        {
            if (body != null)
            {
                req.method = "POST";
                req.uploadHandler = new UploadHandlerRaw(Encoding.UTF8.GetBytes(body));
                req.SetRequestHeader("Content-Type", "application/json");
            }
            await Send(req);
            return req.downloadHandler.text;
        }
    }

    public async Task CheckStatus(Action<bool, string> onComplete)
    {
        string json;
        try { json = await JsonRequest("/status"); }
        catch (Exception e) { onComplete(false, e.Message); return; }
        onComplete(true, json);
    }

    private async Task<string> Poll(string endpoint, object body, Action<string, float> onProgress)
    {
        var ticket = JsonUtility.FromJson<Ticket>(await JsonRequest(endpoint, JsonUtility.ToJson(body)));
        while (this)
        {
            var json = await JsonRequest(ticket.status_url);
            var status = JsonUtility.FromJson<Status>(json);
            onProgress?.Invoke(status.stage, status.progress);
            switch (status.status)
            {
                case "succeeded": return json;
                case "failed": throw new InvalidOperationException(status.error);
                case "queued":
                case "running": break;
                default: throw new FormatException("Unknown job status.");
            }
            await Task.Delay(TimeSpan.FromSeconds(Math.Max(0.1, pollSeconds)));
        }
        throw new OperationCanceledException();
    }

    public async Task SubmitPreviewAsync(PreviewRequest request, Action<string, float> onProgress,
                                         Action<PreviewResult, string> onComplete)
    {
        PreviewResult result;
        try
        {
            // Omit an empty delete prompt so the server can supply its default.
            BoundsSelection body = request;
            if (request.edit_operation == "delete" && string.IsNullOrWhiteSpace(request.prompt))
                body = new BoundsSelection { parent_glb = request.parent_glb, bounds = request.bounds,
                                             edit_operation = "delete" };
            var json = await Poll("/jobs/voxhammer/preview", body, onProgress);
            result = JsonUtility.FromJson<PreviewEnvelope>(json).result;
            using (var grid = UnityWebRequestTexture.GetTexture(Url(result.grid_url)))
            {
                await Send(grid);
                result.gridTexture = DownloadHandlerTexture.GetContent(grid);
            }
        }
        catch (Exception e) { onComplete(null, e.Message); return; }
        onComplete(result, null);
    }

    // JsonUtility skips nested arrays. Read the server's [[x,y,z], ...] field.
    private static readonly Regex CoordsStart = new Regex(@"""coords""\s*:\s*\[");
    private static readonly Regex Triple = new Regex(@"\G\s*\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]\s*([,\]])");

    private static Vector3Int[] ReadCoords(string json, int count)
    {
        var start = CoordsStart.Match(json);
        if (!start.Success || count <= 0) throw new FormatException("Missing model coordinates.");
        int offset = start.Index + start.Length;
        var coords = new Vector3Int[count];
        for (int i = 0; i < count; ++i)
        {
            var m = Triple.Match(json, offset);
            if (!m.Success || m.Groups[4].Value != (i + 1 == count ? "]" : ","))
                throw new FormatException("Invalid model coordinates.");
            coords[i] = new Vector3Int(int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value),
                                       int.Parse(m.Groups[3].Value));
            offset += m.Length;
        }
        return coords;
    }

    public async Task SubmitEditAsync(string parentGlb, string previewId, int candidateIndex, int steps,
                                      bool fastPreview, Action<string, float> onProgress,
                                      Action<EditResult, string> onComplete)
    {
        EditResult result;
        GltfImport pending = null;
        try
        {
            var body = new EditRequest { parent_glb = parentGlb, preview_id = previewId,
                candidate_index = candidateIndex, steps = steps, fast_preview = fastPreview };
            var json = await Poll("/jobs/voxhammer/edit", body, onProgress);
            result = JsonUtility.FromJson<EditEnvelope>(json).result;
            result.coords = ReadCoords(json, result.voxel_count);
            pending = new GltfImport();
            if (!await pending.Load(Url(result.model_url)) || !this ||
                !await pending.InstantiateMainSceneAsync(target ? target : transform) || !this)
                throw new InvalidOperationException("Could not instantiate the edited model.");
            imports.Add(pending);
        }
        catch (Exception e) { pending?.Dispose(); onComplete(null, e.Message); return; }
        onComplete(result, null);
    }

    private void OnDestroy()
    {
        foreach (var import in imports) import.Dispose();
    }
}
