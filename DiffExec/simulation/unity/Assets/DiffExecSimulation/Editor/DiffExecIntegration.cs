using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

// Explicit CLI integration runner. Never saves the source scenes or settings.
[InitializeOnLoad]
public static class DiffExecIntegration
{
    [Serializable] class Command { public string id, action, scene, output; }
    [Serializable] class SceneReport {
        public string scene;
        public int renderers, colliders;
        public Vector3 center, size;
        public string[] nearbyObjects;
        public Vector3[] clearSpawnCandidates;
    }
    static double nextPoll, nextStatus;
    [Serializable] class RuntimeStatus {
        public bool playing;
        public string[] scenes, roots;
        public string drone;
        public Vector3 position;
        public int bridges;
    }
    static string pendingScene {
        get => SessionState.GetString("diffexec.pendingScene", "");
        set => SessionState.SetString("diffexec.pendingScene", value ?? "");
    }
    static bool pendingPlay;
    static string Output => SessionState.GetString("diffexec.output", "Library/DiffExecEvidence");
    static string CommandPath => Path.Combine(Output, "editor-command.json");

    static DiffExecIntegration() { EditorApplication.update += Update; }

    // Explicit first-build CLI entry, used with -diffVlnScene timber_house.
    public static void BuildTimberHouse()
    {
        var args = Environment.GetCommandLineArgs();
        string output = "Library/DiffExecEvidence";
        for (int i=0;i+1<args.Length;i++) if(args[i]=="-diffVlnOutput") output=args[i+1];
        output=Path.GetFullPath(output);
        DiffExecTimberHouse.Build();
        DiffExecTimberHouse.ValidateGeometry(output);
        DiffExecTimberHouse.CaptureDesign(output);
        Run();
    }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        string scene = "office", output = "Library/DiffExecEvidence";
        for (int i = 0; i + 1 < args.Length; ++i) {
            if (args[i] == "-diffVlnScene") scene = args[i+1];
            if (args[i] == "-diffVlnOutput") output = args[i+1];
        }
        SessionState.SetBool("diffexec.automation", true);
        SessionState.SetString("diffexec.output", Path.GetFullPath(output));
        Directory.CreateDirectory(Output);
        Open(scene);
        pendingPlay = true;
        Debug.Log("DIFF_EXEC_INTEGRATION_READY scene=" + scene + " output=" + Output);
    }

    static void Open(string scene)
    {
        Lightmapping.giWorkflowMode=Lightmapping.GIWorkflowMode.OnDemand;
        Lightmapping.Cancel();
        string name = DiffExecSceneCatalog.Name(scene);
        EditorSceneManager.OpenScene("Assets/Scenes/MainScene.unity", OpenSceneMode.Single);
        var environment = EditorSceneManager.OpenScene("Assets/Scenes/"+name+".unity", OpenSceneMode.Additive);
        SceneManager.SetActiveScene(environment);
        Lightmapping.giWorkflowMode=Lightmapping.GIWorkflowMode.OnDemand;
        Lightmapping.Cancel();
        Physics.SyncTransforms();
        SessionState.SetString("diffexec.scene", scene);
        Report(scene);
        if (SystemInfo.graphicsDeviceType != UnityEngine.Rendering.GraphicsDeviceType.Null) Topdown(scene);
    }

    static void Report(string scene)
    {
        var renderers = UnityEngine.Object.FindObjectsOfType<Renderer>().Where(r=>r.enabled && r.gameObject.scene.name != "MainScene").ToArray();
        var colliders = UnityEngine.Object.FindObjectsOfType<Collider>().Where(c=>c.enabled && c.gameObject.scene.name != "MainScene").ToArray();
        Bounds bounds = renderers.Length > 0 ? renderers[0].bounds : new Bounds(Vector3.zero,Vector3.one);
        foreach (var r in renderers) bounds.Encapsulate(r.bounds);
        var candidates = new System.Collections.Generic.List<Vector3>();
        for (int x=-10; x<=10; x+=2) for (int z=-10; z<=10; z+=2) {
            var p = new Vector3(x,2,z);
            RaycastHit floor;
            if (Physics.Raycast(p,Vector3.down,out floor,2,~(1<<2),QueryTriggerInteraction.Ignore)
                && !Physics.CheckSphere(p,.35f,~(1<<2),QueryTriggerInteraction.Ignore)) candidates.Add(p);
        }
        var report = new SceneReport {
            scene=scene, renderers=renderers.Length, colliders=colliders.Length,center=bounds.center,size=bounds.size,
            nearbyObjects=colliders.OrderBy(c=>c.bounds.SqrDistance(new Vector3(0,1,0))).Take(25)
                .Select(c=>c.name+" center="+c.bounds.center.ToString("F2")+" size="+c.bounds.size.ToString("F2")).ToArray(),
            clearSpawnCandidates=candidates.ToArray()
        };
        File.WriteAllText(Path.Combine(Output,scene+"-scene.json"),JsonUtility.ToJson(report,true));
    }

    static void Topdown(string scene)
    {
        var go=new GameObject("Diff-Exec inspection camera"); go.hideFlags=HideFlags.HideAndDontSave;
        var camera=go.AddComponent<Camera>(); camera.enabled=false;
        camera.transform.position=new Vector3(0,50,0); camera.transform.rotation=Quaternion.Euler(90,0,0);
        camera.orthographic=true; camera.orthographicSize=25; camera.farClipPlane=150;
        camera.clearFlags=CameraClearFlags.SolidColor; camera.backgroundColor=Color.gray;
        Capture(camera,Path.Combine(Output,scene+"-topdown.png"),1024,1024);
        UnityEngine.Object.DestroyImmediate(go);
    }

    static void Capture(Camera camera,string path,int width,int height)
    {
        var old=camera.targetTexture; var active=RenderTexture.active;
        var rt=new RenderTexture(width,height,24); var image=new Texture2D(width,height,TextureFormat.RGB24,false);
        try {
            camera.targetTexture=rt; camera.Render(); RenderTexture.active=rt;
            image.ReadPixels(new Rect(0,0,width,height),0,0); image.Apply();
            File.WriteAllBytes(path,image.EncodeToPNG());
        } finally {
            camera.targetTexture=old; RenderTexture.active=active; rt.Release();
            UnityEngine.Object.DestroyImmediate(rt); UnityEngine.Object.DestroyImmediate(image);
        }
    }

    static void Update()
    {
        if (!SessionState.GetBool("diffexec.automation",false) || EditorApplication.isCompiling || EditorApplication.isUpdating) return;
        if (EditorApplication.timeSinceStartup > nextStatus) {
            nextStatus=EditorApplication.timeSinceStartup+2;
            var scenes=Enumerable.Range(0,SceneManager.sceneCount).Select(SceneManager.GetSceneAt).ToArray();
            var drone=GameObject.Find("uav0");
            File.WriteAllText(Path.Combine(Output,"runtime-status.json"),JsonUtility.ToJson(new RuntimeStatus {
                playing=EditorApplication.isPlaying,scenes=scenes.Select(s=>s.name).ToArray(),
                roots=scenes.Where(s=>s.isLoaded).SelectMany(s=>s.GetRootGameObjects()).Select(g=>g.name).ToArray(),
                drone=drone==null ? "missing" : drone.name,position=drone==null ? Vector3.zero : drone.transform.position,
                bridges=UnityEngine.Object.FindObjectsOfType<DiffExecMeshBridge>(true).Length
            },true));
        }
        if (!string.IsNullOrEmpty(pendingScene) && !EditorApplication.isPlayingOrWillChangePlaymode) {
            var scene=pendingScene; pendingScene=null; Open(scene); pendingPlay=true;
        }
        if (pendingPlay && !EditorApplication.isPlayingOrWillChangePlaymode) {
            pendingPlay=false; Application.runInBackground=true; Application.targetFrameRate=30;
            if (!Application.isBatchMode)
                EditorApplication.ExecuteMenuItem("Window/General/Game");
            EditorApplication.isPlaying=true;
        }
        if (EditorApplication.timeSinceStartup < nextPoll || !File.Exists(CommandPath)) return;
        nextPoll=EditorApplication.timeSinceStartup+.25;
        try {
            var command=JsonUtility.FromJson<Command>(File.ReadAllText(CommandPath));
            File.Delete(CommandPath);
            switch(command.action) {
                case "refresh": AssetDatabase.Refresh(ImportAssetOptions.ForceUpdate); break;
                case "examples_visibility": DiffExecExamples.Visibility(command.output); break;
                case "examples_fingerprint": DiffExecExamples.Fingerprint(command.output); break;
                case "examples_export": DiffExecExamples.Export(command.output); break;
                case "examples_layout": DiffExecExamples.ExportLayout(command.output); break;
                case "examples_probe": DiffExecExamples.Probe(command.output); break;
                case "examples_capture_batch": DiffExecExamples.CaptureCases(command.output); break;
                case "examples_capture": DiffExecExamples.CaptureCase(command.output); break;
                case "examples_audit": DiffExecExamples.Audit(command.output); break;
                case "capture_fixed": DiffExecTimberCapture.Capture(command.output); break;
                case "capture_reflections":
                    DiffExecTimberHouse.CaptureReflections();
                    EditorSceneManager.SaveScene(SceneManager.GetSceneByName("TimberHouse"),DiffExecTimberHouse.ScenePath);
                    break;
                case "build_timber_house":
                    if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Stop Play before building");
                    if (!string.IsNullOrEmpty(command.output)) {
                        SessionState.SetString("diffexec.output",Path.GetFullPath(command.output));
                        Directory.CreateDirectory(Output);
                    }
                    DiffExecTimberHouse.Build();
                    DiffExecTimberHouse.ValidateGeometry(Output);
                    DiffExecTimberHouse.CaptureDesign(Output);
                    Open("timber_house");
                    break;
                case "preview_timber_house":
                    DiffExecTimberHouse.ValidateGeometry(Output);
                    DiffExecTimberHouse.CaptureDesign(Output);
                    break;
                case "audit_trajectory": DiffExecTimberHouse.AuditTrajectory(command.output); break;
                case "export_timber_house":
                    AssetDatabase.ExportPackage(new[]{DiffExecTimberHouse.ScenePath,"Assets/DiffExecGenerated/TimberHouse"},command.output,ExportPackageOptions.Recurse|ExportPackageOptions.IncludeDependencies);
                    break;
                case "open": pendingScene=command.scene; EditorApplication.isPlaying=false; break;
                case "play": pendingPlay=true; break;
                case "stop": EditorApplication.isPlaying=false; break;
                case "sensors_off": case "sensors_on":
                    var bridge=UnityEngine.Object.FindObjectOfType<DiffExecMeshBridge>(true);
                    if (bridge != null) bridge.enabled=command.action=="sensors_on";
                    break;
                case "capture_follow":
                    var follow = GameObject.Find("Camera Follower")?.GetComponent<Camera>();
                    if (follow == null || !follow.isActiveAndEnabled || follow.targetTexture != null)
                        throw new Exception("Third-person camera is not rendering to the Game view");
                    Capture(follow,Path.Combine(Output,"follow.png"),640,480);
                    break;
                case "capture":
                    var camera=GameObject.Find("Diff-Exec forward camera")?.GetComponent<Camera>();
                    if (camera==null) throw new Exception("Runtime camera unavailable");
                    Capture(camera,Path.Combine(Output,SessionState.GetString("diffexec.scene","")+"-camera-reference.png"),640,480);
                    break;
                case "quit": EditorApplication.Exit(0); break;
                default: throw new ArgumentException("Unknown command");
            }
            Debug.Log("DIFF_EXEC_COMMAND_DONE id="+command.id+" action="+command.action);
        } catch(Exception error) { Debug.LogException(error); }
    }
}
