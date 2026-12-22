using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;
using Object=UnityEngine.Object;

public static partial class DiffExecTimberHouse
{
    static void RefineInterior()
    {
        RefineMaterials();
        ReplaceSofa();
        ReplaceCoffeeTable();
        RefineReadingCorner();
        AddLivingDetails();
        MergeFloorForLighting();
        ConfigureInteriorLights();
        lighting.gameObject.AddComponent<DiffExecTimberLighting>();
        RenderSettings.ambientMode=AmbientMode.Flat;
        RenderSettings.ambientLight=new Color(.16f,.15f,.135f);
        RenderSettings.ambientIntensity=1;
        RenderSettings.reflectionIntensity=.35f;
    }

    static void RefineMaterials()
    {
        var wood=Texture("oak_grain_detailed",1024,(x,y)=>{
            float warp=.65f*Mathf.PerlinNoise(x*3,y*6);
            float v=.87f+.085f*Mathf.PerlinNoise(x*2,y*48)+.025f*Mathf.Sin(y*260+warp*8);
            return new Color(v,v,v,1);
        });
        var fabric=Texture("linen_weave_detailed",1024,(x,y)=>{
            float w=Mathf.Sin(x*1450)*Mathf.Sin(y*1450);
            float v=.90f+.045f*w+.045f*Mathf.PerlinNoise(x*55,y*55);
            return new Color(v,v,v,1);
        });
        var plaster=Texture("limewash_detailed",1024,(x,y)=>{
            float v=.92f+.05f*Mathf.PerlinNoise(x*13,y*13)+.018f*Mathf.PerlinNoise(x*150,y*150);
            return new Color(v,v,v,1);
        });
        var rug=Texture("rug_loop_pile",1024,(x,y)=>{
            float v=.83f+.07f*Mathf.Sin(x*760)*Mathf.Sin(y*760)+.045f*Mathf.PerlinNoise(x*90,y*90);
            return new Color(v,v,v,1);
        });
        Texture2D wn=NormalFromHeight("oak_normal",wood,.0015f),fn=NormalFromHeight("linen_normal",fabric,.0010f);
        Texture2D pn=NormalFromHeight("limewash_normal",plaster,.0012f),rn=NormalFromHeight("rug_normal",rug,.0020f);
        foreach(string key in new[]{"oak","oakLight","walnut"}.Concat(Enumerable.Range(0,7).Select(i=>"plank"+i)))
            Surface(key,wood,wn,.26f,.32f);
        foreach(string key in Enumerable.Range(0,7).Select(i=>"plank"+i))M(key).SetFloat("_BumpScale",.075f);
        foreach(string key in new[]{"navy","linen","cream"})Surface(key,fabric,fn,.12f,.32f);
        Surface("rug",rug,rn,.055f,.55f);Surface("plaster",plaster,pn,.06f,.28f);
        M("navy").color=new Color(.19f,.27f,.39f);
        M("linen").color=new Color(.72f,.66f,.55f);M("cream").color=new Color(.91f,.84f,.71f);
        M("oak").color=new Color(.75f,.56f,.36f);M("oakLight").color=new Color(.83f,.65f,.43f);
        M("walnut").color=new Color(.38f,.23f,.12f);M("rug").color=new Color(.76f,.68f,.54f);
        M("plaster").color=new Color(.90f,.86f,.78f);
        M("ceramic").color=new Color(.80f,.74f,.62f);M("ceramic").SetFloat("_Glossiness",.31f);
        M("lamp").globalIlluminationFlags=MaterialGlobalIlluminationFlags.EmissiveIsBlack;
        foreach(var m in mats.Values)EditorUtility.SetDirty(m);
    }
    static Texture2D NormalFromHeight(string name,Texture2D source,float strength)
    {
        string sourcePath=AssetDatabase.GetAssetPath(source);
        var importer=(TextureImporter)AssetImporter.GetAtPath(sourcePath);importer.isReadable=true;importer.SaveAndReimport();
        source=AssetDatabase.LoadAssetAtPath<Texture2D>(sourcePath);
        int w=source.width,h=source.height;Color[] heights=source.GetPixels(),pixels=new Color[w*h];
        for(int y=0;y<h;y++)for(int x=0;x<w;x++)
        {
            float dx=(heights[y*w+(x+1)%w].r-heights[y*w+(x+w-1)%w].r)*w*strength;
            float dy=(heights[((y+1)%h)*w+x].r-heights[((y+h-1)%h)*w+x].r)*h*strength;
            Vector3 n=new Vector3(-dx,-dy,1).normalized;pixels[y*w+x]=new Color(n.x*.5f+.5f,n.y*.5f+.5f,n.z*.5f+.5f,1);
        }
        var texture=new Texture2D(w,h,TextureFormat.RGB24,true);texture.SetPixels(pixels);texture.Apply();
        string path=AssetsRoot+"/Textures/"+name+".png";File.WriteAllBytes(path,texture.EncodeToPNG());Object.DestroyImmediate(texture);
        AssetDatabase.ImportAsset(path);
        var ni=(TextureImporter)AssetImporter.GetAtPath(path);ni.textureType=TextureImporterType.NormalMap;
        ni.convertToNormalmap=false;ni.sRGBTexture=false;ni.wrapMode=TextureWrapMode.Repeat;ni.anisoLevel=8;
        ni.textureCompression=TextureImporterCompression.Uncompressed;ni.SaveAndReimport();
        return AssetDatabase.LoadAssetAtPath<Texture2D>(path);
    }
    static void Surface(string key,Texture2D color,Texture2D normal,float smoothness,float bump)
    {
        var m=M(key);m.mainTexture=color;m.SetTexture("_BumpMap",normal);m.EnableKeyword("_NORMALMAP");m.SetFloat("_BumpScale",bump);
        // Standard uses the metallic map's alpha channel as smoothness.
        var rgba=new Texture2D(128,128,TextureFormat.RGBA32,true);
        var pixels=new Color[128*128];for(int y=0;y<128;y++)for(int x=0;x<128;x++)pixels[y*128+x]=new Color(0,0,0,Mathf.Clamp01(smoothness+.06f*(Mathf.PerlinNoise(x/16f,y/16f)-.5f)));
        rgba.SetPixels(pixels);rgba.Apply();string path=AssetsRoot+"/Textures/smooth_"+key+".png";File.WriteAllBytes(path,rgba.EncodeToPNG());Object.DestroyImmediate(rgba);AssetDatabase.ImportAsset(path);
        var importer=(TextureImporter)AssetImporter.GetAtPath(path);importer.sRGBTexture=false;importer.SaveAndReimport();
        m.SetTexture("_MetallicGlossMap",AssetDatabase.LoadAssetAtPath<Texture2D>(path));m.EnableKeyword("_METALLICGLOSSMAP");
        m.SetFloat("_GlossMapScale",1);m.SetFloat("_Glossiness",smoothness);EditorUtility.SetDirty(m);
    }

