# Unity Mesh / 3DGS + C++ Diff-Exec

本入口使用当前分支的 **Diff-Exec 导航主控、规划器适配器和操作终端**，配合开源 Diff-Planner、SO3 控制器和四旋翼动力学模型运行。
宿主机运行 Unity Editor，单个算法容器运行 ROS。无需 `uss-nav`、diff-dockers、PX4 SITL 或真机。

首次使用见 [开发者快速开始](DEVELOPER_QUICKSTART.md)。

## 仿真入口

十二场景工程支持 [Habitat-GS 启动与预览](DEVELOPER_QUICKSTART.md#habitat-gs3dgs)。

完成环境配置后，在另一终端保持模型服务运行。

```bash
python3 simulation/model/check.py
bash scripts/start_diff_exec.sh --env unity --scene timber_house --doctor
bash scripts/start_diff_exec.sh --env unity --scene timber_house
```

所有入口默认运行 Unity 仿真，保留 `--env unity` 参数。

一键入口使用 `docker/.env.unity`，下文的 Compose 开发方式使用 `docker/.env.simulation`。两者均可配置 `ROS_MASTER_PORT` 与 `TCP_PORT`，默认分别是 `11311` 和 `10000`。也可为一键入口传入 `--master-port 11331 --tcp-port 10031`，详见[自定义通信端口](DEVELOPER_QUICKSTART.md#自定义通信端口)。

## 仿真能力与上游验证记录

仿真使用 [diff_exec ROS 包](../ros_ws/ros_utils/src/diff_exec/)。仿真测试步骤见[第 7 节](#7-验证与已知限制)。下文带日期的性能、镜像和场景实测来自上游历史构建。

已提供开发/运行 Docker 构建目标、固定版本依赖准备、社区 C++ 构建、十二个场景入口、Unity 观测组件和仿真状态适配。
2026-12-10 上游已完成开发/运行镜像构建、12 个 ROS 包的正式 C++ 编译与安装，以及两种镜像的ROS、SO3 和 C++ 组件验证。
SO3 里程计约 200 Hz，初始悬停、外力扰动响应与恢复、Endpoint 监听、原生组件启动及无 Unity 时拒绝就绪均通过。
宿主机 Editor `2022.3.60f1c1` 已完成正式 UAV-Diff 工程导入与编译，Office、Neighborhood 的真实观测、规划器地图、运动和模型目标导航均已验收。
Neighborhood 另完成实际树干绕行；Office 完成起降和断流保持/显式恢复。覆盖本次指定起点和有限任务，未做全场景成功率评测。
2026-12-11 上游另用旧版 TimberHouse 验证了同一开发启动流程，并重建运行镜像，实测不挂源码的观测、基础运动与蓝色沙发目标导航通过。
长路线重复测试仍出现反馈超时；兼容性通过与长任务稳定性应分别判断，详见 [TIMBER_HOUSE.md](TIMBER_HOUSE.md) 的历史记录。

已增加 [100 个固定功能样例](examples/README.md) 和 [离线图文索引](examples/index.html)：73 个物体导航、9 个视觉问答、9 个原地旋转、9 个定距平移。
每例包含不同起点、指令、真实起始截图和独立 ground truth；导航和平移另有几何可行参考路径。样例执行器沿用同一 Docker/Unity 启动入口，逐例复位并保存实际轨迹与判分。
其中三个参考场景使用 `diff-exec-examples-v3`，其中 `timber_house` 对应精装木屋。旧工程需配合 v2 使用。已校验全部起点、参考终点和完整参考路径均在房屋内部或有效街区布局内。汇总数据见 [GT CSV](examples/ground_truth.csv) 和 [JSONL](examples/ground_truth.jsonl)。离线校验覆盖 100 条任务和 608 个冻结文件，不执行模型回放。

## 边界与目录

- `simulation/ros/`：组合规划器、SO3 和通信，提供仿真飞行状态及健康检查。
- `simulation/unity/Assets/DiffExecSimulation/`：自有 Unity 接入源码。
- `simulation/config/`：导航主控、规划器适配器及场景参数。
- `docker/Dockerfile.simulation`：包含预编译工具和程序的 `developer`、需本地编译的 `dev`、构建用 `builder` 和独立运行用 `runtime`。
- Unity 场景工程、模型权重、编译缓存和日志均不进入运行镜像。

## 1. 准备确定版本的导航源码

从仓库根目录执行。本机已有干净 Diff-Navigation 时：

```bash
python3 simulation/scripts/prepare_navigation.py --source ../Diff-Navigation
```

社区用户也可以省略 `--source`，从 `simulation/dependencies.json` 指定的仓库和提交获取。
本地模式检查 planner/utils 的 Git HEAD 和干净状态；只复制选定包到 `.simulation/deps/`，不会修改原导航工作区。
ROS-TCP-Endpoint 固定到官方 ROS1 0.7.0 提交，首次准备需要网络。
输出已存在时拒绝覆盖；升级前应检查并显式移除这个生成目录，保留模型、日志和其他用户数据。

准备过程为旧包补充 install 规则、消息生成顺序及 OpenCV 链接，修正已注释依赖的残留声明。
这些改动仅应用于生成副本，由脚本可重复产生；源版本及每个文件 SHA256 一并记录。
所有组件共用当前 Diff-Exec 的 `quadrotor_msgs`，避免同名消息包竞争和 MD5 不一致。

## 2. 创建开发容器

要求 Linux x86_64、可用 Docker Engine/Compose v2，以及宿主机图形桌面和 Unity Editor 2022.3.60f1c1。
Docker 与 Unity 需运行在同一台 Linux 主机。本入口的 host network 不适用于所有 Docker Desktop 网络环境。
算法容器默认不要求 GPU；Unity 使用宿主机 GPU，模型服务按所选部署方式使用 GPU。

Ubuntu 主机尚未安装 Docker 时，请先检查安装脚本。直接联网的主机可以在宿主机终端执行以下命令。

```bash
sudo env DOCKER_SETUP_PROXY= bash simulation/scripts/install_docker_host.sh
```

未设置 `DOCKER_SETUP_PROXY` 时，安装脚本使用 `http://127.0.0.1:7890`。上面的空值显式关闭代理。如需代理，请填入实际地址。脚本使用 Docker 官方签名软件源，不修改 k3s。遇到冲突安装或不同的 Docker 代理配置会停止，要求先人工核对。
Docker 组和 socket 权限具有宿主机管理员级能力，只应授予可信用户。

```bash
cp docker/.env.simulation.example docker/.env.simulation
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml build
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml up -d
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml exec algorithm \
  bash simulation/scripts/build.sh
```

复制示例仅适用于首次配置。已有 `.env.simulation` 时跳过 `cp` 并保留现有值。模板中的代理字段默认为空。
需要代理的其他主机在此文件设置 `BUILD_HTTP_PROXY`、`BUILD_HTTPS_PROXY`；国内构建可选设置
`UBUNTU_MIRROR=https://mirrors.tuna.tsinghua.edu.cn/ubuntu`。这些只影响容器构建，不修改宿主机 Ubuntu 软件源。

`dev` 镜像只安装依赖，源码挂载在 `/workspace`，C++ 构建/安装产物写入命名卷 `/build`。
构建会校验 `.simulation/deps/SHA256SUMS.json`，然后把 [planner 修改](patches/diff_planner/) 应用到 `/build/generated/diff_planner`。修改 C++、补丁或消息后重新执行 `build.sh`，并用同一构建重启 planner、traj_server、adapter 和 VLN。
不要在两个不同 checkout 之间共用构建卷。源码移动后使用新的卷重建，避免 catkin 缓存旧绝对路径。

基础为 ROS Noetic/Focal；源码提交固定，系统包来自构建时的软件源，不声称逐字节可复现。
可通过 `ROS_IMAGE`（开发/构建）和 `ROS_CORE_IMAGE`（运行）构建参数固定基础镜像 digest；发布时保存镜像 digest、构建日志和包版本清单。

## 3. 接入已有 Unity 工程

配套发布工程已经包含接入组件。仅在接入尚无 `Assets/DiffExecSimulation` 的工程时，才需要在宿主机运行安装器。

```bash
python3 simulation/scripts/install_unity.py --project /path/to/UAV-Diff
```

安装器只新增 `Assets/DiffExecSimulation`。不改现有 scene、Packages 或原脚本；目标目录存在时拒绝覆盖。
需要更新时先检查目标目录中的社区修改，再手动同步。自有组件的权威源码位于本仓库。

在 Unity Hub 中使用 2022.3.60f1c1 打开工程，等待依赖导入和编译完成，然后选择：

- `Diff-Exec > Open Office`：MainScene + Office。
- `Diff-Exec > Open Neighborhood`：MainScene + Neighborhood。
- `Diff-Exec > Open Timber House`：MainScene + TimberHouse。发布工程已包含场景，无需重新生成；仅自行制作缺少该场景的工程时才使用构建菜单，详见 [TIMBER_HOUSE.md](TIMBER_HOUSE.md)。

确认 ROSConnection 使用 ROS1。桥接组件 `DiffExecMeshBridge` 默认连接 `127.0.0.1:10000`。手工启动 Editor 时，若容器使用 `TCP_PORT=10031`，请同时传入 `-diffVlnTcpPort 10031`。自动启动 Editor 时由启动器传入。使用底层[样例执行器](examples/README.md)时，需显式传入与容器一致的 `--master-port` 和 `--tcp-port`。
先启动下一节的 sim，再点击 Play。Editor 的手动暂停和退出 Play 会使观测失效。

Play 中会创建 `Diff-Exec runtime sensors`：

- 原无人机模型跟随 SO3 里程计；传感器使用不继承模型缩放的独立坐标架。
- 原无人机下的观测脚本、相机和位姿收发暂时停用，保留旋翼动画；Mesh 场景使用 OpenGL，Habitat-GS 场景通过 Vulkan 渲染。
- 专用前向 RGB 相机：640×480、垂直 FOV 57°、10 Hz、JPEG；静态内参与 `exec.yaml` 一致。
- 360° × 垂直 ±30° 的 Collider 射线雷达：360×32 条射线、5 m 量程、0.6 m 盲区。
- RGB、点云、观测位姿使用同一个 SO3 里程计时间戳。点云已经是 `world` 坐标，不能再乘一次机体变换。
- 仿真 master 启用 `/use_sim_time`，由独立单调时钟节点按真实经过时间发布 `/clock`，避免宿主机 NTP 跳变扰乱反馈时限。Unity 暂停时 `/clock` 仍推进，真实断流门控保持生效；不会修改系统时间或其他 ROS master。
- 导航主控保留高频 SO3 位姿历史，按图像携带的采集时间插值；Unity 观测位姿仅用于配对检查与观测健康监测，不回灌动力学。
- 首版导航主控使用 RGB + 点云定位，不消费深度图，因此不为它增加深度流或对应依赖。

退出 Play 后运行时对象和停用状态随 Editor 恢复，不保存到原场景。首次实测必须核对图像上下方向、左右方向及目标点回投。
传感器字段可在 Play 中用于排查；正式参数修改应同步仓库源码与导航主控配置。暂未验证的内外参不得当成标定结果。

## 4. 分步启动与停止

在以下命令前使用相同的 Compose `--env-file` 和 `-f` 参数（完整示例保留以便复制）：

终端 A，启动 ROS master（roslaunch 自动管理）、Endpoint、planner、SO3、状态适配：

```bash
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml exec algorithm \
  bash simulation/scripts/run.sh sim
```

初始位置与地图范围来自 `simulation/config/office.yaml`、`neighborhood.yaml` 或 `timber_house.yaml`；选择来自 `.env.simulation` 中的 `SCENE`。
默认已经悬停，无需先输入起飞。当前默认位置与朝向来自已校验 GT：Office 为 ROS `(-5.2,9,1.8)`、yaw `-125.92002°`；Neighborhood 为 `(-10,2,1.25)`、yaw `118.63767°`；TimberHouse 为 `(-3.2,-3.2,1.25)`、yaw `-72.60916°`。Office 不再出生于入口前厅。

Unity Play 后，终端 B 检查真实观测，并启动导航主控与规划器适配器：

检查同时确认 Unity 报告的场景与 `SCENE` 一致，规划器实际订阅了 Unity 点云且持续发布非空占据地图；两种环境同时加载或选错环境时不会通过。

```bash
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml exec algorithm \
  bash simulation/scripts/run.sh check
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml exec algorithm \
  bash simulation/scripts/run.sh vln
```

终端 C：

```bash
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml exec algorithm \
  bash simulation/scripts/run.sh terminal
```

先检查 `/chat`、小距离平移、旋转及 `/stop`，再做目标物导航。确保只有一个动作请求来源。
模型地址由 `MODEL_URL` 配置，当前示例为 `http://127.0.0.1:2231/v1`；需要兼容图像、工具调用和[视觉定位语法约束](../docs/grounding-modes.md)的模型服务。
Compose 分步入口需在宿主机单独启动模型服务。
因此模型服务是完整语言闭环的显式依赖，传感器通过不代表模型任务通过。

退出 Play、SO3 位姿或 planner 心跳失联后，状态适配锁定当前 SO3 悬停目标，并阻止继续转发轨迹命令。
恢复反馈后，先显式取消原任务/完成 STOP，等待旧 planner 指令流结束，再在容器内调用 `rosservice call /simulation/reset_fault`，然后重新提交任务。
旧指令流尚未空闲时，故障复位会拒绝；不会自动重放旧任务。
状态适配仅是 SO3 仿真的状态接口，不是真实 MAVROS/PX4。
降落根据动力学实际高度与速度判定，完成后报告 ground/disarmed；再次起飞前可在容器内执行：

```bash
rosservice call /simulation/arm "data: true"
```

再由 terminal 输入起飞。降落高度由场景配置 `ground_height` 指定：Office 为 1.1，Neighborhood 和 TimberHouse 均为 0.1。不会自动识别任意楼层。

停止时在导航主控和仿真后端的终端分别按 Ctrl+C，退出 Unity Play，然后执行：

```bash
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml down
```

日志保留在命名卷，`docker compose logs` 不包含所有 exec 会话输出；ROS 日志在 `/logs/ros`。
需要交互式 ROS shell 时，使用 `docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml exec algorithm /usr/local/bin/diff-exec-entrypoint bash`。
普通 `docker exec` 不会执行镜像入口脚本；本页 run.sh 子命令会自行加载 ROS、overlay 和运行库环境。
不使用 `down -v`，除非明确要清理本项目构建与日志卷。

## 5. 主要接口

| 输入/输出 | 内容 | 权威来源 |
|---|---|---|
| `/simulation/dynamics/odom` | 高频真实动力学状态 | SO3 四旋翼模型 |
| `/drone_0_visual_slam/odom` | 标准化 frame 的同一动力学状态 | 状态适配，不回灌 Unity 位姿 |
| `/simulation/observation_odom` | 与图像、点云同时间的观测位姿 | Unity |
| `/simulation/rgb/compressed` | 前向图像 | Unity |
| `/simulation/cloud` | 世界坐标点云 | Unity |
| `/exec/planner/request` | 导航、转向或独立 STOP 请求 | native adapter |
| `/exec/planner/execution` | 与动作编号和 yaw 策略绑定的轨迹或转向锚点 | Diff-Planner |
| `/drone_0_planning/trajectory` | 实际规划轨迹 | Diff-Planner |
| `/drone_0_planning/pos_cmd` | 轨迹执行指令 | traj_server |
| `/simulation/so3/position_cmd` | 唯一送入 SO3 的位置指令 | 状态适配 |
| `/simulation/disturbance/force`、`moment` | 外力/力矩扰动 | 调试输入 |

Planner 启动使用专门的组合 launch，不加载随机地图、PCD 渲染、真机雷达、MAVROS 或手动接管节点。
动力学不与 Unity Collider 做接触求解；Collider 用于观测和规划避障，不宣称具备碰撞动力学。

在已编译的开发容器内，可以运行独立 ROS 联调。它使用临时 Master 和合成的传感器输入，实际运行 adapter、planner、traj_server 和 SO3，覆盖接近、抬升、运动制动、转向中停止和后续导航。此测试不启动 Unity 或模型。

```bash
source /build/install/setup.bash
python3 simulation/tests/ros_motion_handover.py
```

## 6. 运行镜像与体积

```bash
docker build -f docker/Dockerfile.simulation --target runtime -t diff-exec-simulation:runtime .
```

runtime 在 builder 中编译安装，再复制安装产物及 ELF 运行依赖，不复制完整 checkout、C++ 源码、GCC 工具链、项目头文件或构建缓存。
运行基础使用同系列 `ros:noetic-ros-core-focal`，避免 `ros-base` 中用于编译的额外包。
`cv_bridge`、nodelet 等 ROS Debian 包会间接安装大量开发依赖，因此仅在 dev 中安装；
运行入口只复制 nodelet 程序与包资源，所需共享库由 ELF 依赖收集器带入。
`build-packages.txt` 与 `runtime-libraries.json` 记录构建包版本和库来源；运行镜像仍须实际启动检查动态库完整性。
Compose 默认挂载源码供开发。独立分发运行镜像时可不挂源码，配置位于 `/workspace/simulation/config`；日志可单独挂载。
运行镜像提供 `run.sh` 和 `validate_components.sh`。请在挂载源码的开发容器中运行[观测检查](scripts/inspect_observations.py)、[运动验证](scripts/validate_motion.py)和[模型任务](scripts/run_native_task.py)脚本。
上游实测 Docker 报告 dev 约 5.18 GB、runtime 约 2.97 GB，两者都不含 Unity、模型权重或 CUDA。
官方 ROS 基础层仍含 CMake、Boost 头文件和 LLVM/Fortran 依赖；runtime 不宣称完全不含开发工具。
上游运行镜像在只挂日志卷的条件下通过了真实 Office Unity 观测、模型旋转、三维目标导航和独立 ROS/SO3 组件检查。

## 7. 验证与已知限制

无需 ROS 的桥接逻辑测试：

```bash
python3 -m unittest discover -s simulation/tests -v
python3 -m unittest discover -s simulation/examples/tests -v
python3 simulation/examples/run.py validate
```

开发容器正式编译后，可独立验证 ROS/SO3 与原生组件（无需 Unity 和模型）：

```bash
docker compose --env-file docker/.env.simulation -f docker/compose.simulation.yaml exec algorithm \
  bash simulation/scripts/validate_components.sh
```

验证使用独立 ROS master `11321` 和 Endpoint `10021`，端口被占用时拒绝启动，结束时只关闭本次启动的进程。
它执行有限外力扰动和恢复检查，启动导航主控和规划器适配器，并验证终端的 `/help`，不调用模型或提交导航目标。
结果与进程日志保存在 `/logs/components/<时间>/`。可用 `--master-port`、`--tcp-port`、`--output` 覆盖验证参数。
独立运行镜像也支持同一验证：

```bash
docker run --rm --network host -v diff-exec-simulation_simulation-logs:/logs \
  diff-exec-simulation:runtime bash simulation/scripts/validate_components.sh
```

真实验收依次进行：Docker 干净构建 → ROS 启动 → Unity 编译/Play → 非空配对观测 → 平移/旋转/停止 → 避障 → 模型任务。
Office 与 Neighborhood 分别记录任务、实际轨迹、终点误差、停止结果和日志；任一环节失败均不得标记闭环通过。
依赖版本、传感器方向、出生位置、SO3 增益、Unity 帧率和 CPU 预算均需在目标主机实测。

仿真构建生成 `diff_exec_fsm`、`diff_exec_planner_adapter`、`diff_exec_terminal`。
仿真通过 [exec.launch](ros/diff_exec_unity_bridge/launch/exec.launch) 加载 [exec.yaml](config/exec.yaml) 和 [adapter.yaml](config/adapter.yaml)。
