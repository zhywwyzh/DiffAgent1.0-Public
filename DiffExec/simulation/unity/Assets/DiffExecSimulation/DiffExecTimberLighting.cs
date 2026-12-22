using System.Collections.Generic;
using UnityEngine;
using UnityEngine.SceneManagement;

// Scene-local lighting isolation. Never edits the MainScene asset on disk.
[ExecuteAlways]
public sealed class DiffExecTimberLighting : MonoBehaviour
{
    readonly Dictionary<Light,bool> inheritedLights=new Dictionary<Light,bool>();
    void OnEnable() { SceneManager.sceneLoaded+=Loaded; Apply(); }
    void Loaded(Scene scene,LoadSceneMode mode) { Apply(); }
    void Apply()
    {
        foreach(var light in FindObjectsOfType<Light>())
            if(light.type==LightType.Directional&&light.gameObject.scene.name=="MainScene")
            {
                if(!inheritedLights.ContainsKey(light))inheritedLights.Add(light,light.enabled);
                light.enabled=false;
            }
    }
    void OnDisable()
    {
        SceneManager.sceneLoaded-=Loaded;
        foreach(var pair in inheritedLights)if(pair.Key!=null)pair.Key.enabled=pair.Value;
        inheritedLights.Clear();
    }
}
