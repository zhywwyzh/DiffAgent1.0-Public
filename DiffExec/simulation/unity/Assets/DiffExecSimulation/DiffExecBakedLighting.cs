#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

// A bake is an optional visual overlay. Neither the source scene nor its
// lighting assets are changed, so scene/target validation still sees the source.
public sealed class DiffExecBakedLighting : ScriptableObject
{
    [Serializable] public struct Atlas
    {
        public Texture2D color, direction, shadow;
    }
    [Serializable] public struct Receiver
    {
        public string key;
        public int index;
        public Vector4 scaleOffset;
    }
    [Serializable] public struct Reflection
    {
        public string key;
        public Cubemap cube;
    }
    public string sourceHash;
    public Atlas[] maps;
    public Receiver[] receivers;
    public Reflection[] reflections;

    public static string Key(Transform t)
    {
        string key = t.name;
        for (; t != null; t=t.parent) key = t.GetSiblingIndex()+"/"+key;
        return key;
    }

    public static List<ReflectionProbe> Apply(string scene)
    {
        var active = SceneManager.GetSceneByName(DiffExecSceneCatalog.Name(scene));
        string path = "Assets/DiffExecBakes/"+scene+".asset";
        var data = AssetDatabase.LoadAssetAtPath<DiffExecBakedLighting>(path);
        if (!data) return null;
        if (data.sourceHash != AssetDatabase.GetAssetDependencyHash(active.path).ToString())
        {
            Debug.LogWarning("Diff-Exec lighting is stale. Keeping source lighting for "+scene);
            return null;
        }
        var targets = new Dictionary<string,MeshRenderer>();
        var probes = new Dictionary<string,ReflectionProbe>();
        foreach (var root in active.GetRootGameObjects())
        {
            foreach (var r in root.GetComponentsInChildren<MeshRenderer>(true))
                targets.Add(Key(r.transform),r);
            foreach (var r in root.GetComponentsInChildren<ReflectionProbe>(true))
                probes.Add(Key(r.transform),r);
        }
        var maps = new List<LightmapData>(LightmapSettings.lightmaps);
        int offset = maps.Count;
        foreach (var atlas in data.maps)
        {
            if (!atlas.color || !atlas.direction) throw new InvalidOperationException("Incomplete lightmap atlas");
            maps.Add(new LightmapData {lightmapColor=atlas.color,lightmapDir=atlas.direction,shadowMask=atlas.shadow});
        }
        foreach (var row in data.receivers)
            if (!targets.ContainsKey(row.key) || row.index<0 || row.index>=data.maps.Length)
                throw new InvalidOperationException("Lightmap target mismatch: "+row.key);
        foreach (var row in data.reflections)
            if (!probes.ContainsKey(row.key) || !row.cube)
                throw new InvalidOperationException("Invalid reflection probe: "+row.key);
        LightmapSettings.lightmapsMode=LightmapsMode.CombinedDirectional;
        LightmapSettings.lightmaps=maps.ToArray();
        int batched=0;
        foreach (var row in data.receivers)
        {
            var r=targets[row.key];
            if (r.isPartOfStaticBatch) { batched++; continue; }
            r.lightmapIndex=offset+row.index;
            r.lightmapScaleOffset=row.scaleOffset;
        }
        var mapped=new List<ReflectionProbe>();
        foreach (var row in data.reflections)
        {
            var p=probes[row.key];
            p.mode=ReflectionProbeMode.Custom;
            p.customBakedTexture=row.cube;
            p.boxProjection=true;
            mapped.Add(p);
        }
        Debug.Log($"Diff-Exec GI {scene} maps={data.maps.Length} applied={data.receivers.Length-batched} batched={batched} probes={data.reflections.Length}");
        return mapped;
    }

    // Capture once after installing the final visual meshes. Keep using the
    // baked cubemaps on machines that cannot render realtime reflections.
    public static System.Collections.IEnumerator Refresh(List<ReflectionProbe> probes)
    {
        if (!QualitySettings.realtimeReflectionProbes || probes.Count==0) yield break;
        // Let the additive scene and its renderers enter the culling system.
        yield return null;
        var jobs=new Dictionary<ReflectionProbe,int>();
        foreach (var p in probes)
        {
            p.mode=ReflectionProbeMode.Realtime;
            p.refreshMode=ReflectionProbeRefreshMode.ViaScripting;
            p.timeSlicingMode=ReflectionProbeTimeSlicingMode.NoTimeSlicing;
            p.cullingMask &= ~(1<<2);
            p.resolution=256;
            p.hdr=true;
            jobs.Add(p,p.RenderProbe());
            // Avoid exhausting Unity's queue when many probes share a scene.
            if (jobs.Count%3==0) yield return null;
        }
        for (int frame=0;frame<30;frame++)
        {
            yield return null;
            bool done=true;
            foreach (var job in jobs)
                if (job.Value>=0 && !job.Key.IsFinishedRendering(job.Value)) done=false;
            if (done) break;
        }
        int ready=0;
        foreach (var job in jobs)
        {
            var p=job.Key;
            int id=job.Value;
            if (id<0 || !p.IsFinishedRendering(id) || !p.realtimeTexture)
            {
                // Some drivers reject a probe during scene startup. Retry
                // just that probe once, then restore its baked fallback.
                id=p.RenderProbe();
                for (int frame=0;frame<10 && id>=0;frame++)
                {
                    yield return null;
                    if (p.IsFinishedRendering(id) && p.realtimeTexture) break;
                }
            }
            if (id>=0 && p.IsFinishedRendering(id) && p.realtimeTexture) ready++;
            else
            {
                Debug.LogWarning($"Diff-Exec using baked reflection for {p.name} (job={id}, active={p.isActiveAndEnabled})");
                p.mode=ReflectionProbeMode.Custom;
            }
        }
        Debug.Log($"Diff-Exec refreshed probes={ready}/{jobs.Count}");
    }
}
#endif
