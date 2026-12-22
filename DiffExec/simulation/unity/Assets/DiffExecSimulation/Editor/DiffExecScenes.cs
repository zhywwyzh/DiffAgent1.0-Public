using UnityEditor;
using UnityEditor.SceneManagement;

public static class DiffExecScenes
{
    [MenuItem("Diff-Exec/Open Office")]
    static void Office() { Open("Office"); }
    [MenuItem("Diff-Exec/Open Neighborhood")]
    static void Neighborhood() { Open("Neighborhood"); }
    [MenuItem("Diff-Exec/Open Timber House")]
    static void TimberHouse() { Open("TimberHouse"); }
    [MenuItem("Diff-Exec/Open Industrial Factory")]
    static void IndustrialFactory() { Open("IndustrialFactory"); }
    [MenuItem("Diff-Exec/Open Logistics Warehouse")]
    static void LogisticsWarehouse() { Open("LogisticsWarehouse"); }
    [MenuItem("Diff-Exec/Open City Park")]
    static void CityPark() { Open("CityPark"); }
    [MenuItem("Diff-Exec/Open Science Museum")]
    static void ScienceMuseum() { Open("ScienceMuseum"); }
    static void Open(string name)
    {
        if (EditorApplication.isPlaying) return;
        if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;
        Lightmapping.giWorkflowMode = Lightmapping.GIWorkflowMode.OnDemand;
        Lightmapping.Cancel();
        EditorSceneManager.OpenScene("Assets/Scenes/MainScene.unity", OpenSceneMode.Single);
        var environment = EditorSceneManager.OpenScene("Assets/Scenes/" + name + ".unity", OpenSceneMode.Additive);
        UnityEngine.SceneManagement.SceneManager.SetActiveScene(environment);
        Lightmapping.giWorkflowMode = Lightmapping.GIWorkflowMode.OnDemand;
        Lightmapping.Cancel();
    }
}