    static GameObject SoftBox(string name,Vector3 p,Vector3 size,string material,Transform parent,float radius=.09f)
    {
        string key="tailored_"+size.ToString("F3").Replace(" ","").Replace(",","_").Replace("(","").Replace(")","");
        if(!meshes.TryGetValue(key,out Mesh mesh))
        {
            var vertices=new List<Vector3>();var normals=new List<Vector3>();var uv=new List<Vector2>();var lightUV=new List<Vector2>();var tris=new List<int>();
            Vector3 half=size*.5f;radius=Mathf.Min(radius,Mathf.Min(half.x,Mathf.Min(half.y,half.z))*.85f);Vector3 core=half-Vector3.one*radius;
            Vector3[] ns={Vector3.right,Vector3.left,Vector3.up,Vector3.down,Vector3.forward,Vector3.back};
            Vector3[] us={Vector3.back,Vector3.forward,Vector3.right,Vector3.right,Vector3.right,Vector3.left};
            Vector3[] vs={Vector3.up,Vector3.up,Vector3.back,Vector3.forward,Vector3.up,Vector3.up};
            const int divisions=18;
            for(int f=0;f<6;f++)
            {
                int offset=vertices.Count;float hu=Vector3.Dot(half,Abs(us[f])),hv=Vector3.Dot(half,Abs(vs[f])),hn=Vector3.Dot(half,Abs(ns[f]));
                Func<int,float,float> coord=(i,h)=>{
                    if(i<3)return -h+radius*(i==0?0:(i==1?.25f:.65f));
                    if(i>divisions-3)return h-radius*(i==divisions?0:(i==divisions-1?.25f:.65f));
                    return Mathf.Lerp(-h+radius,h-radius,(i-3f)/(divisions-6));
                };
                for(int j=0;j<=divisions;j++)for(int i=0;i<=divisions;i++)
                {
                    float a=coord(i,hu),b=coord(j,hv);Vector3 q=ns[f]*hn+us[f]*a+vs[f]*b;
                    Vector3 c=V(Mathf.Clamp(q.x,-core.x,core.x),Mathf.Clamp(q.y,-core.y,core.y),Mathf.Clamp(q.z,-core.z,core.z));Vector3 n=(q-c).normalized;
                    float edge=Mathf.Max(0,1-Mathf.Pow(a/hu,2))*Mathf.Max(0,1-Mathf.Pow(b/hv,2));
                    float puff=.019f*edge;
                    float fold=.0035f*Mathf.Sin(a*48+b*11)*Mathf.Sin(b*35)*edge*Mathf.Pow(1-edge,2);
                    vertices.Add(c+n*(radius+puff+fold));uv.Add(new Vector2(a,b));normals.Add(n);
                    lightUV.Add(new Vector2((f%3+.04f+.92f*(a/hu*.5f+.5f))/3,(f/3+.04f+.92f*(b/hv*.5f+.5f))/2));
                }
                for(int j=0;j<divisions;j++)for(int i=0;i<divisions;i++)
                {int a=offset+j*(divisions+1)+i,b=a+1,c=a+divisions+1;tris.AddRange(new[]{a,b,c,b,c+1,c});}
            }
            mesh=new Mesh{name=key};mesh.SetVertices(vertices);mesh.SetUVs(0,uv);mesh.SetUVs(1,lightUV);mesh.SetNormals(normals);mesh.SetTriangles(tris,0);mesh.RecalculateTangents();mesh.RecalculateBounds();mesh=SaveMesh(key,mesh);
        }
        return MeshObject(name,mesh,p,M(material),parent);
    }
    static void Tube(string name,List<Vector3> path,float radius,string material,Transform parent,bool closed=false)
    {
        const int sides=8;var vertices=new List<Vector3>();var normals=new List<Vector3>();var uv=new List<Vector2>();var tris=new List<int>();
        for(int i=0;i<path.Count;i++)
        {
            Vector3 tangent=(path[Mathf.Min(path.Count-1,i+1)]-path[Mathf.Max(0,i-1)]).normalized;
            Vector3 side=Vector3.Cross(tangent,Vector3.up).normalized;if(side.sqrMagnitude<.1f)side=Vector3.right;
            Vector3 up=Vector3.Cross(side,tangent).normalized;
            for(int j=0;j<sides;j++)
            {float a=2*Mathf.PI*j/sides;Vector3 n=side*Mathf.Cos(a)+up*Mathf.Sin(a);vertices.Add(path[i]+n*radius);normals.Add(n);uv.Add(new Vector2(i*.03f,j/(float)sides));}
        }
        for(int i=0;i<path.Count-1;i++)for(int j=0;j<sides;j++)
        {int a=i*sides+j,b=i*sides+(j+1)%sides,c=a+sides,d=b+sides;tris.AddRange(new[]{a,c,b,b,c,d});}
        string key="detail_"+name.Replace(" ","_")+"_"+meshes.Count;
        var mesh=new Mesh{name=key};mesh.SetVertices(vertices);mesh.SetNormals(normals);mesh.SetUVs(0,uv);mesh.SetTriangles(tris,0);mesh.RecalculateBounds();mesh=SaveMesh(key,mesh);
        MeshObject(name,mesh,Vector3.zero,M(material),parent,false);
    }
    static void Seam(Transform parent,Vector3 center,float width,float depth,float y,string material="navy")
    {
        float radius=Mathf.Min(.09f,Mathf.Min(width,depth)*.2f);var points=new List<Vector3>();
        for(int corner=0;corner<4;corner++)for(int i=0;i<=8;i++)
        {
            float a=(corner*90+i*90f/8)*Mathf.Deg2Rad;
            float cx=(corner==0||corner==3?1:-1)*(width/2-radius),cz=(corner<2?1:-1)*(depth/2-radius);
            points.Add(center+V(cx+radius*Mathf.Cos(a),y,cz+radius*Mathf.Sin(a)));
        }
        points.Add(points[0]);Tube("Upholstery welt seam",points,.003f,material,parent,true);
    }
    static void ReplaceSofa()
    {
        var old=furniture.Find("Navy blue sectional sofa");if(old!=null)Object.DestroyImmediate(old.gameObject);
        var g=At("Navy blue tailored sectional sofa",-2.3f,-6.45f);
        Box("Walnut recessed plinth",V(0,.17f,0),V(3.12f,.13f,1.0f),"walnut",g,.035f);
        SoftBox("Upholstered lower frame",V(0,.30f,.015f),V(3.20f,.25f,1.02f),"navy",g,.07f);
        for(int i=0;i<3;i++)
        {
            float x=(i-1)*.94f;SoftBox("Tailored seat cushion",V(x,.49f,.05f),V(.91f,.25f,.94f),"navy",g,.09f);
            Seam(g,V(x,0,.05f),.82f,.85f,.55f);
            var b=SoftBox("Padded segmented back",V(x,.88f,-.40f),V(.94f,.66f,.28f),"navy",g,.10f);b.transform.localRotation=Quaternion.Euler(-8,0,0);
        }
        foreach(float x in new[]{-1.54f,1.54f})SoftBox("Upholstered curved arm",V(x,.64f,.015f),V(.27f,.66f,1.13f),"navy",g,.10f);
        SoftBox("Chaise extension base",V(-.98f,.30f,.72f),V(1.02f,.24f,1.13f),"navy",g,.09f);
        SoftBox("Tailored chaise cushion",V(-.98f,.49f,.76f),V(.97f,.25f,1.16f),"navy",g,.09f);Seam(g,V(-.98f,0,.76f),.88f,1.05f,.55f);
        for(int i=0;i<3;i++)
        {
            var pillow=SoftBox("Loose linen pillow with folds",V(-.94f+i*.85f,.84f,-.16f),V(.49f,.47f,.18f),i==1?"linen":"cream",g,.075f);
            pillow.transform.localRotation=Quaternion.Euler(-14,(i-1)*5,(i-1)*9);
        }
        // A folded linen throw stays within the existing chaise footprint.
        var textile=SoftBox("Folded linen throw on chaise",V(-.98f,.637f,1.02f),V(.82f,.035f,.45f),"linen",g,.012f);
        for(int i=0;i<20;i++)Rod("Throw fringe",V(-1.35f+i*.039f,.642f,1.22f),V(-1.35f+i*.039f,.63f,1.29f),.002f,"linen",g);
    }

