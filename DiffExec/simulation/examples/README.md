# Diff-Exec 100 个固定功能样例

这套固定样例用于学习功能与二次开发后的回归测试。场景、起点、朝向、指令和判分规则固定；实际模型或算法失败不会改变 ground truth。

| 场景 | 物体导航 | 视觉问答 | 原地旋转 | 定距平移 | 合计 |
|---|---:|---:|---:|---:|---:|
| Office | 25 | 3 | 3 | 3 | 34 |
| Neighborhood | 24 | 3 | 3 | 3 | 33 |
| TimberHouse | 24 | 3 | 3 | 3 | 33 |
| 合计 | 73 | 9 | 9 | 9 | 100 |

100 个起始 XYZ 在各自场景中不重复。当前每例一条指令，格式允许最多两个顺序步骤。
打开 [index.html](index.html) 可以离线查看全部起始视角、指令与标注；[index.csv](index.csv) 提供可筛选的索引。
数据版本为 `diff-exec-examples-v3`。[manifest.json](manifest.json) 的 `artifact_sha256` 固定 608 个文件的原始字节摘要。每例 6 个文件，另有 3 份布局、3 份来源记录和 2 份 GT 汇总。运行前会逐项校验。[.gitattributes](../../.gitattributes) 对样例 CSV 设有 `-text`，请勿转换换行或用电子表格软件重存。
直接查看 [ground_truth.csv](ground_truth.csv) 或 [ground_truth.jsonl](ground_truth.jsonl)，可一次读取全部 100 例的指令、起点、参考终点和标准答案。
起终点分布图：[Office](overview/office.png)、[Neighborhood](overview/neighborhood.png)、[TimberHouse](overview/timber_house.png)。绿点为起点，橙方块为参考终点，绿线为允许布局边界。
当前样例中物体在起始视角已经可见，主要测试目标理解、定位和靠近；尚未覆盖跨房间搜索、长程探索或目标初始不可见的任务。
三个场景分别使用 9、7、7 个具体导航物体，从不同起点接近同一物体也算不同样例。导航参考路径长约 1.13～4.10 m，73 条导航样例中有 11 条的目标可见比例低于 80%，最低为 50.69%。

## 每例的数据

`cases/<id>/` 包含：

- `case.json`：场景、起始位置/朝向、指令、请求通道、超时。
- `ground_truth.json`：独立真实标注、允许误差和对应场景 SHA256。
- `start.jpg`：同一相机内参、同一起点/朝向的实际 Unity 渲染。
- `geometry_certificate.json`：实际场景 Collider 查询结果，检查球半径 0.22 m。
- `layout_certificate.json`：起点、终点和整条参考折线均位于已审阅布局内，距布局边界至少 0.30 m。
- `reference_path.csv`：导航/平移的几何可行参考折线；其他任务用 `start_pose.csv` 保存静止参考位置。

坐标为 ROS world，米，Z 向上；`yaw_deg` 是从 +X 朝 +Y 的逆时针角度。Unity 对应 `(ROS x, ROS z, ROS y)`。
参考路径来自半径 0.30 m 的球体/胶囊体净空检查与网格寻路，不是最优路径、动力学轨迹或模型生成结果，不能直接当作最短路径计算 SPL。
算法可以走不同路线。实际观测、实际轨迹和模型回答保存在独立运行结果中，不用它们反向生成标准答案。

`domains/*.json` 给出 ROS XY 多边形和高度范围。Office 限制在主体办公室、内部大厅和走廊，入口前厅/外侧平台被排除；TimberHouse 严格位于四面外墙以内。
Neighborhood 本身是室外街区，限制在核心街道/院落布局内，不宣称位于房屋内部，也不使用场景外围空地。
区域校验检查连续线段到边界的距离，不能用“两个端点都在内部”代替整条路径检查。
v3 保留全部样例编号。精装木屋的 33 条样例均重新渲染并核验，其中 25 条起始位姿、20 条参考路径、10 条指令有变化。Office 和 Neighborhood 的 67 个样例目录与 v2 逐文件一致。

**版本配套**　请使用随本次三场景工程分发的 `Assets/Scenes/TimberHouse.unity`。工程根目录 `diff-exec-project.json` 的 `gt_version` 与 `gt_data_sha256` 应与本目录 `manifest.json` 的 `data_version` 及 `data_sha256` 一致。扩展工程中的 `timber_house_detailed` 用于独立演示，不可直接替代本批评测工程。复现 v2 结果时，请同时使用 v2 数据和原版木屋。

`goal_pose` 是一条可行参考解的终点。导航的正确终点仍由目标物体和允许距离区域定义；不要求算法复制该唯一坐标或朝向。
GT v3 的 100 个样例均已通过数据与布局校验。尚未对整套样例执行模型回放，旧版运行结果仅供诊断。

