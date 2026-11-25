using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;
using UnityEngine.UI;

/// <summary>Run the rear-window edit through Unity's actual mouse and UI event path.</summary>
[InitializeOnLoad]
public static class VolumeMouseValidation
{
    private const string Key = "VolumeMouseValidation";
    private static readonly Stack<IEnumerator> Steps = new();
    private static Mouse mouse;
    private static double deadline;
    private static int frame = -1;

    static VolumeMouseValidation() { EditorApplication.update += Tick; }
    public static void Run()
    {
        EditorSceneManager.OpenScene("Assets/Scenes/SampleScene.unity");
        SessionState.SetBool(Key,true);
        EditorApplication.EnterPlaymode();
    }

    private static void Tick()
    {
        if (!SessionState.GetBool(Key,false) || !EditorApplication.isPlaying || Time.time<3 || frame==Time.frameCount) return;
        frame=Time.frameCount;
        try
        {
            if (Steps.Count==0) { deadline=EditorApplication.timeSinceStartup+1800; Steps.Push(Check()); }
            Require(EditorApplication.timeSinceStartup<deadline,"timeout");
            while (Steps.Count>0)
            {
                var it=Steps.Peek();
                if (!it.MoveNext()) { Steps.Pop(); continue; }
                if (it.Current is IEnumerator next) { Steps.Push(next); continue; }
                return;
            }
            Debug.Log("VOLUME_MOUSE PASS");
            SessionState.SetBool(Key,false);
            EditorApplication.Exit(0);
        }
        catch(Exception error)
        {
            Debug.LogError("VOLUME_MOUSE FAILED "+error);
            SessionState.SetBool(Key,false);
            EditorApplication.Exit(1);
        }
    }

    private static void Require(bool ok,string reason)
    {
        if (!ok) throw new InvalidOperationException(reason);
    }

    private static Vector2 Point(string name,float u,float v)
    {
        Canvas.ForceUpdateCanvases();
        var obj=GameObject.Find(name);
        Require(obj!=null,"Missing "+name);
        var r=(RectTransform)obj.transform;
        var pos=RectTransformUtility.WorldToScreenPoint(null,r.TransformPoint(Rect.NormalizedToPoint(r.rect,new Vector2(u,v))));
        var hits=new List<RaycastResult>();
        var events=EventSystem.current;
        events.RaycastAll(new PointerEventData(events){position=pos},hits);
        Require(hits.Count>0 && hits[0].gameObject.transform.IsChildOf(obj.transform),"UI ray missed "+name);
        return pos;
    }

    private static IEnumerator Send(Vector2 pos,bool down)
    {
        InputSystem.QueueStateEvent(mouse,new MouseState{position=pos}.WithButton(MouseButton.Left,down));
        InputSystem.Update();
        yield return null; yield return null;
    }

    private static IEnumerator Click(string name,float u=.5f)
    {
        var point=Point(name,u,.5f);
        yield return Send(point,false);
        yield return Send(point,true);
        yield return Send(point,false);
    }

    private static IEnumerator DragWindow()
    {
        var a=Point("Roof height map",22.5f/64,20.5f/64);
        var b=Point("Roof height map",29.5f/64,27.5f/64);
        yield return Send(a,false);
        yield return Send(a,true);
        yield return Send((a+b)/2,true);
        yield return Send(b,true);
        yield return Send(b,false);
    }

