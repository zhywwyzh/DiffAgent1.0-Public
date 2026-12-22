using System;
using UnityEngine.SceneManagement;

// One environment at a time; identifiers must also match simulation/config and ROS.
public static class DiffExecSceneCatalog
{
    public static readonly string[] Ids = { "office", "neighborhood", "timber_house",
        "industrial_factory", "logistics_warehouse", "city_park", "science_museum",
        "scene63", "scene55", "scene58", "scene14", "scene39" };
    public static readonly string[] Names = { "Office", "Neighborhood", "TimberHouse",
        "IndustrialFactory", "LogisticsWarehouse", "CityPark", "ScienceMuseum",
        "Scene63", "Scene55", "Scene58", "Scene14", "Scene39" };

    public static string Name(string id)
    {
        int i = Array.IndexOf(Ids, id);
        if (i < 0) throw new ArgumentException("Unknown Diff-Exec scene: " + id);
        return Names[i];
    }
    public static int LoadedCount()
    {
        int count = 0;
        foreach (string name in Names) if (SceneManager.GetSceneByName(name).isLoaded) ++count;
        return count;
    }
    public static bool TryGetLoaded(out string id)
    {
        id = null;
        for (int i = 0; i < Names.Length; ++i)
            if (SceneManager.GetSceneByName(Names[i]).isLoaded)
            {
                if (id != null) { id = null; return false; }
                id = Ids[i];
            }
        return id != null;
    }
}
