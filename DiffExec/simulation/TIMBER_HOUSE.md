# 无玻璃木质环廊住宅 TimberHouse

这是独立的单层室内 mesh 环境，按选定的木质住宅概念从零程序化建模。
建筑、圆角家具、书籍、弧形植物叶片、陶瓷器皿和纹理均由 `DiffExecTimberHouse.cs` 生成；不引用 Office / Neighborhood 资源包。
概念图用于风格与布局选择，实际交付以 Unity 输出为准。没有玻璃窗、玻璃隔断、透明家具或镜面。

## 工程与生成

在既有 UAV-Diff 工程中使用 Unity 2022.3.60f1c1：

1. 退出 Play，选择 `Diff-Exec > Build Timber House (from scratch)`。
2. 生成 `Assets/Scenes/TimberHouse.unity` 和 `Assets/DiffExecGenerated/TimberHouse/` 下的 mesh、材质及纹理。
3. 选择 `Diff-Exec > Open Timber House`，加载公共 MainScene 和新环境，再启动 ROS 并 Play。

生成器在原路径更新自己的生成资产。重新生成会覆盖 TimberHouse 的手工修改，需先另存自定义版本。
Office、Neighborhood、MainScene 的源文件不由生成器保存或改写。
自有接入代码的权威源码位于 `simulation/unity/Assets/DiffExecSimulation/`；同步至 Unity 工程同名目录后才会生效。

## 空间与运行配置

- 建筑范围：Unity X `[-9,9]`、Z `[-8,8]` 米；地面高度 0，净层高约 3.2 米，梁下约 2.96 米。
- 中央阅读室及环廊，西侧阅读休息区，前方蓝色沙发客厅和餐厅，东侧厨房，后方两间卧室与储物区。
- 室内门洞宽 1.9～2.0 米、高约 2.45 米；后方走廊净宽约 1.6 米。
- 所有房间使用实体墙及敞开门洞，完整不透明天花板在运行时保留。
- ROS 出生点 `(-6,-4.5,1.25)`、航向 0（+X），降落保持高度 0.1 米；地图范围 24×24 米。
- Unity 与 ROS 映射继续使用 `Unity=(ROS x, ROS z, ROS y)`。
- 标准 RGB / 点云 / 位姿接口、640×480 相机和 5 米 Collider 射线雷达沿用已有接入。

在 `docker/.env.simulation` 设置 `SCENE=timber_house`。已有容器需要重新执行同一 Compose 的 `up -d` 才会更新环境变量：

```bash
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml up -d
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml exec algorithm bash simulation/scripts/run.sh sim
```

Unity Play 后，另一个终端运行 `run.sh check`、`run.sh vln`，再运行 `run.sh terminal`。
完整命令及停止/失联恢复方法见 [README.md](README.md)。也可为单次 `docker exec` 显式使用 `-e SCENE=timber_house`。
运行镜像需要包含更新后的场景配置和健康检查代码；旧镜像不能仅靠修改 SCENE 获得新场景支持。

## 实际验收

`DiffExecTimberHouse.ValidateGeometry` 检查自有 mesh / 材质引用、透明材质、出生净空、门洞、后方走廊及完整天花板。
设计截图临时隐藏屋顶和近侧外墙，拍摄结束恢复；这些隐藏状态不用于导航验收。

开发容器安装/编译后，依次运行已有 `inspect_observations.py`、`validate_motion.py`，以及：

```bash
python3 simulation/scripts/validate_timber_house.py --route rooms --output /logs/timber-house/rooms
python3 simulation/scripts/validate_timber_house.py --route detour --output /logs/timber-house/detour
```

这些命令需要先加载 ROS 和 `/build/install/setup.bash`，且只能有一个飞行任务来源。
`rooms` 验证穿过阅读室两侧门洞、后方走廊和储物区并返回。
`detour` 包含越过中央阅读室挡住直线的目标；不预设绕行轨迹，交给真实 Diff-Planner 决定。
实际 SO3 轨迹 CSV 可交给 `DiffExecTimberHouse.AuditTrajectory`，按半径 0.22 米球体逐样本核对当前场景 Collider。
这只是几何净空检查，系统仍未实现与墙面的接触碰撞动力学。

