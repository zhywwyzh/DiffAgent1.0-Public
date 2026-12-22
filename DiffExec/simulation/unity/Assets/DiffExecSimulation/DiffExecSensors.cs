using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using UnityEngine.Rendering;

// The launcher validates the shared calibration and freezes it for this run.
[Serializable]
public class DiffExecCalibration
{
    public string profile, pbrPath, environment;
    public Vector3[] irradiance;
    public bool pbr, bakedLighting, detailMeshes, surfaceRefinement;
    public int seed, horizontalRays, verticalRays, supersample;
    public float range, scanRate, rangeSigma, dropout, delayMs, exposureMs, noise;

    public static DiffExecCalibration Load()
    {
        var args = Environment.GetCommandLineArgs();
        int i = Array.IndexOf(args, "-diffVlnSensors");
        if (i < 0) return null;
        var config = JsonUtility.FromJson<DiffExecCalibration>(File.ReadAllText(args[i+1]));
        if (config.profile != "realistic" && config.profile != "randomized")
            throw new InvalidDataException("Unknown sensor profile");
        return config;
    }

}

[RequireComponent(typeof(Camera))]
public sealed class DiffExecSensors : MonoBehaviour
{
    DiffExecCalibration settings;
    Camera sensor;
    Material filter, cabinet;
    DiffExecSurfaces measured;
#if UNITY_EDITOR
    DiffExecDetails details;
#endif
    readonly Dictionary<Material, Material> surfaces = new Dictionary<Material, Material>();
    readonly Dictionary<Texture, RenderTexture> carMasks = new Dictionary<Texture, RenderTexture>();
    System.Random domain, lidar;
    float exposure = 1, bias, warmth, shutter, noise;
    Vector3 previousPosition;
    Quaternion previousRotation;
    double previousTime;
    int sequence;

    float Vary(float amount) => settings.profile == "randomized"
        ? (float)(domain.NextDouble()*2-1)*amount : 0;

    public void Configure(DiffExecCalibration config, string scene, int w, int h)
    {
        settings = config;
        domain = new System.Random(settings.seed);
        lidar = new System.Random(settings.seed ^ 0x35a81);
        sensor = GetComponent<Camera>();
        // Leave the bridge's projection untouched at every sampling resolution.
        float focal = .5f*h/Mathf.Tan(.5f*sensor.fieldOfView*Mathf.Deg2Rad);
        sensor.depthTextureMode |= DepthTextureMode.Depth;
        sensor.allowMSAA = false;
        sensor.allowHDR = true;
        var shader = Resources.Load<Shader>("DiffExecCamera");
        if (!shader || !shader.isSupported) throw new InvalidOperationException("DiffExecCamera shader unavailable");
        filter = new Material(shader);
        if (config.surfaceRefinement) filter.EnableKeyword("LOCAL_CONTACTS");
        bias = Mathf.Pow(2,Vary(.5f));
        warmth = Vary(.065f);
        shutter = .001f*settings.exposureMs*(1+Vary(.45f));
        noise = settings.noise*(1+Vary(.6f));
        settings.dropout = Mathf.Clamp01(settings.dropout*(1+Vary(.7f)));
        settings.rangeSigma *= 1+Vary(.5f);
        settings.delayMs *= 1+Vary(.4f);
        filter.SetVector("_Lens",new Vector4(focal/w, focal/h,.5f,.5f));
        if (settings.pbr) measured = new DiffExecSurfaces(settings,scene);
        ApplyEnvironment(scene);
#if UNITY_EDITOR
        var lighting = settings.bakedLighting ? DiffExecBakedLighting.Apply(scene) : null;
        if (settings.detailMeshes)
        {
            details = new DiffExecDetails();
            details.Apply(scene);
        }
        if (lighting != null && settings.surfaceRefinement)
            StartCoroutine(DiffExecBakedLighting.Refresh(lighting));
#endif
        if (measured != null)
            Debug.Log($"Diff-Exec PBR {settings.environment} measured_materials={measured.Count}");
        Vector3 center = sensor.WorldToViewportPoint(transform.position + transform.forward);
        if (Mathf.Abs(center.x*w-.5f*w)>.01f || Mathf.Abs((1-center.y)*h-.5f*h)>.01f)
            throw new InvalidOperationException("Camera principal point mismatch");
        Debug.Log($"Diff-Exec sensors {settings.profile} seed={settings.seed} focal={focal:F3} principal={center.x*w:F2},{(1-center.y)*h:F2} materials={surfaces.Count} bias={bias:F3} delay_ms={settings.delayMs:F2}");
    }