    private static IEnumerator Check()
    {
        Application.runInBackground=true;
        InputSystem.settings.backgroundBehavior=InputSettings.BackgroundBehavior.IgnoreFocus;
        InputSystem.settings.editorInputBehaviorInPlayMode=InputSettings.EditorInputBehaviorInPlayMode.AllDeviceInputAlwaysGoesToGameView;
        mouse=InputSystem.AddDevice<Mouse>("VolumeTestMouse");
        mouse.MakeCurrent();
        var gen=UnityEngine.Object.FindFirstObjectByType<ModelGenerationServerTest_Voxel>();
        double started=EditorApplication.timeSinceStartup;
        yield return Click("Desktop Get 3D Model");
        Require(gen.IsRunning,"Generate did not start");
        while(gen.IsRunning) yield return null;
        Require(gen.CanSubmitEdits && gen.SupportsVolumes,gen.StatusMessage);
        var original=gen.VoxelRoot.GetComponentsInChildren<GeneratedVoxel>().ToDictionary(v=>v.id,v=>v.Cell);
        string url=gen.GenerationUrl;
        Debug.Log($"VOLUME_MOUSE generation={url} initial_seconds={EditorApplication.timeSinceStartup-started:F1}");
        if(Array.IndexOf(Environment.GetCommandLineArgs(),"-contourText")>=0)
        {
            yield return ContourText(gen);
            yield break;
        }
        for(int i=0;i<4;i++) yield return Click("Desktop View: Roof");
        yield return DragWindow();
        yield return Click("Box depth",.15f);
        yield return Click("Desktop Clear selection");
        Require(QuestVoxelEditor.Active.SelectionCount==0,"Clear did not cancel preview");
        yield return DragWindow();
        var ids=gen.VoxelRoot.GetComponentsInChildren<GeneratedVoxel>().Where(v=>v.IsSelected).Select(v=>v.id).ToHashSet();
        Require(ids.Count>0,"Window preview was empty");
        yield return Click("Desktop AI surface"); // Glazed frame
        started=EditorApplication.timeSinceStartup;
        yield return Click("Desktop Delete patch");
        while(gen.IsRunning) yield return null;
        Require(gen.HasPendingHole && gen.CurrentRevision==1 && gen.HoleDirection==-3,gen.StatusMessage);
        int[] box=gen.HoleBounds;
        Require(box.Length==6 && box[0]==22 && box[1]==20 && box[3]==29 && box[4]==27 && box[5]-box[2]>=5,"Wrong dragged box");
        Require(ids.SetEquals(original.Where(k=> Enumerable.Range(0,3).All(i=>k.Value[i]>=box[i] && k.Value[i]<=box[i+3])).Select(k=>k.Key)),"Preview/volume disagreement");
        var kept=gen.VoxelRoot.GetComponentsInChildren<GeneratedVoxel>().ToDictionary(v=>v.id,v=>v.Cell);
        Require(kept.Count+ids.Count==original.Count && kept.All(k=>!ids.Contains(k.Key) && original[k.Key]==k.Value),"Deletion changed exterior IDs");
        Debug.Log($"VOLUME_MOUSE deletion_seconds={EditorApplication.timeSinceStartup-started:F1}");
        yield return null;
        started=EditorApplication.timeSinceStartup;
        yield return Click("Desktop Regenerate here");
        while(gen.IsRunning) yield return null;
        Require(gen.CurrentRevision==2 && !gen.HasPendingHole && gen.GenerationUrl==url,gen.StatusMessage);
        var final=gen.VoxelRoot.GetComponentsInChildren<GeneratedVoxel>().ToDictionary(v=>v.id,v=>v.Cell);
        Require(kept.All(k=>final[k.Key]==k.Value) && !ids.Any(final.ContainsKey),"Refill changed exterior or reused deleted IDs");
        var filters=gen.LoadedModel.GetComponentsInChildren<MeshFilter>(true);
        int submeshes=filters.Sum(f=>f.sharedMesh.subMeshCount);
        Require(submeshes>=3,"New frame and glazing materials did not load");
        Debug.Log($"VOLUME_MOUSE box={string.Join(",",box)} deleted={ids.Count} new={final.Count-kept.Count} kept={kept.Count} submeshes={submeshes} refill_seconds={EditorApplication.timeSinceStartup-started:F1}");
        yield return null;
        yield return Click("Desktop Inspect mesh");
        Require(Selection.activeGameObject==gen.LoadedModel && SceneVisibilityManager.instance.IsCurrentStageIsolated(),
                "Scene inspection did not isolate the new model");
        SceneVisibilityManager.instance.ExitIsolation();
    }

    private static IEnumerator Trace(int dx)
    {
        var points=new[]{new Vector2Int(20,18),new Vector2Int(32,18),new Vector2Int(32,29),
            new Vector2Int(27,29),new Vector2Int(27,24),new Vector2Int(20,24),new Vector2Int(20,18)};
        Vector2 pos=default;
        foreach(var p in points)
        {
            var next=Point("Roof height map",(p.x+dx+.5f)/64,(p.y+.5f)/64);
            if(pos==default) yield return Send(next,false);
            yield return Send(next,true);
            pos=next;
        }
        yield return Send(pos,false);
    }

    private static IEnumerator WaitFor(Func<bool> predicate,string message,int seconds=60)
    {
        var until=EditorApplication.timeSinceStartup+seconds;
        while(!predicate())
        {
            Require(EditorApplication.timeSinceStartup<until,message);
            yield return null;
        }
    }