## 查看、检查与执行

从仓库根目录运行，宿主机 Python 只需要标准库：

```bash
python3 simulation/examples/run.py list --pilot
python3 simulation/examples/run.py list --scene timber_house
python3 simulation/examples/run.py validate
```

### v1.0 开发镜像下运行一例

先按[用户指南](../../docs/Diff-Exec-v1.0.md)完成配置和模型检查。结束交互会话，保留外部模型。当前分支会自动关闭本会话启动的 Editor。若手动打开了同一工程，请先关闭该窗口。交互启动默认使用 `gui`，单例评分要求显式选择 `batch`。

```bash
bash scripts/start_diff_exec.sh --env unity --editor-mode batch --case office_029
```

启动器自动选择场景并管理批处理 Editor。结果默认写到源码同级的 `results/office_029-时间戳/`，可用 `--results` 指定父目录。检查 `summary.json` 与 `office_029/evaluation.json`。上游曾在 GT v2 基线上通过此单例。

自定义端口时，启动器会把 ROS Master 和 TCP Endpoint 的端口同时传给单例执行器，并把 TCP 端口传给 Editor。例如在关闭原会话后执行以下命令。

```bash
bash scripts/start_diff_exec.sh --env unity --editor-mode batch --case timber_house_001 --master-port 11331 --tcp-port 10031
```

单例模式根据样例选择场景，使用批处理 Editor。`--case`、`--doctor` 与 `--dry-run` 须分开使用。

### Compose 容器与手工 Editor 的底层用法

实际运行沿用原开发容器与宿主机 Unity/模型。先完成 [仿真环境安装和编译](../README.md)，并以 `DiffExecIntegration.Run` CLI 入口打开 Unity，使本地控制文件生效。
**先显式停止原有的仿真后端和导航主控会话，释放 ROS master 和 TCP Endpoint 端口。执行器遇到已有监听会拒绝启动，不会关闭别人的 ROS 进程。**
回放默认使用 `--master-port 11311 --tcp-port 10000`。自定义端口时，将这两个参数设为 `docker/.env.simulation` 中的 `ROS_MASTER_PORT` 和 `TCP_PORT`，并为手工启动的 Editor 指定相同的 `-diffVlnTcpPort`。执行器将参数传给仿真、观测检查、导航主控和轨迹采集进程。
模型服务需要已经启动，例如 `http://127.0.0.1:2231/v1`。本例不会下载或启动模型，不包含场景或权重。

```bash
python3 simulation/examples/run.py run --case timber_house_001 \
  --container diff-exec-simulation-algorithm-1 \
  --master-port 11311 --tcp-port 10000 \
  --project /absolute/path/to/Diff-Exec-Unity-Project \
  --editor-output /absolute/path/to/editor-output \
  --editor-log /absolute/path/to/unity-editor.log \
  --model-url http://127.0.0.1:2231/v1 \
  --output .simulation/my-example-run
```

`--editor-output` 必须与 Editor 的 `-diffVlnOutput` 一致，`--editor-log` 对应 `-logFile`。
输出目录必须尚不存在，防止覆盖历史结果。选择参数可替换为 `--pilot`（每场景 2 导航 + 1 问答 + 1 旋转 + 1 平移，共 15 个）、`--scene office` 或 `--all`。
完整 100 例顺序执行；不要并行向同一架无人机提交任务。

每例都独立重启本次拥有的 ROS master、动力学、地图、导航主控和规划器适配器，并重新进入 Unity Play。
`CASE_JSON`（执行器使用）或 `CASE_FILE` 为 `run.sh sim` 提供起始 XYZ 与 yaw，原场景配置文件不会被改写。朝向由真实 SO3 控制响应收敛，不通过修改 Unity 模型位姿假造运动。
等待初始关联 STOP 确认、旧指令流空闲和正确起始位姿后，才开始记录被测任务。
冷启动已经锁定反馈故障时，最多显式复位一次，并在记录里标注；实际任务失败后不会复位重试以制造成功。

## 独立判分

- 导航：必须实际完成请求、定位到正确真实物体、与该物体的真实几何表面保持 `1.0±0.35 m` 三维距离，并全程满足净空。定位点距真实目标表面超过 0.35 m 判为错误定位。
- 问答：根据起始图像核对的短答案集合判分，忽略标点和颜色词可选的“色”字后缀（如“深灰/深灰色”）。问题明确要求只回答颜色/类别/有无；HTTP 成功或收到一段回答不代表正确。
- 旋转：终点位置误差不超过 0.2 m、航向误差不超过 5°。
- 平移：终点位置误差不超过 0.3 m、航向误差不超过 5°。
- 所有任务还检查实际起始位姿与停止后的低速状态。路径不要求逐点匹配参考折线。