    // The neighborhood cars share a packed mask. Their dark, smooth windows
    // have metalness 1, suppressing dielectric reflections in Standard.
    void CorrectCarMask(Material material)
    {
        Texture mask = material.GetTexture("_MetallicGlossMap");
        if (!mask || mask.name != "Car_Red_MaskMap") return;
        if (!carMasks.TryGetValue(mask, out var corrected))
        {
            corrected = new RenderTexture(mask.width, mask.height, 0, RenderTextureFormat.ARGB32,
                RenderTextureReadWrite.Linear) {useMipMap=true, wrapMode=mask.wrapMode, filterMode=mask.filterMode};
            var target = RenderTexture.active;
            Graphics.Blit(mask, corrected, filter, 1);
            RenderTexture.active = target;
            carMasks.Add(mask, corrected);
        }
        material.SetTexture("_MetallicGlossMap", corrected);
    }

    Material AdjustMaterial(Material src, string key, string scene, float tint, float polish)
    {
        float gloss;
        bool car = scene == "neighborhood" && (key == "car_red" || key == "car_gray");
        bool linen = scene == "timber_house" && (key == "navy" || key == "linen" || key == "cream");
        if (car) gloss=.93f;
        else if (linen || key.Contains("carpet") || key.Contains("fabric") || key.Contains("book")) gloss=.12f;
        else if (key.Contains("brick") || key.Contains("concrete") || key.Contains("stucco")) gloss=.19f;
        else if (key.Contains("wood") || key.Contains("drawer") || key.Contains("desk")) gloss=.36f;
        else if (key.Contains("metal") || key.Contains("locker")) gloss=.49f;
        else if (key.Contains("glass") || key.Contains("marble")) gloss=.81f;
        else if (key.Contains("floor") || key.Contains("tile") || key.Contains("leather")) gloss=.38f;
        else return null;
        if (settings.surfaceRefinement && scene=="office" && key=="glass" && src.GetFloat("_Mode")==3)
        {
            var pane=Resources.Load<Shader>("DiffExecPane");
            if (!pane || !pane.isSupported) throw new InvalidOperationException("Missing glass shader");
            return new Material(pane);
        }
        var m = new Material(src);
        if (car) CorrectCarMask(m);
        if (settings.surfaceRefinement && key=="glass" && m.GetFloat("_Mode")==3)
        {
            // Clear panes use the Standard premultiplied dielectric Fresnel term.
            // The source maps also contain metalness and embossed metal normals.
            m.DisableKeyword("_METALLICGLOSSMAP");
            m.DisableKeyword("_NORMALMAP");
            m.SetTexture("_MetallicGlossMap",null);
            m.SetTexture("_BumpMap",null);
            m.SetTexture("_OcclusionMap",null);
            m.mainTexture=null;
            m.SetFloat("_Metallic",0);
            m.color=new Color(.34f,.42f,.44f,.125f);
            gloss=.93f;
        }
        else if (measured != null && scene=="office" && key=="glass" && m.GetFloat("_Mode")==3)
        {
            m.SetFloat("_Metallic",0);
            m.SetFloat("_BumpScale",.04f);
            m.color=new Color(.36f,.41f,.43f,.32f);
        }
        if (linen && m.GetTexture("_BumpMap"))
        {
            m.mainTextureScale = Vector2.one*.32f;
            m.SetFloat("_BumpScale",1f);
        }
        float smoothness = Mathf.Clamp(gloss+polish,.05f,.94f);
        m.SetFloat("_Glossiness",smoothness);
        if (m.HasProperty("_GlossMapScale") && m.IsKeywordEnabled("_METALLICGLOSSMAP"))
            m.SetFloat("_GlossMapScale",Mathf.Lerp(m.GetFloat("_GlossMapScale"),smoothness,.45f));
        if (m.HasProperty("_Color"))
            m.color *= new Color(tint,tint,tint,1);
        return m;
    }

