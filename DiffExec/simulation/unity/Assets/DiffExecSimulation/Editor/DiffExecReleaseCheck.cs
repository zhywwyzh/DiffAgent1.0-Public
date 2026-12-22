using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

// Explicit validation entry for a release COPY. Never saves source scenes.
public static class DiffExecReleaseCheck
{
    [Serializable] class Result { public string editorVersion; public bool success; public Row[] scenes; }
    [Serializable] class Row { public string scene,assetDependencyHash; public int renderers,colliders; }
    public static void Validate()
    {
        string output="Library/DiffExecReleaseCheck";var args=Environment.GetCommandLineArgs();
        for(int i=0;i+1<args.Length;i++)if(args[i]=="-diffVlnReport")output=args[i+1];
        Directory.CreateDirectory(output);var rows=new System.Collections.Generic.List<Row>();
        foreach(var id in DiffExecSceneCatalog.Ids){
            var scene=EditorSceneManager.OpenScene("Assets/Scenes/"+DiffExecSceneCatalog.Name(id)+".unity",OpenSceneMode.Single);
            Physics.SyncTransforms();
            var roots=scene.GetRootGameObjects();
            var row=new Row{scene=id,assetDependencyHash=AssetDatabase.GetAssetDependencyHash(scene.path).ToString(),
                renderers=roots.Sum(g=>g.GetComponentsInChildren<Renderer>(false).Length),colliders=roots.Sum(g=>g.GetComponentsInChildren<Collider>(false).Length)};
            if(row.renderers==0||row.colliders==0)throw new InvalidOperationException("Empty scene: "+id);
            rows.Add(row);DiffExecExamples.Fingerprint(Path.Combine(output,id+"-fingerprint.json"));
        }
        var result=new Result{editorVersion=Application.unityVersion,success=true,scenes=rows.ToArray()};
        File.WriteAllText(Path.Combine(output,"result.json"),JsonUtility.ToJson(result,true));
        Debug.Log("DIFF_EXEC_RELEASE_CHECK_PASS "+output);
    }
}