当前回放器对接开源 Diff-Exec 的 `/exec/input/request`、`/exec/chat/request` 和对应结果通道。
导航还读取 `/exec/output/result` 的定位输出，再与指定目标的 Collider 独立比较。
二次开发如果替换了请求/完成协议或不再发布定位结果，需要同时适配 `episode.py` 的采集接口；不能直接把缺少结果消息的运行当作通过。

导航距离通过 Unity primitive collider 或非凸 MeshCollider 的真实三角面计算，不用模型估计的位置作为距离基准，不用物体总包围盒替代实际表面。
净空通过实际 Collider 查询；SO3 和 Unity 仍不做接触碰撞求解，因此即使导航主控报告完成，穿墙轨迹也会被判失败。

输出含 `episode.json`、`odometry.csv`、`start.jpg`、`geometry_audit.json`、`evaluation.json`、仿真后端日志 `sim.log` 和导航主控日志 `vln.log`，以及总 `summary.json`。
初始化/反馈失联等基础设施失败会保留并计入整体失败，不能悄悄排除。一次通过不代表该例有稳定成功率；重复测量应使用不同输出目录保留每次结果。
`evaluation.json` 还记录宿主机实时时钟相对单调时钟的跳变，便于排查 ROS 时间戳失联；不会修改系统时间或因为检测到跳变就排除失败。

可以导出不含大体积日志的基线包，保留所有已尝试样例、实际起始照片、压缩实际轨迹、独立判分和模型/源码来源：

```bash
python3 simulation/examples/export_baseline.py --run .simulation/my-example-run \
  --provenance /path/to/baseline-provenance.json \
  --output simulation/examples/baseline/my-algorithm
```

来源文件应包含 `data_sha256`、实际模型配置和源码/依赖哈希，不能用后续修改后的配置冒充运行时配置。
基线目录和原始日志不会打入 runtime 镜像，ground truth 也不会被基线覆盖。

## 场景改动与重新标注

运行时检查 `.unity` 文件 SHA256 和 Unity 资产依赖指纹。场景改动后旧标注会被拒绝；需要重新导出几何、审阅物体语义和答案、生成新版本。
不要在旧版本上静默更新标注来适配算法输出。

`prepare.py` 与回放器共用 `--master-port` 和 `--tcp-port` 参数，离线标注前会检查这两个端口是否空闲。下列示例只适用于新的独立目录。`build_index.py` 会写入索引和两份 GT 汇总，不要对已发布的 GT v3 原地运行。下面用 `diff-exec-examples-v3-local` 表示自行制作的版本。若需在索引页显示版本号，生成索引前请将新目录中 `manifest.json` 的 `data_version` 设为与 `--version` 一致的值。

```bash
python3 simulation/examples/prepare.py probe \
  --output .simulation/new-probes \
  --editor-output /absolute/path/to/editor-output \
  --editor-log /absolute/path/to/unity-editor.log
python3 simulation/examples/prepare.py visibility --probes .simulation/new-probes \
  --output .simulation/visibility-requests \
  --editor-output /absolute/path/to/editor-output \
  --editor-log /absolute/path/to/unity-editor.log
python3 simulation/examples/build_corpus.py --probes .simulation/new-probes --output /path/to/new-corpus
python3 simulation/examples/prepare.py capture --corpus /path/to/new-corpus \
  --output .simulation/capture-requests --editor-output /path/to/editor-output --editor-log /path/to/unity-editor.log
python3 simulation/examples/prepare.py certify --corpus /path/to/new-corpus \
  --output .simulation/geometry-requests --editor-output /path/to/editor-output --editor-log /path/to/unity-editor.log
# 审阅实际图片、语义和答案后，生成索引，再冻结新版本
python3 simulation/examples/build_index.py --corpus /path/to/new-corpus
python3 simulation/examples/freeze.py --corpus /path/to/new-corpus --reviewed --version diff-exec-examples-v3-local
python3 simulation/examples/run.py validate --corpus /path/to/new-corpus
```

物体层级路径与语义配置在 `scenes/*.json`。摄像图要逐例审阅，尤其是遮挡、目标歧义和颜色；不能只看几何导出成功。
`prepare.py visibility` 使用实际替换着色器渲染，在生成样例前剔除目标可见像素不足或可见比例低于 50% 的起点；透明遮挡物保守地视作不透明。
`build_corpus.py` 拒绝覆盖已有 manifest，避免误改已发布版本。修改后的语义与答案必须基于场景事实，而不是让当前模型更容易得分。