    static GameObject RoundedTop(string name,Vector3 p,float width,float depth,float thickness,float radius,string material,Transform parent)
    {
        string key="rounded_top_"+width+"_"+depth+"_"+thickness+"_"+radius;
        if(!meshes.TryGetValue(key,out Mesh mesh))
        {
            var v=new List<Vector3>();var uv=new List<Vector2>();var tris=new List<int>();const int steps=12;int count=4*(steps+1);
            for(int layer=0;layer<4;layer++)for(int corner=0;corner<4;corner++)for(int i=0;i<=steps;i++)
            {
                float a=(corner*90+i*90f/steps)*Mathf.Deg2Rad;
                float bevel=(layer==0||layer==3)?.012f:0;
                float cx=(corner==0||corner==3?1:-1)*(width/2-radius),cz=(corner<2?1:-1)*(depth/2-radius);
                float y=layer==0?-thickness/2:layer==1?-thickness/2+.012f:layer==2?thickness/2-.012f:thickness/2;
                Vector3 q=V(cx+(radius-bevel)*Mathf.Cos(a),y,cz+(radius-bevel)*Mathf.Sin(a));v.Add(q);uv.Add(new Vector2(q.x,q.z));
            }
            for(int layer=0;layer<3;layer++)for(int i=0;i<count;i++)
            {int a=layer*count+i,b=layer*count+(i+1)%count,c=a+count,d=b+count;tris.AddRange(new[]{a,c,b,b,c,d});}
            int bottom=v.Count;v.Add(V(0,-thickness/2,0));uv.Add(Vector2.zero);int top=v.Count;v.Add(V(0,thickness/2,0));uv.Add(Vector2.zero);
            for(int i=0;i<count;i++){int next=(i+1)%count;tris.AddRange(new[]{bottom,i,next,top,3*count+next,3*count+i});}
            mesh=new Mesh{name=key};mesh.SetVertices(v);mesh.SetUVs(0,uv);mesh.SetTriangles(tris,0);mesh.RecalculateNormals();mesh.RecalculateBounds();mesh=SaveMesh(key,mesh);
        }
        return MeshObject(name,mesh,p,M(material),parent);
    }
    static void ReplaceCoffeeTable()
    {
        var old=furniture.Find("Walnut living room coffee table");if(old!=null)Object.DestroyImmediate(old.gameObject);
        var g=At("Sculpted walnut coffee table",-1.85f,-4.6f);
        RoundedTop("Beveled pill-shaped walnut top",V(0,.385f,0),1.50f,.72f,.09f,.24f,"walnut",g);
        foreach(float x in new[]{-.43f,.43f})Lathe("Turned oval pedestal",V(x,0,0),new[]{new Vector2(.15f,0),new Vector2(.16f,.04f),new Vector2(.12f,.34f)},"walnut",g,48).transform.localScale=V(1,1,1.35f);
        var tray=Group("Ceramic tea setting",g);tray.localPosition=V(0,.435f,.12f);
        Lathe("Opaque stoneware tray",Vector3.zero,new[]{new Vector2(.14f,0),new Vector2(.14f,.014f),new Vector2(.13f,.021f)},"ceramic",tray,48);
        foreach(float x in new[]{-.065f,.065f})Lathe("Opaque ceramic tea cup",V(x,.021f,0),new[]{new Vector2(.029f,0),new Vector2(.037f,.054f),new Vector2(.032f,.06f)},"ceramic",tray,32);
    }
    static void RefineReadingCorner()
    {
        foreach(var t in furniture.GetComponentsInChildren<Transform>().Where(t=>t.name=="Linen reading armchair").ToArray())
        {
            var seat=t.Find("Upholstered seat");if(seat!=null){Object.DestroyImmediate(seat.gameObject);SoftBox("Tailored linen seat",V(0,.51f,0),V(.71f,.14f,.73f),"cream",t,.055f);Seam(t,Vector3.zero,.65f,.67f,.54f,"cream");}
            var back=t.Find("Upholstered backrest");if(back!=null){Object.DestroyImmediate(back.gameObject);var b=SoftBox("Tailored linen back",V(0,.84f,-.334f),V(.75f,.40f,.14f),"cream",t,.055f);b.transform.localRotation=Quaternion.Euler(-8,0,0);}
        }
        var ottoman=At("Reading room linen ottoman",1.23f,2.0f,-28);
        Box("Ottoman oak frame",V(0,.23f,0),V(.65f,.09f,.46f),"oak",ottoman,.025f);
        SoftBox("Ottoman linen cushion",V(0,.34f,0),V(.70f,.15f,.50f),"cream",ottoman,.06f);Seam(ottoman,Vector3.zero,.64f,.44f,.37f,"cream");
        foreach(float x in new[]{-.26f,.26f})foreach(float z in new[]{-.16f,.16f})Rod("Ottoman leg",V(x,0,z),V(x,.23f,z),.023f,"oak",ottoman);
        var shelf=furniture.GetComponentsInChildren<Transform>().First(t=>t.name=="Oak bookcase"&&Mathf.Abs(t.position.x)<.1f);
        foreach(var t in shelf.Cast<Transform>().Where(t=>(t.name=="Book cover"||t.name=="Book spine band")&&t.localPosition.y<.55f).ToArray())Object.DestroyImmediate(t.gameObject);
        for(int i=0;i<3;i++)
        {
            float x=(i-1)*1.08f;Box("Reading cabinet panel",V(x,.34f,.205f),V(1.04f,.46f,.045f),"oak",shelf,.012f);
            Rod("Reading cabinet brass pull",V(x-.08f,.47f,.24f),V(x+.08f,.47f,.24f),.007f,"metal",shelf);
        }
        var small=Group("Reading side table objects",furniture);small.localPosition=V(.15f,.52f,1.3f);
        Box("Reading notebook",V(0,.015f,0),V(.20f,.03f,.15f),"sage",small,.004f);
        Lathe("Reading mug in opaque stoneware",V(.12f,.03f,.06f),new[]{new Vector2(.033f,0),new Vector2(.042f,.085f),new Vector2(.037f,.092f)},"ceramic",small,32);
        AddRelief(-1.55f,-1.51f,.62f,.83f);
        AddRelief(1.55f,-1.51f,.62f,.83f);
        // Shallow opaque wall reliefs are outside the doorway and circulation envelope.
        var lamp=At("Reading floor lamp",1.72f,2.48f);
        Lathe("Reading lamp weighted foot",Vector3.zero,new[]{new Vector2(.15f,0),new Vector2(.15f,.035f)},"metal",lamp,32);
        Rod("Reading lamp brass stem",V(0,.03f,0),V(0,1.55f,0),.012f,"metal",lamp);
        Lathe("Reading lamp opaque linen shade",V(0,1.3f,0),new[]{new Vector2(.21f,0),new Vector2(.16f,.34f)},"lamp",lamp,48);
    }
    static void AddRelief(float x,float z,float width,float height)
    {
        var g=At("Framed opaque sculptural wall art",x,z,180);g.localPosition+=V(0,1.70f,0);
        Box("Walnut picture frame",Vector3.zero,V(width,height,.045f),"walnut",g,.012f);
        Box("Linen art backing",V(0,0,.026f),V(width-.055f,height-.055f,.012f),"linen",g,.004f);
        var disc=Lathe("Matte ceramic relief disc",V(-.08f,.04f,.04f),new[]{new Vector2(width*.22f,0),new Vector2(width*.22f,.012f)},"ceramic",g,48);disc.transform.localRotation=Quaternion.Euler(90,0,0);
        Box("Oak sculptural vertical",V(.11f,-.10f,.045f),V(.055f,height*.48f,.022f),"oak",g,.016f);
    }
    static void AddLivingDetails()
    {
        var console=At("Living room oak sideboard",-2.65f,-7.64f);
        Box("Sideboard body",V(0,.49f,0),V(3.0f,.76f,.36f),"oakLight",console,.025f);
        Box("Sideboard walnut top",V(0,.90f,0),V(3.10f,.07f,.40f),"walnut",console,.02f);
        for(int i=0;i<4;i++)
        {
            float x=-1.12f+i*.746f;Box("Sideboard solid oak door",V(x,.50f,.192f),V(.72f,.65f,.035f),"oak",console,.012f);
            for(int j=0;j<8;j++)Box("Fine oak door flute",V(x-.30f+j*.086f,.50f,.216f),V(.012f,.59f,.012f),"oakLight",console,.003f);
        }
        Vase(console,V(-1.0f,.94f,0),.75f);
        for(int i=0;i<3;i++)Box("Sideboard stacked art book",V(.75f,.96f+i*.04f,0),V(.40f,.035f,.25f),i==0?"sage":"page",console,.003f);
        var art=At("Large living wall art",-2.65f,-7.89f);art.localPosition+=V(0,2.05f,0);
        Box("Oak artwork frame",Vector3.zero,V(1.55f,.85f,.04f),"oak",art,.015f);
        Box("Opaque woven art canvas",V(0,0,.025f),V(1.48f,.78f,.015f),"linen",art,.004f);
        for(int i=0;i<3;i++){var disc=Lathe("Abstract ceramic relief",V(-.4f+i*.4f,(i-1)*.09f,.042f),new[]{new Vector2(.18f,0),new Vector2(.18f,.015f)},i==1?"rust":"ceramic",art,48);disc.transform.localRotation=Quaternion.Euler(90,0,0);}
        foreach(var g in furniture.Cast<Transform>().Where(t=>t.name=="Woven wool rug").ToArray())
        {
            var floor=g.Find("Rug");if(floor==null)continue;var bounds=floor.GetComponent<Renderer>().bounds;
            float width=bounds.size.x,depth=bounds.size.z;
            for(int i=0;i<44;i++)
            {
                float x=-width/2+.05f+i*(width-.1f)/43;
                foreach(float side in new[]{-1f,1f})Rod("Handwoven rug fringe",V(x,.017f,side*depth/2),V(x+.007f,.009f,side*(depth/2+.045f)),.0018f,"linen",g);
            }
        }
    }