    void ApplyEnvironment(string scene)
    {
        // Clone shared surfaces in memory. Cabinet doors use only one part
        // of the MetalShelf atlas, also shared with unrelated props.
        int doors=0, panes=0;
        string active = DiffExecSceneCatalog.Name(scene);
        float tint = 1+Vary(.09f), polish = Vary(.09f);
        var renderers = FindObjectsOfType<MeshRenderer>();
        if (scene=="neighborhood") measured?.CollectVehicles(renderers,active);
        foreach (var r in renderers)
        {
            if (r.gameObject.scene.name != active) continue;
            var slots = r.sharedMaterials;
            bool changed = false;
            for (int i=0;i<slots.Length;i++)
            {
                Material src = slots[i];
                if (!src || !src.shader.name.StartsWith("Standard") || !src.HasProperty("_Glossiness")) continue;
                // The accent palette is shared by cushions, books and pottery.
                if (scene=="timber_house" && (src.name=="sage" || src.name=="rust")
                    && !r.name.StartsWith("Loose linen pillow")) continue;
                if (settings.surfaceRefinement && scene=="office" && src.name=="MetalShelf" &&
                    (r.name=="Cabinet_A_door_L" || r.name=="Cabinet_A_door_R") && !r.isPartOfStaticBatch)
                {
                    if (!cabinet)
                    {
                        var coating=Resources.Load<Shader>("DiffExecCabinet");
                        if (!coating || !coating.isSupported) throw new InvalidOperationException("Missing cabinet shader");
                        cabinet=new Material(coating);
                        cabinet.color=src.color*new Color(tint,tint,tint,1);
                        cabinet.mainTexture=src.mainTexture;
                        cabinet.SetTexture("_Mask",src.GetTexture("_MetallicGlossMap"));
                        cabinet.SetTexture("_BumpMap",src.GetTexture("_BumpMap"));
                        cabinet.SetFloat("_Polish",polish);
                    }
                    var b=r.localBounds;
                    var block=new MaterialPropertyBlock();
                    r.GetPropertyBlock(block,i);
                    block.SetVector("_Panel",new Vector4(b.center.x,b.center.y,b.extents.x,b.extents.y));
                    r.SetPropertyBlock(block,i);
                    slots[i]=cabinet;
                    changed=true;
                    doors++;
                    continue;
                }
                if (src.name=="Glass" && src.GetFloat("_Mode")==3) panes++;
                if (!surfaces.TryGetValue(src,out var m))
                {
                    string key = src.name.ToLowerInvariant();
                    m = measured?.Create(src,key,tint,polish) ?? AdjustMaterial(src,key,scene,tint,polish);
                    if (!m) continue;
                    surfaces.Add(src,m);
                }
                slots[i]=m;
                changed=true;
            }
            if (changed) r.sharedMaterials=slots;
        }
        if (settings.surfaceRefinement) Debug.Log($"Diff-Exec finish panes={panes} doors={doors}");
        float lightScale=1+Vary(.22f), temperature=Vary(.08f);
        foreach (var l in FindObjectsOfType<Light>())
        {
            if (l.lightmapBakeType == LightmapBakeType.Baked || !l.enabled) continue;
            l.intensity *= lightScale;
            l.color *= new Color(1+temperature,1,1-temperature,1);
            if (l.shadows == LightShadows.Hard) l.shadows = LightShadows.Soft;
        }
        RenderSettings.reflectionIntensity *= 1+Vary(.15f);
        if (scene=="office" && measured!=null)
        {
            var e = settings.irradiance;
            RenderSettings.ambientMode = AmbientMode.Trilight;
            RenderSettings.ambientIntensity = 1;
            RenderSettings.ambientSkyColor = (Color)(Vector4)(e[2]*.21f*lightScale);
            RenderSettings.ambientEquatorColor = (Color)(Vector4)((e[0]+e[1]+e[4]+e[5])*.035f*lightScale);
            RenderSettings.ambientGroundColor = (Color)(Vector4)(e[3]*.08f*lightScale);
        }
        else if (scene == "office" && RenderSettings.ambientIntensity < .05f)
        {
            RenderSettings.ambientMode = AmbientMode.Trilight;
            RenderSettings.ambientIntensity = 1;
            RenderSettings.ambientSkyColor = new Color(.16f,.17f,.19f)*lightScale;
            RenderSettings.ambientEquatorColor = new Color(.10f,.10f,.095f)*lightScale;
            RenderSettings.ambientGroundColor = new Color(.06f,.055f,.05f)*lightScale;
        }
    }

