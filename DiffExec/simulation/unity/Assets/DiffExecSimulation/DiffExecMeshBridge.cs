using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.SceneManagement;
using Unity.Robotics.ROSTCPConnector;
using RosMessageTypes.Nav;
using RosMessageTypes.Sensor;
using RosMessageTypes.Std;

// Runtime-only integration: original scenes are never saved or rewritten.
// ROS world: x forward, y left, z up. This project maps Unity = (ROS x, ROS z, ROS y).
public sealed class DiffExecMeshBridge : MonoBehaviour
{
    public int width = 640, height = 480;
    public float verticalFov = 57f, scanRate = 10f, range = 5f;
    public int horizontalRays = 360, verticalRays = 32;
    public string rosHost = "127.0.0.1";
    public int rosPort = 10000;
    ROSConnection ros;
    OdometryMsg latest;
    Transform drone;
    Camera sensor;
    Texture2D texture;
    Camera geometryCamera;
    Texture2D depthTexture;
    Shader depthShader;
    MeshRenderer depthSurface;
    float depthUntil = -1f;
    DiffExecCalibration config;
    DiffExecSensors sensors;
    readonly Queue<(float due, OdometryMsg pose, CompressedImageMsg jpeg, ImageMsg raw, ImageMsg depth, PointCloud2Msg cloud)> pending
        = new Queue<(float, OdometryMsg, CompressedImageMsg, ImageMsg, ImageMsg, PointCloud2Msg)>();
    float receivedAt = -100f, nextScan;
    uint lastSec, lastNsec;
    string sceneName;
    readonly List<Vector3> directions = new List<Vector3>();

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
    static void RegisterBootstrap()
    {
        SceneManager.sceneLoaded -= OnSceneLoaded;
        SceneManager.sceneLoaded += OnSceneLoaded;
        Debug.Log("Diff-Exec bootstrap registered for additive scene loading.");
    }
    static void OnSceneLoaded(Scene scene, LoadSceneMode mode) { StartBridge(); }

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void StartBridge()
    {
        // Activate only for this project's common scene, not arbitrary Unity projects.
        var uav = GameObject.Find("uav0");
        if (uav == null) { Debug.Log("Diff-Exec bootstrap: waiting for uav0."); return; }
        if (FindObjectOfType<DiffExecMeshBridge>() != null) return;
        // AfterSceneLoad runs before Start: prevent legacy Start methods from registering
        // callbacks that would survive disabling the MonoBehaviour later.
        foreach (var b in uav.GetComponentsInChildren<MonoBehaviour>(true))
            if (b.GetType().Name != "CubeRa") b.enabled = false;
        foreach (var c in uav.GetComponentsInChildren<Camera>(true)) c.enabled = false;
        foreach (var t in uav.GetComponentsInChildren<Transform>(true)) t.gameObject.layer = 2;
        var gs = GameObject.Find("3DGS Renderer");
        if (gs != null) gs.SetActive(false);
        if (DiffExecSceneCatalog.LoadedCount() == 0) return;
        var root = new GameObject("Diff-Exec runtime sensors");
        root.AddComponent<DiffExecMeshBridge>().drone = uav.transform;
    }

    internal static int ResolveTcpPort(string[] args, int configuredPort)
    {
        int index = Array.IndexOf(args, "-diffVlnTcpPort");
        if (index < 0) return configuredPort;
        if (index + 1 >= args.Length || !int.TryParse(args[index + 1], out int port) || port < 1 || port > 65535)
            throw new ArgumentException("-diffVlnTcpPort requires a port in the range 1..65535.");
        return port;
    }

