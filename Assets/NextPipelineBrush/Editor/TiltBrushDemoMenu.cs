#if UNITY_EDITOR
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem.UI;
using UnityEngine.SceneManagement;

public static class TiltBrushDemoMenu
{
    private const string ScenePath = "Assets/NextPipelineBrush/TiltBrushDemo.unity";
    private const string PedestalMaterialPath = "Assets/NextPipelineBrush/TiltBrushPedestal.mat";

    [MenuItem("VR-Crafter/Open Tilt-Brush Demo Scene")]
    public static void OpenDemoScene()
    {
        if (EditorApplication.isPlayingOrWillChangePlaymode) return;
        for (int i = 0; i < SceneManager.sceneCount; i++)
        {
            if (!SceneManager.GetSceneAt(i).isDirty) continue;
            EditorUtility.DisplayDialog("Tilt-Brush Demo", "Save or close your current scene before opening the demo.", "OK");
            return;
        }

        if (File.Exists(ScenePath))
        {
            EditorSceneManager.OpenScene(ScenePath, OpenSceneMode.Single);
            return;
        }

        Scene scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var cameraObject = new GameObject("Main Camera", typeof(Camera), typeof(AudioListener));
        cameraObject.tag = "MainCamera";
        var camera = cameraObject.GetComponent<Camera>();
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color32(0x12, 0x16, 0x20, 0xff);
        camera.fieldOfView = 40f;
        camera.nearClipPlane = 0.03f;
        camera.farClipPlane = 25f;
        camera.transform.position = new Vector3(0.85f, 0.35f, -1.35f);
        camera.transform.LookAt(Vector3.zero);

        RenderSettings.ambientMode = UnityEngine.Rendering.AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(0.25f, 0.29f, 0.36f);
        MakeLight("Key Light", new Vector3(45f, 135f, 0f), new Color(1f, 0.93f, 0.87f), 1.22f);
        MakeLight("Fill Light", new Vector3(22f, 225f, 0f), new Color(0.68f, 0.82f, 1f), 0.56f);
        MakeLight("Rim Light", new Vector3(28f, -28f, 0f), new Color(0.70f, 0.86f, 1f), 0.92f);

        GameObject pedestal = GameObject.CreatePrimitive(PrimitiveType.Cylinder);
        pedestal.name = "Studio Pedestal";
        pedestal.transform.SetPositionAndRotation(new Vector3(0f, -0.53f, 0f), Quaternion.identity);
        pedestal.transform.localScale = new Vector3(1.15f, 0.015f, 1.15f);
        Object.DestroyImmediate(pedestal.GetComponent<Collider>());
        pedestal.GetComponent<Renderer>().sharedMaterial = PedestalMaterial();

        new GameObject("EventSystem", typeof(EventSystem), typeof(InputSystemUIInputModule));
        var modelRoot = new GameObject("ModelRoot");
        var demo = new GameObject("TiltBrushDemo");
        var client = demo.AddComponent<NextPipelineBrushClient>();
        var painter = demo.AddComponent<TiltBrushVoxelPainter>();
        painter.modelRoot = modelRoot.transform;
        var ui = new SerializedObject(demo.AddComponent<TiltBrushDemoUI>());
        ui.FindProperty("client").objectReferenceValue = client;
        ui.FindProperty("painter").objectReferenceValue = painter;
        ui.FindProperty("modelRoot").objectReferenceValue = modelRoot.transform;
        ui.ApplyModifiedPropertiesWithoutUndo();

        EditorSceneManager.MarkSceneDirty(scene);
        if (EditorSceneManager.SaveScene(scene, ScenePath)) Selection.activeGameObject = demo;
    }

    private static Material PedestalMaterial()
    {
        var material = AssetDatabase.LoadAssetAtPath<Material>(PedestalMaterialPath);
        if (material) return material;
        material = new Material(Shader.Find("Standard")) { color = new Color32(28, 36, 49, 255) };
        material.SetFloat("_Glossiness", 0.22f);
        AssetDatabase.CreateAsset(material, PedestalMaterialPath);
        return material;
    }

    private static void MakeLight(string name, Vector3 rotation, Color color, float intensity)
    {
        var light = new GameObject(name).AddComponent<Light>();
        light.type = LightType.Directional;
        light.color = color;
        light.intensity = intensity;
        light.transform.rotation = Quaternion.Euler(rotation);
    }
}
#endif
