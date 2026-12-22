# 开发用户的 Unity 仿真启动

架构：宿主机 Unity Editor 提供场景、图像和点云；Docker 中的 Diff-Exec 使用 **Diff-Planner** 规划避障轨迹，再交给 SO3 控制器与四旋翼动力学。模型服务运行在宿主机或可访问的服务地址。

当前支持 Linux x86_64；Editor 为 `2022.3.60f1c1`。工程包嵌入四个固定提交的 Git 包，避免首次 Git 拉取；Unity registry 包仍可能需要联网，不承诺 Windows/macOS 的等价运行。

默认使用 **Unity Editor 图形模式**（`gui`），启动时会打开窗口并进入 Play，无需构建 Player。首次启动前请关闭通过 Hub 手动打开的同一工程。若要在无窗口的情况下渲染图像与点云，请显式传入 `--editor-mode batch`。

此版本的 Editor 失去焦点后，刷新率实测可能降至约 1 Hz，切到终端会影响观测健康。见 [Unity 官方记录 UUM-91847](https://issuetracker.unity.com/issues/3601/low-fps-in-the-game-view-when-the-editor-window-loses-focus)。

## 1. 准备一次

准备包含 7 个 Mesh 场景和 5 个 3DGS 场景的 Unity 工程、配套 Editor、模型和预编译镜像。

在源码上一级放置 Unity、Diff-Exec-Unity-Project、模型文件和 llama.cpp 源码镜像。配套的开发镜像标签是 `diff-exec-simulation:developer-v1.1-sim12`，需要先从压缩归档导入。下面从源码根目录执行。已有 `docker/.env.unity` 时请跳过配置生成步骤，脚本会拒绝覆盖现有文件。

```bash
docker load -i ../downloads/diff-exec-developer-v1.1.tar.gz
python3 simulation/scripts/configure.py
```

若目录不同，请用 `python3 simulation/scripts/configure.py --help` 查看参数，或编辑 `docker/.env.unity`。下列内容是配置示意。路径须替换为本机真实绝对路径。

```text
UNITY_EDITOR=/你的目录/Unity/Editor/Unity
UNITY_PROJECT=/你的目录/Diff-Exec-Unity-Project
UNITY_EDITOR_MODE=gui
MODEL_URL=http://127.0.0.1:2231/v1
SIMULATION_IMAGE=diff-exec-simulation:developer-v1.1-sim12
SCENE=office
ROS_MASTER_PORT=11311
TCP_PORT=10000
```

配置值为普通字符串，不执行 `$()` 或环境变量展开。包含空格的路径可用引号包围。

首次可先使用 Hub 打开工程，完成登录/激活、包下载与编译后关闭该工程。这样一键启动不会与手工打开的 Editor 竞争工程锁。无需构建 Unity Linux Player，也无需从头生成 TimberHouse。

模型服务须支持当前视觉与工具调用协议。维护者的参考组合是 Qwen3.5-2B-Q8_0 GGUF + 对应 BF16 mmproj、Jinja 模板、reasoning off。模型权重和 CUDA 不在算法镜像内。
模型已经启动会被复用；如果希望一键入口负责启动模型，可设置 `MODEL_START_SCRIPT=/绝对路径/启动模型.sh`。该脚本应以前台方式运行或 `exec llama-server ...`，不要自行后台化，否则入口无法可靠管理退出。

**工程与模型配套**

请核对工程 `diff-exec-project.json` 与 [GT v3 清单](examples/manifest.json) 中的版本和数据摘要。`timber_house` 加载精装木屋，旧版木屋只适用于 v2。在仓库根目录运行 `python3 simulation/examples/run.py validate` 可离线校验全部 100 个样例。

仿真默认模型端口为 `2231`。两种[定位模式](../docs/grounding-modes.md)均可直接使用预编译镜像。

## 2. 一键启动

首次运行先在宿主机执行 `bash simulation/model/setup.sh`。在终端 A 执行 `bash simulation/model/start.sh` 保持前台。在终端 B 依次检查，遇错先修复。

```bash
python3 simulation/model/check.py
bash scripts/start_diff_exec.sh --env unity --scene office --doctor
```

就绪后在终端 B 执行以下一条。

```bash
bash scripts/start_diff_exec.sh --env unity --scene office
```

基础场景可选 `office`、`neighborhood`、`timber_house`。十二场景工程另含 `industrial_factory`、`logistics_warehouse`、`city_park`、`science_museum` 和五个 Habitat-GS 场景。

### Habitat-GS（3DGS）

将 `UNITY_PROJECT` 指向带有高斯渲染资源的十二场景工程，使用配套的 Unity Editor 和支持 Vulkan 的显卡。旧三场景工程不含这些资源。

```bash
bash scripts/start_diff_exec.sh --env unity --container diff-exec-gs --scene scene58 --editor-mode batch --doctor
bash scripts/start_diff_exec.sh --env unity --container diff-exec-gs --scene scene58 --editor-mode batch
```

另开终端在源码根目录运行 `python3 simulation/scripts/viewer.py --container diff-exec-gs`。如使用其他容器名，请同步修改以上命令。可选场景为 `scene63`、`scene55`、`scene58`、`scene14`、`scene39`。默认使用 `--profile baseline`，启动器为 3DGS 选择 Vulkan，检测到 NVIDIA Vulkan 驱动时 Mesh 图形模式也使用 Vulkan，其余 Mesh 会话使用 OpenGL。切换前先停稳并退出旧会话。物体定位参数 `--output-mode 3d` 与场景渲染方式独立。

### 交互与退出

入口创建当前 checkout 专属容器和构建/日志卷，检查模型，启动仿真后端，打开对应 Unity 场景并进入 Play，等待实际观测与非空地图，启动 Diff-Exec 导航主控，最后打开交互终端。

日志出现 `All components ready` 后可输入 `/chat 当前画面中有什么？`、小角度旋转和小距离平移。默认已悬停，无需先起飞。物体导航需要目标在当前场景和视角中可用，不保证小模型每次定位正确。

预览需要支持 `pidfd_open` 的 Linux 宿主机和 Python 3.9 及以上版本。从另一终端运行 `python3 simulation/scripts/viewer.py` 可查看本机相机、位置与航向。先在交互终端输入 `/stop`，等待急停完成，再输入 `/quit`。结束一键会话时，启动器会停止本次启动的导航主控、仿真后端及自启模型，并关闭本会话启动的 GUI 或 batch Editor。手动打开的 Editor 和外部模型服务不受影响。

如要保存日志，请在下次启动前运行 `bash scripts/start_simulation.sh --export-logs ../results`，分享前检查内容。[独立单例评分](examples/README.md)要求批处理模式。结束会话后，保持外部模型运行，再执行 `bash scripts/start_diff_exec.sh --env unity --editor-mode batch --case office_029`。

### 纯仿真写实渲染

默认使用 `--profile baseline`。若独立 Unity 工程装有旧桥接脚本，先关闭该副本的 Editor，再运行更新。安装程序备份并替换仿真桥接、材质、烘焙脚本和着色器，同步场景菜单和运行入口，保留场景与预制件。

```bash
project="$PWD/.simulation/Unity-Sim2Real"  # 已准备的独立工程，也可以换成自己的路径
python3 simulation/scripts/install_unity.py --project "$project" --update-sensors
python3 simulation/scripts/prepare_pbr.py
# 首次准备模型、光照贴图和反射探针。按本机安装路径调整
editor="$HOME/Unity/Hub/Editor/2022.3.60f1c1/Editor/Unity"
python3 simulation/scripts/bake_lighting.py --project "$project" --editor "$editor"
bash scripts/start_simulation.sh --env unity --unity-project "$project" --editor-mode batch --scene office --profile realistic --with-unity
```

可在另一个终端运行 `python3 simulation/scripts/viewer.py`。启动完整导航时将上面的启动脚本换成 `scripts/start_diff_exec.sh` 并移除 `--with-unity`，需要容器中的导航程序和当前源码匹配。

| 配置 | RGB 和成像 | 点云和地图 |
|---|---|---|
| `baseline` | 原始 Unity 画面，JPEG 90 | 5 m，360 × 32 射线，累积 3 帧，10 cm 栅格 |
| `realistic` | PBR、HDR 环境补光、1280 × 960 超采样后输出 640 × 480 RGB8 | 同样的射线、量程和累积，6.25 cm 栅格 |
| `randomized` | 在 realistic 上按种子改变灯光、反射、光滑度、白平衡、曝光与噪声 | 默认沿用 realistic 的点云参数 |

所有档位共用 Unity 原生投影。640 × 480、垂直视场 57°，对应水平视场约 71.805°，焦距 442.025 像素，主点 (320, 240)。[导航主控](config/exec.yaml)和 ROS 规划器使用同一组仿真内参。增强档使用同戳 RGB8、JPEG、点云和观测里程计，导航同步容差为 5 ms。障碍膨胀仍为 25 cm，场景布置、碰撞体和任务真值不变。

[渲染与采样配置](config/sim2real.json)默认开启 `pbr`、`bakedLighting`、`detailMeshes` 和 `surfaceRefinement`。前三项分别控制纹理和 HDR 补光、烘焙光照和反射、局部模型替换。模型替换仅涉及木屋靠枕和街区灌木，办公室保留原有书籍和摆放。第四项控制玻璃、柜门涂层、接触阴影、亮部过渡和探针刷新。仅关闭第四项可对照上一版重烘焙效果。只开 `pbr` 可对照最初的材质版本。调整开关后重启仿真会话。已有上一版烘焙与模型时，仅需更新桥接脚本，无需重烘焙。首次使用会校验并按需下载 [Poly Haven CC0 贴图](https://polyhaven.com/license) 至 `.simulation/pbr/`。离线运行可从联网机器复制准备好的缓存。三组 HDR 的相对辐照度已随仓库提供，正常启动不需要 OpenCV。如需复算，可用装有 OpenCV 和 NumPy 的 Python 运行 `python3 simulation/scripts/prepare_pbr.py --measure`。该命令下载并验证原始 HDR，更新 [pbr_lighting.json](config/pbr_lighting.json)。

烘焙工具可追加 `--scene office`、`--scene timber_house` 或 `--scene neighborhood` 限定场景，可重复指定。只导入高精度模型时追加 `--details-only`。模型来源和校验值见 [CC0 资产清单](config/detail_sources.json)。已有同名文件被修改时工具会停止，避免覆盖自定义资产。

烘焙过程在 Unity 项目的 `Assets/DiffExecBakes/` 下创建独立场景副本。Unity 使用 CPU 计算多次反弹的间接光和方向光照贴图，并重新采集 HDR 反射。耗时取决于场景面积、光源和机器负载。每次重烘焙使用独立目录，保留旧文件以便回溯。日志位于该项目的 `Logs/DiffExecBake-场景名.log`。在项目未烘焙或原场景依赖已变化时，仿真会继续使用场景自带的光照。检查 Editor 日志中的 `Diff-Exec GI` 和 `Diff-Exec details` 可确认实际启用的贴图、探针和替换数量。

图像保留自动曝光和位姿差分运动模糊。测距噪声、丢点和额外传输延迟默认关闭。修改配置后重启仿真和 Editor。在仿真容器内运行 `python3 simulation/scripts/inspect_observations.py --output /tmp/observations` 可检查图像方向、通道、时间戳和帧率。

同一个会话的分步命令应使用一致的 `--profile` 和 `--seed`（默认 42）。在批处理模式可对同一个起点运行以下两次独立评分，结果中的 `summary.json` 会记录模式和种子。种子固定环境采样参数，物理时序和模型输出仍可能变化。

```bash
for mode in realistic randomized; do
  bash scripts/start_diff_exec.sh --env unity --unity-project "$project" --editor-mode batch \
    --profile "$mode" --seed 42 --case office_002 --results .simulation/evaluations
done
```

### 可选的第一视角神经渲染对比

普通预览无需神经渲染依赖。若宿主机已有可运行的 Edinburgh-DLSS 实验环境（`python-nr`、Legacy71 FP8 权重、CUDA 扩展和 `bin/resolve.so`），在仿真运行时另开终端执行

```bash
python3 simulation/scripts/viewer.py --port 8765 --nr-port 8766
```

若使用独立容器，给 Viewer 添加同一个 `--container`。可用 `--nr-runtime` 指向另一处 `python-nr`。在[本机对比页](http://127.0.0.1:8766/)点击「冻结对比」，切换原图、1–4 次社区 DLSS-NR 或「提亮柔化 + 1 次」。最后一档先提升暗部和饱和度、轻微平滑后再推理。对比页每次刷新计算所有档位，Hz 显示源相机频率。Ctrl+C 关闭这两个预览，不会停止仿真。

`python3 simulation/scripts/viewer.py --port 8766 --snapshot .simulation/nr-sample` 保存一组新采集的同帧图和状态，目标目录须尚不存在。前四档文件按推理次数编号，`nr-5` 是提亮柔化加单次。普通预览使用基线 JPEG 或新版 RGB8 的无损 PNG。模型仅在宿主机处理 RGB，不向 ROS 写入，不调用官方 NGX，也未使用深度、运动矢量或历史帧。多次处理可能引入偏色和假纹理。

### 自定义通信端口

以下示例将 ROS Master 和 ROS-TCP-Endpoint 分别设为 `11331` 和 `10031`。默认值为 `11311` 和 `10000`。如需长期使用，可将端口写入 `docker/.env.unity` 的 `ROS_MASTER_PORT` 和 `TCP_PORT`。

```bash
bash scripts/start_diff_exec.sh --env unity --scene office --master-port 11331 --tcp-port 10031 --dry-run
bash scripts/start_diff_exec.sh --env unity --scene office --master-port 11331 --tcp-port 10031 --doctor
bash scripts/start_diff_exec.sh --env unity --scene office --master-port 11331 --tcp-port 10031
```

启动器将 `-diffVlnTcpPort 10031` 传给 Editor。分步启动和检查观测时也需要使用相同的两项端口。Viewer 默认从运行中的后端读取端口，在另一终端执行 `python3 simulation/scripts/viewer.py --port 8766` 即可更换网页端口。若手动传入 `--master-port`、`--tcp-port` 或 `--container`，请与后端保持一致。

退出交互会话后，可在同一对端口上运行精装木屋的第一个样例。单例启动器会将两项端口传给独立评分程序。

```bash
bash scripts/start_diff_exec.sh --env unity --editor-mode batch --case timber_house_001 --master-port 11331 --tcp-port 10031
```

## 3. 分步骤启动

终端 A（保持运行）：

```bash
bash scripts/start_simulation.sh --env unity --scene office --with-unity
```

仅在传入 `--with-unity` 时，后端入口才会打开 Editor、进入对应场景 Play 并检查观测。默认显示 GUI 窗口，添加 `--editor-mode batch` 可无窗口运行。省略 `--with-unity` 时只启动后端，需要另行启动 Unity Play 才有观测。

终端 B（模型服务先启动，保持运行）：

```bash
bash scripts/run_exec_runtime_release.sh --env unity --scene office
```

该命令对应 `launch.py --component vln`，先验证真实观测，再启动导航主控和规划器适配器。看到 `READY: vln` 后，在终端 C 执行：

```bash
bash scripts/run_exec_runtime_release.sh --env unity --scene office --terminal
```

三个终端使用同一场景，不能在现有任务运行时直接切换场景。结束时先输入 `/stop`，等待停止确认，然后退出交互终端、导航主控和后端。终端 A 的后端退出时会关闭由 `--with-unity` 启动的 Editor，GUI 和 batch 模式均适用。

辅助命令：

```bash
# 仅显示启动计划，不启动任何组件
bash scripts/start_diff_exec.sh --env unity --scene office --dry-run
# 查看本 checkout 管理的组件
bash scripts/start_simulation.sh --status
# 检查真实观测与地图
python3 simulation/scripts/launch.py --component check --scene office
# 停止本会话的组件并关闭它启动的 Editor，保留日志和卷
bash scripts/start_simulation.sh --stop
```

`scripts/start_simulation.sh` 启动后端，`scripts/run_exec_runtime_release.sh` 启动导航，`scripts/start_diff_exec.sh` 启动完整仿真。

## 4. 修改与重新编译

源码挂载到容器 `/workspace`，构建产物写入当前 checkout 专属的 `/build` 卷。首次空构建卷使用镜像预编译产物 `/opt/diff-exec`。

修改 C++、容器内安装的 ROS Python 节点或 launch 文件后，停止仿真后端和导航主控，再执行：

```bash
python3 simulation/scripts/launch.py --component build
```

预编译开发镜像自带固定导航依赖副本；本地尚未准备依赖时，构建脚本会复制该副本到忽略目录 `.simulation/deps`，不需要重复联网获取。成功编译后会写完成标记，默认 `auto` 改用 `/build/install`。构建失败时不写成功标记。

重启后生效，不需要重新构建 Docker。可以通过 `--install prebuilt` 临时选择镜像产物，或 `--install local` 明确要求本地已完成构建的产物。三个组件应使用相同模式，不要混用消息或二进制版本。

修改 Unity 接入代码后，需要同步到工程的 `Assets/DiffExecSimulation`，等待 C# 编译。不要覆盖用户自己修改的场景，GT 绑定固定场景/资产版本。

## 5. 排错与停止边界

| 提示 | 处理 |
|---|---|
| `Port … already occupied` | 先确认是否已有自己的后端；不会自动杀死占用端口的其他 ROS 进程 |
| `Active scene is ...` | 停止旧场景，再用同一参数启动全部组件 |
| `Model unavailable` | 检查 `MODEL_URL` 和模型健康接口；导航主控不会悄悄切换模型端口 |
| `Project already open outside this launcher` | 请正常关闭占用该工程的 Editor，或继续使用分步骤方式。启动器在打开 Editor 和执行 `--stop` 时会自动清理确认无主的 `Temp/UnityLockfile`。`--doctor` 只检查，不删除文件。 |
| 观测/地图超时 | 确认正确场景已进入 Play，ROSConnection 指向本机 `TCP_PORT`（默认 10000），查看 sim.log 与 Unity Console |
| `Image tag was rebuilt` | 使用新的 `--container` 名称，不会在旧容器中假装使用新镜像 |
| 飞行中反馈故障 | GUI 模式下，五路反馈均正常、飞机悬停稳定且 planner 已停发指令超过 0.5 秒，这三个条件连续满足 1 秒后自动恢复连接。batch 模式仍需[手动复位](README.md#4-分步启动与停止)。两种模式都需重新提交任务。 |

宿主机日志位于 `.simulation/sessions/<容器名>/`：`sim.log`、`vln.log`、`unity-editor.log`、`model.log`。ROS 日志位于容器 `/logs/ros`。
命令行参数优先于环境变量，环境变量优先于配置文件；仿真模型默认端口为 2231。

不会自动删除容器卷、重写系统代理或 NTP，不会关闭其他 checkout、k3s 或其他 ROS 栈。仿真 master 使用按单调时钟推进的 `/clock`，隔离宿主机实时时钟跳变；退出 Unity Play 后该时钟仍推进，因此真实图像/点云/心跳断流依然触发原有超时和锁定，不会把暂停伪装成健康。图形性能不足和实际传感器中断仍可能导致失败。

Endpoint 的固定源码副本包含一个接入补丁：相同类型、队列与 latch 配置的重复发布者注册复用原连接，避免连接器建连时的重复注册打断 TCPROS 握手。更改配置仍会重新注册，依赖准备脚本和校验清单记录此补丁。

曾测试 `QueuePlayerLoopUpdate`，仍无法解除此 Editor 的后台降频，未将该办法保留为解决方案。显式选择 `batch` 时保留渲染，未使用 `-nographics`，不通过放宽观测超时绕过低帧率。

## 6. 维护者构建与工程发布

本节供维护者使用，普通用户应获取预构建镜像。

```bash
SIMULATION_IMAGE=diff-exec-simulation:developer bash simulation/scripts/build_image.sh
```

自行构建的测试镜像使用 `:developer` 标签，请在本地配置中设置相同的 `SIMULATION_IMAGE`，避免覆盖发行镜像。脚本会准备缺失的依赖，并检查现有依赖的版本。网络受限时可指定 `UBUNTU_MIRROR`。制作工程前应准备配套的 Inventory、Museum、Park 和 THIRD_PARTY 目录。

工程制作分为“准备副本 → 无旧 Library 首次导入 → GT 指纹核对 → 打包”：

```bash
python3 simulation/scripts/prepare_unity_release.py --project /原工程/项目目录 --output /发布目录/Diff-Exec-Unity-Project --embed-git-packages
/你的/Editor/Unity -batchmode -quit -force-vulkan \
  -projectPath /发布目录/Diff-Exec-Unity-Project \
  -executeMethod DiffExecReleaseCheck.Validate \
  -diffVlnReport /发布目录/import-report -logFile /发布目录/import.log
python3 simulation/scripts/package_unity_release.py --project /发布目录/Diff-Exec-Unity-Project \
  --report /发布目录/import-report --output /发布目录/Diff-Exec-Unity-Project-v1.1.zip
```

打包器纳入 Assets、Packages、ProjectSettings、第三方声明和版本校验信息，保留 `.meta`，排除 Library、Temp、日志和用户设置。Git 包固定为当前 lock 记录的提交，并从维护者已经解析的同提交包快照嵌入，逐文件记录哈希与上游声明；不是复制整个 Library。打包器保留工程中已有的 3DGS 包，不会自动下载缺失的高斯场景。
三场景与 100 例 GT 指纹不一致时拒绝打包，不通过删除检查掩盖差异。下载地址、资产分发范围与第三方声明需要维护者在公开发布前确认；本地生成压缩包不等于已对外发布。
