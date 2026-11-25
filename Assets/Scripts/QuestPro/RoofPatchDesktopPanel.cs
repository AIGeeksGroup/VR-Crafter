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
    private RawImage surfaceMap;
    private string surfaceKey;
    private Texture2D surfaceTexture;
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
    // Roof preserves the original tool. Orthographic views use the two
    // displayed coordinates and an independently adjustable front slice/depth.
    private static readonly int[] Directions = { 2, 3, 1, 2, -3, -1, -2 };
    private static readonly string[] Views = { "Roof", "Front +Z", "Right +X", "Top +Y", "Back -Z", "Left -X", "Bottom -Y" };
    private static readonly string[] Styles = { "sample", "frame", "grille", "inset", "outset" };
    private static readonly string[] StyleLabels = { "AI surface", "Glazed frame", "Open grille", "Inset 1 cell", "Raise 1 cell" };
    private int view, style, slice, depth = 4;
    private Vector2Int dragStart, dragEnd;
    private int[] bounds;
    private int[] visibleDepth;
    private Button viewButton, styleButton;
    private Slider sliceSlider, depthSlider;
    private Text depthLabel, instructions;
    private QuestVoxelEditor boxOwner;
    private Texture2D chosenImage;
    private Button imageButton;
    private Button contourButton;
    private bool lasso;
    private int lassoOrigin;
    private readonly List<Vector2Int> path = new();
    private PatchDescriptionPanel descriptionPanel;
    private float[] volumeBaseline;
    private string volumeGeneration;
    private int volumeDirection, volumeRevision;
    private Vector2Int volumePoint;
    private int Direction => Directions[view];
    private int Axis => Mathf.Abs(Direction)-1;
    private int U => Axis == 0 ? 2 : 0;
    private int V => Axis == 1 ? 2 : 1;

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
        panel = Box("Roof patch", overlay.transform, 12, 8, 248, 680);
        panel.gameObject.AddComponent<Image>().color = new Color(.08f,.10f,.13f,.97f);
        instructions = Label(panel, "Click the roof to select a 5 × 5 patch", 8, 6, 232, 32, 15);
        surfaceMap = Box("Textured surface", panel, 12, 42, 224, 224).gameObject.AddComponent<RawImage>();
        surfaceMap.raycastTarget=false;
        surfaceMap.enabled=false;
        map = Box("Roof height map", panel, 12, 42, 224, 224).gameObject.AddComponent<RawImage>();
        var trigger = map.gameObject.AddComponent<EventTrigger>();
        var entry = new EventTrigger.Entry { eventID = EventTriggerType.PointerClick };
        entry.callback.AddListener(e => Pick((PointerEventData)e));
        trigger.triggers.Add(entry);
        BindPointer(trigger, EventTriggerType.PointerDown, e => DragBox(e,true));
        BindPointer(trigger, EventTriggerType.Drag, e => DragBox(e,false));
        BindPointer(trigger, EventTriggerType.EndDrag, e => DragBox(e,false));
        raise = Action("Raise 1 cell", 12, 274, () => { if (QuestVoxelEditor.Active.RaiseSelection() && view==0) lastRaised = picked; });
        clear = Action("Clear selection", 128, 274, ClearBox);
        generate = Action("Get 3D Model", 12, 314, generator.UploadImageAndGenerate);
        submit = Action("Submit Edits", 128, 314, Submit);
        deletePatch = Action("Delete patch", 12, 354, DeletePatch);
        regenerate = Action("Regenerate here", 128, 354,
            () => generator.SubmitRoofPatch("regenerate", generator.HoleCenter, System.Array.Empty<int>(),
                generator.HoleBounds, generator.HoleDirection==0 ? 2 : generator.HoleDirection, Styles[style]));
        inspect = Action("Inspect mesh", 12, 394, InspectMesh);
        imageButton = Action("Choose image", 128, 430, ChooseImage);
        keep = Action("Keep hole", 128, 394, () => {
            volumeBaseline=null;
            generator.SubmitRoofPatch("keep", generator.HoleCenter, System.Array.Empty<int>());
        });
        contourButton=Action("Tool: Box",12,430,() => {
            ClearBox();
            lasso=!lasso;
            contourButton.GetComponentInChildren<Text>().text=lasso ? "Tool: Lasso" : "Tool: Box";
            instructions.text=lasso ? "Trace an outline; depth follows each visible column." : "Drag across the surface. Adjust slice and depth.";
        });
        descriptionPanel=overlay.AddComponent<PatchDescriptionPanel>();
        descriptionPanel.Initialize(generator);
        status = Label(panel, "", 8, 466, 232, 38, 13);
        measurement = Label(panel, "", 8, 502, 232, 36, 13);
        viewButton = Action("View: Roof", 12, 540, ChangeView);
        styleButton = Action("AI surface", 128, 540, () => {
            style=(style+1)%Styles.Length;
            styleButton.GetComponentInChildren<Text>().text=StyleLabels[style];
        });
        depthLabel = Label(panel,"",8,578,232,26,14);
        sliceSlider = Range("Front slice",608,0,63,0, value => { slice=(int)value; ApplyBox(); });
        depthSlider = Range("Box depth",642,1,64,4, value => { depth=(int)value; ApplyBox(); });
    }

    private void ChooseImage()
    {
        string path = EditorUtility.OpenFilePanelWithFilters("Reference image", "",
            new[] { "PNG or JPEG", "png,jpg,jpeg" });
        if (string.IsNullOrEmpty(path)) return;
        Texture2D next = new Texture2D(2,2);
        try
        {
            if (!next.LoadImage(System.IO.File.ReadAllBytes(path)))
                throw new System.IO.InvalidDataException("Could not decode this image.");
            generator.SetReferenceImage(next);
            if (chosenImage!=null) Destroy(chosenImage);
            chosenImage=next;
            generator.ReportStatus("Ready: "+System.IO.Path.GetFileName(path));
        }
        catch (System.Exception e)
        {
            Destroy(next);
            generator.ReportStatus(e.Message);
        }
    }

    private static void BindPointer(EventTrigger trigger, EventTriggerType type, System.Action<PointerEventData> action)
    {
        var entry = new EventTrigger.Entry { eventID = type };
        entry.callback.AddListener(e => action((PointerEventData)e));
        trigger.triggers.Add(entry);
    }

    private Slider Range(string name,int y,int min,int max,int value,UnityAction<float> callback)
    {
        Label(panel,name,6,y,78,24,13);
        var track=Box(name,panel,88,y,146,22);
        track.gameObject.AddComponent<Image>().color=new Color(.18f,.25f,.30f);
        var slider=track.gameObject.AddComponent<Slider>();
        var handle=Box("Handle",track,0,0,10,22);
        slider.handleRect=handle;
        slider.targetGraphic=handle.gameObject.AddComponent<Image>();
        slider.wholeNumbers=true;
        slider.minValue=min;
        slider.maxValue=max;
        slider.value=value;
        slider.onValueChanged.AddListener(callback);
        return slider;
    }

    private void ClearBox()
    {
        path.Clear();
        bounds=null;
        boxOwner=null;
        QuestVoxelEditor.Active?.ClearSelection();
        version=-1;
    }

    private void ChangeView()
    {
        ClearBox();
        view=(view+1)%Views.Length;
        viewButton.GetComponentInChildren<Text>().text="View: "+Views[view];
        instructions.text=view==0 ? "Click the roof to select a 5 × 5 patch" :
            lasso ? "Trace an outline; depth follows each visible column." : "Drag across the surface. Adjust slice and depth.";
        lastRaised=null;
    }

    private void DragBox(PointerEventData e,bool start)
    {
        if (view==0 || !generator.CanSubmitEdits || generator.HasPendingHole || e.button!=PointerEventData.InputButton.Left) return;
        var rect=map.rectTransform;
        if (!RectTransformUtility.ScreenPointToLocalPointInRectangle(rect,e.position,e.pressEventCamera,out var point)) return;
        var uv=Rect.PointToNormalized(rect.rect,point);
        int n=generator.GridSize;
        dragEnd=new Vector2Int(Mathf.Clamp((int)(uv.x*n),0,n-1),Mathf.Clamp((int)(uv.y*n),0,n-1));
        if (start)
        {
            path.Clear();
            dragStart=dragEnd;
            boxOwner=QuestVoxelEditor.Active;
            int hit=visibleDepth[dragStart.y*n+dragStart.x];
            if (hit>=0) { slice=hit; sliceSlider.SetValueWithoutNotify(hit); }
            lassoOrigin=slice;
        }
        if (lasso && (path.Count==0 || path[path.Count-1]!=dragEnd) && path.Count<1024) path.Add(dragEnd);
        ApplyBox();
    }

    private void ApplyBox()
    {
        if (view==0 || !generator.CanSubmitEdits || boxOwner==null || boxOwner!=QuestVoxelEditor.Active || generator.HasPendingHole) return;
        if(lasso) { ApplyContour(); return; }
        Vector3Int lo=default,hi=default;
        lo[U]=Mathf.Min(dragStart.x,dragEnd.x); hi[U]=Mathf.Max(dragStart.x,dragEnd.x);
        lo[V]=Mathf.Min(dragStart.y,dragEnd.y); hi[V]=Mathf.Max(dragStart.y,dragEnd.y);
        int end=Mathf.Clamp(slice-System.Math.Sign(Direction)*(depth-1),0,generator.GridSize-1);
        lo[Axis]=Mathf.Min(slice,end); hi[Axis]=Mathf.Max(slice,end);
        bounds=new[]{lo.x,lo.y,lo.z,hi.x,hi.y,hi.z};
        picked=new Vector2Int((lo.x+hi.x)/2,(lo.z+hi.z)/2);
        boxOwner.SelectBox(lo,hi);
        version=-1;
    }

    private bool Encloses(int x,int y)
    {
        bool inside=false;
        for(int i=0,j=path.Count-1;i<path.Count;j=i++)
        {
            var a=path[j]; var b=path[i];
            int cross=(b.x-a.x)*(y-a.y)-(b.y-a.y)*(x-a.x);
            if(cross==0 && x>=Mathf.Min(a.x,b.x) && x<=Mathf.Max(a.x,b.x) && y>=Mathf.Min(a.y,b.y) && y<=Mathf.Max(a.y,b.y)) return true;
            if((a.y>y)!=(b.y>y) && (cross>0)==(b.y>a.y)) inside=!inside;
        }
        return inside;
    }

    private void ApplyContour()
    {
        int n=generator.GridSize;
        version=-1;
        bounds=null;
        // A straight drag is an unfinished lasso, including paths sampled at
        // several collinear cells.
        if(path.Count<3 || !path.Exists(p=>(p.x-path[0].x)*(path[1].y-path[0].y)!=(p.y-path[0].y)*(path[1].x-path[0].x)))
        { boxOwner.ClearSelection(); return; }
        var lows=new int[n*n]; var highs=new int[n*n];
        System.Array.Fill(highs,-1);
        var lo=new Vector3Int(n,n,n); var hi=new Vector3Int(-1,-1,-1);
        for(int y=0;y<n;y++)
        for(int x=0;x<n;x++)
        {
            int i=y*n+x;
            if(visibleDepth[i]<0 || !Encloses(x,y)) continue;
            int front=visibleDepth[i]+slice-lassoOrigin;
            int end=front-System.Math.Sign(Direction)*(depth-1);
            lows[i]=Mathf.Max(0,Mathf.Min(front,end)); highs[i]=Mathf.Min(n-1,Mathf.Max(front,end));
            if(lows[i]>highs[i]) continue;
            lo[U]=Mathf.Min(lo[U],x); hi[U]=Mathf.Max(hi[U],x);
            lo[V]=Mathf.Min(lo[V],y); hi[V]=Mathf.Max(hi[V],y);
            lo[Axis]=Mathf.Min(lo[Axis],lows[i]); hi[Axis]=Mathf.Max(hi[Axis],highs[i]);
        }
        boxOwner.SelectDepthColumns(U,V,Axis,n,lows,highs);
        if(boxOwner.SelectionCount==0) return;
        bounds=new[]{lo.x,lo.y,lo.z,hi.x,hi.y,hi.z};
        picked=new Vector2Int((lo.x+hi.x)/2,(lo.z+hi.z)/2);
    }

    private int[] PackContour()
    {
        if(!lasso || view==0) return null;
        var packed=new int[path.Count*2];
        for(int i=0;i<path.Count;i++) { packed[i*2]=path[i].x; packed[i*2+1]=path[i].y; }
        return packed;
    }

    private static void DrawContour(Color32[] pixels,int n,int[] points,Color32 color)
    {
        for(int i=0;i<points.Length;i+=2)
        {
            int j=(i+2)%points.Length, x=points[i],y=points[i+1];
            int dx=points[j]-x,dy=points[j+1]-y,steps=Mathf.Max(Mathf.Abs(dx),Mathf.Abs(dy));
            for(int k=0;k<=steps;k++)
            {
                float t=steps==0 ? 0 : (float)k/steps;
                pixels[Mathf.RoundToInt(y+t*dy)*n+Mathf.RoundToInt(x+t*dx)]=color;
            }
        }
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
        string wanted=lasso && view!=0 && ready && generator.SupportsContourDesign ?
            $"{generator.GenerationUrl}/revisions/{generator.CurrentRevision}/views/{Direction}.png" : null;
        if(surfaceKey!=wanted)
        {
            surfaceKey=wanted; surfaceMap.enabled=false; version=-1;
            if(wanted!=null) StartCoroutine(LoadSurfaceView(wanted));
        }
        bool canBox=ready && generator.SupportsVolumes;
        contourButton.interactable=canBox && view!=0 && !generator.HasPendingHole && generator.SupportsContourDesign;
        viewButton.interactable=canBox && !generator.HasPendingHole;
        styleButton.interactable=canBox && (generator.HasPendingHole ? generator.HoleBounds?.Length==6 : view!=0);
        sliceSlider.interactable=depthSlider.interactable=canBox && view!=0 && !generator.HasPendingHole;
        depthLabel.text=view==0 ? "" : $"Slice {slice}   ·   Depth {depth} cells";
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
        if (volumeBaseline!=null && ready && !generator.HasPendingHole && generator.CurrentRevision==volumeRevision+2 &&
            generator.GenerationUrl==volumeGeneration && generator.HasAlignedModel)
        {
            var after=Measure(volumePoint,volumeDirection);
            if (after!=null)
            {
                measuredGeneration=volumeGeneration;
                measurement.text=RoofSurfaceHeight.Compare(volumeBaseline,after,volumePoint,"Surface");
                Debug.Log("[Volume patch] "+measurement.text);
            }
            volumeBaseline=null;
        }
        generate.interactable = !generator.IsRunning;
        imageButton.interactable = generate.interactable;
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
        visibleDepth = new int[n*n];
        System.Array.Fill(visibleDepth,-1);
        var highlights=new bool[n*n];
        System.Array.Fill(pixels, new Color32(39,47,54,255));
        editor.GetComponentsInChildren(false,voxels);
        foreach (var v in voxels)
        {
            if (v.IsOutsideGrid) continue;
            var cell=v.Cell;
            int index=cell[V]*n+cell[U], d=cell[Axis];
            highlights[index]|=v.IsSelected;
            if (visibleDepth[index]>=0 && (d-visibleDepth[index])*Direction<0) continue;
            visibleDepth[index]=d;
            pixels[index]=Color.Lerp(new Color(.15f,.32f,.38f), new Color(.90f,.94f,.88f),
                (Direction>0 ? d+1f : n-d)/n);
        }
        for(int i=0;i<highlights.Length;i++)
        {
            if(highlights[i]) pixels[i]=surfaceMap.enabled ? new Color32(255,75,205,140) : QuestVoxelEditor.SelectedColor;
            else if(surfaceMap.enabled) pixels[i]=new Color32(0,0,0,0);
        }
        int[] outline = generator.HasPendingHole ? generator.HoleBounds : bounds;
        var curve=generator.HasPendingHole ? generator.HoleContour : boxOwner==editor ? PackContour() : null;
        if(curve!=null && curve.Length>=2)
            DrawContour(pixels,n,curve,generator.HasPendingHole ? new Color32(255,185,65,255) : new Color32(100,241,255,255));
        else if ((generator.HasPendingHole || boxOwner==editor) && outline?.Length==6)
        {
            for (int y=outline[V]; y<=outline[V+3]; y++)
            for (int x=outline[U]; x<=outline[U+3]; x++)
                if (x==outline[U] || x==outline[U+3] || y==outline[V] || y==outline[V+3])
                    pixels[y*n+x]=generator.HasPendingHole ? new Color32(255,185,65,255) : QuestVoxelEditor.SelectedColor;
        }
        else if (generator.HasPendingHole)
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
        if (view!=0 || e.button != PointerEventData.InputButton.Left || !generator.CanSubmitEdits) return;
        var r = map.rectTransform;
        if (!RectTransformUtility.ScreenPointToLocalPointInRectangle(r,e.position,e.pressEventCamera,out var p) || !r.rect.Contains(p)) return;
        Vector2 uv = Rect.PointToNormalized(r.rect,p);
        picked = new Vector2Int(Mathf.FloorToInt(uv.x*generator.GridSize), Mathf.FloorToInt(uv.y*generator.GridSize));
        QuestVoxelEditor.Active.SelectRoofPatch(picked.x,picked.y);
    }

    private System.Collections.IEnumerator LoadSurfaceView(string url)
    {
        using(var r=UnityEngine.Networking.UnityWebRequestTexture.GetTexture(url))
        {
            r.timeout=30;
            yield return r.SendWebRequest();
            if(surfaceKey!=url || r.result!=UnityEngine.Networking.UnityWebRequest.Result.Success) yield break;
            if(surfaceTexture!=null) Destroy(surfaceTexture);
            surfaceTexture=UnityEngine.Networking.DownloadHandlerTexture.GetContent(r);
            surfaceMap.texture=surfaceTexture; surfaceMap.enabled=true; version=-1;
        }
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
        if(view!=0 && bounds!=null && generator.HasAlignedModel)
        {
            volumePoint=new Vector2Int((bounds[U]+bounds[U+3])/2,(bounds[V]+bounds[V+3])/2);
            volumeDirection=Direction;
            volumeGeneration=generator.GenerationUrl;
            volumeRevision=generator.CurrentRevision;
            volumeBaseline=Measure(volumePoint,Direction);
        }
        generator.SubmitRoofPatch("delete",picked,ids.ToArray(),view==0 ? null : bounds,Direction,
            contour:PackContour(),depth:depth,offset:slice-lassoOrigin);
    }

    private float[] Measure(Vector2Int cell,int direction=2)
    {
        try { return RoofSurfaceHeight.Measure(generator,cell,direction); }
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
        if(surfaceTexture!=null) Destroy(surfaceTexture);
        if (chosenImage != null) Destroy(chosenImage);
    }
}
#endif
