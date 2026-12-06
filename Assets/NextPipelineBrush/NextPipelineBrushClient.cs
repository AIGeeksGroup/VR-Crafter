using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using GLTFast;
using UnityEngine;

public sealed class NextPipelineBrushClient : MonoBehaviour
{
    public string serverUrl = "http://127.0.0.1:18088";
    [Min(0.1f)] public float pollSeconds = 0.5f;

    [Serializable] public sealed class CandidateInfo { public int seed; public string filename, url; }
    [Serializable] public sealed class PreviewResult
    {
        public string preview_id, grid_url;
        public CandidateInfo[] candidates;
        [NonSerialized] public Texture2D gridTexture;
    }
    [Serializable] public sealed class EditResult { public string model_url; public int voxel_count; }

    [Serializable] public sealed class PreviewParams
    {
        public string parentGlb, editOperation = "replace", prompt;
        public List<Vector3Int> editVoxels = new List<Vector3Int>();
        public List<Vector3Int> addVoxels = new List<Vector3Int>();
        public bool artdecoDetailize;
        public int[] seeds = { 42, 123, 777 };
    }

    [Serializable] public sealed class EditParams
    {
        public string parentGlb, previewId, voxelGuidanceMode = "2d_only";
        public int candidateIndex, steps = 12, skipStep = 2, seed = 42;
        public bool fastPreview;
    }

    [Serializable] private sealed class Ticket { public string status_url = null; }
    [Serializable] private sealed class JobStatus
    {
        public string status = null, stage = null, error = null;
        public float progress = 0f;
    }
    [Serializable] private sealed class PreviewEnvelope { public PreviewResult result = null; }
    [Serializable] private sealed class EditEnvelope { public EditResult result = null; }
    [Serializable] private class EditBody
    {
        public string parent_glb, preview_id, voxel_guidance_mode;
        public int candidate_index, steps, seed;
        public bool fast_preview;
    }
    [Serializable] private sealed class SoftInitEditBody : EditBody
    {
        public int skip_step;
        public SoftInitEditBody(int skipStep) { skip_step = skipStep; }
    }

    // The desktop pipeline defaults to plain HTTP. Keep transport local to this demo.
    private static readonly HttpClient Http = new HttpClient { Timeout = TimeSpan.FromSeconds(60) };
    private readonly Dictionary<GameObject, GltfImport> imports = new Dictionary<GameObject, GltfImport>();

    public async Task CheckStatusAsync(Action<bool, string> onComplete)
    {
        string json;
        try { json = await JsonRequest(ServerUri(), "/status", null, destroyCancellationToken); }
        catch (Exception ex) { if (this) onComplete?.Invoke(false, ex.Message); return; }
        if (this) onComplete?.Invoke(true, json);
    }

    // Grid textures belong to the caller after a successful callback.
    public async Task SubmitPreviewAsync(PreviewParams p, Action<string, float> onProgress,
        Action<PreviewResult, string> onComplete)
    {
        PreviewResult result;
        try
        {
            Uri server = ServerUri();
            CancellationToken token = destroyCancellationToken;
            string json = await Poll(server, "/jobs/voxhammer/preview", PreviewJson(p), onProgress, token);
            result = JsonUtility.FromJson<PreviewEnvelope>(json)?.result;
            if (result == null || string.IsNullOrEmpty(result.preview_id) ||
                string.IsNullOrEmpty(result.grid_url) || result.candidates == null || result.candidates.Length == 0)
                throw new FormatException("Preview response is missing its ID, grid, or candidates.");

            byte[] grid = await Request(Url(server, result.grid_url), null, token);
            var texture = new Texture2D(2, 2, TextureFormat.RGBA32, false);
            if (!texture.LoadImage(grid, true))
            {
                Destroy(texture);
                throw new FormatException("Could not read the preview grid image.");
            }
            result.gridTexture = texture;
        }
        catch (Exception ex) { if (this) onComplete?.Invoke(null, ex.Message); return; }

        if (this && onComplete != null) onComplete(result, null);
        else Destroy(result.gridTexture);
    }

