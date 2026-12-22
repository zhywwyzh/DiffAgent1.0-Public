using System;
using System.IO;
using UnityEngine;
using Object = UnityEngine.Object;

// Identical, explicit camera geometry for before/after captures. Works in Play.
public static class DiffExecTimberCapture
{
    [Serializable] class View { public string name; public Vector3 position,lookAt; public float verticalFov=72; public int width=1600,height=1000; }
    [Serializable] class Views { public View[] cameras; }
    public static void Capture(string directory)
    {
        Directory.CreateDirectory(directory);
        var views=new[]{
            new View{name="living-fixed",position=new Vector3(-6.5f,1.45f,-6.7f),lookAt=new Vector3(.7f,1.15f,-.5f)},
            new View{name="reading-fixed",position=new Vector3(0,1.4f,-.9f),lookAt=new Vector3(0,1.2f,2.8f)}
        };
        foreach(var view in views)
        {
            var go=new GameObject("Temporary fixed comparison camera");var cam=go.AddComponent<Camera>();cam.enabled=false;
            cam.transform.position=view.position;cam.transform.LookAt(view.lookAt);cam.fieldOfView=view.verticalFov;
            cam.nearClipPlane=.05f;cam.farClipPlane=80;cam.cullingMask=~(1<<2);cam.allowHDR=true;
            cam.clearFlags=CameraClearFlags.SolidColor;cam.backgroundColor=new Color(.2f,.2f,.2f);
            var rt=RenderTexture.GetTemporary(view.width,view.height,24,RenderTextureFormat.ARGBHalf,RenderTextureReadWrite.Default,4);
            var previous=RenderTexture.active;var texture=new Texture2D(view.width,view.height,TextureFormat.RGB24,false);
            try
            {
                cam.targetTexture=rt;cam.Render();RenderTexture.active=rt;
                texture.ReadPixels(new Rect(0,0,view.width,view.height),0,0);texture.Apply();
                File.WriteAllBytes(Path.Combine(directory,view.name+".png"),texture.EncodeToPNG());
            }
            finally{cam.targetTexture=null;RenderTexture.active=previous;RenderTexture.ReleaseTemporary(rt);Object.DestroyImmediate(texture);Object.DestroyImmediate(go);}
        }
        File.WriteAllText(Path.Combine(directory,"cameras.json"),JsonUtility.ToJson(new Views{cameras=views},true));
        Debug.Log("DIFF_EXEC_FIXED_VIEWS "+directory);
    }
}