    void Start()
    {
        if (drone == null) { enabled = false; return; }
        Application.runInBackground = true;
        Application.targetFrameRate = 30;
        if (!DiffExecSceneCatalog.TryGetLoaded(out sceneName))
        {
            Debug.LogError("Diff-Exec requires exactly one registered environment.");
            enabled = false; return;
        }
        rosPort = ResolveTcpPort(Environment.GetCommandLineArgs(), rosPort);
        ros = ROSConnection.GetOrCreateInstance();
        // Do not depend on prefab Start ordering or previous HUD preferences.
        // Only one connection thread may own this simulation's endpoint.
        bool endpointChanged = ros.RosIPAddress != rosHost || ros.RosPort != rosPort;
        ros.ConnectOnStart = false;
        if (endpointChanged && ros.HasConnectionThread) ros.Disconnect();
        ros.RosIPAddress = rosHost; ros.RosPort = rosPort;
        config = DiffExecCalibration.Load();
        if (config != null)
        {
            horizontalRays = config.horizontalRays;
            verticalRays = config.verticalRays;
            scanRate = config.scanRate;
            range = config.range;
            ros.RegisterPublisher<ImageMsg>("/simulation/rgb/raw");
            ros.RegisterPublisher<StringMsg>("/simulation/sensor_profile");
        }
        ros.RegisterPublisher<StringMsg>("/simulation/scene");
        ros.RegisterPublisher<CompressedImageMsg>("/simulation/rgb/compressed");
        ros.RegisterPublisher<ImageMsg>("/simulation/depth");
        ros.Subscribe<BoolMsg>("/simulation/request_depth", msg => {
            depthUntil = msg.data ? Time.realtimeSinceStartup + 3f : -1f;
        });
        ros.RegisterPublisher<PointCloud2Msg>("/simulation/cloud");
        ros.RegisterPublisher<OdometryMsg>("/simulation/observation_odom");
        ros.Subscribe<OdometryMsg>("/drone_0_visual_slam/odom", msg => {
            latest = msg; receivedAt = Time.realtimeSinceStartup;
        });
        var cameraObject = new GameObject("Diff-Exec forward camera");
        cameraObject.transform.SetParent(transform, false);
        // Unity +X corresponds to ROS body +X; optical +Z faces forward.
        cameraObject.transform.localRotation = Quaternion.Euler(0, 90, 0);
        sensor = cameraObject.AddComponent<Camera>();
        sensor.enabled = false;
        sensor.fieldOfView = verticalFov;
        sensor.aspect = (float)width / height;
        sensor.nearClipPlane = 0.1f;
        sensor.farClipPlane = 150f;
        sensor.cullingMask = ~(1 << 2);
        if (config != null)
        {
            sensors = cameraObject.AddComponent<DiffExecSensors>();
            sensors.Configure(config, sceneName, width, height);
        }
        texture = new Texture2D(width, height, TextureFormat.RGB24, false);
        for (int v = 0; v < verticalRays; ++v)
        {
            float pitch = Mathf.Lerp(-30, 30, (float)v / (verticalRays-1)) * Mathf.Deg2Rad;
            for (int h = 0; h < horizontalRays; ++h)
            {
                float yaw = h * 2 * Mathf.PI / horizontalRays;
                directions.Add(new Vector3(Mathf.Cos(pitch)*Mathf.Cos(yaw), Mathf.Sin(pitch), Mathf.Cos(pitch)*Mathf.Sin(yaw)));
            }
        }
        if (!ros.HasConnectionThread) ros.Connect();
        Debug.Log("Diff-Exec: waiting for SO3 odometry; using paired ROS timestamps and world-frame raycast points.");
    }