    private static IEnumerator ContourText(ModelGenerationServerTest_Voxel gen)
    {
        bool interpret=Array.IndexOf(Environment.GetCommandLineArgs(),"-interpretBrief")>=0;
        Require(gen.SupportsContourDesign,"Backend does not support contour edits");
        for(int i=0;i<4;i++) yield return Click("Desktop View: Roof");
        yield return Click("Desktop Tool: Box");
        yield return Click("Box depth",.15f);
        yield return Click("Desktop Describe edit");
        var field=GameObject.Find("Edit description").GetComponent<InputField>();
        var preview=GameObject.Find("Design preview").GetComponent<RawImage>();
        var apply=GameObject.Find("Desktop Apply preview").GetComponent<Button>();
        for(int round=0; round<2; round++)
        {
            int dx=round*12;
            yield return WaitFor(()=>GameObject.Find("Textured surface").GetComponent<RawImage>().enabled,"No textured tracing map");
            var original=gen.VoxelRoot.GetComponentsInChildren<GeneratedVoxel>().ToDictionary(v=>v.id,v=>v.Cell);
            yield return Trace(dx);
            var ids=gen.VoxelRoot.GetComponentsInChildren<GeneratedVoxel>().Where(v=>v.IsSelected).Select(v=>v.id).ToHashSet();
            Require(ids.Count>0 && original.Any(k=>k.Value.x==22+dx && k.Value.y==27) &&
                    !ids.Any(i=>original[i].x<27+dx && original[i].y>24),"Concave notch leaked");
            yield return Click("Desktop Delete patch");
            while(gen.IsRunning) yield return null;
            Require(gen.HasPendingHole && gen.HoleContour?.Length>=6,gen.StatusMessage);
            var remaining=gen.VoxelRoot.GetComponentsInChildren<GeneratedVoxel>().ToDictionary(v=>v.id,v=>v.Cell);
            Require(remaining.Count+ids.Count==original.Count && remaining.All(k=>!ids.Contains(k.Key)&&original[k.Key]==k.Value),"Contour delete mismatch");
            if(round==0)
            {
                field.text="让金鱼在窗里游动";
                yield return Click("Desktop Preview");
                yield return WaitFor(()=>GameObject.Find("Description editor").GetComponentsInChildren<Text>()
                    .Any(t=>t.text.Contains("Unrecognized")||t.text.Contains("Describe a window")),"Unsupported request was not reported");
                Require(!apply.interactable && gen.CurrentRevision==1,"Invalid brief was applied");
            }
            else yield return Click("Desktop Structure");
            field.text=round==0 ? (interpret ? "想要一扇老教堂那样的窗：顶部是半圆，深褐色的木边，透出蜂蜜一样暖的光。" :
                "换成拱形胡桃木窗，配琥珀色玻璃") : (interpret ? "象牙白的瓷砖上，一条钴蓝色的锦鲤绕着荷叶游动，传统青花瓷花纹" :
                "a cobalt blue koi fish and lotus leaves in a delicate blue and white porcelain pattern on ivory ceramic");
            yield return Click("Desktop Preview");
            yield return WaitFor(()=>preview.enabled && apply.interactable,"No applicable preview",260);
            string folder=Environment.GetEnvironmentVariable("VRCRAFTER_PREVIEW_RESULTS");
            if(!string.IsNullOrEmpty(folder)) System.IO.File.WriteAllBytes(System.IO.Path.Combine(folder,$"unity-preview-{round}.png"),
                ((Texture2D)preview.texture).EncodeToPNG());
            yield return Click("Desktop Apply preview");
            while(gen.IsRunning) yield return null;
            Require(!gen.HasPendingHole && gen.CurrentRevision==2+2*round,gen.StatusMessage);
            var filled=gen.VoxelRoot.GetComponentsInChildren<GeneratedVoxel>().ToDictionary(v=>v.id,v=>v.Cell);
            Require(remaining.All(k=>filled[k.Key]==k.Value) && !ids.Any(filled.ContainsKey),"Exterior or deleted ID mismatch");
            var names=gen.LoadedModel.GetComponentsInChildren<MeshRenderer>().SelectMany(r=>r.sharedMaterials).Select(m=>m.name).Distinct().ToArray();
            Require(names.Any(n=>n.Contains(round==0 ? (interpret?"wood frame":"walnut wood frame") : "Prompt image relief")),string.Join(",",names));
            Debug.Log($"CONTOUR_TEXT revision={gen.CurrentRevision} deleted={ids.Count} retained={remaining.Count} added={filled.Count-remaining.Count} materials={string.Join(",",names)}");
        }
        Debug.Log("CONTOUR_TEXT PASS");
    }
}
