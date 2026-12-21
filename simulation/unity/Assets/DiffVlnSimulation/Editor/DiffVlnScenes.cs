using UnityEditor;
using UnityEditor.SceneManagement;

public static class DiffVlnScenes
{
    [MenuItem("Diff-VLN/Open Office")]
    static void Office() { Open("Office"); }
    [MenuItem("Diff-VLN/Open Neighborhood")]
    static void Neighborhood() { Open("Neighborhood"); }
    [MenuItem("Diff-VLN/Open Timber House")]
    static void TimberHouse() { Open("TimberHouse"); }
    [MenuItem("Diff-VLN/Open Industrial Factory")]
    static void IndustrialFactory() { Open("IndustrialFactory"); }
    [MenuItem("Diff-VLN/Open Logistics Warehouse")]
    static void LogisticsWarehouse() { Open("LogisticsWarehouse"); }
    [MenuItem("Diff-VLN/Open City Park")]
    static void CityPark() { Open("CityPark"); }
    [MenuItem("Diff-VLN/Open Science Museum")]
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
