using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using UnityEditor;
using Unity.Collections;
using UnityEngine;
using UnityEngine.SceneManagement;

// Ground truth comes from the loaded scene's geometry, never from model outputs.
// All coordinates in JSON/CSV are ROS world (x,y,z), meters; yaw is degrees CCW.
public static class DiffExecExamples
{
    [Serializable] public class Item {
        public string path, name, id;
        public Vector3 center, size;
        public int colliderCount;
        public string[] materials;
    }
    [Serializable] class Catalog { public string scene, sceneSha256, assetDependencyHash; public Item[] objects; }
    [Serializable] public class Target { public string path, label, color; }
    [Serializable] class Request {
        public string output;
        public Target[] targets;
        public float minX, maxX, minY, maxY, floorZ, maxFloorZ, flightZ, step=.4f;
    }
    [Serializable] class Node { public Vector3 position; public bool free; public int edges; }
    [Serializable] class TargetData {
        public Target semantic;
        public Item geometry;
        public int[] starts, goals;
    }
    [Serializable] class ProbeData {
        public string scene, sceneSha256;
        public float clearanceRadius=.30f, step;
        public int width, height;
        public Vector3 origin;
        public Node[] nodes;
        public TargetData[] targets;
    }
    [Serializable] class Pose { public Vector3 position; public float yaw_deg; }
    [Serializable] class CaptureRequest { public string output; public Pose start; }
    [Serializable] class CaptureBatch { public CaptureRequest[] captures; }
    [Serializable] class AuditRequest { public string output, trajectory, target_path; public float radius=.22f; public Vector3[] grounded_points; }
    [Serializable] class AuditResult {
        public string scene, trajectory;
        public int samples, violations;
        public string[] hitObjects;
        public bool collision_free;
        public Vector3 endpoint, target_closest_point;
        public float target_distance_3d=-1, target_distance_xy=-1, grounding_min_distance=-1;
    }
    [Serializable] class VisibilityView { public int node; public string target_path; public Pose start; }
    [Serializable] class VisibilityRequest { public string output; public VisibilityView[] views; }
    [Serializable] class VisibilityRow { public int node, visible_pixels, projected_pixels; public string target_path; public float fraction; }
    [Serializable] class VisibilityResult { public string scene; public int width=320,height=240; public VisibilityRow[] rows; }
    static readonly int[] DX={1,1,0,-1,-1,-1,0,1};
    static readonly int[] DY={0,1,1,1,0,-1,-1,-1};
    const int Mask=~(1<<2);
    static Vector3 Ros(Vector3 p) => new Vector3(p.x,p.z,p.y);
    static Vector3 Unity(Vector3 p) => new Vector3(p.x,p.z,p.y);
    static string SceneId() {
        string id;
        if(!DiffExecSceneCatalog.TryGetLoaded(out id))throw new InvalidOperationException("Load exactly one environment");
        return id;
    }
    static Scene EnvironmentScene() => SceneManager.GetSceneByName(DiffExecSceneCatalog.Name(SceneId()));
    static string Hash(string text) {
        using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-","").ToLowerInvariant();
    }
    static string SceneHash() {
        using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(File.ReadAllBytes(EnvironmentScene().path))).Replace("-","").ToLowerInvariant();
    }
    static string PathOf(Transform t) {
        var parts=new List<string>();
        while(t!=null){parts.Add(t.name+"["+t.GetSiblingIndex()+"]");t=t.parent;}
        parts.Reverse();return string.Join("/",parts);
    }
    static Dictionary<string,Transform> Transforms() {
        return EnvironmentScene().GetRootGameObjects().SelectMany(g=>g.GetComponentsInChildren<Transform>(true))
            .ToDictionary(t=>PathOf(t),t=>t);
    }
    static Collider[] Colliders(Transform t) => t.GetComponentsInChildren<Collider>(false)
        .Where(c=>c.enabled&&!c.isTrigger).ToArray();
    static Item Describe(Transform t) {
        var cs=Colliders(t);if(cs.Length==0)throw new InvalidOperationException("No enabled collider: "+PathOf(t));
        var bounds=cs[0].bounds;foreach(var c in cs.Skip(1))bounds.Encapsulate(c.bounds);
        return new Item {path=PathOf(t),name=t.name,id=Hash(EnvironmentScene().path+"/"+PathOf(t)).Substring(0,20),
            center=Ros(bounds.center),size=Ros(bounds.size),colliderCount=cs.Length,
            materials=t.GetComponentsInChildren<Renderer>(false).SelectMany(r=>r.sharedMaterials)
                .Where(m=>m!=null).Select(m=>m.name).Distinct().OrderBy(n=>n).ToArray()};
    }
    static void Write(string path,object value) {
        Directory.CreateDirectory(System.IO.Path.GetDirectoryName(System.IO.Path.GetFullPath(path)));
        File.WriteAllText(path,JsonUtility.ToJson(value,true));
    }
    public static void Fingerprint(string output) {
        Write(output,new Catalog{scene=SceneId(),sceneSha256=SceneHash(),assetDependencyHash=AssetDatabase.GetAssetDependencyHash(EnvironmentScene().path).ToString()});
    }
    public static void Export(string output) {
        Physics.SyncTransforms();
        var objects=new List<Item>();
        foreach(var t in Transforms().Values){
            var cs=Colliders(t);if(cs.Length==0||cs.Length>100)continue;
            var item=Describe(t);
            if(item.size.x<=12&&item.size.y<=12&&item.size.z<=6 || t.GetComponent<Collider>()!=null)objects.Add(item);
        }
        Write(output,new Catalog{scene=SceneId(),sceneSha256=SceneHash(),assetDependencyHash=AssetDatabase.GetAssetDependencyHash(EnvironmentScene().path).ToString(),objects=objects.OrderBy(x=>x.path).ToArray()});
    }
    public static void ExportLayout(string output) {
        var items=new List<Item>();
        foreach(var t in Transforms().Values)foreach(var renderer in t.GetComponents<Renderer>()){
            if(!renderer.enabled||!t.gameObject.activeInHierarchy)continue;
            var b=renderer.bounds;
            items.Add(new Item{path=PathOf(t),name=t.name,center=Ros(b.center),size=Ros(b.size),
                materials=renderer.sharedMaterials.Where(m=>m!=null).Select(m=>m.name).ToArray()});
        }
        Write(output,new Catalog{scene=SceneId(),sceneSha256=SceneHash(),assetDependencyHash=AssetDatabase.GetAssetDependencyHash(EnvironmentScene().path).ToString(),objects=items.OrderBy(x=>x.path).ToArray()});
    }
    static bool Clear(Vector3 p,float radius,float floorZ,float maxFloorZ) {
        var u=Unity(p);RaycastHit hit;
        if(Physics.CheckSphere(u,radius,Mask,QueryTriggerInteraction.Ignore))return false;
        if(!Physics.Raycast(u,Vector3.down,out hit,4,Mask,QueryTriggerInteraction.Ignore)
            ||hit.normal.y<.9f||hit.point.y<floorZ-.12f||hit.point.y>Math.Max(floorZ,maxFloorZ)+.12f)return false;
        return !Physics.Raycast(new Vector3(u.x,hit.point.y+.04f,u.z),Vector3.up,p.z-hit.point.y+radius-.04f,Mask,QueryTriggerInteraction.Ignore);
    }
    static readonly Dictionary<Collider,Vector3[]> Triangles=new Dictionary<Collider,Vector3[]>();
    static Vector3 TrianglePoint(Vector3 p,Vector3 a,Vector3 b,Vector3 c) {
        var ab=b-a;var ac=c-a;var ap=p-a;float d1=Vector3.Dot(ab,ap),d2=Vector3.Dot(ac,ap);
        if(d1<=0&&d2<=0)return a;
        var bp=p-b;float d3=Vector3.Dot(ab,bp),d4=Vector3.Dot(ac,bp);
        if(d3>=0&&d4<=d3)return b;
        float vc=d1*d4-d3*d2;
        if(vc<=0&&d1>=0&&d3<=0)return a+(d1/(d1-d3))*ab;
        var cp=p-c;float d5=Vector3.Dot(ab,cp),d6=Vector3.Dot(ac,cp);
        if(d6>=0&&d5<=d6)return c;
        float vb=d5*d2-d1*d6;
        if(vb<=0&&d2>=0&&d6<=0)return a+(d2/(d2-d6))*ac;
        float va=d3*d6-d5*d4;
        if(va<=0&&(d4-d3)>=0&&(d5-d6)>=0)return b+((d4-d3)/((d4-d3)+(d5-d6)))*(c-b);
        float sum=va+vb+vc;
        if(Math.Abs(sum)<1e-12f)return a;
        return a+(vb/sum)*ab+(vc/sum)*ac;
    }
    static Vector3 ColliderPoint(Collider c,Vector3 p) {
        var mc=c as MeshCollider;
        if(mc==null||mc.convex)return c.ClosestPoint(p);
        Vector3[] triangles;
        if(!Triangles.TryGetValue(c,out triangles)){
            var mesh=mc.sharedMesh;var result=new List<Vector3>();
            using(var snapshot=MeshUtility.AcquireReadOnlyMeshData(mesh)){
                var data=snapshot[0];var vertices=new NativeArray<Vector3>(data.vertexCount,Allocator.Temp);
                try{
                    data.GetVertices(vertices);
                    for(int sub=0;sub<data.subMeshCount;sub++){
                        var desc=data.GetSubMesh(sub);if(desc.topology!=MeshTopology.Triangles)continue;
                        var indices=new NativeArray<int>(desc.indexCount,Allocator.Temp);
                        try{data.GetIndices(indices,sub);foreach(var i in indices)result.Add(c.transform.TransformPoint(vertices[i]));}
                        finally{indices.Dispose();}
                    }
                }finally{vertices.Dispose();}
            }
            triangles=result.ToArray();if(triangles.Length==0)throw new InvalidOperationException("Empty target mesh");
            Triangles[c]=triangles;
        }
        var best=triangles[0];float d=float.PositiveInfinity;
        for(int i=0;i+2<triangles.Length;i+=3){var q=TrianglePoint(p,triangles[i],triangles[i+1],triangles[i+2]);var v=(q-p).sqrMagnitude;if(v<d){best=q;d=v;}}
        return best;
    }
    static Vector3 Closest(Collider[] cs,Vector3 p) {
        var best=ColliderPoint(cs[0],p);float d=(best-p).sqrMagnitude;
        foreach(var c in cs.Skip(1)){
            if(c.bounds.SqrDistance(p)>d)continue;
            var q=ColliderPoint(c,p);var v=(q-p).sqrMagnitude;if(v<d){best=q;d=v;}
        }
        return best;
    }
    static void CheckTriangleDistance() {
        var a=Vector3.zero;var b=Vector3.right;var c=Vector3.up;
        if(Vector3.Distance(TrianglePoint(new Vector3(.2f,.2f,2),a,b,c),new Vector3(.2f,.2f,0))>1e-5f
           ||Vector3.Distance(TrianglePoint(new Vector3(2,0,0),a,b,c),b)>1e-5f)
            throw new InvalidOperationException("Triangle distance self-check failed");
    }
    static bool Visible(Collider[] cs,Vector3 from,Vector3 aim) {
        RaycastHit hit;var delta=aim-from;
        return delta.magnitude<5f&&delta.magnitude>.7f
            &&Physics.Raycast(from,delta.normalized,out hit,delta.magnitude+.05f,Mask,QueryTriggerInteraction.Ignore)
            &&cs.Contains(hit.collider);
    }
    public static void Probe(string requestPath) {
        var r=JsonUtility.FromJson<Request>(File.ReadAllText(requestPath));
        if(r.step<.2f||r.step>1||r.maxX<=r.minX||r.maxY<=r.minY)throw new ArgumentException("Invalid grid");
        Physics.SyncTransforms();Triangles.Clear();CheckTriangleDistance();var transforms=Transforms();
        int w=1+Mathf.FloorToInt((r.maxX-r.minX)/r.step),h=1+Mathf.FloorToInt((r.maxY-r.minY)/r.step);
        if(w*h>100000)throw new ArgumentException("Grid too large");
        var occupied=r.targets.Select(t=>{var cs=Colliders(transforms[t.path]);var bounds=cs[0].bounds;foreach(var c in cs.Skip(1))bounds.Encapsulate(c.bounds);return bounds;}).ToArray();
        var data=new ProbeData{scene=SceneId(),sceneSha256=SceneHash(),step=r.step,width=w,height=h,
            origin=new Vector3(r.minX,r.minY,r.flightZ),nodes=new Node[w*h]};
        for(int y=0;y<h;y++)for(int x=0;x<w;x++){
            var p=new Vector3(r.minX+x*r.step,r.minY+y*r.step,r.flightZ);
            data.nodes[y*w+x]=new Node{position=p,free=Clear(p,data.clearanceRadius,r.floorZ,r.maxFloorZ)&&!occupied.Any(bounds=>bounds.Contains(Unity(p)))};
        }
        for(int y=0;y<h;y++)for(int x=0;x<w;x++){
            int a=y*w+x;if(!data.nodes[a].free)continue;
            for(int k=0;k<8;k++){
                int nx=x+DX[k],ny=y+DY[k];if(nx<0||nx>=w||ny<0||ny>=h)continue;
                int b=ny*w+nx;if(!data.nodes[b].free)continue;
                if(!Physics.CheckCapsule(Unity(data.nodes[a].position),Unity(data.nodes[b].position),data.clearanceRadius,Mask,QueryTriggerInteraction.Ignore))
                    data.nodes[a].edges|=1<<k;
            }
        }
        var targets=new List<TargetData>();
        foreach(var target in r.targets){
            if(!transforms.ContainsKey(target.path))throw new ArgumentException("Unknown target: "+target.path);
            var t=transforms[target.path];var item=Describe(t);var cs=Colliders(t);
            var starts=new List<int>();var goals=new List<int>();var aim=Unity(item.center);
            for(int i=0;i<data.nodes.Length;i++){
                if(!data.nodes[i].free)continue;var p=Unity(data.nodes[i].position);
                float distance=Vector3.Distance(p,Closest(cs,p));
                if(distance>=.75f&&distance<=1.25f)goals.Add(i);
                var surface=Closest(cs,p);
                float horizontal=new Vector2(surface.x-p.x,surface.z-p.z).magnitude;
                float pitch=Math.Abs(Mathf.Atan2(surface.y-p.y,horizontal)*Mathf.Rad2Deg);
                if(distance>=2.0f&&distance<=4.5f&&pitch<24&&Visible(cs,p,surface))starts.Add(i);
            }
            targets.Add(new TargetData{semantic=target,geometry=item,starts=starts.ToArray(),goals=goals.ToArray()});
        }
        data.targets=targets.ToArray();Write(r.output,data);
    }
    public static void Visibility(string requestPath) {
        var r=JsonUtility.FromJson<VisibilityRequest>(File.ReadAllText(requestPath));
        var shader=AssetDatabase.LoadAssetAtPath<Shader>("Assets/DiffExecSimulation/Editor/DiffExecExampleMask.shader");
        if(shader==null||!shader.isSupported)throw new InvalidOperationException("Visibility shader unavailable");
        if(UnityEngine.Object.FindObjectsOfType<Renderer>().Any(v=>v.gameObject.layer==31))throw new InvalidOperationException("Layer 31 is already used");
        var transforms=Transforms();var result=new VisibilityResult{scene=SceneId()};var rows=new List<VisibilityRow>();
        var go=new GameObject("Example visibility camera");go.hideFlags=HideFlags.HideAndDontSave;
        var camera=go.AddComponent<Camera>();camera.enabled=false;camera.fieldOfView=57;camera.aspect=4f/3;
        camera.nearClipPlane=.1f;camera.farClipPlane=150;camera.clearFlags=CameraClearFlags.SolidColor;camera.backgroundColor=Color.black;
        var rt=RenderTexture.GetTemporary(result.width,result.height,24,RenderTextureFormat.ARGB32);
        var texture=new Texture2D(result.width,result.height,TextureFormat.RGB24,false);var active=RenderTexture.active;
        Func<int> count=()=>{
            camera.targetTexture=rt;camera.RenderWithShader(shader,"");RenderTexture.active=rt;
            texture.ReadPixels(new Rect(0,0,result.width,result.height),0,0);texture.Apply();
            var bytes=texture.GetRawTextureData<byte>();int n=0;
            for(int i=0;i<bytes.Length;i+=3)if(bytes[i]>240&&bytes[i+1]>240&&bytes[i+2]>240)n++;
            return n;
        };
        try{
            foreach(var group in r.views.GroupBy(v=>v.target_path)){
                var renderers=transforms[group.Key].GetComponentsInChildren<Renderer>(false).Where(v=>v.enabled).ToArray();
                var blocks=new Dictionary<Renderer,MaterialPropertyBlock>();var layers=new Dictionary<GameObject,int>();
                try{
                    foreach(var renderer in renderers){
                        var block=new MaterialPropertyBlock();renderer.GetPropertyBlock(block);blocks[renderer]=block;
                        var white=new MaterialPropertyBlock();renderer.GetPropertyBlock(white);white.SetColor("_ExampleTargetColor",Color.white);renderer.SetPropertyBlock(white);
                        layers[renderer.gameObject]=renderer.gameObject.layer;
                    }
                    foreach(var view in group){
                        camera.transform.position=Unity(view.start.position);camera.transform.rotation=Quaternion.Euler(0,90-view.start.yaw_deg,0);
                        camera.cullingMask=Mask;int visible=count();
                        foreach(var obj in layers.Keys)obj.layer=31;
                        camera.cullingMask=1<<31;int projected=count();
                        foreach(var pair in layers)pair.Key.layer=pair.Value;
                        rows.Add(new VisibilityRow{node=view.node,target_path=view.target_path,visible_pixels=visible,projected_pixels=projected,
                            fraction=projected>0?(float)visible/projected:0});
                    }
                }finally{
                    foreach(var pair in layers)pair.Key.layer=pair.Value;
                    foreach(var pair in blocks)pair.Key.SetPropertyBlock(pair.Value);
                }
            }
            result.rows=rows.ToArray();Write(r.output,result);
        }finally{RenderTexture.active=active;camera.targetTexture=null;RenderTexture.ReleaseTemporary(rt);UnityEngine.Object.DestroyImmediate(texture);UnityEngine.Object.DestroyImmediate(go);}
    }
    public static void CaptureCases(string requestPath) {
        foreach(var r in JsonUtility.FromJson<CaptureBatch>(File.ReadAllText(requestPath)).captures) CapturePose(r);
    }
    public static void CaptureCase(string requestPath) { CapturePose(JsonUtility.FromJson<CaptureRequest>(File.ReadAllText(requestPath))); }
    static void CapturePose(CaptureRequest r) {
        var go=new GameObject("Diff-Exec example preview");go.hideFlags=HideFlags.HideAndDontSave;
        var camera=go.AddComponent<Camera>();camera.enabled=false;
        camera.transform.position=Unity(r.start.position);camera.transform.rotation=Quaternion.Euler(0,90-r.start.yaw_deg,0);
        camera.fieldOfView=57;camera.aspect=640f/480;camera.nearClipPlane=.1f;camera.farClipPlane=150;camera.cullingMask=Mask;
        var old=RenderTexture.active;var rt=RenderTexture.GetTemporary(640,480,24);var image=new Texture2D(640,480,TextureFormat.RGB24,false);
        try{
            camera.targetTexture=rt;camera.Render();RenderTexture.active=rt;image.ReadPixels(new Rect(0,0,640,480),0,0);image.Apply();
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(System.IO.Path.GetFullPath(r.output)));
            File.WriteAllBytes(r.output,image.EncodeToJPG(90));
        }finally{RenderTexture.active=old;camera.targetTexture=null;RenderTexture.ReleaseTemporary(rt);UnityEngine.Object.DestroyImmediate(image);UnityEngine.Object.DestroyImmediate(go);}
    }
    public static void Audit(string requestPath) {
        var r=JsonUtility.FromJson<AuditRequest>(File.ReadAllText(requestPath));Physics.SyncTransforms();
        Triangles.Clear();CheckTriangleDistance();
        var result=new AuditResult{scene=SceneId(),trajectory=r.trajectory};var names=new HashSet<string>();
        var culture=CultureInfo.InvariantCulture;
        foreach(var line in File.ReadLines(r.trajectory).Skip(1)){
            var row=line.Split(',');if(row.Length<4)continue;
            var p=new Vector3(float.Parse(row[1],culture),float.Parse(row[2],culture),float.Parse(row[3],culture));
            var hits=Physics.OverlapSphere(Unity(p),r.radius,Mask,QueryTriggerInteraction.Ignore)
                .Where(c=>c.gameObject.scene==EnvironmentScene()).ToArray();
            result.samples++;result.endpoint=p;
            if(hits.Length>0){result.violations++;foreach(var c in hits)names.Add(PathOf(c.transform));}
        }
        if(!string.IsNullOrEmpty(r.target_path)){
            var cs=Colliders(Transforms()[r.target_path]);var p=Unity(result.endpoint);var q=Closest(cs,p);
            result.target_closest_point=Ros(q);result.target_distance_3d=Vector3.Distance(q,p);
            result.target_distance_xy=new Vector2(q.x-p.x,q.z-p.z).magnitude;
            if(r.grounded_points!=null&&r.grounded_points.Length>0)result.grounding_min_distance=r.grounded_points.Min(g=>Vector3.Distance(Unity(g),Closest(cs,Unity(g))));
        }
        result.collision_free=result.samples>0&&result.violations==0;result.hitObjects=names.OrderBy(x=>x).ToArray();Write(r.output,result);
    }
}
