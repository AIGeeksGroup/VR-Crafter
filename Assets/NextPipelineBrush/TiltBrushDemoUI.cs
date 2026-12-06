using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;
using UnityEngine.InputSystem.UI;
using UnityEngine.UI;

public sealed class TiltBrushDemoUI : MonoBehaviour
{
    [SerializeField] private NextPipelineBrushClient client = null;
    [SerializeField] private TiltBrushVoxelPainter painter = null;
    [SerializeField] private Transform modelRoot = null;

    [Serializable] private sealed class PresetFile { public string server_url = ""; public Preset[] presets = Array.Empty<Preset>(); }
    [Serializable] private sealed class Preset
    {
        public string name = "", local_glb = "", remote_glb = "", default_prompt = "", default_mode = "add";
        public bool default_artdeco = false, default_soft_init = false;
    }

    private static readonly Color PanelColor = new Color32(15, 21, 32, 239);
    private static readonly Color ControlColor = new Color32(32, 42, 58, 255);
    private static readonly Color WellColor = new Color32(10, 15, 24, 255);
    private static readonly Color Ink = new Color32(231, 242, 251, 255);
    private static readonly Color Muted = new Color32(159, 178, 197, 255);
    private static readonly Color Cyan = new Color32(125, 238, 246, 255);
    private static readonly Color Rose = new Color32(255, 148, 179, 255);

    private readonly List<Button> presetButtons = new List<Button>();
    private readonly List<Button> candidateButtons = new List<Button>();
    private Font font;
    private bool ownsFont, busy, pinging, viewingEdited;
    private Sprite fillSprite;
    private Preset[] presets;
    private int presetIndex = -1, candidateIndex, steps = 12, seenRevision = -1;
    private NextPipelineBrushClient.PreviewResult preview;
    private GameObject originalModel, editedModel;
    private InputField serverInput, promptInput;
    private Text connection, readout, radiusLabel, status;
    private Button pingButton, addButton, eraseButton, undoButton, clearButton;
    private Button stepsButton, previewButton, editButton, compareButton;
    private Toggle artdeco, softInit, fastPreview;
    private Slider radiusSlider;
    private Image progress;
    private RectTransform previewPanel, candidateBar;
    private RawImage previewImage;
    private AspectRatioFitter previewAspect;

    private async void Start()
    {
        if (!client || !painter || !modelRoot)
        {
            Debug.LogError("Wire the demo client, painter, and model root before entering Play mode.", this);
            enabled = false;
            return;
        }

        painter.PaintingEnabled = false;
        EnsureInputModule();
        font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
        if (!font)
        {
            font = Font.CreateDynamicFontFromOSFont("Arial", 14);
            ownsFont = true;
        }
        Texture2D white = Texture2D.whiteTexture;
        fillSprite = Sprite.Create(white, new Rect(0, 0, white.width, white.height), Vector2.one * 0.5f);
        string presetPath = Path.Combine(Application.streamingAssetsPath, "NextPipelineDemo", "presets.json");
        PresetFile file = ReadPresets(presetPath, out string presetError);
        if (!string.IsNullOrWhiteSpace(file.server_url)) client.serverUrl = file.server_url.Trim();
        presets = file.presets;
        BuildHud();
        await Task.WhenAll(Ping(), SelectPreset(0));
        if (this && presetError != null && originalModel) SetStatus(presetError, 0f);
    }

    private static void EnsureInputModule()
    {
        EventSystem events = EventSystem.current;
        if (!events) events = FindAnyObjectByType<EventSystem>();
        if (!events) events = new GameObject("EventSystem").AddComponent<EventSystem>();
        var module = events.GetComponent<InputSystemUIInputModule>();
        if (!module) module = events.gameObject.AddComponent<InputSystemUIInputModule>();
        if (!module.actionsAsset) module.AssignDefaultActions();
        if (!module.inputOverride) module.inputOverride = events.gameObject.AddComponent<TiltBrushTextInput>();
    }

