using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

// All meshes, textures, materials and furniture below are generated from scratch.
// No asset-pack references, glass, downloaded models or preview-image geometry.
public static partial class DiffExecTimberHouse
{
    const string AssetsRoot = "Assets/DiffExecGenerated/TimberHouse";
    public const string ScenePath = "Assets/Scenes/TimberHouse.unity";
    static readonly Dictionary<string, Material> mats = new Dictionary<string, Material>();
    static readonly Dictionary<string, Mesh> meshes = new Dictionary<string, Mesh>();
    static Transform architecture, furniture, lighting;
    static System.Random rng;
    const float H = 3.2f;

    [MenuItem("Diff-Exec/Build Timber House (from scratch)")]
    public static void BuildMenu()
    {
        if (EditorApplication.isPlaying) throw new InvalidOperationException("Exit Play before building.");
        if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;
        Build();
    }

    public static void Build()
    {
        if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Exit Play before building.");
        rng = new System.Random(20261210); mats.Clear(); meshes.Clear();
        foreach (string dir in new[] { AssetsRoot, AssetsRoot+"/Materials", AssetsRoot+"/Meshes", AssetsRoot+"/Textures" })
            Directory.CreateDirectory(dir);
        AssetDatabase.Refresh();
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        scene.name = "TimberHouse";
        Lightmapping.giWorkflowMode = Lightmapping.GIWorkflowMode.OnDemand;
        Lightmapping.Cancel();
        MakeMaterials();
        architecture = Group("Architecture"); furniture = Group("Bespoke furniture"); lighting = Group("Lighting");
        BuildArchitecture(); BuildFurniture(); BuildLighting();
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.56f,.54f,.49f);
        RenderSettings.ambientIntensity = 1f;
        RenderSettings.reflectionIntensity = .25f;
        RenderSettings.skybox = null; RenderSettings.fog = false;
        RefineInterior();
        Lightmapping.realtimeGI = false; Lightmapping.bakedGI = true;
        foreach (var r in Object.FindObjectsOfType<Renderer>()) r.gameObject.isStatic = true;
        Physics.SyncTransforms();
        AssetDatabase.SaveAssets();
        if (!EditorSceneManager.SaveScene(scene, ScenePath)) throw new IOException("Scene save failed");
        BakePolishedLighting();
        EditorSceneManager.SaveScene(scene, ScenePath);
        AssetDatabase.Refresh();
        Debug.Log("DIFF_EXEC_TIMBER_BUILT " + ScenePath + " renderers=" + Object.FindObjectsOfType<Renderer>().Length);
    }

    static Transform Group(string name, Transform parent = null)
    {
        var go = new GameObject(name); go.transform.SetParent(parent, false); return go.transform;
    }
    static Vector3 V(float x, float y, float z) { return new Vector3(x,y,z); }
    static Material M(string key) { return mats[key]; }

    static void MakeMaterials()
    {
        Texture2D wood = Texture("wood", 512, (x,y) => {
            float v = .94f + .025f*Mathf.PerlinNoise(x*1.5f, y*27f)
                + .012f*Mathf.Sin(y*140f + 2f*Mathf.PerlinNoise(x*2f,y*3f));
            return new Color(v,v,v,1);
        });
        Texture2D cloth = Texture("woven", 256, (x,y) => {
            float v = .94f + .018f*Mathf.Sin(x*201f)*Mathf.Sin(y*201f)+.025f*Mathf.PerlinNoise(x*40,y*40);
            return new Color(v,v,v,1);
        });
        Texture2D plaster = Texture("plaster", 256, (x,y) => {
            float v=.91f+.055f*Mathf.PerlinNoise(x*90,y*90)+.025f*Mathf.PerlinNoise(x*6,y*6);
            return new Color(v,v,v,1);
        });
        Mat("plaster", new Color(.86f,.82f,.73f),plaster,0);
        Mat("oak", new Color(.66f,.43f,.23f),wood,.19f);
        Mat("oakLight", new Color(.79f,.62f,.40f),wood,.16f);
        for(int i=0;i<7;i++) Mat("plank"+i,Color.Lerp(new Color(.79f,.64f,.45f),new Color(.86f,.72f,.54f),i/6f),wood,.13f);
        Mat("walnut", new Color(.25f,.135f,.065f),wood,.2f);
        Mat("navy", new Color(.085f,.145f,.23f),cloth,.02f);
        Mat("linen", new Color(.65f,.61f,.51f),cloth,.02f);
        Mat("cream", new Color(.91f,.86f,.74f),cloth,.01f);
        Mat("rug", new Color(.66f,.58f,.43f),cloth,0);
        Mat("stone", new Color(.72f,.70f,.63f),plaster,.1f);
        Mat("ceramic", new Color(.72f,.66f,.53f),plaster,.12f);
        Mat("metal", new Color(.20f,.15f,.09f),null,.24f,.45f);
        Mat("soil", new Color(.085f,.06f,.033f),plaster,0);
        Mat("leaf", new Color(.16f,.27f,.07f),plaster,.08f);
        Mat("leafLight", new Color(.28f,.37f,.11f),plaster,.06f);
        Mat("page", new Color(.78f,.73f,.60f),cloth,0);
        string[] keys={"sage","rust","ochre","ink","sand"};
        Color[] colors={new Color(.31f,.38f,.27f),new Color(.43f,.20f,.12f),new Color(.59f,.43f,.18f),new Color(.16f,.22f,.25f),new Color(.64f,.56f,.42f)};
        for(int i=0;i<keys.Length;i++) Mat(keys[i],colors[i],cloth,.05f);
        Mat("lamp",new Color(.94f,.79f,.51f),cloth,.05f);
        M("lamp").EnableKeyword("_EMISSION"); M("lamp").SetColor("_EmissionColor",new Color(.9f,.65f,.28f)*.9f);
    }

    static Texture2D Texture(string name, int size, Func<float,float,Color> sample)
    {
        var t=new Texture2D(size,size,TextureFormat.RGB24,true);
        var pixels=new Color[size*size];
        for(int y=0;y<size;y++) for(int x=0;x<size;x++) pixels[y*size+x]=sample(x/(float)size,y/(float)size);
        t.SetPixels(pixels);t.Apply();
        string path=AssetsRoot+"/Textures/"+name+".png";File.WriteAllBytes(path,t.EncodeToPNG());Object.DestroyImmediate(t);
        AssetDatabase.ImportAsset(path);
        var importer=(TextureImporter)AssetImporter.GetAtPath(path);
        importer.wrapMode=TextureWrapMode.Repeat;importer.anisoLevel=4;importer.textureCompression=TextureImporterCompression.Uncompressed;
        importer.SaveAndReimport();return AssetDatabase.LoadAssetAtPath<Texture2D>(path);
    }
    static void Mat(string name,Color color,Texture2D texture,float smooth,float metal=0)
    {
        string path=AssetsRoot+"/Materials/"+name+".mat";
        var m=AssetDatabase.LoadAssetAtPath<Material>(path);
        if(m==null){m=new Material(Shader.Find("Standard"));AssetDatabase.CreateAsset(m,path);}
        m.color=color;m.mainTexture=texture;m.SetFloat("_Glossiness",smooth);m.SetFloat("_Metallic",metal);
        m.SetFloat("_Mode",0);m.renderQueue=-1;EditorUtility.SetDirty(m);mats[name]=m;
    }

    // Rounded boxes have per-face physical UVs, normals and actual mesh geometry.
    static Mesh RoundedMesh(Vector3 size,float radius)
    {
        string key=string.Format(System.Globalization.CultureInfo.InvariantCulture,"box_{0:F3}_{1:F3}_{2:F3}_{3:F3}",size.x,size.y,size.z,radius);
        if(meshes.TryGetValue(key,out Mesh cached))return cached;
        var verts=new List<Vector3>();var normals=new List<Vector3>();var uv=new List<Vector2>();var lightUV=new List<Vector2>();var tris=new List<int>();
        Vector3 half=size*.5f,core=half-Vector3.one*radius;
        Vector3[] ns={Vector3.right,Vector3.left,Vector3.up,Vector3.down,Vector3.forward,Vector3.back};
        Vector3[] us={Vector3.back,Vector3.forward,Vector3.right,Vector3.right,Vector3.right,Vector3.left};
        Vector3[] vs={Vector3.up,Vector3.up,Vector3.back,Vector3.forward,Vector3.up,Vector3.up};
        float[] ticks={-1,-.94f,-.75f,0,.75f,.94f,1};
        for(int f=0;f<6;f++)
        {
            Vector3 n=ns[f],u=us[f],v=vs[f];int offset=verts.Count;int count=ticks.Length;
            float hu=Vector3.Dot(half,Abs(u)),hv=Vector3.Dot(half,Abs(v));
            float hn=Vector3.Dot(half,Abs(n));
            for(int j=0;j<count;j++)for(int i=0;i<count;i++)
            {
                float a=Edge(ticks[i],hu,radius),b=Edge(ticks[j],hv,radius);
                Vector3 p=n*hn+u*a+v*b;
                Vector3 c=V(Mathf.Clamp(p.x,-core.x,core.x),Mathf.Clamp(p.y,-core.y,core.y),Mathf.Clamp(p.z,-core.z,core.z));
                Vector3 normal=radius>0?(p-c).normalized:n;
                verts.Add(radius>0?c+normal*radius:p);normals.Add(normal);uv.Add(new Vector2(a,b));
                lightUV.Add(new Vector2((f%3+.04f+.92f*(a/hu*.5f+.5f))/3,(f/3+.04f+.92f*(b/hv*.5f+.5f))/2));
            }
            for(int j=0;j<count-1;j++)for(int i=0;i<count-1;i++)
            {
                int a=offset+j*count+i,b=a+1,c=a+count,d=c+1;
                tris.AddRange(new[]{a,b,c,b,d,c});
            }
        }
        var mesh=new Mesh{name=key};mesh.SetVertices(verts);mesh.SetNormals(normals);mesh.SetUVs(0,uv);mesh.SetUVs(1,lightUV);mesh.SetTriangles(tris,0);mesh.RecalculateTangents();mesh.RecalculateBounds();
        return SaveMesh(key,mesh);
    }
    static Vector3 Abs(Vector3 p){return V(Mathf.Abs(p.x),Mathf.Abs(p.y),Mathf.Abs(p.z));}
    static float Edge(float t,float h,float r)
    {
        if(t==0)return 0;
        float a=Mathf.Abs(t),value=a==1?h:(a>.9f?h-r*.3f:h-r);
        return Mathf.Sign(t)*value;
    }
    static Mesh SaveMesh(string key,Mesh mesh)
    {
        string path=AssetsRoot+"/Meshes/"+key+".asset";
        var old=AssetDatabase.LoadAssetAtPath<Mesh>(path);
        if(old==null)AssetDatabase.CreateAsset(mesh,path);
        else{EditorUtility.CopySerialized(mesh,old);Object.DestroyImmediate(mesh);mesh=old;EditorUtility.SetDirty(old);}
        meshes[key]=mesh;return mesh;
    }
    static GameObject MeshObject(string name,Mesh mesh,Vector3 p,Material material,Transform parent,bool collider=true)
    {
        var go=new GameObject(name);go.transform.SetParent(parent,false);go.transform.localPosition=p;
        go.AddComponent<MeshFilter>().sharedMesh=mesh;go.AddComponent<MeshRenderer>().sharedMaterial=material;
        if(collider)go.AddComponent<MeshCollider>().sharedMesh=mesh;
        return go;
    }
    static GameObject Box(string name,Vector3 p,Vector3 size,string mat,Transform parent,float radius=.012f,bool collider=true)
    {
        radius=Mathf.Min(radius,Mathf.Min(size.x,Mathf.Min(size.y,size.z))*.45f);
        return MeshObject(name,RoundedMesh(size,radius),p,M(mat),parent,collider);
    }

    // Lathed pots, lamps, legs and cups, including opaque top/bottom caps.
    static GameObject Lathe(string name,Vector3 p,Vector2[] profile,string mat,Transform parent,int sides=24)
    {
        string key="lathe_"+string.Join("_",profile.Select(v=>v.x.ToString("F3",System.Globalization.CultureInfo.InvariantCulture)+"x"+v.y.ToString("F3",System.Globalization.CultureInfo.InvariantCulture)))+"_"+sides;
        if(!meshes.TryGetValue(key,out Mesh mesh))
        {
            var vertices=new List<Vector3>();var uvs=new List<Vector2>();var indices=new List<int>();
            for(int j=0;j<profile.Length;j++)for(int i=0;i<=sides;i++)
            {
                float a=i*2*Mathf.PI/sides;vertices.Add(V(profile[j].x*Mathf.Cos(a),profile[j].y,profile[j].x*Mathf.Sin(a)));
                uvs.Add(new Vector2(i/(float)sides,profile[j].y));
            }
            for(int j=0;j<profile.Length-1;j++)for(int i=0;i<sides;i++)
            {
                int a=j*(sides+1)+i,b=a+1,c=a+sides+1,d=c+1;indices.AddRange(new[]{a,c,b,b,c,d});
            }
            int bottom=vertices.Count;vertices.Add(V(0,profile[0].y,0));uvs.Add(Vector2.zero);
            int top=vertices.Count;vertices.Add(V(0,profile[profile.Length-1].y,0));uvs.Add(Vector2.zero);
            for(int i=0;i<sides;i++)
            {
                indices.AddRange(new[]{bottom,i,i+1});int a=(profile.Length-1)*(sides+1)+i;indices.AddRange(new[]{top,a+1,a});
            }
            mesh=new Mesh{name=key};mesh.SetVertices(vertices);mesh.SetUVs(0,uvs);mesh.SetTriangles(indices,0);mesh.RecalculateNormals();mesh.RecalculateBounds();mesh=SaveMesh(key,mesh);
        }
        return MeshObject(name,mesh,p,M(mat),parent);
    }
    static GameObject Rod(string name,Vector3 a,Vector3 b,float radius,string mat,Transform parent)
    {
        float length=(b-a).magnitude;
        var go=Lathe(name,a,new[]{new Vector2(radius,0),new Vector2(radius,length)},mat,parent,12);
        go.transform.localRotation=Quaternion.FromToRotation(Vector3.up,b-a);return go;
    }

    static void WallX(Transform parent,string name,float x1,float x2,float z,float gapCenter=float.NaN,float gapWidth=1.9f)
    {
        Wall(parent,name,x1,x2,z,false,gapCenter,gapWidth);
    }
    static void WallZ(Transform parent,string name,float z1,float z2,float x,float gapCenter=float.NaN,float gapWidth=1.9f)
    {
        Wall(parent,name,z1,z2,x,true,gapCenter,gapWidth);
    }
    static void Wall(Transform parent,string name,float from,float to,float fixedAxis,bool alongZ,float gap,float gapWidth)
    {
        var group=Group(name,parent);Action<float,float,float,float> piece=(a,b,y,h)=>{
            if(b-a<=.001f)return;
            Vector3 p=alongZ?V(fixedAxis,y,(a+b)/2):V((a+b)/2,y,fixedAxis);
            Vector3 size=alongZ?V(.18f,h,b-a):V(b-a,h,.18f);
            Box("Opaque plaster",p,size,"plaster",group,.004f);
            if(y<2) {
                Vector3 low=p;low.y=.075f;Vector3 trim=size;trim.y=.15f;
                if(alongZ)trim.x=.22f;else trim.z=.22f;
                Box("Oak skirting",low,trim,"oak",group,.005f);
            }
        };
        if(float.IsNaN(gap))piece(from,to,H/2,H);
        else{
            piece(from,gap-gapWidth/2,H/2,H);piece(gap+gapWidth/2,to,H/2,H);
            piece(gap-gapWidth/2,gap+gapWidth/2,2.85f,.7f);
            foreach(float edge in new[]{gap-gapWidth/2,gap+gapWidth/2})
                Box("Solid oak doorway jamb",alongZ?V(fixedAxis,1.25f,edge):V(edge,1.25f,fixedAxis),alongZ?V(.24f,2.5f,.06f):V(.06f,2.5f,.24f),"oak",group,.005f);
            Box("Doorway lintel",alongZ?V(fixedAxis,2.49f,gap):V(gap,2.49f,fixedAxis),alongZ?V(.24f,.08f,gapWidth+.12f):V(gapWidth+.12f,.08f,.24f),"oak",group,.006f);
        }
    }

    static void BuildArchitecture()
    {
        var floor=Group("Oak plank floor",architecture);
        // Plank tops are y=0; keep the substrate below them to avoid z-fighting.
        Box("Continuous structural floor",V(0,-.14f,0),V(18,.24f,16),"oak",floor,.003f,false);
        var ground=floor.gameObject.AddComponent<BoxCollider>();ground.center=V(0,-.12f,0);ground.size=V(18,.24f,16);
        for(int row=0;row<72;row++)
        {
            float z=-8+(row+.5f)*16/72f;
            float x=-9;
            while(x<8.999f)
            {
                float end=Mathf.Min(9,x+(x==-9?(row%3+1)*.8f:2.4f));
                Box("Individual oak plank",V((x+end)/2,-.009f,z),V(end-x-.003f,.018f,16/72f-.003f),"plank"+rng.Next(7),floor,.002f,false);x=end;
            }
        }
        var south=Group("South exterior - hide for cutaway only",architecture);
        var west=Group("West exterior - hide for cutaway only",architecture);
        WallX(south,"Solid south wall",-9,9,-8);WallZ(west,"Solid west wall",-8,8,-9);
        WallX(architecture,"Solid north wall",-9,9,8);WallZ(architecture,"Solid east wall",-8,8,9);
        Box("Closed solid timber entry door",V(0,1.16f,-7.89f),V(1.55f,2.32f,.09f),"oak",south,.015f);
        for(int i=-6;i<=6;i++)Box("Entry door wood slat",V(i*.112f,1.15f,-7.83f),V(.015f,2.18f,.023f),"walnut",south,.002f);
        Rod("Entry handle",V(.55f,.95f,-7.76f),V(.55f,1.3f,-7.76f),.018f,"metal",south);
        WallX(architecture,"Reading room front",-2.2f,2.2f,-1.4f,0,2f);
        WallX(architecture,"Reading room back",-2.2f,2.2f,3.2f);
        WallZ(architecture,"Reading room west",-1.4f,3.2f,-2.2f,.8f,1.9f);
        WallZ(architecture,"Reading room east",-1.4f,3.2f,2.2f,.8f,1.9f);
        WallX(architecture,"West lounge front",-9,-5,-1.5f,-7,1.9f);
        WallZ(architecture,"West lounge side",-1.5f,3.5f,-5,.7f,1.9f);
        WallX(architecture,"West lounge back",-9,-5,3.5f);
        WallX(architecture,"North guest room front",-9,-3,5,-6.1f,1.9f);
        WallX(architecture,"North storage front",-3,3,5,0,2f);
        WallX(architecture,"North bedroom front",3,9,5,5.2f,1.9f);
        WallZ(architecture,"North west divider",5,8,-3);
        WallZ(architecture,"North east divider",5,8,3);
        var ceiling=Group("Ceiling - hide for cutaway only",architecture);
        Box("Opaque plaster ceiling",V(0,3.27f,0),V(18,.14f,16),"plaster",ceiling,.004f);
        for(int i=0;i<8;i++)Box("Exposed oak ceiling beam",V(0,3.08f,-7+i*2f),V(18,.24f,.18f),"oak",ceiling,.008f);
        for(int i=0;i<6;i++)Box("Oak cross beam",V(-7.5f+i*3,3.13f,0),V(.12f,.16f,16),"oak",ceiling,.006f);
    }

    static Transform At(string name,float x,float z,float yaw=0)
    {
        var t=Group(name,furniture);t.localPosition=V(x,0,z);t.localRotation=Quaternion.Euler(0,yaw,0);return t;
    }
    static void Sofa(float x,float z)
    {
        var g=At("Navy blue sectional sofa",x,z);
        Box("Walnut plinth",V(0,.19f,0),V(3.25f,.16f,1.05f),"walnut",g,.025f);
        for(int i=0;i<3;i++) {
            float a=(i-1)*.94f;
            Box("Navy seat cushion",V(a,.46f,.04f),V(.92f,.30f,.95f),"navy",g,.11f);
            var back=Box("Navy upholstered back",V(a,.87f,-.40f),V(.94f,.68f,.27f),"navy",g,.10f);back.transform.localRotation=Quaternion.Euler(-8,0,0);
        }
        foreach(float a in new[]{-1.54f,1.54f})Box("Padded arm",V(a,.63f,.015f),V(.27f,.67f,1.15f),"navy",g,.10f);
        Box("Chaise frame",V(-.98f,.23f,.67f),V(1.05f,.22f,1.1f),"walnut",g,.025f);
        Box("Chaise cushion",V(-.98f,.46f,.72f),V(.98f,.30f,1.2f),"navy",g,.10f);
        for(int i=0;i<3;i++) {
            var p=Box("Loose linen pillow",V(-.95f+i*.84f,.84f,-.17f),V(.50f,.47f,.17f),i==1?"linen":"cream",g,.075f);
            p.transform.localRotation=Quaternion.Euler(-14,0,(i-1)*8);
        }
    }
    static void Table(Transform parent,string name,Vector3 p,Vector3 size,string mat="walnut")
    {
        var g=Group(name,parent);g.localPosition=p;
        Box("Rounded solid wood top",V(0,size.y-.055f,0),V(size.x,.11f,size.z),mat,g,.045f);
        foreach(float x in new[]{-size.x*.37f,size.x*.37f})foreach(float z in new[]{-size.z*.30f,size.z*.30f})
            Rod("Tapered timber leg",V(x*.94f,0,z*.94f),V(x,size.y-.08f,z),.035f,mat,g);
        Box("Long apron",V(0,size.y-.18f,0),V(size.x*.8f,.16f,.08f),mat,g,.008f);
    }
    static void Chair(Transform parent,Vector3 p,float yaw,bool lounge=false)
    {
        var g=Group(lounge?"Linen reading armchair":"Oak dining chair",parent);g.localPosition=p;g.localRotation=Quaternion.Euler(0,yaw,0);
        float w=lounge?.75f:.49f,d=lounge?.76f:.49f;
        foreach(float x in new[]{-w*.38f,w*.38f})foreach(float z in new[]{-d*.35f,d*.35f})Rod("Oak chair leg",V(x,.02f,z),V(x*.9f,.47f,z*.9f),.024f,"oak",g);
        Box("Seat base",V(0,.43f,0),V(w,.10f,d),"oak",g,.025f);
        Box("Upholstered seat",V(0,.51f,0),V(w-.04f,.13f,d-.03f),lounge?"cream":"linen",g,.05f);
        foreach(float x in new[]{-w*.42f,w*.42f})Rod("Back support",V(x,.43f,-d*.38f),V(x,1.02f,-d*.48f),.022f,"oak",g);
        var b=Box("Upholstered backrest",V(0,.84f,-d*.44f),V(w,.40f,.12f),lounge?"cream":"oakLight",g,.045f);b.transform.localRotation=Quaternion.Euler(-8,0,0);
        if(lounge)foreach(float x in new[]{-w*.48f,w*.48f})Box("Oak armrest",V(x,.70f,0),V(.07f,.08f,d),"oak",g,.025f);
    }
    static void Bookshelf(float x,float z,float width,float yaw)
    {
        var g=At("Oak bookcase",x,z,yaw);float height=2.30f,depth=.35f;
        Box("Bookcase solid back",V(0,height/2,-.14f),V(width,height,.06f),"oak",g,.006f);
        foreach(float a in new[]{-width/2,width/2})Box("Bookcase side",V(a,height/2,0),V(.065f,height,depth),"oak",g,.009f);
        for(int row=0;row<=5;row++)Box("Shelf board",V(0,.12f+row*.425f,0),V(width,.055f,depth),"oakLight",g,.008f);
        int columns=Mathf.Max(1,Mathf.RoundToInt(width/1.1f));
        for(int col=1;col<columns;col++)Box("Shelf upright",V(-width/2+col*width/columns,height/2,0),V(.045f,height,depth),"oak",g,.004f);
        string[] colors={"sage","rust","ochre","ink","sand","linen"};
        for(int row=0;row<5;row++)
        {
            float a=-width/2+.12f;
            while(a<width/2-.14f)
            {
                float bw=.045f+(float)rng.NextDouble()*.055f,bh=.23f+(float)rng.NextDouble()*.11f;
                string color=colors[rng.Next(colors.Length)];
                Box("Book cover",V(a+bw/2,.15f+row*.425f+bh/2,.015f),V(bw,bh,.23f),color,g,.003f);
                Box("Book spine band",V(a+bw/2,.20f+row*.425f,.135f),V(bw*.75f,.011f,.004f),"page",g,.001f);
                a+=bw+.008f;if(rng.NextDouble()<.07)a+=.13f;
            }
        }
    }
    static void Vase(Transform parent,Vector3 p,float scale=1)
    {
        var g=Group("Opaque ceramic vase",parent);g.localPosition=p;g.localScale=Vector3.one*scale;
        Lathe("Matte ceramic body",Vector3.zero,new[]{new Vector2(.09f,0),new Vector2(.13f,.05f),new Vector2(.14f,.16f),new Vector2(.09f,.25f),new Vector2(.055f,.29f)},"ceramic",g);
        for(int i=0;i<6;i++)
        {
            float a=i*2.4f;Vector3 end=V(.19f*Mathf.Cos(a),.45f+(i%3)*.1f,.15f*Mathf.Sin(a));Rod("Plant stem",V(0,.27f,0),end,.004f,"walnut",g);
            for(int j=0;j<3;j++)Leaf(g,Vector3.Lerp(V(0,.27f,0),end,.45f+j*.17f),a+j,.09f);
        }
    }
    static void Leaf(Transform parent,Vector3 p,float a,float length)
    {
        const string key="curved_leaf";
        if(!meshes.TryGetValue(key,out Mesh mesh))
        {
            var vertices=new List<Vector3>();var uv=new List<Vector2>();var triangles=new List<int>();
            for(int side=0;side<2;side++)for(int i=0;i<=10;i++)for(int j=0;j<=4;j++)
            {
                float t=i/10f,s=j/2f-1;
                float width=.23f*Mathf.Pow(Mathf.Max(0,Mathf.Sin(Mathf.PI*t)),.8f);
                vertices.Add(V(t-.5f,.1f*Mathf.Sin(Mathf.PI*t)-.045f*s*s+(side==0?.009f:-.009f),s*width));
                uv.Add(new Vector2(t,j/4f));
            }
            for(int side=0;side<2;side++)for(int i=0;i<10;i++)for(int j=0;j<4;j++)
            {
                int q=side*55+i*5+j;
                if(side==0)triangles.AddRange(new[]{q,q+1,q+5,q+1,q+6,q+5});
                else triangles.AddRange(new[]{q,q+5,q+1,q+1,q+5,q+6});
            }
            mesh=new Mesh{name=key};mesh.SetVertices(vertices);mesh.SetUVs(0,uv);mesh.SetTriangles(triangles,0);mesh.RecalculateNormals();mesh.RecalculateBounds();mesh=SaveMesh(key,mesh);
        }
        var go=MeshObject("Curved modeled leaf",mesh,p,M(rng.Next(2)==0?"leaf":"leafLight"),parent);
        go.transform.localScale=Vector3.one*length;
        go.transform.localRotation=Quaternion.Euler(15+25*Mathf.Sin(a),a*Mathf.Rad2Deg,25);
    }
    static void Plant(float x,float z,float height=1.5f)
    {
        var g=At("Indoor plant in opaque ceramic pot",x,z);
        Lathe("Ceramic planter",Vector3.zero,new[]{new Vector2(.18f,0),new Vector2(.22f,.06f),new Vector2(.25f,.48f),new Vector2(.23f,.51f)},"ceramic",g);
        Lathe("Visible soil",V(0,.49f,0),new[]{new Vector2(.225f,0),new Vector2(.225f,.01f)},"soil",g);
        Rod("Main plant stem",V(0,.5f,0),V(.06f,height,0),.013f,"walnut",g);
        for(int i=0;i<13;i++)
        {
            float a=i*2.4f,y=.70f+(height-.72f)*i/13f;
            Vector3 end=V(.35f*Mathf.Cos(a),y+.13f,.35f*Mathf.Sin(a));Rod("Plant branch",V(0,y-.08f,0),end,.006f,"walnut",g);
            Leaf(g,end,a,.38f);Leaf(g,Vector3.Lerp(V(0,y,0),end,.65f),a+.6f,.27f);
        }
    }
    static void Rug(float x,float z,float width,float depth)
    {
        var g=At("Woven wool rug",x,z);Box("Rug",V(0,.009f,0),V(width,.018f,depth),"rug",g,.005f);
        for(int i=-1;i<=1;i+=2)Box("Woven edge binding",V(0,.019f,i*(depth/2-.06f)),V(width-.04f,.005f,.025f),"linen",g,.001f);
    }
    static void Bed(float x,float z)
    {
        var g=At("Guest bed",x,z);
        Box("Oak bed base",V(0,.20f,0),V(1.75f,.30f,2.12f),"oak",g,.04f);
        Box("Padded headboard",V(0,.65f,.99f),V(1.83f,1.16f,.16f),"oakLight",g,.045f);
        Box("Mattress and linen duvet",V(0,.48f,-.01f),V(1.65f,.30f,2.0f),"cream",g,.10f);
        Box("Folded wool throw",V(0,.64f,-.62f),V(1.66f,.035f,.67f),"linen",g,.009f);
        foreach(float a in new[]{-.43f,.43f})Box("Linen pillow",V(a,.68f,.65f),V(.66f,.15f,.44f),"cream",g,.065f);
        Table(g,"Bedside table",V(1.18f,0,.65f),V(.46f,.53f,.42f),"oak");
        Vase(g,V(1.18f,.53f,.65f),.65f);
    }
    static void BuildFurniture()
    {
        Rug(-2.5f,-5.1f,4.5f,3.5f);Sofa(-2.3f,-6.45f);
        Table(furniture,"Walnut living room coffee table",V(-1.85f,0,-4.6f),V(1.50f,.43f,.72f));
        var books=At("Coffee table books",-2.25f,-4.6f);
        for(int i=0;i<3;i++)Box("Stacked book",V(0,.46f+i*.035f,0),V(.31f,.032f,.23f),i==0?"sage":"page",books,.003f);
        Vase(furniture,V(-1.42f,.43f,-4.6f),.8f);
        Chair(furniture,V(-6.9f,0,-5.9f),25,true);
        Plant(-7.8f,-7,1.65f);Plant(1.8f,-7,1.5f);
        Bookshelf(0,2.87f,3.40f,180);Rug(0,.9f,3.4f,3.2f);
        Chair(furniture,V(1.05f,0,1.25f),-28,true);
        Table(furniture,"Reading side table",V(.15f,0,1.3f),V(.46f,.52f,.46f),"oak");
        Plant(-1.65f,2.3f,1.6f);
        Bookshelf(-7.02f,3.16f,3.45f,180);Rug(-7,.9f,2.9f,2.8f);
        Chair(furniture,V(-7.7f,0,.85f),-18,true);Chair(furniture,V(-6.15f,0,1.3f),30,true);
        Table(furniture,"Quiet lounge side table",V(-6.9f,0,1.2f),V(.5f,.5f,.5f),"oak");
        Plant(-8.5f,2.7f,1.4f);
        Rug(6.1f,-3.8f,3.8f,3.6f);
        Table(furniture,"Solid oak dining table",V(6.1f,0,-3.8f),V(1.35f,.78f,2.25f),"oakLight");
        foreach(float z in new[]{-4.6f,-3.1f}){Chair(furniture,V(5.05f,0,z),90);Chair(furniture,V(7.15f,0,z),-90);}
        Chair(furniture,V(6.1f,0,-5.35f),180);Chair(furniture,V(6.1f,0,-2.25f),0);
        Vase(furniture,V(6.1f,.78f,-3.8f),1.0f);
        var kitchen=At("Bespoke oak kitchen",0,0);
        for(int i=0;i<7;i++)
        {
            float z=-.5f+i*.74f;
            Box("Solid lower cabinet",V(8.49f,.43f,z),V(.80f,.86f,.72f),"oakLight",kitchen,.015f);
            Box("Cabinet front panel",V(8.07f,.44f,z),V(.035f,.72f,.66f),"oak",kitchen,.008f);
            Rod("Cabinet handle",V(8.035f,.69f,z-.12f),V(8.035f,.69f,z+.12f),.009f,"metal",kitchen);
            Box("Stone countertop",V(8.46f,.91f,z),V(.90f,.09f,.74f),"stone",kitchen,.018f);
            if(i>=2)Box("Upper oak cabinet",V(8.65f,2.12f,z),V(.47f,.80f,.71f),"oak",kitchen,.015f);
        }
        Box("Kitchen island body",V(6.25f,.43f,2.9f),V(1.05f,.86f,2.1f),"oak",kitchen,.02f);
        Box("Island stone slab",V(6.25f,.92f,2.9f),V(1.20f,.10f,2.24f),"stone",kitchen,.035f);
        Vase(kitchen,V(6.25f,.97f,3.35f),.85f);
        Plant(8.35f,-6.9f,1.65f);
        Bed(-6.2f,6.7f);Bed(5.9f,6.7f);
        var storage=At("Rear storage shelving",0,0);
        Box("Storage cabinet",V(0,.55f,7.52f),V(4.7f,1.1f,.60f),"oak",storage,.02f);
        for(int i=0;i<5;i++)Box("Opaque storage door",V(-1.88f+i*.94f,.57f,7.19f),V(.91f,.98f,.05f),"oakLight",storage,.009f);
        for(int i=0;i<2;i++)Box("Storage open shelf",V(0,1.45f+i*.60f,7.5f),V(4.7f,.07f,.60f),"oakLight",storage,.01f);
        for(int i=0;i<6;i++)Box("Linen storage basket",V(-1.9f+i*.76f,1.74f,7.50f),V(.65f,.45f,.48f),i%2==0?"linen":"rug",storage,.035f);
        Plant(3.2f,-.65f,1.7f);
    }

    static void BuildLighting()
    {
        Vector3[] points={V(-4,2.85f,-5),V(1.5f,2.85f,-5),V(6.1f,2.85f,-3.8f),V(0,2.85f,.9f),V(-7,2.85f,1),V(-3.6f,2.85f,1),V(3.7f,2.85f,1),V(6.3f,2.85f,3.6f),V(-6,2.85f,6.6f),V(0,2.85f,6.6f),V(6,2.85f,6.6f),V(0,2.85f,4.2f)};
        for(int i=0;i<points.Length;i++)
        {
            var g=Group("Warm ceiling luminaire "+i,lighting);g.localPosition=points[i];
            Box("Opaque oak fixture",V(0,.09f,0),V(.30f,.08f,.30f),"oak",g,.04f);
            Box("Recessed light diffuser",V(0,.04f,0),V(.20f,.012f,.20f),"lamp",g,.04f,false);
            var light=g.gameObject.AddComponent<Light>();light.type=LightType.Point;light.color=new Color(1,.87f,.66f);light.intensity=1.8f;light.range=6.5f;
            light.shadows=(i==0||i==2||i==3||i==4)?LightShadows.Soft:LightShadows.None;light.shadowStrength=.65f;light.shadowBias=.035f;
            light.renderMode=LightRenderMode.ForcePixel;
        }
        // Opaque paper-shade floor lamp beside sofa.
        var lamp=At("Paper shade floor lamp",-4.8f,-7.35f);
        Lathe("Lamp foot",Vector3.zero,new[]{new Vector2(.22f,0),new Vector2(.22f,.045f)},"metal",lamp);
        Rod("Lamp stem",V(0,.04f,0),V(0,1.55f,0),.018f,"metal",lamp);
        Lathe("Opaque paper lampshade",V(0,1.28f,0),new[]{new Vector2(.23f,0),new Vector2(.30f,.16f),new Vector2(.27f,.40f),new Vector2(.15f,.47f)},"lamp",lamp,32);
    }

    public static void CaptureDesign(string directory)
    {
        if(EditorApplication.isPlaying)throw new InvalidOperationException("Capture design outside Play.");
        Directory.CreateDirectory(directory);
        var hidden=Object.FindObjectsOfType<Transform>().Where(t=>t.name.EndsWith("hide for cutaway only")).Select(t=>t.gameObject).ToArray();
        var states=hidden.Select(g=>g.activeSelf).ToArray();
        var go=new GameObject("Temporary design camera");var cam=go.AddComponent<Camera>();cam.enabled=false;
        cam.clearFlags=CameraClearFlags.SolidColor;cam.backgroundColor=new Color(.21f,.22f,.22f);cam.nearClipPlane=.05f;cam.farClipPlane=100;
        try
        {
            foreach(var g in hidden)g.SetActive(false);
            cam.transform.position=V(-19,22,-25);cam.transform.LookAt(V(0,0,0));cam.orthographic=true;cam.orthographicSize=12;
            SaveCamera(cam,Path.Combine(directory,"timber-house-cutaway.png"),1600,1200);
            for(int i=0;i<hidden.Length;i++)hidden[i].SetActive(states[i]);
            cam.orthographic=false;cam.fieldOfView=72;cam.transform.position=V(-6.5f,1.45f,-6.7f);cam.transform.LookAt(V(.7f,1.15f,-.5f));
            SaveCamera(cam,Path.Combine(directory,"timber-house-living.png"),1600,1000);
            cam.transform.position=V(-3.7f,1.4f,-.7f);cam.transform.LookAt(V(-3.7f,1.3f,5.2f));
            SaveCamera(cam,Path.Combine(directory,"timber-house-corridor.png"),1280,960);
        }
        finally { for(int i=0;i<hidden.Length;i++)hidden[i].SetActive(states[i]);Object.DestroyImmediate(go); }
    }
    static void SaveCamera(Camera cam,string path,int width,int height)
    {
        var previous=RenderTexture.active;var rt=RenderTexture.GetTemporary(width,height,24,RenderTextureFormat.ARGB32,RenderTextureReadWrite.Default,4);
        var texture=new Texture2D(width,height,TextureFormat.RGB24,false);
        try {cam.targetTexture=rt;cam.Render();RenderTexture.active=rt;texture.ReadPixels(new Rect(0,0,width,height),0,0);texture.Apply();File.WriteAllBytes(path,texture.EncodeToPNG());}
        finally{cam.targetTexture=null;RenderTexture.active=previous;RenderTexture.ReleaseTemporary(rt);Object.DestroyImmediate(texture);}
    }

    [Serializable] class GeometryReport
    {
        public string scene="timber_house";
        public int renderers,colliders,triangles;
        public string[] transparentMaterials,foreignAssets,invalidMeshes;
        public bool spawnClear,ceilingPresent,westDoorClear,eastDoorClear,northCorridorClear;
        public Vector3 spawnUnity=new Vector3(-6,1.25f,-4.5f);
    }
    public static void ValidateGeometry(string directory)
    {
        Physics.SyncTransforms();
        var rs=Object.FindObjectsOfType<Renderer>().Where(r=>r.gameObject.scene.name=="TimberHouse").ToArray();
        var report=new GeometryReport{
            renderers=rs.Length,colliders=Object.FindObjectsOfType<Collider>().Count(c=>c.gameObject.scene.name=="TimberHouse"),
            triangles=rs.Sum(r=>r.GetComponent<MeshFilter>()?.sharedMesh.triangles.Length/3??0),
            transparentMaterials=rs.SelectMany(r=>r.sharedMaterials).Where(m=>m!=null&&(m.renderQueue>=3000||m.color.a<.999f||m.GetFloat("_Mode")!=0)).Select(m=>m.name).Distinct().ToArray(),
            foreignAssets=rs.SelectMany(r=>new[]{AssetDatabase.GetAssetPath(r.GetComponent<MeshFilter>()?.sharedMesh)}.Concat(r.sharedMaterials.Select(AssetDatabase.GetAssetPath))).Where(p=>!p.StartsWith(AssetsRoot+"/")).Distinct().ToArray(),
            invalidMeshes=rs.Select(r=>r.GetComponent<MeshFilter>()?.sharedMesh).Where(m=>m==null||m.vertices.Any(v=>float.IsNaN(v.x)||float.IsNaN(v.y)||float.IsNaN(v.z)||float.IsInfinity(v.x)||float.IsInfinity(v.y)||float.IsInfinity(v.z))).Select(m=>m==null?"missing":m.name).Distinct().ToArray(),
            spawnClear=!Physics.CheckSphere(V(-6,1.25f,-4.5f),.35f),
            ceilingPresent=Physics.Raycast(V(-6,1.25f,-4.5f),Vector3.up,3),
            westDoorClear=!Physics.CheckSphere(V(-2.2f,1.25f,.8f),.35f),
            eastDoorClear=!Physics.CheckSphere(V(2.2f,1.25f,.8f),.35f),
            northCorridorClear=!Physics.CheckSphere(V(0,1.25f,4.1f),.35f)
        };
        Directory.CreateDirectory(directory);File.WriteAllText(Path.Combine(directory,"timber-house-geometry.json"),JsonUtility.ToJson(report,true));
        if(report.renderers==0||report.transparentMaterials.Length>0||report.foreignAssets.Length>0||report.invalidMeshes.Length>0||!report.spawnClear||!report.ceilingPresent||!report.westDoorClear||!report.eastDoorClear||!report.northCorridorClear)
            throw new InvalidOperationException("TimberHouse geometry validation failed; see JSON report.");
        Debug.Log("DIFF_EXEC_TIMBER_GEOMETRY_PASS");
    }

    [Serializable] class ClearanceReport
    {
        public string trajectory;
        public int samples,violations;
        public float sphereRadius=.22f;
        public string[] hitObjects;
        public bool success;
    }
    public static void AuditTrajectory(string trajectory)
    {
        if(!SceneManager.GetSceneByName("TimberHouse").isLoaded)throw new InvalidOperationException("Load TimberHouse first");
        Physics.SyncTransforms();var report=new ClearanceReport{trajectory=trajectory};
        var hits=new HashSet<string>();var buffer=new Collider[64];
        var culture=System.Globalization.CultureInfo.InvariantCulture;
        foreach(string line in File.ReadLines(trajectory).Skip(1))
        {
            string[] row=line.Split(',');if(row.Length<4)continue;
            var p=V(float.Parse(row[1],culture),float.Parse(row[3],culture),float.Parse(row[2],culture));
            int count=Physics.OverlapSphereNonAlloc(p,report.sphereRadius,buffer,~(1<<2),QueryTriggerInteraction.Ignore);
            bool collision=false;
            for(int i=0;i<count;i++)if(buffer[i].gameObject.scene.name=="TimberHouse")
            {collision=true;hits.Add(buffer[i].transform.parent.name+"/"+buffer[i].name);}
            report.samples++;if(collision)report.violations++;
        }
        report.hitObjects=hits.OrderBy(s=>s).ToArray();report.success=report.samples>0&&report.violations==0;
        File.WriteAllText(Path.ChangeExtension(trajectory,"clearance.json"),JsonUtility.ToJson(report,true));
        Debug.Log("DIFF_EXEC_CLEARANCE "+report.success+" "+trajectory+" samples="+report.samples+" violations="+report.violations);
    }
}
