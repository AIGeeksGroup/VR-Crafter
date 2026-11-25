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
}