    private static PresetFile ReadPresets(string path, out string error)
    {
        error = null;
        try
        {
            if (File.Exists(path))
            {
                var file = JsonUtility.FromJson<PresetFile>(File.ReadAllText(path));
                if (file != null)
                {
                    file.presets = file.presets?.Where(preset => preset != null && !string.IsNullOrWhiteSpace(preset.local_glb)).ToArray();
                    if (file.presets != null && file.presets.Length > 0) return file;
                }
                error = "Preset list has no local assets. Using the sample preset.";
            }
        }
        catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
        {
            error = "Could not read presets.json. Using the sample preset.";
        }

        const string demoHouse = "Assets/StreamingAssets/NextPipelineDemo/house_rev0.glb";
        const string packageSample = "Assets/Scripts/Test Code/ServerConnection/sample.glb";
        bool hasHouse = File.Exists(Path.Combine(Application.streamingAssetsPath, "NextPipelineDemo", "house_rev0.glb"));
        return new PresetFile
        {
            presets = new[] { new Preset
            {
                name = hasHouse ? "Sample House" : "Sample Model",
                local_glb = hasHouse ? "house_rev0.glb" : packageSample,
                remote_glb = hasHouse ? demoHouse : packageSample,
                default_prompt = "Add a small sculpted detail matching the model's material and style."
            } }
        };
    }