    static void MergeFloorForLighting()
    {
        var floor=architecture.Find("Oak plank floor");
        var parts=floor.GetComponentsInChildren<MeshRenderer>().Where(r=>r.name=="Individual oak plank").ToArray();
        // A continuous receiving surface prevents lightmap filtering across hundreds
        // of disconnected plank charts. Physical floor/collision remains exactly y=0.
        var atlas=Texture("continuous_oak_planks",2048,(u,v)=>
        {
            float x=u*18,z=v*16,row=Mathf.Floor(z/(16f/72));float a=(x+(row%3)*.8f)/2.4f,b=z/(16f/72);
            float fx=a-Mathf.Floor(a),fz=b-Mathf.Floor(b);
            float edge=Mathf.Min(Mathf.Min(fx,1-fx)*2.4f,Mathf.Min(fz,1-fz)*(16f/72));
            float variation=Mathf.PerlinNoise(row*3.17f+2,Mathf.Floor(a)*5.73f+1);
            float grain=Mathf.PerlinNoise(x*.9f,z*38)+.25f*Mathf.Sin(z*220+x*.8f);
            float value=(.86f+.075f*variation+.027f*grain)*Mathf.Lerp(.78f,1,Mathf.SmoothStep(0,1,edge/.007f));
            return new Color(value,value,value,1);
        });
        Mat("continuousFloor",new Color(.74f,.60f,.43f),atlas,.20f);
        var normal=NormalFromHeight("continuous_floor_normal",atlas,.00004f);Surface("continuousFloor",atlas,normal,.20f,.10f);
        var mesh=new Mesh{name="continuous_floor_receiver"};
        mesh.vertices=new[]{V(-9,0,-8),V(-9,0,8),V(9,0,8),V(9,0,-8)};
        mesh.normals=new[]{Vector3.up,Vector3.up,Vector3.up,Vector3.up};
        mesh.uv=new[]{Vector2.zero,Vector2.up,Vector2.one,Vector2.right};mesh.uv2=mesh.uv;
        mesh.triangles=new[]{0,1,2,0,2,3};mesh.RecalculateTangents();mesh.RecalculateBounds();mesh=SaveMesh(mesh.name,mesh);
        MeshObject("Continuous oak floor receiver",mesh,Vector3.zero,M("continuousFloor"),floor,false);
        foreach(var r in parts)Object.DestroyImmediate(r.gameObject);
        var substrate=floor.Find("Continuous structural floor");if(substrate!=null)Object.DestroyImmediate(substrate.gameObject);
    }
    static void ConfigureInteriorLights()
    {
        foreach(var old in lighting.GetComponentsInChildren<Light>())
        {
            var light=new GameObject("Baked ceiling emitter").AddComponent<Light>();light.transform.SetParent(old.transform,false);
            light.type=LightType.Area;light.areaSize=new Vector2(1.55f,1.55f);light.transform.localRotation=Quaternion.LookRotation(Vector3.down,Vector3.forward);
            light.color=new Color(1,.94f,.85f);light.intensity=5.6f;light.lightmapBakeType=LightmapBakeType.Baked;light.shadows=LightShadows.Soft;Object.DestroyImmediate(old);
        }
        AddBakedArea("Living room indirect fill",V(-1.4f,2.8f,-4.9f),new Vector2(2.0f,1.8f),3.4f);
        AddBakedArea("Reading soft ceiling light",V(0,2.85f,1.1f),new Vector2(1.6f,1.6f),3.6f);
        AddSconce(-2.0f,-1.55f);AddSconce(2.0f,-1.55f);
        foreach(var g in furniture.GetComponentsInChildren<Transform>().Where(t=>t.name=="Oak bookcase").ToArray())
        {
            // Each shelf gets a physical, warm luminous strip and a small baked emitter.
            for(int row=1;row<=5;row++)
            {
                float y=.08f+row*.425f;
                Box("Recessed shelf light strip",V(0,y,.13f),V(3.1f,.012f,.018f),"lamp",g,.003f,false);
                var light=new GameObject("Baked bookshelf accent").AddComponent<Light>();light.transform.SetParent(g,false);light.transform.localPosition=V(0,y-.025f,.11f);
                light.transform.localRotation=Quaternion.LookRotation(Vector3.down,Vector3.forward);light.type=LightType.Area;light.areaSize=new Vector2(2.9f,.08f);
                light.color=new Color(1,.85f,.64f);light.intensity=1.2f;light.lightmapBakeType=LightmapBakeType.Baked;
            }
        }
        var probes=new GameObject("Interior light probes").AddComponent<LightProbeGroup>();probes.transform.SetParent(lighting,false);
        var points=new List<Vector3>();for(float x=-8;x<=8;x+=2)for(float z=-7;z<=7;z+=2)foreach(float y in new[]{.35f,1.2f,2.4f})points.Add(V(x,y,z));probes.probePositions=points.ToArray();
        foreach(var p in new[]{V(-2,1.5f,-5),V(0,1.5f,1)})
        {
            var probe=new GameObject(p.z<0?"Living reflection":"Reading reflection").AddComponent<ReflectionProbe>();probe.transform.SetParent(lighting,false);probe.transform.position=p;
            probe.mode=ReflectionProbeMode.Baked;probe.resolution=128;probe.size=p.z<0?V(10,3.1f,6):V(4.2f,3.1f,4.4f);
            probe.boxProjection=true;probe.hdr=true;probe.clearFlags=ReflectionProbeClearFlags.SolidColor;probe.backgroundColor=new Color(.18f,.16f,.13f);
        }
    }
    static void AddBakedArea(string name,Vector3 p,Vector2 size,float intensity)
    {
        var go=new GameObject(name);go.transform.SetParent(lighting,false);go.transform.position=p;go.transform.rotation=Quaternion.LookRotation(Vector3.down,Vector3.forward);
        var light=go.AddComponent<Light>();light.type=LightType.Area;light.areaSize=size;light.color=new Color(1,.94f,.85f);light.intensity=intensity;light.lightmapBakeType=LightmapBakeType.Baked;
    }
    static void AddSconce(float x,float z)
    {
        var g=Group("Opaque warm wall sconce",lighting);g.localPosition=V(x,1.9f,z);g.localRotation=Quaternion.Euler(0,180,0);
        Box("Sconce oak mount",Vector3.zero,V(.14f,.30f,.06f),"oak",g,.012f);
        Box("Opaque linen diffuser",V(0,0,.07f),V(.105f,.25f,.08f),"lamp",g,.025f);
        var light=g.gameObject.AddComponent<Light>();light.type=LightType.Point;light.intensity=1.0f;light.range=3;light.color=new Color(1,.79f,.52f);light.lightmapBakeType=LightmapBakeType.Baked;
    }
    static void BakePolishedLighting()
    {
        foreach(var r in Object.FindObjectsOfType<MeshRenderer>())
        {
            bool detail=r.name.Contains("seam")||r.name.Contains("fringe")||r.name.Contains("leaf")||r.name.Contains("flute")||r.name.Contains("spine band");
            bool contribute=!detail&&r.bounds.size.magnitude>.65f&&r.GetComponent<MeshFilter>().sharedMesh.vertexCount>0;
            var flags=StaticEditorFlags.BatchingStatic|StaticEditorFlags.OccludeeStatic|StaticEditorFlags.OccluderStatic;
            if(contribute)flags|=StaticEditorFlags.ContributeGI;
            GameObjectUtility.SetStaticEditorFlags(r.gameObject,flags);
            r.receiveGI=contribute?ReceiveGI.Lightmaps:ReceiveGI.LightProbes;
            var serialized=new SerializedObject(r);serialized.FindProperty("m_ScaleInLightmap").floatValue=contribute?(r.name=="Continuous oak floor receiver"?1.4f:1f):0f;serialized.ApplyModifiedPropertiesWithoutUndo();
            if(contribute)
            {
                var mesh=r.GetComponent<MeshFilter>().sharedMesh;
                if(mesh.uv2.Length!=mesh.vertexCount){Unwrapping.GenerateSecondaryUVSet(mesh);EditorUtility.SetDirty(mesh);}
            }
            var geometry=r.GetComponent<MeshFilter>().sharedMesh;
            if(geometry.tangents.Length!=geometry.vertexCount&&geometry.uv.Length==geometry.vertexCount){geometry.RecalculateTangents();EditorUtility.SetDirty(geometry);}
        }
        string path=AssetsRoot+"/TimberHouseLighting.lighting";var settings=AssetDatabase.LoadAssetAtPath<LightingSettings>(path);
        if(settings==null){settings=new LightingSettings{name="Timber House interior baked lighting"};AssetDatabase.CreateAsset(settings,path);}
        settings.bakedGI=true;settings.realtimeGI=false;settings.lightmapper=LightingSettings.Lightmapper.ProgressiveCPU;
        settings.lightmapResolution=16;settings.lightmapMaxSize=1024;settings.lightmapPadding=4;
        settings.directSampleCount=32;settings.indirectSampleCount=64;settings.environmentSampleCount=32;
        settings.maxBounces=3;settings.ao=true;settings.aoMaxDistance=.65f;settings.aoExponentDirect=.6f;settings.aoExponentIndirect=1;
        settings.prioritizeView=false;Lightmapping.lightingSettings=settings;EditorUtility.SetDirty(settings);
        AssetDatabase.SaveAssets();EditorSceneManager.SaveScene(SceneManager.GetActiveScene(),ScenePath);
        Debug.Log("DIFF_EXEC_BAKE_BEGIN renderers="+Object.FindObjectsOfType<MeshRenderer>().Length);
        if(!Lightmapping.Bake())throw new InvalidOperationException("Interior light bake did not complete");
        CaptureReflections();
        AssetDatabase.SaveAssets();
        Debug.Log("DIFF_EXEC_BAKE_DONE lightmaps="+LightmapSettings.lightmaps.Length);
    }