本机实际验收结果与截图保存在 `.simulation/timber-house-20261210/`。具体验收状态见该目录结果文件；不得仅因 mesh 生成成功就声称模型导航通过。

### 2026-12-10 本机验收结果

| 项目 | 结果 |
|---|---|
| Unity 正式编译、加载、Play | 通过；2,107 个 Renderer、1,495 个 Collider、758,896 个三角形 |
| 自有资产与几何 | 无外部环境 mesh / 材质引用、无透明材质、无无效顶点；出生点、主要门洞与后方走廊检查通过 |
| 实际 ROS 观测 | 640×480 RGB 与点云约 8.98 Hz；SO3 约 199.85 Hz；本次采样 9,124 点/帧；三种观测时间戳相同 |
| 实际规划器地图 | 确认订阅 Unity 点云，本次起点约 49,658 个占据地图点 |
| 平移、转向、STOP、返回 | 通过；0.5 米平移终点误差约 0.0023 米，30° 转向误差约 0.49° |
| 多房间路线 | 11 段完成，包括阅读室两侧门洞、后方走廊、储物区和返回客厅 |
| 障碍绕行 | 到达中央房间另一侧的目标并返回，规划器自行选择轨迹 |
| 实际模型问答 | 识别日式室内、木梁、蓝色 L 型沙发、茶几和餐桌 |
| 实际模型目标导航 | “移动到蓝色沙发前1米处”：取得 `visible=true` 的三维目标并完成实际飞行，目标终点误差约 0.0021 米 |
| 轨迹几何净空 | 基本动作、多房间、绕行及模型导航共 44,567 个实测样本，半径 0.22 米球体检查无 Collider 相交 |
| 检查器负对照 | 人工构造的穿墙直线（不是实际飞行）201 个样本中检测到 76 个相交，符合预期 |
| 旧场景观测回归 | Office、Neighborhood 均重新加载，实际 RGB / 点云 / 非空地图检查通过；本轮未重复旧场景全部运动和语言任务 |
| 单元测试 | 仿真测试 18 项通过；另通过 Python 语法及 shell 语法检查 |

上述误差是本次理想 SO3 仿真和有限任务的测量值，不代表实机精度或任意任务成功率。
构建过程中修正了地板共面闪烁和叶片端点无效顶点；中间日志保留，最终几何报告的 `invalidMeshes` 为空。
未新增接触碰撞动力学，也未重新制作旧的独立 runtime Docker 镜像；本机开发容器已更新并完成验证。

在工作区 `scene-design/timber-house-built-20261210/` 保存实际 Unity 截图、实际 ROS 相机图像、环境包与验收摘要。
`TimberHouse.unitypackage` 仅包含新环境及自有资产（约 5.6 MB），用于导入 Unity；完整仿真仍使用 MainScene、自有桥接代码和 ROS 配置。

## 客厅与中央阅读室视觉优化（2026-12-10）

本轮继续保存到同一 `Assets/Scenes/TimberHouse.unity`，配套资产仍在同工程的 `Assets/DiffExecGenerated/TimberHouse/`。
优化前的 scene、资产、接入代码完整备份位于 `.simulation/timber-house-polish-20261210/backup/`。

### 实现

- 木纹、织物、石灰墙面、地毯新增自制细节贴图、法线和粗糙度变化。
- 沙发和阅读椅改为连续圆角法线的软包曲面，增加缝边、靠垫起伏和折叠盖毯。
- 茶几改为圆润胡桃木台面及木质底座，增加不透明陶瓷茶具。
- 新增沙发后矮柜、木质柜门细节、立体壁画、阅读脚凳、书柜下柜、阅读杯及笔记本；门洞和既有环廊保持原布局。
- 使用面光源、烘焙间接光、环境遮蔽、书架灯、壁灯及室内光照探针。
- `DiffExecTimberLighting` 仅在 TimberHouse 加载时暂时停用 MainScene 的方向光，离开场景时恢复，不保存覆盖 MainScene 文件。
- 反射纹理由当前 Unity 场景实际相机六面采集生成，保存为自有 cubemap。
- 地板改为连续可烘焙表面，以纹理表现木板及接缝；可见表面和原有地面 BoxCollider 同为 Unity y=0。
- 全部表面保持不透明；未修改全局渲染管线、色彩空间、无人机相机内参和 ROS 话题。