    public async Task SubmitEditAsync(EditParams p, Transform modelTarget, Action<string, float> onProgress,
        Action<EditResult, GameObject, string> onComplete)
    {
        EditResult result;
        GameObject root;
        try
        {
            Uri server = ServerUri();
            CancellationToken token = destroyCancellationToken;
            EditBody body = p.voxelGuidanceMode == "2d_plus_soft_init" ? new SoftInitEditBody(p.skipStep) : new EditBody();
            body.parent_glb = p.parentGlb;
            body.preview_id = p.previewId;
            body.candidate_index = p.candidateIndex;
            body.voxel_guidance_mode = p.voxelGuidanceMode;
            body.steps = p.steps;
            body.fast_preview = p.fastPreview;
            body.seed = p.seed;

            string json = await Poll(server, "/jobs/voxhammer/edit", JsonUtility.ToJson(body), onProgress, token);
            result = JsonUtility.FromJson<EditEnvelope>(json)?.result;
            if (result == null || string.IsNullOrEmpty(result.model_url))
                throw new FormatException("Edit response is missing its model URL.");

            onProgress?.Invoke("Loading edited model", 1f);
            root = await ImportGlb(Url(server, result.model_url), modelTarget, "Edited Model", token);
        }
        catch (Exception ex) { if (this) onComplete?.Invoke(null, null, ex.Message); return; }

        if (this && onComplete != null) onComplete(result, root, null);
        else ReleaseModel(root);
    }

    public async Task LoadGlbAsync(string localPathOrUrl, Transform parent, string rootName,
        Action<GameObject, string> onComplete)
    {
        GameObject root;
        try
        {
            if (string.IsNullOrWhiteSpace(localPathOrUrl)) throw new ArgumentException("A GLB path is required.");
            string path = localPathOrUrl.Trim();
            if (!path.StartsWith("http://", StringComparison.OrdinalIgnoreCase) &&
                !path.StartsWith("https://", StringComparison.OrdinalIgnoreCase) &&
                !path.StartsWith("file://", StringComparison.OrdinalIgnoreCase))
                path = new Uri(Path.GetFullPath(path)).AbsoluteUri;

            root = await ImportGlb(path, parent, rootName, destroyCancellationToken);
        }
        catch (Exception ex) { if (this) onComplete?.Invoke(null, ex.Message); return; }

        if (this && onComplete != null) onComplete(root, null);
        else ReleaseModel(root);
    }

    public void ReleaseModel(GameObject root)
    {
        if (ReferenceEquals(root, null) || !imports.Remove(root, out GltfImport import)) return;
        if (root)
        {
            root.SetActive(false);
            Destroy(root);
        }
        import.Dispose();
    }

    private async Task<GameObject> ImportGlb(string path, Transform parent, string rootName, CancellationToken token)
    {
        var import = new GltfImport();
        GameObject root = null;
        try
        {
            var uri = new Uri(path);
            bool loaded;
            if (uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps)
            {
                byte[] glb = await Request(uri.AbsoluteUri, null, token);
                loaded = await import.Load(glb, uri, cancellationToken: token);
            }
            else
            {
                loaded = await import.Load(path, cancellationToken: token);
            }
            if (!loaded) throw new InvalidOperationException("Could not load the GLB.");
            token.ThrowIfCancellationRequested();
            if (!parent) throw new InvalidOperationException("The model target is missing.");

            root = new GameObject(rootName);
            root.SetActive(false);
            root.transform.SetParent(parent, false);
            if (!await import.InstantiateMainSceneAsync(root.transform, token))
                throw new InvalidOperationException("Could not instantiate the GLB scene.");
            token.ThrowIfCancellationRequested();
            if (!root) throw new InvalidOperationException("The model target was removed during import.");

            foreach (MeshFilter filter in root.GetComponentsInChildren<MeshFilter>(true))
            {
                Mesh mesh = filter.sharedMesh;
                if (!mesh || mesh.vertexCount < 3) continue;
                for (int submesh = 0; submesh < mesh.subMeshCount; submesh++)
                {
                    if (mesh.GetTopology(submesh) != MeshTopology.Triangles || mesh.GetIndexCount(submesh) < 3) continue;
                    filter.gameObject.AddComponent<MeshCollider>().sharedMesh = mesh;
                    break;
                }
            }

            imports.Add(root, import);
            root.SetActive(true);
            return root;
        }
        catch
        {
            if (root) Destroy(root);
            import.Dispose();
            throw;
        }
    }

    private Uri ServerUri()
    {
        if (!Uri.TryCreate(serverUrl?.Trim().TrimEnd('/') + "/", UriKind.Absolute, out Uri uri) ||
            (uri.Scheme != Uri.UriSchemeHttp && uri.Scheme != Uri.UriSchemeHttps))
            throw new ArgumentException("Enter a valid HTTP or HTTPS server URL.");
        return uri;
    }

    private static string Url(Uri server, string path)
    {
        return new Uri(server, path.TrimStart('/')).AbsoluteUri;
    }

