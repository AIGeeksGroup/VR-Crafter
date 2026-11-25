#if UNITY_EDITOR
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.EventSystems;
using UnityEngine.UI;

/// <summary>Mouse controls for the Game view while playing without a headset.</summary>
public sealed class RoofPatchDesktopPanel : MonoBehaviour
{
    private ModelGenerationServerTest_Voxel generator;
    private QuestVoxelEditor displayed;
    private Canvas canvas;
    private RectTransform panel;
    private RawImage map;
    private Texture2D texture;
    private Button generate, raise, clear, submit, inspect;
    private Button deletePatch, regenerate, keep;
    private Text status;
    private int version = -1;
    private readonly List<GeneratedVoxel> voxels = new();
    private Vector2Int picked;
    private Vector2Int? lastRaised;
    private float[] before;
    private string measuredGeneration;
    private int expectedRevision;
    private Text measurement;

    private void Start()
    {
        generator = GetComponent<ModelGenerationServerTest_Voxel>();
        var overlay = new GameObject("Roof patch desktop controls", typeof(RectTransform), typeof(Canvas),
            typeof(CanvasScaler), typeof(GraphicRaycaster));
        overlay.transform.SetParent(transform, false);
        canvas = overlay.GetComponent<Canvas>();
        canvas.renderMode = RenderMode.ScreenSpaceOverlay;
        canvas.sortingOrder = 100;
        var scaler = overlay.GetComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(1152, 720);
        scaler.matchWidthOrHeight = 1;
        panel = Box("Roof patch", overlay.transform, 12, 12, 248, 544);
        panel.gameObject.AddComponent<Image>().color = new Color(.08f,.10f,.13f,.97f);
        Label(panel, "Click the roof to select a 5 × 5 patch", 8, 6, 232, 32, 15);
        map = Box("Roof height map", panel, 12, 42, 224, 224).gameObject.AddComponent<RawImage>();
        var trigger = map.gameObject.AddComponent<EventTrigger>();
        var entry = new EventTrigger.Entry { eventID = EventTriggerType.PointerClick };
        entry.callback.AddListener(e => Pick((PointerEventData)e));
        trigger.triggers.Add(entry);
        raise = Action("Raise 1 cell", 12, 274, () => { if (QuestVoxelEditor.Active.RaiseSelection()) lastRaised = picked; });
        clear = Action("Clear selection", 128, 274, () => QuestVoxelEditor.Active.ClearSelection());
        generate = Action("Get 3D Model", 12, 314, generator.UploadImageAndGenerate);
        submit = Action("Submit Edits", 128, 314, Submit);
        deletePatch = Action("Delete patch", 12, 354, DeletePatch);
        regenerate = Action("Regenerate here", 128, 354,
            () => generator.SubmitRoofPatch("regenerate", generator.HoleCenter, System.Array.Empty<int>()));
        inspect = Action("Inspect mesh", 12, 394, InspectMesh);
        keep = Action("Keep hole", 128, 394,
            () => generator.SubmitRoofPatch("keep", generator.HoleCenter, System.Array.Empty<int>()));
        status = Label(panel, "", 10, 431, 228, 60, 14);
        measurement = Label(panel, "", 10, 490, 228, 48, 14);
    }

    private static RectTransform Box(string name, Transform parent, int x, int y, int w, int h)
    {
        var r = (RectTransform)new GameObject(name, typeof(RectTransform)).transform;
        r.SetParent(parent, false);
        r.pivot = r.anchorMin = r.anchorMax = new Vector2(0,1);
        r.anchoredPosition = new Vector2(x,-y);
        r.sizeDelta = new Vector2(w,h);
        return r;
    }

    private static Text Label(Transform parent, string value, int x, int y, int w, int h, int size)
    {
        var t = Box("Label", parent, x,y,w,h).gameObject.AddComponent<Text>();
        t.font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
        t.fontSize = size;
        t.text = value;
        t.alignment = TextAnchor.MiddleCenter;
        t.raycastTarget = false;
        return t;
    }

    private Button Action(string title, int x, int y, UnityAction action)
    {
        var obj = Box("Desktop " + title, panel, x,y,108,34).gameObject;
        var background = obj.AddComponent<Image>();
        background.color = new Color(.30f,.43f,.54f);
        var b = obj.AddComponent<Button>();
        b.targetGraphic = background;
        b.onClick.AddListener(action);
        Label(obj.transform, title, 0,0,108,34,14);
        return b;
    }