    public static void CaptureReflections() => CaptureSceneReflections("TimberHouse",AssetsRoot);

    internal static void CaptureSceneReflections(string sceneName,string destination)
    {
        if(EditorApplication.isPlaying)throw new InvalidOperationException("Capture reflection assets outside Play");
        var probes=Object.FindObjectsOfType<ReflectionProbe>().Where(p=>p.gameObject.scene.name==sceneName).ToArray();
        var directions=new[]{Vector3.right,Vector3.left,Vector3.up,Vector3.down,Vector3.forward,Vector3.back};
        var ups=new[]{Vector3.up,Vector3.up,Vector3.back,Vector3.forward,Vector3.up,Vector3.up};
        foreach(var probe in probes)
        {
            int size=128;var cube=new Cubemap(size,TextureFormat.RGBAHalf,true);cube.name=probe.name+" actual interior";
            var go=new GameObject("Temporary reflection capture");var cam=go.AddComponent<Camera>();cam.enabled=false;cam.transform.position=probe.transform.position;
            cam.fieldOfView=90;cam.aspect=1;cam.nearClipPlane=.05f;cam.farClipPlane=60;cam.cullingMask=~(1<<2);cam.allowHDR=true;
            cam.clearFlags=CameraClearFlags.SolidColor;cam.backgroundColor=Color.black;
            var previous=RenderTexture.active;var rt=RenderTexture.GetTemporary(size,size,24,RenderTextureFormat.ARGBHalf);
            var image=new Texture2D(size,size,TextureFormat.RGBAHalf,false);float energy=0;
            try
            {
                for(int face=0;face<6;face++)
                {
                    cam.transform.rotation=Quaternion.LookRotation(directions[face],ups[face]);cam.targetTexture=rt;cam.Render();RenderTexture.active=rt;
                    image.ReadPixels(new Rect(0,0,size,size),0,0);image.Apply();Color[] pixels=image.GetPixels();cube.SetPixels(pixels,(CubemapFace)face);
                    energy+=pixels.Average(c=>c.grayscale);
                }
                cube.Apply(true,false);
                if(energy/6<.005f)throw new InvalidOperationException("Reflection capture is empty: "+probe.name);
                string path=destination+"/"+probe.name.Replace(" ","_")+"_actual.cubemap";
                var old=AssetDatabase.LoadAssetAtPath<Cubemap>(path);
                if(old==null)AssetDatabase.CreateAsset(cube,path);
                else{EditorUtility.CopySerialized(cube,old);Object.DestroyImmediate(cube);cube=old;EditorUtility.SetDirty(old);}
                if(sceneName=="TimberHouse")probe.bakedTexture=cube;
                else {probe.mode=ReflectionProbeMode.Custom;probe.customBakedTexture=cube;}
                EditorUtility.SetDirty(probe);
                Debug.Log("DIFF_EXEC_REFLECTION_CAPTURE "+probe.name+" mean="+energy/6);
            }
            finally{cam.targetTexture=null;RenderTexture.active=previous;RenderTexture.ReleaseTemporary(rt);Object.DestroyImmediate(image);Object.DestroyImmediate(go);}
        }
        AssetDatabase.SaveAssets();
    }
}