    ImageMsg CaptureDepth(OdometryMsg pose)
    {
        bool gaussian = sceneName.StartsWith("scene", StringComparison.Ordinal);
        if (gaussian && !depthSurface)
        {
            depthSurface = GameObject.Find("DiffExecDepthSurface")?.GetComponent<MeshRenderer>();
            if (!depthSurface)
            {
                Debug.LogError("Missing DiffExecDepthSurface in " + sceneName);
                depthUntil = -1f;
                return null;
            }
        }
        if (depthShader == null)
        {
            depthShader = Resources.Load<Shader>("DiffExecDepth");
            if (depthShader == null || !depthShader.isSupported)
            {
                Debug.LogError("Diff-Exec depth shader unavailable");
                depthUntil = -1f;
                depthShader = null;
                return null;
            }
            depthTexture = new Texture2D(width, height, TextureFormat.RFloat, false, true);
            geometryCamera = new GameObject("Diff-Exec geometry depth").AddComponent<Camera>();
            geometryCamera.transform.SetParent(sensor.transform, false);
        }
        // Share the optical pose and projection. DiffExecSensors and its RGB
        // image effect stay on the original camera for a single RGB pass.
        geometryCamera.CopyFrom(sensor);
        geometryCamera.enabled = false;
        // Skip Gaussian splat command buffers in the metric depth pass.
        if (gaussian) geometryCamera.cameraType = CameraType.Preview;
        geometryCamera.clearFlags = CameraClearFlags.SolidColor;
        geometryCamera.backgroundColor = Color.clear;
        var previous = RenderTexture.active;
        var target = RenderTexture.GetTemporary(width, height, 24, RenderTextureFormat.RFloat,
                                                RenderTextureReadWrite.Linear);
        try
        {
            geometryCamera.targetTexture = target;
            bool wasEnabled = gaussian && depthSurface.enabled;
            if (gaussian) depthSurface.enabled = true;
            try { geometryCamera.RenderWithShader(depthShader, ""); }
            finally { if (gaussian) depthSurface.enabled = wasEnabled; }
            RenderTexture.active = target;
            depthTexture.ReadPixels(new Rect(0, 0, width, height), 0, 0, false);
            var raw = depthTexture.GetRawTextureData<float>();
            var bytes = new byte[width * height * 2];
            // Convert bottom-up optical Z in meters to top-down little-endian millimeters.
            for (int y = 0; y < height; ++y)
            for (int x = 0; x < width; ++x)
            {
                float z = raw[(height - 1 - y) * width + x];
                int mm = z > 0 && z <= 65.535f ? Mathf.RoundToInt(z * 1000f) : 0;
                int i = 2 * (y * width + x);
                bytes[i] = (byte)(mm & 255);
                bytes[i+1] = (byte)(mm >> 8);
            }
            return new ImageMsg(Header(pose, "camera_optical"), (uint)height, (uint)width,
                                "16UC1", 0, (uint)(2 * width), bytes);
        }
        finally
        {
            geometryCamera.targetTexture = null;
            RenderTexture.active = previous;
            RenderTexture.ReleaseTemporary(target);
        }
    }

