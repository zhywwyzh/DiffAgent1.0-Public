using System;
using System.IO;
using UnityEditor;

// Configure only staged assets. A project-wide AssetPostprocessor would
// invalidate unrelated scene imports and the navigation asset fingerprints.
public static class DiffExecDetailImporter
{
    public static void Run()
    {
        const string folder = "Assets/DiffExecDetails";
        if (!Directory.Exists(folder)) throw new DirectoryNotFoundException(folder);
        foreach (string file in Directory.GetFiles(folder))
        {
            if (file.EndsWith(".meta")) continue;
            var importer=AssetImporter.GetAtPath(file);
            if (importer is ModelImporter model && !model.isReadable)
            {
                model.isReadable=true;
                model.SaveAndReimport();
            }
            else if (importer is TextureImporter tex)
            {
                if (file.Contains("_nor_gl_") && tex.textureType!=TextureImporterType.NormalMap)
                {
                    tex.textureType=TextureImporterType.NormalMap;
                    tex.SaveAndReimport();
                }
                if (file.Contains("_alpha_") && tex.sRGBTexture)
                {
                    tex.sRGBTexture=false;
                    tex.SaveAndReimport();
                }
            }
        }
    }
}

// Unity's static batching rewrites UV2 for the original atlas. Keep the
// original mesh coordinates until the simulator binds the new atlas in Play.
public sealed class DiffExecLightingLayout : UnityEditor.Build.IProcessSceneWithReport
{
    public int callbackOrder => -1000;
    public void OnProcessScene(UnityEngine.SceneManagement.Scene scene, UnityEditor.Build.Reporting.BuildReport report)
    {
        if (report != null || !scene.path.StartsWith("Assets/Scenes/")) return;
        var config=DiffExecCalibration.Load();
        if (config==null || (!config.bakedLighting && !config.detailMeshes && !config.surfaceRefinement)) return;
        int index=Array.IndexOf(DiffExecSceneCatalog.Names,scene.name);
        if (index<0) return;
        string id=DiffExecSceneCatalog.Ids[index];
        bool remap=config.bakedLighting && File.Exists("Assets/DiffExecBakes/"+id+".asset");
        int count=0;
        foreach (var root in scene.GetRootGameObjects())
        foreach (var r in root.GetComponentsInChildren<UnityEngine.MeshRenderer>(true))
        {
            bool panel=config.surfaceRefinement && id=="office" && r.name.StartsWith("Cabinet_A_door_");
            if (!remap && !panel && !(config.detailMeshes && DiffExecDetails.IsCandidate(id,r.name))) continue;
            var flags=GameObjectUtility.GetStaticEditorFlags(r.gameObject);
            if ((flags & StaticEditorFlags.BatchingStatic)==0) continue;
            GameObjectUtility.SetStaticEditorFlags(r.gameObject,flags & ~StaticEditorFlags.BatchingStatic);
            count++;
        }
        UnityEngine.Debug.Log($"Diff-Exec preserved mesh coordinates {scene.name} count={count}");
    }
}
