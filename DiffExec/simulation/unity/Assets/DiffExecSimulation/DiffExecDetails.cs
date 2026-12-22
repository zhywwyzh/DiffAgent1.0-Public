#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using Object=UnityEngine.Object;

// Fit a limited set of visual meshes inside existing local bounding boxes.
// Never modify the source mesh, a transform used by the task, or a collider.
public sealed class DiffExecDetails : IDisposable
{
    const string Folder="Assets/DiffExecDetails/";
    readonly List<Object> owned=new List<Object>();
    readonly Dictionary<int,Mesh> cache=new Dictionary<int,Mesh>();
    readonly List<MeshRenderer> hidden=new List<MeshRenderer>();
    Mesh Variant(MeshFilter part,int index)
    {
        if (cache.TryGetValue(index,out var result)) return result;
        var mesh=part.sharedMesh;
        var sections=new CombineInstance[mesh.subMeshCount];
        for (int i=0;i<sections.Length;i++)
            sections[i]=new CombineInstance {mesh=mesh, subMeshIndex=i, transform=part.transform.localToWorldMatrix};
        result=new Mesh {indexFormat=IndexFormat.UInt32, name="DiffExec "+part.name};
        result.CombineMeshes(sections);
        owned.Add(result);
        cache.Add(index,result);
        return result;
    }

    void Fit(MeshRenderer r,Mesh mesh,Material material)
    {
        var box=r.localBounds;
        var size=mesh.bounds.size;
        var scale=new Vector3(box.size.x/size.x,box.size.y/size.y,box.size.z/size.z);
        var go=new GameObject("DiffExec visual detail");
        owned.Add(go);
        go.layer=r.gameObject.layer;
        var t=go.transform;
        t.SetParent(r.transform,false);
        t.localScale=scale;
        t.localPosition=box.center-Vector3.Scale(mesh.bounds.center,scale);
        go.AddComponent<MeshFilter>().sharedMesh=mesh;
        var renderer=go.AddComponent<MeshRenderer>();
        renderer.sharedMaterial=material;
        renderer.shadowCastingMode=r.shadowCastingMode;
        r.forceRenderingOff=true;
        hidden.Add(r);
    }

    public static bool IsCandidate(string scene,string name)
    {
        if (scene=="timber_house") return name=="Loose linen pillow with folds";
        return scene=="neighborhood" && name.StartsWith("Plant_bush_") && name.Length>=12 && "ABC".IndexOf(name[11])>=0;
    }

    public void Apply(string scene)
    {
        // Keep the authored office shelves intact, including the original book spines.
        if (scene!="timber_house" && scene!="neighborhood") return;
        bool pillows=scene=="timber_house";
        string asset=pillows?"throw_pillows_01":"wild_rooibos_bush";
        var model=AssetDatabase.LoadAssetAtPath<GameObject>(Folder+asset+".fbx");
        if (!model) return;
        var parts=model.GetComponentsInChildren<MeshFilter>().OrderBy(x=>x.name).ToArray();
        if (parts.Length==0 || parts.Any(x=>!x.sharedMesh.isReadable))
            throw new InvalidOperationException("Reimport the detail meshes: "+asset);
        Material foliage=null;
        if (!pillows)
        {
            foliage=new Material(Resources.Load<Shader>("DiffExecFoliage"));
            owned.Add(foliage);
            foliage.mainTexture=AssetDatabase.LoadAssetAtPath<Texture2D>(Folder+asset+"_diff_1k.jpg");
            foliage.SetTexture("_Mask",AssetDatabase.LoadAssetAtPath<Texture2D>(Folder+asset+"_alpha_1k.png"));
        }
        string active=DiffExecSceneCatalog.Name(scene);
        foreach (var r in Object.FindObjectsOfType<MeshRenderer>())
        {
            if (r.gameObject.scene.name!=active || !r.enabled || !r.sharedMaterial) continue;
            if (!IsCandidate(scene,r.name)) continue;
            int variant=r.transform.GetSiblingIndex()%parts.Length;
            Fit(r,Variant(parts[variant],variant),pillows?r.sharedMaterial:foliage);
        }
        Debug.Log($"Diff-Exec details {asset} parts={parts.Length} replaced={hidden.Count} meshes={cache.Count}");
    }

    public void Dispose()
    {
        foreach (var r in hidden) if (r) r.forceRenderingOff=false;
        foreach (var obj in owned) if (obj) Object.Destroy(obj);
    }
}
#endif