    void LateUpdate()
    {
        while (pending.Count > 0 && pending.Peek().due <= Time.realtimeSinceStartup)
        {
            var frame = pending.Dequeue();
            if (Time.realtimeSinceStartup-frame.due < .2f)
                Publish(frame.pose,frame.jpeg,frame.raw,frame.depth,frame.cloud);
        }
        var pose = latest;
        if (pose == null || Time.realtimeSinceStartup - receivedAt > 0.2f) return;
        var p = pose.pose.pose.position;
        var q = pose.pose.pose.orientation;
        var position = new Vector3((float)p.x, (float)p.z, (float)p.y);
        var rotation = new Quaternion(-(float)q.x, -(float)q.z, -(float)q.y, (float)q.w);
        // No scale inheritance: uav0's model scale is 0.5, sensor geometry is in meters.
        drone.SetPositionAndRotation(position, rotation);
        transform.SetPositionAndRotation(position, rotation);
        if (Time.realtimeSinceStartup < nextScan) return;
        if (pose.header.stamp.sec == lastSec && pose.header.stamp.nanosec == lastNsec) return;
        nextScan = Time.realtimeSinceStartup + 1f / scanRate;
        lastSec = pose.header.stamp.sec; lastNsec = pose.header.stamp.nanosec;
        var previous = RenderTexture.active;
        int scale = config?.supersample ?? 1;
        var frameTarget = RenderTexture.GetTemporary(width*scale, height*scale, 24, RenderTextureFormat.ARGB32);
        RenderTexture reduced = null;
        ImageMsg raw = null;
        byte[] jpeg;
        try
        {
            sensor.targetTexture = frameTarget;
            if (sensors) sensors.BeforeCapture(lastSec + lastNsec*1e-9);
            sensor.Render();
            if (scale == 2)
            {
                reduced = RenderTexture.GetTemporary(width,height,0,RenderTextureFormat.ARGB32);
                frameTarget.filterMode = FilterMode.Bilinear;
                Graphics.Blit(frameTarget,reduced);
            }
            RenderTexture.active = reduced ? reduced : frameTarget;
            texture.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            // Unity's image encoder handles the Texture2D row convention.
            // A second manual flip made the ROS image upside down in real tests.
            texture.Apply();
            if (sensors)
            {
                sensors.Meter(texture);
                // Texture2D raw rows start at the bottom. ROS Image starts at the top.
                int stride = 3*width;
                var bytes = texture.GetRawTextureData<byte>();
                var topDown = new byte[height*stride];
                for (int y=0;y<height;y++)
                    Unity.Collections.NativeArray<byte>.Copy(bytes,(height-1-y)*stride,topDown,y*stride,stride);
                raw = new ImageMsg(Header(pose,"camera_optical"),(uint)height,(uint)width,
                                   "rgb8",0,(uint)stride,topDown);
            }
            jpeg = texture.EncodeToJPG(90);
        }
        finally {
            sensor.targetTexture = null;
            RenderTexture.active = previous;
            if (reduced) RenderTexture.ReleaseTemporary(reduced);
            RenderTexture.ReleaseTemporary(frameTarget);
        }
        var image = new CompressedImageMsg();
        image.header = Header(pose, "camera_optical"); image.format = "jpeg"; image.data = jpeg;
        var depth = Time.realtimeSinceStartup < depthUntil ? CaptureDepth(pose) : null;
        var data = new List<byte>(directions.Count * 12);
        foreach (var dir in directions)
        {
            RaycastHit hit;
            if (!Physics.Raycast(position, rotation*dir, out hit, range, ~(1 << 2), QueryTriggerInteraction.Ignore) || hit.distance < 0.6f) continue;
            Vector3 point = hit.point;
            if (sensors && !sensors.Measure(ref point,position,hit.distance)) continue;
            data.AddRange(BitConverter.GetBytes(point.x));
            data.AddRange(BitConverter.GetBytes(point.z));
            data.AddRange(BitConverter.GetBytes(point.y));
        }
        var cloud = new PointCloud2Msg();
        cloud.header = Header(pose, "world"); cloud.height = 1; cloud.width = (uint)(data.Count/12);
        cloud.fields = new[] { Field("x", 0), Field("y", 4), Field("z", 8) };
        cloud.point_step = 12; cloud.row_step = (uint)data.Count; cloud.is_bigendian = false;
        cloud.is_dense = true; cloud.data = data.ToArray();
        if (config != null && config.delayMs > 0)
            pending.Enqueue((Time.realtimeSinceStartup+config.delayMs*.001f,pose,image,raw,depth,cloud));
        else Publish(pose,image,raw,depth,cloud);
    }

    void Publish(OdometryMsg pose, CompressedImageMsg jpeg, ImageMsg raw, ImageMsg depth, PointCloud2Msg cloud)
    {
        ros.Publish("/simulation/scene", new StringMsg(sceneName));
        ros.Publish("/simulation/observation_odom", pose);
        if (raw != null)
        {
            ros.Publish("/simulation/sensor_profile",new StringMsg(config.profile+":"+config.seed));
            ros.Publish("/simulation/rgb/raw",raw);
        }
        ros.Publish("/simulation/rgb/compressed", jpeg);
        if (depth != null) ros.Publish("/simulation/depth", depth);
        ros.Publish("/simulation/cloud", cloud);
    }

    static HeaderMsg Header(OdometryMsg odom, string frame)
    {
        var h = new HeaderMsg(); h.frame_id = frame; h.stamp = odom.header.stamp; return h;
    }
    static PointFieldMsg Field(string name, uint offset)
    {
        var f = new PointFieldMsg(); f.name = name; f.offset = offset; f.datatype = 7; f.count = 1; return f;
    }
    void OnDestroy()
    {
        if (ros != null) ros.Disconnect();
        if (texture != null) Destroy(texture);
        if (depthTexture != null) Destroy(depthTexture);
    }
}
