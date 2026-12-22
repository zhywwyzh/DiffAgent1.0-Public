using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;

// Attach measured microstructure only to known opaque surfaces. Vehicle masks,
// transparency, emissive props and texture atlases with mixed materials stay intact.
public sealed class DiffExecSurfaces : IDisposable
{
    readonly Shader shader;
    readonly string folder, scene;
    readonly bool surfaceRefinement;
    readonly List<Matrix4x4> footprints = new List<Matrix4x4>();
    readonly Vector4[] light = new Vector4[6];
    readonly Dictionary<string,Texture2D> maps = new Dictionary<string,Texture2D>();
    public int Count { get; private set; }

    public DiffExecSurfaces(DiffExecCalibration config, string scene)
    {
        shader = Resources.Load<Shader>("DiffExecSurface");
        if (!shader || !shader.isSupported || config.irradiance?.Length != 6)
            throw new InvalidDataException("Missing DiffExecSurface shader or HDR light data");
        this.scene = scene;
        folder = config.pbrPath;
        surfaceRefinement=config.surfaceRefinement;
        for (int i=0;i<6;i++) light[i] = config.irradiance[i];
    }

    // Approximate the loss of sky illumination below the parked vehicles.
    // A footprint only affects road fragments near the lowest face of a car.
    public void CollectVehicles(MeshRenderer[] renderers, string active)
    {
        foreach (var r in renderers)
        {
            if (r.gameObject.scene.name != active || !r.sharedMaterial) continue;
            string name = r.sharedMaterial.name;
            if (name != "Car_Gray" && name != "Car_Red") continue;
            var b = r.localBounds;
            if (b.extents.x<.2f || b.extents.z<.2f) continue;
            var center = b.center;
            center.y = b.min.y;
            var scale = new Vector3(1/b.extents.x,1,1/b.extents.z);
            footprints.Add(Matrix4x4.Scale(scale)*Matrix4x4.Translate(-center)*r.worldToLocalMatrix);
            if (footprints.Count == 8) break;
        }
    }

    Texture2D Map(string name, bool linear)
    {
        if (maps.TryGetValue(name, out var tex)) return tex;
        tex = new Texture2D(2,2,TextureFormat.RGB24,true,linear)
            {name=name, filterMode=FilterMode.Trilinear, anisoLevel=4};
        maps.Add(name,tex);
        if (!tex.LoadImage(File.ReadAllBytes(Path.Combine(folder,name+".jpg")),true))
            throw new InvalidDataException("Cannot decode PBR map " + name);
        return tex;
    }

    public Material Create(Material src, string key, float tint, float polish)
    {
        if (src.shader.name != "Standard" || src.GetFloat("_Mode") != 0) return null;
        // Scale per authored UV set, relative diffuse and normal detail,
        // mean scan luminance in gamma space, and retained scan chroma.
        string set;
        Vector4 detail;
        float chroma, finish;
        if (scene=="timber_house" && (key=="navy" || key=="linen" || key=="cream" || key=="rust" || key=="sage") ||
            scene=="neighborhood" && key=="couch_fabric")
        {
            set="rough_linen"; detail=new Vector4(1.35f,.85f,.88f,.659f);
            chroma=key=="navy" ? .50f : 0; finish=-.21f;
        }
        else if (key=="other_woodblack_tiled" || key=="drawercloset" || key=="wall_woodenpanel" ||
                 key=="oak" || key=="oaklight" || key=="walnut" || key=="door_garage_brown")
        {
            set="fine_grained_wood"; detail=new Vector4(scene=="office"?5f:1.6f,.85f,2,.20f);
            chroma=scene=="timber_house" ? .12f : .65f; finish=.16f;
        }
        else if (key.StartsWith("wall_stucco") || key=="plaster" || key.StartsWith("in_whiteplaster"))
        {
            set="grey_plaster"; detail=new Vector4(1.5f,.23f,.45f,.526f);
            chroma=.15f; finish=-.10f;
        }
        else if (key.StartsWith("floor_carpet") || key=="in_floor_carpet" || key=="rug")
        {
            set="dirty_carpet"; detail=new Vector4(1.4f,.46f,.65f,.185f);
            chroma=.18f; finish=-.10f;
        }
        else if (scene=="neighborhood" && key=="road")
        {
            set="clean_asphalt"; detail=new Vector4(4,.92f,1.45f,.274f);
            chroma=1; finish=-.14f;
        }
        else return null;
        var m=new Material(shader);
        m.mainTexture=src.mainTexture;
        m.mainTextureScale=src.mainTextureScale;
        m.mainTextureOffset=src.mainTextureOffset;
        if (set=="rough_linen" && scene=="timber_house" && src.GetTexture("_BumpMap"))
            m.mainTextureScale=Vector2.one*.32f;
        if (key=="road" && footprints.Count>0)
        {
            // The three authored cars share one mesh. Tire contact centers in
            // local metres are x=±.78 and z=1.286 / -1.355.
            if (surfaceRefinement) m.EnableKeyword("TIRE_CONTACTS");
            m.SetInt("_Vehicles",footprints.Count);
            m.SetMatrixArray("_Footprints",footprints);
        }
        float value=tint*(key=="road" ? .70f : set=="rough_linen" ? 1.10f : 1f);
        m.color=src.color*new Color(value,value,value,1);
        m.SetTexture("_BumpMap",src.GetTexture("_BumpMap"));
        m.SetFloat("_BumpScale",src.GetFloat("_BumpScale"));
        m.SetTexture("_OcclusionMap",src.GetTexture("_OcclusionMap"));
        m.SetTexture("_Scan",Map(set+"_Diffuse",false));
        m.SetTexture("_ScanNormal",Map(set+"_nor_gl",true));
        m.SetTexture("_ARM",Map(set+"_arm",true));
        m.SetVector("_Surface",detail);
        float fill=scene=="office" ? .18f : scene=="timber_house" ? .075f : .055f;
        m.SetVector("_Finish",new Vector4(finish+polish,fill,chroma,0));
        m.SetVectorArray("_Irradiance",light);
        Count++;
        return m;
    }

    public void Dispose()
    {
        foreach (var texture in maps.Values) UnityEngine.Object.Destroy(texture);
    }
}