### 同机位实际截图

工作区 `scene-design/timber-house-polish-20261210/` 的 `before/` 与 `after/` 分别保存优化前后的实际 Unity 截图。
由 `DiffExecTimberCapture.Capture` 在 Play 中离屏渲染，未经过 AI 重绘或图片后期；两个目录的 `cameras.json` 应完全相同。

| 视角 | Unity 位置 | 看向 | 垂直 FOV | 分辨率 |
|---|---|---|---|---|
| 客厅 | `(-6.5,1.45,-6.7)` | `(0.7,1.15,-0.5)` | 72° | 1600×1000 |
| 中央阅读室 | `(0,1.4,-0.9)` | `(0,1.2,2.8)` | 72° | 1600×1000 |

独立展示相机的参数不代替无人机观测相机参数，后者仍为 640×480、垂直 FOV 57°。
中间轮次的 `after-first/`、`after-v2/` 用于记录修正过程；最终比较使用 `after/`。

构建器现在会执行同步 CPU 灯光烘焙，重新生成可能需要数分钟。
烘焙日志仍保留部分细小物体/边缘的 UV 重叠提示；本轮修正了主地板的分块光照与黑条，最终视图和导航分别验收。
当前版本仍是有限室内路线的导航仿真，未新增接触碰撞动力学。
本轮原始日志、几何报告、观测与飞行结果保存在 `.simulation/timber-house-polish-20261210/`。

### 本轮实测结果

- 正式 C# 编译与 Play 通过；当前 1,926 个 Renderer、1,895 个 Collider、609,826 个三角形；透明材质、外部环境资产引用和无效顶点检查均为空。
- 出生点、主要门洞、走廊和完整天花板检查通过；旧场景、项目设置、Packages 文件以及 TimberHouse 的 `.meta` 标识保持不变。
- 640×480 RGB / 点云约 8.18 Hz，SO3 约 199.64 Hz；本次起点采样 9,140 个点，规划器订阅关系与非空地图通过。
- 基本平移、转向、运动中 STOP 和返回通过；11 段跨房间路线及中央房间挡路后的绕行通过。
- “移动到蓝色沙发前1米处”取得实际三维目标并完成飞行。
- 基本动作、路线、目标任务及准备机位的 10 段轨迹共 61,931 个实测位置样本，半径 0.22 米球体与当前场景 Collider 核对，无相交样本。
- Office 与 Neighborhood 分别重新加载并通过实际 RGB / 点云 / 非空地图观测回归；本轮未重复旧场景全部语言任务。
- 仿真单元测试 18 项通过，另通过 Python 与 shell 语法检查。

书架任务另做了几何复核：两个低机位虽然上报任务完成，但三维估计偏向前景，分别距已知书架 AABB 约 0.57 米、1.14 米，未计入书架定位通过。
抬高到 1.9 米机位后，估计进入书架附近范围（距 AABB 约 0.153 米，以 0.25 米裕量核对），并完成安全飞行。
这不是精确表面距离测量，也不代表遮挡定位问题已解决；没有更改模型或定位核心来隐藏这些结果。
各次结果和判定保存在 `bookcase-grounding-review.json` 及交付目录的 `validation-summary.json`。

最终比较使用 `scene-design/timber-house-polish-20261210/before/` 与 `after/`，两个 `cameras.json` 完全相同。
同目录的 `TimberHouse-Polished.unitypackage` 为更新环境包（约 20.1 MB），仅包含本场景自有资产及其依赖；原版导出包保留用于对照。

## 现有 Docker 启动与执行方式复验（2026-12-11）

结论：现有架构与接口能够接入当前 TimberHouse。开发方式仍为宿主机 Editor、宿主机模型、Docker 算法，依次执行 `run.sh sim`、`check`、`vln`、`terminal`，无需单独一套 Docker 或算法入口。
本机 `.env.simulation` 与开发容器都已设置 `SCENE=timber_house`；出生点仍为 ROS `(-6,-4.5,1.25)`，Unity 同时加载 MainScene / TimberHouse。
等待导航主控日志出现 `Initialization complete` 后再发任务，同一时间只保留一个飞行指令来源。