    private static async Task<byte[]> Request(string url, string body, CancellationToken token)
    {
        using (var request = new HttpRequestMessage(body == null ? HttpMethod.Get : HttpMethod.Post, url))
        {
            if (body != null) request.Content = new StringContent(body, Encoding.UTF8, "application/json");
            using (HttpResponseMessage response = await Http.SendAsync(request, token))
            {
                byte[] bytes = await response.Content.ReadAsByteArrayAsync();
                token.ThrowIfCancellationRequested();
                if (!response.IsSuccessStatusCode)
                {
                    string detail = Encoding.UTF8.GetString(bytes, 0, Math.Min(bytes.Length, 1024));
                    throw new HttpRequestException($"HTTP {(int)response.StatusCode} {response.ReasonPhrase} {detail}".Trim());
                }
                return bytes;
            }
        }
    }

    private static async Task<string> JsonRequest(Uri server, string path, string body, CancellationToken token)
    {
        byte[] bytes = await Request(Url(server, path), body, token);
        return Encoding.UTF8.GetString(bytes);
    }

    private async Task<string> Poll(Uri server, string endpoint, string body,
        Action<string, float> onProgress, CancellationToken token)
    {
        var ticket = JsonUtility.FromJson<Ticket>(await JsonRequest(server, endpoint, body, token));
        if (string.IsNullOrEmpty(ticket?.status_url)) throw new FormatException("Job response has no status URL.");

        while (true)
        {
            string json = await JsonRequest(server, ticket.status_url, null, token);
            var status = JsonUtility.FromJson<JobStatus>(json);
            if (status == null) throw new FormatException("Invalid job status response.");
            onProgress?.Invoke(string.IsNullOrEmpty(status.stage) ? status.status : status.stage, status.progress);
            switch (status.status)
            {
                case "succeeded": return json;
                case "failed": throw new InvalidOperationException(status.error ?? "Pipeline job failed.");
                case "queued":
                case "running": break;
                default: throw new FormatException("Unknown job status: " + status.status);
            }
            await Task.Delay(TimeSpan.FromSeconds(Mathf.Max(0.1f, pollSeconds)), token);
        }
    }

    private static string PreviewJson(PreviewParams p)
    {
        bool replace = p.editOperation == "replace";
        bool includeAdd = replace && p.addVoxels != null && p.addVoxels.Count > 0;
        var json = new StringBuilder("{\"parent_glb\":");
        AppendString(json, p.parentGlb);
        json.Append(",\"edit_operation\":");
        AppendString(json, p.editOperation);
        if (p.editOperation != "delete" || !string.IsNullOrWhiteSpace(p.prompt))
        {
            json.Append(",\"prompt\":");
            AppendString(json, p.prompt);
        }
        json.Append(",\"edit_voxels\":");
        AppendCells(json, p.editVoxels);
        if (includeAdd)
        {
            json.Append(",\"add_voxels\":");
            AppendCells(json, p.addVoxels);
            if (p.artdecoDetailize) json.Append(",\"artdeco_detailize\":true");
        }
        json.Append(",\"seeds\":[");
        for (int i = 0; p.seeds != null && i < p.seeds.Length; i++)
        {
            if (i > 0) json.Append(',');
            AppendInt(json, p.seeds[i]);
        }
        return json.Append("]}").ToString();
    }

    private static void AppendCells(StringBuilder json, List<Vector3Int> cells)
    {
        json.Append('[');
        for (int i = 0; cells != null && i < cells.Count; i++)
        {
            if (i > 0) json.Append(',');
            Vector3Int cell = cells[i];
            json.Append('[');
            AppendInt(json, cell.x);
            json.Append(',');
            AppendInt(json, cell.y);
            json.Append(',');
            AppendInt(json, cell.z);
            json.Append(']');
        }
        json.Append(']');
    }

    private static void AppendInt(StringBuilder json, int number)
    {
        json.Append(number.ToString(CultureInfo.InvariantCulture));
    }

    private static void AppendString(StringBuilder json, string value)
    {
        json.Append('"');
        foreach (char ch in value ?? string.Empty)
        {
            if (ch == '"' || ch == '\\') json.Append('\\').Append(ch);
            else if (ch < ' ' || char.IsSurrogate(ch)) json.Append("\\u").Append(((int)ch).ToString("x4", CultureInfo.InvariantCulture));
            else json.Append(ch);
        }
        json.Append('"');
    }

    private void OnDestroy()
    {
        foreach (var entry in imports)
        {
            if (entry.Key) Destroy(entry.Key);
            entry.Value.Dispose();
        }
        imports.Clear();
    }
}