    private void LateUpdate()
    {
        bool desktop = !OVRManager.isHmdPresent;
        if (canvas.gameObject.activeSelf != desktop) canvas.gameObject.SetActive(desktop);
        if (!desktop) return;
        var editor = QuestVoxelEditor.Active;
        bool ready = generator.CanSubmitEdits;
        if (before != null && !generator.IsRunning)
        {
            var baseline = before;
            before = null;
            if (ready && generator.HasAlignedModel && generator.GenerationUrl == measuredGeneration &&
                generator.CurrentRevision == expectedRevision && lastRaised.HasValue)
            {
                var after = Measure(lastRaised.Value);
                if (after != null)
                {
                    measurement.text = RoofSurfaceHeight.Compare(baseline,after,lastRaised.Value);
                    Debug.Log("[Roof patch] " + measurement.text);
                }
                lastRaised = null;
            }
        }
        if (displayed != editor && !generator.IsRunning) lastRaised = null;
        if (measurement.text.Length > 0 && generator.GenerationUrl != measuredGeneration) measurement.text = "";
        generate.interactable = !generator.IsRunning;
        submit.interactable = map.raycastTarget = ready && !generator.HasPendingHole;
        deletePatch.interactable = ready && generator.SupportsRoofPatches && !generator.HasPendingHole && editor.SelectionCount > 0;
        regenerate.interactable = ready && generator.SupportsRoofPatches && generator.HasPendingHole;
        keep.interactable = regenerate.interactable;
        raise.interactable = clear.interactable = ready && !generator.HasPendingHole && editor.SelectionCount > 0;
        inspect.interactable = !generator.IsRunning && generator.LoadedModel != null;
        status.text = ready && editor.SelectionCount > 0
            ? $"{editor.SelectionCount} selected\n{generator.StatusMessage}" : generator.StatusMessage;
        if (ready && generator.HasPendingHole && generator.StatusMessage.StartsWith("Revision "))
            status.text = $"Hole saved at {generator.HoleCenter}. Regenerate here to fill it.";
        if (editor == null || editor.transform != generator.VoxelRoot)
        {
            map.enabled = false;
            displayed = null;
            return;
        }
        if (displayed == editor && version == editor.DisplayVersion) return;
        displayed = editor;
        version = editor.DisplayVersion;
        int n = generator.GridSize;
        if (texture == null || texture.width != n)
        {
            if (texture != null) Destroy(texture);
            texture = new Texture2D(n,n,TextureFormat.RGBA32,false) { filterMode = FilterMode.Point };
            map.texture = texture;
        }
        var pixels = new Color32[n*n];
        var top = new int[n*n];
        System.Array.Fill(pixels, new Color32(39,47,54,255));
        editor.GetComponentsInChildren(false,voxels);
        foreach (var v in voxels)
        {
            if (v.IsOutsideGrid) continue;
            int index = v.z*n+v.x;
            if (v.y+1 < top[index]) continue;
            top[index] = v.y+1;
            pixels[index] = v.IsSelected ? QuestVoxelEditor.SelectedColor :
                Color.Lerp(new Color(.15f,.32f,.38f), new Color(.90f,.94f,.88f), (v.y+1f)/n);
        }
        if (generator.HasPendingHole)
        {
            Vector2Int h = generator.HoleCenter;
            for (int z = Mathf.Max(0,h.y-2); z <= Mathf.Min(n-1,h.y+2); z++)
            for (int x = Mathf.Max(0,h.x-2); x <= Mathf.Min(n-1,h.x+2); x++)
                if (Mathf.Abs(x-h.x)==2 || Mathf.Abs(z-h.y)==2) pixels[z*n+x] = new Color32(255,185,65,255);
        }
        texture.SetPixels32(pixels);
        texture.Apply(false);
        map.enabled = true;
    }

    private void Pick(PointerEventData e)
    {
        if (e.button != PointerEventData.InputButton.Left || !generator.CanSubmitEdits) return;
        var r = map.rectTransform;
        if (!RectTransformUtility.ScreenPointToLocalPointInRectangle(r,e.position,e.pressEventCamera,out var p) || !r.rect.Contains(p)) return;
        Vector2 uv = Rect.PointToNormalized(r.rect,p);
        picked = new Vector2Int(Mathf.FloorToInt(uv.x*generator.GridSize), Mathf.FloorToInt(uv.y*generator.GridSize));
        QuestVoxelEditor.Active.SelectRoofPatch(picked.x,picked.y);
    }

    private void Submit()
    {
        if (!generator.CanSubmitEdits) return;
        measurement.text = "";
        if (lastRaised.HasValue && generator.HasAlignedModel)
        {
            measuredGeneration = generator.GenerationUrl;
            expectedRevision = generator.CurrentRevision+1;
            before = Measure(lastRaised.Value);
        }
        generator.SubmitEdits();
    }

    private void DeletePatch()
    {
        var editor = QuestVoxelEditor.Active;
        if (!generator.CanSubmitEdits || editor.SelectionCount == 0) return;
        var ids = new List<int>(editor.SelectionCount);
        editor.GetComponentsInChildren(false,voxels);
        foreach (var voxel in voxels) if (voxel.IsSelected) ids.Add(voxel.id);
        generator.SubmitRoofPatch("delete",picked,ids.ToArray());
    }

    private float[] Measure(Vector2Int cell)
    {
        try { return RoofSurfaceHeight.Measure(generator,cell); }
        catch (System.Exception error)
        {
            measurement.text = "Surface measurement unavailable.";
            Debug.LogWarning("[Roof patch] " + error.Message);
            return null;
        }
    }

    private void InspectMesh()
    {
        var model = generator.LoadedModel;
        if (model == null) return;
        var sceneView = EditorWindow.GetWindow<SceneView>();
        Selection.activeGameObject = model;
        SceneVisibilityManager.instance.Isolate(model,true);
        sceneView.FrameSelected();
        sceneView.Focus();
    }

    private void OnDestroy()
    {
        if (texture != null) Destroy(texture);
    }
}
#endif
