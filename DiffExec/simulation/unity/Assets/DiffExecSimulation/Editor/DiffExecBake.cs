using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

public static class DiffExecBake
{
    const string Root = "Assets/DiffExecBakes";

    // Bake in a fresh folder and publish the overlay only after all captures pass.
    public static void Run()
    {
        DiffExecDetailImporter.Run();
        var args=Environment.GetCommandLineArgs();
        int index=Array.IndexOf(args,"-diffVlnScene");
        if (index<0) throw new ArgumentException("Pass -diffVlnScene");
        string id=args[index+1], name=DiffExecSceneCatalog.Name(id);
        string source="Assets/Scenes/"+name+".unity";
        string hash=AssetDatabase.GetAssetDependencyHash(source).ToString();
        string folder=Root+"/"+id+"-"+Guid.NewGuid().ToString("N").Substring(0,8);
        Directory.CreateDirectory(folder);
        AssetDatabase.Refresh();
        string copy=folder+"/"+name+".unity";
        if (!AssetDatabase.CopyAsset(source,copy)) throw new IOException(copy);
        var scene=EditorSceneManager.OpenScene(copy,OpenSceneMode.Single);
        Lightmapping.lightingDataAsset=null;
        var settings=new LightingSettings {
            name=name+" indirect light", bakedGI=true,realtimeGI=false,
            lightmapper=LightingSettings.Lightmapper.ProgressiveCPU,
            lightmapResolution=id=="neighborhood"?7:id=="timber_house"?16:20,
            lightmapMaxSize=id=="office"?2048:1024,lightmapPadding=4,
            directSampleCount=32,indirectSampleCount=id=="office"?128:id=="timber_house"?64:32,
            environmentSampleCount=id=="office"?64:32,
            maxBounces=4,ao=true,aoMaxDistance=id=="neighborhood"?1.2f:.55f,
            aoExponentDirect=.45f,aoExponentIndirect=.95f,prioritizeView=false,
        };
        var serialized=new SerializedObject(settings);
        serialized.FindProperty("m_LightmapsBakeMode").intValue=(int)LightmapsMode.CombinedDirectional;
        serialized.ApplyModifiedPropertiesWithoutUndo();
        AssetDatabase.CreateAsset(settings,folder+"/Light.lighting");
        Lightmapping.lightingSettings=settings;
        Lightmapping.giWorkflowMode=Lightmapping.GIWorkflowMode.OnDemand;
        if (id=="office")
        {
            RenderSettings.ambientMode=AmbientMode.Trilight;
            RenderSettings.ambientIntensity=1;
            RenderSettings.ambientSkyColor=new Color(.25f,.27f,.30f);
            RenderSettings.ambientEquatorColor=new Color(.15f,.15f,.15f);
            RenderSettings.ambientGroundColor=new Color(.095f,.08f,.07f);
            foreach (var l in Object.FindObjectsOfType<Light>())
            {
                if (l.lightmapBakeType!=LightmapBakeType.Baked) continue;
                bool window=l.name.IndexOf("window",StringComparison.OrdinalIgnoreCase)>=0;
                if (window) l.color=new Color(.88f,.94f,1);
                l.intensity *= window?1.25f:.94f;
                l.bounceIntensity=Mathf.Min(1.4f,l.bounceIntensity);
            }
        }
        var probes=Object.FindObjectsOfType<ReflectionProbe>().Where(p=>p.enabled).ToArray();
        foreach (var p in probes) p.mode=ReflectionProbeMode.Custom;
        if (!EditorSceneManager.SaveScene(scene,copy)) throw new IOException(copy);
        Debug.Log($"DIFF_BAKE start {id} probes={probes.Length} stage={folder}");
        if (!Lightmapping.Bake()) throw new InvalidOperationException("Bake did not complete");
        var data=ScriptableObject.CreateInstance<DiffExecBakedLighting>();
        data.sourceHash=hash;
        data.maps=LightmapSettings.lightmaps.Select(m=>new DiffExecBakedLighting.Atlas{
            color=m.lightmapColor,direction=m.lightmapDir,shadow=m.shadowMask}).ToArray();
        data.receivers=Object.FindObjectsOfType<MeshRenderer>()
            .Where(r=>r.lightmapIndex>=0 && r.lightmapIndex<data.maps.Length)
            .Select(r=>new DiffExecBakedLighting.Receiver{key=DiffExecBakedLighting.Key(r.transform),
                index=r.lightmapIndex,scaleOffset=r.lightmapScaleOffset}).ToArray();
        Debug.Log($"DIFF_BAKE mapped {id} atlases={data.maps.Length} receivers={data.receivers.Length}");
        if (data.receivers.Length==0 || data.maps.Any(m=>!m.color || !m.direction ||
            !AssetDatabase.GetAssetPath(m.color).StartsWith(folder+"/")))
            throw new InvalidOperationException("Missing generated directional maps");
        data.reflections=probes.Select((p,i)=>new DiffExecBakedLighting.Reflection{
            key=DiffExecBakedLighting.Key(p.transform),cube=Capture(p,folder+"/Probe-"+i+".cubemap")}).ToArray();
        if (hash!=AssetDatabase.GetAssetDependencyHash(source).ToString())
            throw new InvalidOperationException("Source changed during bake");
        string target=Root+"/"+id+".asset";
        var old=AssetDatabase.LoadAssetAtPath<DiffExecBakedLighting>(target);
        if (old) { EditorUtility.CopySerialized(data,old); EditorUtility.SetDirty(old); }
        else AssetDatabase.CreateAsset(data,target);
        AssetDatabase.SaveAssets();
        Debug.Log("DIFF_BAKE complete "+target);
    }

    static Cubemap Capture(ReflectionProbe probe,string path)
    {
        const int size=256;
        var go=new GameObject("Temporary HDR probe");
        var cam=go.AddComponent<Camera>();
        cam.enabled=false;
        go.transform.position=probe.transform.position;
        cam.nearClipPlane=probe.nearClipPlane;
        cam.farClipPlane=probe.farClipPlane;
        cam.cullingMask=probe.cullingMask & ~(1<<2);
        cam.allowHDR=true;
        cam.clearFlags=probe.clearFlags==ReflectionProbeClearFlags.Skybox ?
            CameraClearFlags.Skybox : CameraClearFlags.SolidColor;
        cam.backgroundColor=probe.backgroundColor;
        var cube=new Cubemap(size,TextureFormat.RGBAHalf,true);
        try
        {
            if (!cam.RenderToCubemap(cube)) throw new InvalidOperationException("Unsupported cubemap capture");
            cube.SmoothEdges(1);
            cube.Apply(true,false);
            float mean=0;
            for (int i=0;i<6;i++) mean+=cube.GetPixels((CubemapFace)i,6).Average(c=>c.grayscale)/6;
            Debug.Log($"DIFF_BAKE {probe.name} mean={mean:F5}");
            if (!(mean>.002f && mean<100)) throw new InvalidOperationException("Invalid reflection energy");
            AssetDatabase.CreateAsset(cube,path);
            return cube;
        }
        finally { Object.DestroyImmediate(go); }
    }
}
