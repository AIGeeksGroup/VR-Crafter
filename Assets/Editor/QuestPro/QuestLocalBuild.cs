using System.IO;
using UnityEditor;
using UnityEditor.Build;
using UnityEditor.Build.Reporting;
using UnityEngine;

internal static class QuestLocalBuild
{
    [MenuItem("VR-Crafter/Build Quest test APK")]
    public static void Build()
    {
        if (EditorUserBuildSettings.activeBuildTarget != BuildTarget.Android)
            throw new BuildFailedException("Switch the active platform to Android before building.");

        var options = new BuildPlayerOptions
        {
            scenes = new[] { "Assets/Scenes/SampleScene.unity" },
            locationPathName = Path.Combine(Path.GetDirectoryName(Application.dataPath), "VR-Crafter-Quest-Standalone.apk"),
            target = BuildTarget.Android,
            options = BuildOptions.None
        };
        BuildReport report = BuildPipeline.BuildPlayer(options);
        if (report.summary.result != BuildResult.Succeeded)
            throw new BuildFailedException($"Quest APK build ended with {report.summary.result}.");

        Debug.Log($"[VR-Crafter Build] {report.summary.result}: {report.summary.outputPath}");
    }
}