    public bool Measure(ref Vector3 point, Vector3 origin, float distance)
    {
        if (settings.dropout==0 && settings.rangeSigma==0) return true;
        if (lidar.NextDouble() < settings.dropout) return false;
        // Radial perturbation only, never move a return to a different beam.
        double z = Math.Sqrt(-2*Math.Log(1-lidar.NextDouble())) * Math.Cos(2*Math.PI*lidar.NextDouble());
        float measured = distance + settings.rangeSigma*Mathf.Clamp((float)z,-3,3);
        if (measured < .6f || measured > settings.range) return false;
        point = origin + (point-origin)*(measured/distance);
        return true;
    }

    public void BeforeCapture(double time)
    {
        float dt=(float)(time-previousTime);
        Vector3 translation = Vector3.zero, angle = Vector3.zero;
        if (sequence>0 && dt>.001f && dt<.4f)
        {
            translation=transform.InverseTransformDirection(transform.position-previousPosition)*(shutter/dt);
            Quaternion delta=Quaternion.Inverse(previousRotation)*transform.rotation;
            // Small-angle quaternion vector stays finite even for identical poses.
            angle = new Vector3(delta.x, delta.y, delta.z)*(2*Mathf.Sign(delta.w)*shutter/dt);
        }
        previousPosition=transform.position;
        previousRotation=transform.rotation;
        previousTime=time;
        filter.SetVector("_Travel",translation);
        filter.SetVector("_Turn",angle);
        filter.SetVector("_CameraResponse",new Vector4(exposure*bias,warmth,noise,(++sequence+settings.seed%4096)%4096));
    }

    void OnRenderImage(RenderTexture src, RenderTexture dst)
    {
        Graphics.Blit(src,dst,filter,0);
    }

    public void Meter(Texture2D frame)
    {
        // Sample the previous display-referred output, not a second GPU readback.
        var pixels=frame.GetRawTextureData<byte>();
        float sum=0;
        for (int y=8;y<480;y+=16)
            for (int x=8;x<640;x+=16)
            {
                int i=3*(640*y+x);
                sum+=.213f*pixels[i]+.715f*pixels[i+1]+.072f*pixels[i+2];
            }
        float average=sum/(40*30*255f);
        float correction=Mathf.Clamp(.38f*bias/Mathf.Max(.05f,average),.65f,1.6f);
        float next=exposure*Mathf.Pow(correction,.16f);
        exposure=settings.surfaceRefinement ? Mathf.Clamp(next,.60f,2.2f) : Mathf.Clamp(next,.74f,1.85f);
    }

    void OnDestroy()
    {
#if UNITY_EDITOR
        details?.Dispose();
#endif
        measured?.Dispose();
        if (filter) Destroy(filter);
        if (cabinet) Destroy(cabinet);
        foreach (var m in surfaces.Values) Destroy(m);
        foreach (var rt in carMasks.Values) Destroy(rt);
    }
}