    private void BuildHud()
    {
        GameObject hud = new GameObject("Tilt-Brush HUD", typeof(RectTransform), typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
        hud.transform.SetParent(transform, false);
        var canvas = hud.GetComponent<Canvas>();
        canvas.renderMode = RenderMode.ScreenSpaceOverlay;
        var scaler = hud.GetComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(1440, 900);
        scaler.screenMatchMode = CanvasScaler.ScreenMatchMode.Expand;

        RectTransform left = Box(hud.transform, "Brush Controls", 22, 22, 338, 712);
        Background(left, PanelColor);
        Background(Box(left, "Accent", 0, 0, 338, 3), Cyan, false);
        Label(left, "VR-Crafter · Tilt-Brush Voxel Edit", 16, 14, 306, 36, 19, Ink, true);

        Label(left, "Pipeline server", 16, 61, 306, 18, 13, Muted, true);
        serverInput = Field(left, "Server URL", 16, 83, 234, 33, "http://localhost:18088", false);
        serverInput.SetTextWithoutNotify(client.serverUrl);
        serverInput.onValueChanged.AddListener(ServerChanged);
        pingButton = MakeButton(left, "Ping", 256, 83, 66, 33, () => _ = Ping());
        connection = Label(left, "Server unchecked", 16, 119, 306, 22, 13, Muted);

        Label(left, "Asset preset", 16, 151, 306, 19, 13, Muted, true);
        RectTransform presetBar = ScrollingBar(left, "Presets", 16, 175, 306, 34);
        for (int i = 0; i < presets.Length; i++)
        {
            int index = i;
            string label = string.IsNullOrWhiteSpace(presets[i].name) ? $"Preset {i + 1}" : presets[i].name;
            presetButtons.Add(BarButton(presetBar, label, i, presets.Length, 306, 142, () => _ = SelectPreset(index)));
        }

        addButton = MakeButton(left, "Add Brush [Cyan]", 16, 225, 149, 36, () => SetMode(BrushToolMode.Add));
        eraseButton = MakeButton(left, "Erase Brush [Rose]", 173, 225, 149, 36, () => SetMode(BrushToolMode.Erase));
        radiusLabel = Label(left, "Brush Size", 16, 272, 143, 18, 13, Muted);
        radiusSlider = MakeSlider(left, 16, 295, 146, 26);
        undoButton = MakeButton(left, "Undo", 173, 291, 71, 33, painter.UndoStroke);
        clearButton = MakeButton(left, "Clear", 251, 291, 71, 33, painter.ClearStrokes);
        var debug = MakeToggle(left, "Show Hidden 64^3 Voxels (Debug)", 16, 335, 306, 26);
        painter.showDebugVoxels = false;
        debug.onValueChanged.AddListener(value => painter.showDebugVoxels = value);
        readout = Label(left, "", 16, 364, 306, 20, 13, Cyan);

        Label(left, "Edit prompt", 16, 395, 306, 18, 13, Muted, true);
        promptInput = Field(left, "Prompt", 16, 418, 306, 61, "Describe what to add", true);
        promptInput.onValueChanged.AddListener(_ => InvalidatePreview());
        artdeco = MakeToggle(left, "ART-DECO", 16, 487, 101, 22);
        softInit = MakeToggle(left, "Soft-Init", 122, 487, 84, 22);
        fastPreview = MakeToggle(left, "Fast Preview", 212, 487, 110, 22);
        artdeco.onValueChanged.AddListener(_ => InvalidatePreview());
        stepsButton = MakeButton(left, "Steps: 12 / 25", 16, 515, 306, 26, ToggleSteps);
        ButtonLook(stepsButton, ControlColor, Cyan);

        previewButton = MakeButton(left, "1. Generate 2D Preview (Auto 3D->2D Mask)", 16, 549, 306, 33, () => _ = GeneratePreview());
        ButtonLook(previewButton, new Color32(43, 128, 147, 255), Color.white);
        editButton = MakeButton(left, "2. Run 3D Edit", 16, 588, 147, 33, () => _ = RunEdit());
        compareButton = MakeButton(left, "Show Original / Show Edited", 170, 588, 152, 33, ToggleModel);

        Background(Box(left, "Progress Track", 16, 633, 306, 4), ControlColor, false);
        progress = Background(Box(left, "Progress", 16, 633, 306, 4), Cyan, false);
        progress.sprite = fillSprite;
        progress.type = Image.Type.Filled;
        progress.fillMethod = Image.FillMethod.Horizontal;
        status = Label(left, "", 16, 641, 306, 30, 12, Muted);
        Label(left, "LMB: Paint | RMB: Orbit | Scroll: Zoom\nShift+Scroll: Size | Ctrl+Z: Undo", 16, 674, 306, 30, 12, Muted);

        previewPanel = Box(hud.transform, "Preview Panel", 22, 22, 460, 390, right: true);
        Background(previewPanel, PanelColor);
        Background(Box(previewPanel, "Accent", 0, 0, 460, 3), Cyan, false);
        Label(previewPanel, "Auto 3D->2D Mask & SDXL Candidates", 16, 14, 428, 32, 19, Ink, true);
        RectTransform frame = Box(previewPanel, "Image Frame", 16, 53, 428, 281);
        Background(frame, WellColor, false);
        RectTransform imageRect = Box(frame, "Candidate Grid", 0, 0, 428, 281);
        imageRect.pivot = Vector2.one * 0.5f;
        previewImage = imageRect.gameObject.AddComponent<RawImage>();
        previewImage.raycastTarget = false;
        previewAspect = imageRect.gameObject.AddComponent<AspectRatioFitter>();
        previewAspect.aspectMode = AspectRatioFitter.AspectMode.FitInParent;
        candidateBar = ScrollingBar(previewPanel, "Candidates", 16, 347, 428, 30);
        previewPanel.gameObject.SetActive(false);
        SetStatus("Loading asset…", 0f);
        RefreshControls();
    }

    private async Task SelectPreset(int index)
    {
        if (busy || index == presetIndex) return;
        Preset preset = presets[index];
        SetBusy(true);
        SetStatus("Loading asset…", 0f);
        string local;
        try { local = ResolveLocalModel(preset.local_glb); }
        catch (Exception ex)
        {
            SetBusy(false);
            SetStatus(ex.Message, 0f, true);
            return;
        }

        await client.LoadGlbAsync(local, modelRoot, "Original Model", (model, error) =>
        {
            if (!this) { client.ReleaseModel(model); return; }
            if (model)
            {
                ForgetPreview();
                client.ReleaseModel(originalModel);
                client.ReleaseModel(editedModel);
                originalModel = model;
                editedModel = null;
                viewingEdited = false;
                presetIndex = index;
                painter.ClearStrokes();
                painter.SetStrokeVisibility(true);
                promptInput.SetTextWithoutNotify(preset.default_prompt ?? "");
                artdeco.SetIsOnWithoutNotify(preset.default_artdeco);
                softInit.SetIsOnWithoutNotify(preset.default_soft_init);
                SetMode(string.Equals(preset.default_mode, "erase", StringComparison.OrdinalIgnoreCase) ? BrushToolMode.Erase : BrushToolMode.Add);
                Physics.SyncTransforms();
            }
            SetBusy(false);
            SetStatus(model ? "Ready to paint" : error, 0f, !model);
        });
    }

    private static string ResolveLocalModel(string path)
    {
        if (Path.IsPathRooted(path) || Uri.TryCreate(path, UriKind.Absolute, out _)) return path;
        string projectRelative = Path.GetFullPath(Path.Combine(Application.dataPath, "..", path));
        if (File.Exists(projectRelative)) return projectRelative;
        return Path.Combine(Application.streamingAssetsPath, "NextPipelineDemo", path);
    }

    private void ServerChanged(string url)
    {
        client.serverUrl = url.Trim();
        SetConnection("Server unchecked", Muted);
        InvalidatePreview();
    }

    private async Task Ping()
    {
        if (pinging) return;
        pinging = true;
        string url = client.serverUrl;
        SetConnection("Checking server…", Muted);
        RefreshControls();
        await client.CheckStatusAsync((ok, detail) =>
        {
            if (!this) return;
            pinging = false;
            if (client.serverUrl == url)
                SetConnection(ok ? "●  Pipeline reachable" : "●  " + detail, ok ? Cyan : Rose);
            RefreshControls();
        });
    }

    private void SetMode(BrushToolMode mode)
    {
        if (painter.ToolMode != mode)
        {
            painter.ToolMode = mode;
            InvalidatePreview();
        }
        bool add = mode == BrushToolMode.Add;
        ((Text)promptInput.placeholder).text = add ? "Describe what to add" : "Erase mode: auto prompt";
        ((Text)promptInput.placeholder).color = add ? Muted : new Color32(129, 145, 162, 255);
        RefreshControls();
    }

    private void ToggleSteps()
    {
        steps = steps == 12 ? 25 : 12;
        stepsButton.GetComponentInChildren<Text>().text = steps == 12 ? "Steps: [12] / 25" : "Steps: 12 / [25]";
    }

    private async Task GeneratePreview()
    {
        if (busy || !originalModel || viewingEdited) return;
        Preset preset = presets[presetIndex];
        if (string.IsNullOrWhiteSpace(preset.remote_glb))
        {
            SetStatus("Set remote_glb for this preset in presets.json.", 0f, true);
            return;
        }
        painter.GetVoxelSelection(out List<Vector3Int> editVoxels, out List<Vector3Int> addVoxels);
        if (editVoxels.Count == 0)
        {
            SetStatus("Paint inside the 64³ volume with the selected brush.", 0f, true);
            return;
        }

        bool adding = painter.ToolMode == BrushToolMode.Add;
        if (adding && string.IsNullOrWhiteSpace(promptInput.text))
        {
            SetStatus("Enter a prompt for the Add Brush.", 0f, true);
            return;
        }

        var request = new NextPipelineBrushClient.PreviewParams
        {
            parentGlb = preset.remote_glb, editOperation = adding ? "replace" : "delete",
            prompt = adding ? promptInput.text.Trim() : "", editVoxels = editVoxels, addVoxels = addVoxels,
            artdecoDetailize = artdeco.isOn
        };
        ForgetPreview();
        SetBusy(true);
        SetStatus("Submitting 2D preview…", 0f);
        await client.SubmitPreviewAsync(request, ReportProgress, (result, error) =>
        {
            if (!this) { if (result?.gridTexture) Destroy(result.gridTexture); return; }
            if (result != null) ShowPreview(result);
            SetBusy(false);
            SetStatus(result != null ? "Preview ready. Select a seed." : error, result != null ? 1f : 0f, result == null);
        });
    }

    private async Task RunEdit()
    {
        if (busy || preview == null || viewingEdited) return;
        var request = new NextPipelineBrushClient.EditParams
        {
            parentGlb = presets[presetIndex].remote_glb, previewId = preview.preview_id, candidateIndex = candidateIndex,
            voxelGuidanceMode = softInit.isOn ? "2d_plus_soft_init" : "2d_only", steps = steps,
            fastPreview = fastPreview.isOn, seed = preview.candidates[candidateIndex].seed
        };
        SetBusy(true);
        SetStatus("Submitting 3D edit…", 0f);
        await client.SubmitEditAsync(request, modelRoot, ReportProgress, (result, model, error) =>
        {
            if (!this) { client.ReleaseModel(model); return; }
            if (model)
            {
                client.ReleaseModel(editedModel);
                editedModel = model;
                SetModelView(true);
            }
            SetBusy(false);
            SetStatus(model ? $"Edited model ready · {result.voxel_count:N0} voxels" : error, model ? 1f : 0f, !model);
        });
    }

    private void ShowPreview(NextPipelineBrushClient.PreviewResult result)
    {
        preview = result;
        candidateIndex = 0;
        previewImage.texture = result.gridTexture;
        previewAspect.aspectRatio = (float)result.gridTexture.width / result.gridTexture.height;
        for (int i = 0; i < result.candidates.Length; i++)
        {
            int index = i;
            candidateButtons.Add(BarButton(candidateBar, $"Seed {result.candidates[i].seed}", i,
                result.candidates.Length, 428, 136, () => SelectCandidate(index)));
        }
        previewPanel.gameObject.SetActive(true);
        candidateBar.parent.parent.GetComponent<ScrollRect>().horizontalNormalizedPosition = 0f;
        SelectCandidate(0);
    }

    private void SelectCandidate(int index)
    {
        candidateIndex = index;
        for (int i = 0; i < candidateButtons.Count; i++)
            ButtonLook(candidateButtons[i], i == index ? new Color32(24, 89, 102, 255) : ControlColor, i == index ? Cyan : Ink);
    }

    private void InvalidatePreview()
    {
        if (preview == null) return;
        ForgetPreview();
        SetStatus("Selection changed. Generate a new preview.", 0f);
        RefreshControls();
    }

    private void ForgetPreview()
    {
        if (preview?.gridTexture) Destroy(preview.gridTexture);
        preview = null;
        previewImage.texture = null;
        previewPanel.gameObject.SetActive(false);
        foreach (Button button in candidateButtons)
        {
            button.gameObject.SetActive(false);
            Destroy(button.gameObject);
        }
        candidateButtons.Clear();
    }

    private void ToggleModel() => SetModelView(!viewingEdited);

    private void SetModelView(bool showEdited)
    {
        viewingEdited = showEdited;
        originalModel.SetActive(!showEdited);
        editedModel.SetActive(showEdited);
        painter.SetStrokeVisibility(!showEdited);
        compareButton.GetComponentInChildren<Text>().text = showEdited ? "Show Original" : "Show Edited";
        Physics.SyncTransforms();
        RefreshControls();
    }

    private void Update()
    {
        if (!readout) return;
        if (seenRevision != painter.SelectionRevision)
        {
            if (seenRevision >= 0) InvalidatePreview();
            seenRevision = painter.SelectionRevision;
            readout.text = $"Strokes: {painter.StrokeCount} | Hidden Voxels: {painter.HiddenVoxelCount}";
            RefreshControls();
        }
        if (radiusSlider.value != painter.brushRadius)
        {
            radiusSlider.SetValueWithoutNotify(painter.brushRadius);
            UpdateRadiusLabel();
        }
    }

    private void SetBusy(bool value)
    {
        busy = value;
        RefreshControls();
    }

    private void RefreshControls()
    {
        bool original = originalModel && !viewingEdited;
        bool canPaint = original && !busy;
        bool adding = painter.ToolMode == BrushToolMode.Add;
        painter.PaintingEnabled = canPaint;
        serverInput.interactable = !busy;
        pingButton.interactable = !pinging && !busy;
        foreach (Button button in presetButtons) button.interactable = !busy;
        for (int i = 0; i < presetButtons.Count; i++)
            ButtonLook(presetButtons[i], i == presetIndex ? new Color32(24, 89, 102, 255) : ControlColor, i == presetIndex ? Cyan : Ink);
        addButton.interactable = eraseButton.interactable = radiusSlider.interactable = canPaint;
        ButtonLook(addButton, adding ? new Color32(24, 89, 102, 255) : ControlColor, Cyan);
        ButtonLook(eraseButton, adding ? ControlColor : new Color32(107, 43, 67, 255), Rose);
        undoButton.interactable = clearButton.interactable = canPaint && painter.StrokeCount > 0;
        promptInput.interactable = artdeco.interactable = canPaint && adding;
        promptInput.textComponent.color = adding ? Ink : Muted;
        promptInput.textComponent.enabled = adding;
        promptInput.placeholder.enabled = !adding || string.IsNullOrEmpty(promptInput.text);
        softInit.interactable = fastPreview.interactable = stepsButton.interactable = canPaint;
        previewButton.interactable = canPaint && painter.HiddenVoxelCount > 0;
        editButton.interactable = canPaint && preview != null;
        compareButton.interactable = !busy && editedModel;
        if (!editedModel) compareButton.GetComponentInChildren<Text>().text = "Show Original / Show Edited";
        foreach (Button button in candidateButtons) button.interactable = canPaint;
    }

    private void SetConnection(string message, Color color)
    {
        connection.text = message;
        connection.color = color;
    }

    private void ReportProgress(string stage, float fraction)
    {
        if (this) SetStatus(stage?.Replace('_', ' '), fraction);
    }

    private void SetStatus(string message, float fraction, bool error = false)
    {
        progress.fillAmount = Mathf.Clamp01(fraction);
        status.text = message ?? "Unknown error";
        status.color = error ? Rose : Muted;
    }

    private static RectTransform Box(Transform parent, string name, float x, float y, float w, float h,
        bool right = false)
    {
        var rect = (RectTransform)new GameObject(name, typeof(RectTransform)).transform;
        rect.SetParent(parent, false);
        rect.anchorMin = rect.anchorMax = rect.pivot = new Vector2(right ? 1f : 0f, 1f);
        rect.anchoredPosition = new Vector2(right ? -x : x, -y);
        rect.sizeDelta = new Vector2(w, h);
        return rect;
    }

    private static Image Background(RectTransform rect, Color color, bool raycast = true)
    {
        var image = rect.gameObject.AddComponent<Image>();
        image.color = color;
        image.raycastTarget = raycast;
        return image;
    }

    private Text Label(Transform parent, string value, float x, float y, float w, float h, int size, Color color,
        bool bold = false, TextAnchor anchor = TextAnchor.MiddleLeft)
    {
        var text = Box(parent, "Label", x, y, w, h).gameObject.AddComponent<Text>();
        text.font = font;
        text.text = value;
        text.fontSize = size;
        text.fontStyle = bold ? FontStyle.Bold : FontStyle.Normal;
        text.color = color;
        text.alignment = anchor;
        text.supportRichText = false;
        text.raycastTarget = false;
        return text;
    }

    private Button MakeButton(Transform parent, string title, float x, float y, float w, float h, Action click)
    {
        RectTransform rect = Box(parent, title, x, y, w, h);
        Image image = Background(rect, ControlColor);
        var button = rect.gameObject.AddComponent<Button>();
        button.targetGraphic = image;
        button.onClick.AddListener(() => click());
        Label(rect, title, 4, 0, w - 8, h, 12, Ink, true, TextAnchor.MiddleCenter);
        return button;
    }

    private static void ButtonLook(Button button, Color background, Color foreground)
    {
        ColorBlock colors = button.colors;
        colors.normalColor = background;
        colors.highlightedColor = Color.Lerp(background, Color.white, 0.15f);
        colors.selectedColor = Color.Lerp(background, Color.white, 0.10f);
        colors.pressedColor = Color.Lerp(background, Color.black, 0.20f);
        colors.disabledColor = WellColor;
        button.colors = colors;
        button.image.color = Color.white;
        button.GetComponentInChildren<Text>().color = button.interactable ? foreground : Muted;
    }

    private InputField Field(Transform parent, string name, float x, float y, float w, float h, string hint, bool multiline)
    {
        RectTransform rect = Box(parent, name, x, y, w, h);
        Image image = Background(rect, WellColor);
        var field = rect.gameObject.AddComponent<InputField>();
        field.targetGraphic = image;
        field.lineType = multiline ? InputField.LineType.MultiLineNewline : InputField.LineType.SingleLine;
        field.contentType = InputField.ContentType.Standard;
        TextAnchor alignment = multiline ? TextAnchor.UpperLeft : TextAnchor.MiddleLeft;
        field.textComponent = Label(rect, "", 9, 5, w - 18, h - 10, 13, Ink, false, alignment);
        field.placeholder = Label(rect, hint, 9, 5, w - 18, h - 10, 13, Muted, false, alignment);
        field.customCaretColor = true;
        field.caretColor = Cyan;
        return field;
    }

    private Toggle MakeToggle(Transform parent, string title, float x, float y, float w, float h)
    {
        RectTransform rect = Box(parent, title, x, y, w, h);
        var toggle = rect.gameObject.AddComponent<Toggle>();
        Background(rect, new Color(0, 0, 0, 0.01f));
        Image outer = Background(Box(rect, "Box", 2, (h - 15) / 2, 15, 15), ControlColor);
        toggle.targetGraphic = outer;
        toggle.graphic = Background(Box(outer.transform, "Check", 3, 3, 9, 9), Cyan, false);
        toggle.SetIsOnWithoutNotify(false);
        Label(rect, title, 24, 0, w - 24, h, 12, Ink);
        return toggle;
    }

    private Slider MakeSlider(Transform parent, float x, float y, float w, float h)
    {
        RectTransform rect = Box(parent, "Brush Radius", x, y, w, h);
        Background(rect, new Color(0, 0, 0, 0.01f));
        Background(Box(rect, "Rail", 0, (h - 4) / 2, w, 4), ControlColor, false);
        RectTransform travel = Box(rect, "Handle Travel", 7, (h - 14) / 2f, w - 14, 14);
        RectTransform knob = Box(travel, "Handle", 0, 0, 14, 0);
        knob.pivot = new Vector2(0.5f, 0.5f);
        knob.anchorMin = Vector2.zero;
        knob.anchorMax = Vector2.up;
        knob.anchoredPosition = Vector2.zero;
        var slider = rect.gameObject.AddComponent<Slider>();
        slider.handleRect = knob;
        slider.targetGraphic = Background(knob, Cyan);
        slider.minValue = TiltBrushVoxelPainter.MinRadius;
        slider.maxValue = TiltBrushVoxelPainter.MaxRadius;
        slider.SetValueWithoutNotify(painter.brushRadius);
        slider.onValueChanged.AddListener(value => { painter.brushRadius = value; UpdateRadiusLabel(); });
        UpdateRadiusLabel();
        return slider;
    }

    private void UpdateRadiusLabel() => radiusLabel.text = $"Brush Size · {painter.brushRadius:0.000}";

    private static RectTransform ScrollingBar(Transform parent, string title, float x, float y, float w, float h)
    {
        RectTransform root = Box(parent, title, x, y, w, h);
        var scroll = root.gameObject.AddComponent<ScrollRect>();
        var viewport = Box(root, "Viewport", 0, 0, w, h);
        viewport.gameObject.AddComponent<RectMask2D>();
        Background(viewport, new Color(0, 0, 0, 0.01f));
        RectTransform content = Box(viewport, "Content", 0, 0, w, h);
        scroll.viewport = viewport;
        scroll.content = content;
        scroll.vertical = false;
        scroll.movementType = ScrollRect.MovementType.Clamped;
        scroll.scrollSensitivity = 22;
        return content;
    }

    private Button BarButton(RectTransform bar, string title, int index, int count, float width, float maxItemWidth, Action click)
    {
        const float gap = 6f;
        float itemWidth = Mathf.Clamp((width - gap * (count - 1)) / count, 90f, maxItemWidth);
        bar.sizeDelta = new Vector2(Mathf.Max(width, count * (itemWidth + gap) - gap), bar.sizeDelta.y);
        return MakeButton(bar, title, index * (itemWidth + gap), 0f, itemWidth, bar.sizeDelta.y, click);
    }

    private void OnDestroy()
    {
        if (preview?.gridTexture) Destroy(preview.gridTexture);
        if (client)
        {
            client.ReleaseModel(originalModel);
            client.ReleaseModel(editedModel);
        }
        if (ownsFont) Destroy(font);
        if (fillSprite) Destroy(fillSprite);
    }
}

// uGUI InputField uses BaseInput for IME and touch detection even with InputSystemUIInputModule.
internal sealed class TiltBrushTextInput : BaseInput
{
    private Keyboard keyboard;
    private string composition = "";
    private IMECompositionMode mode;
    private Vector2 cursorPosition;

    public override string compositionString => composition;
    public override bool touchSupported => Touchscreen.current != null;
    public override IMECompositionMode imeCompositionMode
    {
        get => mode;
        set { mode = value; keyboard?.SetIMEEnabled(value == IMECompositionMode.On); }
    }

    public override Vector2 compositionCursorPos
    {
        get => cursorPosition;
        set { cursorPosition = value; keyboard?.SetIMECursorPosition(value); }
    }

    private void Update()
    {
        if (keyboard == Keyboard.current) return;
        Detach();
        keyboard = Keyboard.current;
        if (keyboard == null) return;
        keyboard.onIMECompositionChange += OnComposition;
        keyboard.SetIMEEnabled(mode == IMECompositionMode.On);
    }

    private void OnComposition(IMECompositionString value) => composition = value.ToString();

    protected override void OnDisable()
    {
        Detach();
        base.OnDisable();
    }

    private void Detach()
    {
        if (keyboard != null) keyboard.onIMECompositionChange -= OnComposition;
        keyboard = null;
        composition = "";
    }
}