本轮重建了独立运行镜像 `diff-exec-simulation:runtime`，ID 为 `sha256:5d78cb91fa3959f2972ca560024cad406b61759e5eec3c9e2b7248f3f36330c4`，Docker 报告大小 2,966,837,797 bytes（约 2.97 GB）。
它已包含第三个场景的配置、场景校验和安装后的节点；仅挂载 `/logs` 命名卷、使用 host network 完成下面的验证，没有挂载源码、Unity 或权重。
这些内容仍在宿主机，本轮没有发布远程镜像，也没有修改场景文件或控制保护阈值。

| 本轮实际检查 | 结果 |
|---|---|
| 开发容器观测 | 640×480 RGB / 点云约 8.24 Hz；9,140 点/帧；三种观测同时间戳；实际 planner 点云订阅与非空地图通过 |
| 独立运行镜像观测 | 640×480 JPEG 可实际解码，RGB / 点云约 8.24 Hz；9,189 点/帧；时间戳配对与非空地图通过 |
| 两种容器基础动作 | 平移、旋转、运动中 STOP 和返回通过；runtime 0.5 m 平移误差约 0.00225 m、30° 转向误差约 0.406°、STOP 后速度约 0.00252 m/s |
| 原生交互终端 | runtime 的 `run.sh terminal`、`/help`、`/quit` 启动/退出通过；未与飞行任务并行发送终端运动指令 |
| 实际模型问答 | 识别木质客厅、蓝色沙发、木梁、餐桌等；文字正确性未作完整标注评测 |
| 正式运行镜像的模型目标任务 | 显式恢复已锁定故障后，“移动到蓝色沙发前1米处”实际完成，取得 `visible=true` 三维目标；终点误差约 0.00250 m，距估计物体的实际 XY 间距约 1.00248 m |
| 多房间诊断轮 | 仅增加故障日志、控制逻辑不变的实例完成 11 段，包括两侧门洞、北侧走廊、储物区和返回；该诊断改动未留在最终镜像或源码 |
| 实测轨迹净空 | runtime 基础运动、11 段诊断路线、模型导航共 29,272 个样本，半径 0.22 m 球体与当前 Collider 检查无相交；这不是接触碰撞动力学 |

### 尚未解决的重复运行超时

兼容性和基本闭环通过，不等于长任务已经稳定验收。本轮正式镜像的两次多房间重复分别出现等待超时、里程计或 planner 心跳失联；开发容器重复也曾锁定反馈故障。
其中一次外部监测记录到动力学里程计约 0.550 s 没有更新，超过现有 0.5 s 阈值；系统停止/拒绝运动符合当前保护逻辑。
其他观测仍连续的锁定未完整定位原因，不能全部归因于编译负载、场景几何或宿主机时钟；20 秒宿主机时钟探测未观察到跳变。
本轮没有通过增大阈值、自动复位或关闭保护来获得成功结果。保留全部失败记录，当前结论不包含长任务稳定成功率。

`run.sh check` 检查实际观测与地图；已锁定故障时，它通过仍不保证 `/mavros/state.connected=true`。
此时先完成显式 STOP / 取消任务，确认观测恢复且旧 planner 指令流已空闲，再调用 `/simulation/reset_fault`，最后重新提交任务。
初次模型任务因 `connected=false` 被拒绝，同句在按上述流程复位后实际完成，两个结果均保留。

原始证据位于 `.simulation/timber-house-docker-20261211/`：

- `build-runtime.log`、`runtime-image.json`、`runtime-mounts.json`
- `dev-observations/`、`dev-motion-retry/`、`runtime-observations/`、`runtime-motion/`
- `diagnostic-rooms-ready/`、`final-runtime-rooms/`、`runtime-feedback.log`、`final-runtime-feedback.log`
- `runtime-model-sofa-after-reset/`、`model-navigation-measurements.json`、`evidence/` 中的完整尝试
- 每段已检查轨迹旁的 `odometry.clearance.json`：实际 Unity Collider 检查结果

源码和安装后的 8 个自有 Unity C# 文件一致；本轮仅更新本地 runtime 镜像与文档，已有未提交测试保持原状。
