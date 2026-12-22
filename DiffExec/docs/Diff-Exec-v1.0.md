# Diff-Exec v1.0 用户手册

**适用范围**　本文介绍 Diff-Exec 无人机视觉语言导航仿真系统的安装、配置、操作与评测方法，适用于首次使用本系统的用户、实验人员及开发人员。全部操作均在本机仿真环境中进行。

**版本说明**　v1.0 内部试用版，修订日期为 2026 年 12 月 13 日。基础工程包含三个场景，配套样例集为 GT v3。安装文件尚未公开，部署前应取得同一版本的配套文件。

**使用当前分支**　本手册以 `~/Diff-Exec-v1.0/Diff-Exec` 表示源码根目录。使用 `open-diff-exec-open-planner-cleaned` 时，请将示例路径换成当前仓库的实际路径。下文的环境、镜像和飞行实测数据来自 v1.0 配套包。当前分支的仿真构建和测试步骤见[仿真说明](../simulation/README.md)。

`scripts/start_diff_exec.sh` 和 `scripts/run_exec_runtime_release.sh` 仅在显式指定 `--env unity` 或 `--env=unity` 时进入仿真。省略该参数进入[生产流程](../README.md#构建与启动)，生产模型默认端口为 `2230`。仿真模型使用独立的 `2231` 端口。

**阅读指引**

- **首次使用**　阅读第 1 章了解系统与场景，按第 2、3 章准备文件并完成部署，在第 4 章完成首次仿真。
- **日常运行**　已部署的系统可从第 4.7 节启动或切换场景。停止与退出见第 4.6 节。
- **实验与评测**　第 5 章介绍固定样例和评分方法。仅分析已有数据时，可直接阅读第 1 章与第 5.4 节，无需安装仿真软件。
- **维护与开发**　第 6.1～6.4 节用于排查故障和导出日志。第 6.5、6.6 节供二次开发时查阅。

## 第 1 章 系统概述

### 1.1 系统功能与组成

视觉语言导航（Vision-and-Language Navigation，VLN）是指移动平台根据自然语言指令和视觉观测，在环境中确定目标并完成移动的过程。Diff-Exec 以仿真无人机为载体，支持视觉问答、原地旋转、定距平移和物体导航。

以“移动到正前方的书柜前 1 米处”为例，系统根据相机图像识别书柜，结合距离观测估计目标位置，再规划并执行运动轨迹。实验结果可通过相机图像、位置、航向及轨迹记录进行分析。

**系统组成**

- **仿真环境**　Unity 工程包含场景资源和仿真程序。Unity Editor 在宿主机上加载工程，生成相机图像和距离观测。宿主机指运行本系统的 Ubuntu 计算机。
- **模型服务**　宿主机上的 llama.cpp 加载语言模型和视觉投影文件。视觉投影将图像特征转换为模型可处理的输入。模型服务负责图像问答与指令解析。
- **任务执行与运动控制**　Docker 镜像包含预装程序，容器是基于镜像创建的运行环境。容器内的机器人操作系统（ROS）负责组件通信。Diff-Exec 导航主控通过状态机推进任务，按需调用模型解析指令和定位目标，Diff-Planner 负责路径规划，SO3 控制器与动力学模型更新无人机的运动状态。宿主机无需单独安装 ROS。

**适用限制**　本版 100 条固定样例均采用单条指令。其中 73 条为物体导航，目标在起始图像中可见，未覆盖跨房间搜索、长程探索或目标初始不可见的任务。系统采用三维网格场景，依据场景几何生成距离观测，未实现完整的接触碰撞求解。目标识别、距离估计和最终停靠位置均可能存在误差。实验结论仅适用于对应的仿真条件。

### 1.2 视觉观测与位姿

位姿由位置和姿态组成。本手册使用 X、Y 表示水平位置，Z 表示高度，单位为米。航向角表示无人机在水平面内的朝向，单位为度。俯视图中，+X 向右，+Y 向上。航向 0° 指向 +X，逆时针左转为正。例如航向从 179° 左转至 −179° 时，实际转角为 2°。图 1-1 和图 1-2 取自同一次办公室场景实验。

![图 1-1　Office 场景原地旋转前的相机图像](assets/office-before.jpg)

![图 1-2　Office 场景向左旋转 20° 后的相机图像](assets/office-left.jpg)

**结果分析**　旋转后，书架在图像中向右偏移，左侧玻璃门的可见范围增大。两次位置读数均约为 (−5.20, 9.00, 1.80) 米，航向角由 −125.92° 增至 −105.97°，变化量约为 19.95°。结合位置和航向读数，可以确认无人机在原位置附近完成了左转。操作步骤见第 4.4 节。

### 1.3 基础场景与参考数据

基础工程包含以下三个场景。场景标识用于启动命令，样例编号用于检索固定起点及参考数据。

| 场景 | 场景标识 | 默认起点对应的样例 | 主要观测对象 |
|---|---|---|---|
| 办公室 Office | office | office_002 | 书架、玻璃门 |
| 室外街区 Neighborhood | neighborhood | neighborhood_002 | 道路、灰色汽车 |
| 精装木屋 TimberHouse | timber_house | timber_house_001 | 蓝色沙发、靠垫 |

![图 1-3　Neighborhood 场景默认起点的相机图像](assets/neighborhood.jpg)

**参考数据**　参考标注（Ground Truth，GT）给出样例的目标、参考答案或判定条件。本地文档站提供三个基础场景的 GT 参考视频。视频沿预先标注的路线渲染，用于说明起点、目标及参考路径。算法运行结果应以独立评测记录为准，详见第 5 章。

### 1.4 终端分工与操作约定

本手册以 A、B、C 区分三个终端窗口。按 Ctrl+Alt+T 可新建 Ubuntu 系统终端。完成第 2、3 章的环境配置后，按以下分工运行系统。

1. **终端 A　模型服务**　服务启动后显示 `listening on http://127.0.0.1:2231`。仿真期间保持该进程运行。
2. **终端 B　仿真与交互**　启动仿真后，等待 `Diff-Exec>` 提示符出现，再输入中文指令或 `/status`。默认起点为悬停状态，无需另行执行起飞指令。
3. **终端 C　实时预览**　启动预览服务后，通过本机浏览器查看图像、位置和航向。Unity 默认显示 Editor 窗口。关闭预览服务不影响仿真进程。

**停止操作**　在终端 B 输入 `/stop`，确认停止提示和画面稳定后再输入 `/quit`。详细退出顺序见第 4.6 节。若交互终端不可用，参见第 6.3 节。

### 1.5 场景版本与工程兼容性

v1.0 是系统版本，v3 是本批样例的数据版本。旧版木屋与精装木屋的启动参数相同，评测前请核对工程版本。

**精装木屋**　三场景工程使用 `timber_house`。图 1-4 为样例 `timber_house_001` 的起始图像。蓝色沙发后方设有山景挂画，前方为木质茶几。

![图 1-4　精装木屋样例 001 的起始视角](assets/timber-detailed.jpg)

**工业厂房**　场景标识为 `industrial_factory`，仅在独立扩展工程中提供。可通过回放观察橙色机械臂、传送线与操作台之间的遮挡关系。

![图 1-5　工业厂房起始视角及机械臂工作区](assets/factory.jpg)

文档站的扩展工程回放使用 `timber_house_detailed` 和 `industrial_factory`。这两个标识不适用于本手册的三场景工程。

## 第 2 章 运行环境与安装准备

部署前应先核对计算机配置和可用空间，再准备安装文件。完成本章后，源码、Unity 工程和模型文件应位于同一安装目录下。

### 2.1 硬件与软件环境

本版本已在 **Ubuntu 26.04.1 LTS 桌面版、x86_64 架构、NVIDIA GPU 与 CUDA** 环境下验证。Ubuntu 20.04 及以上的其他版本尚待逐版验证。部署时需具备本机图形桌面、软件安装权限及访问 Unity 授权和软件包服务的网络条件。

**表 2-1　参考测试环境**

| 项目 | 实测配置 |
|---|---|
| 显卡与驱动 | NVIDIA RTX 5060 Laptop，显存 8151 MiB，驱动 595.112.07 |
| 内存与渲染 | 系统内存约 29 GiB，Unity 使用集成显卡渲染 |
| 编译工具 | CUDA Toolkit 13.5（nvcc 13.5.79）、GCC 15.2、CMake 4.2.3 |
| 运行软件 | Python 3.14.4、Docker Engine 29.10.2、Unity Editor 2022.3.60f1c1 |

参考模型完成图像问答后，模型进程占用约 3.2 GiB 显存。该值仅反映本次测试的进程占用。系统最低配置及峰值资源需求尚未测定。

**存储空间**　含 Editor 在内的首次下载量约 12 GB。实测工程导入后约 14 GiB，Editor 约 7.1 GiB，两份权重合计约 2.5 GiB，开发镜像展开后约 5.48 GB。建议为下载、解压、编译及缓存预留 **至少 50 GB**。Docker 数据目录位于其他分区时，需单独检查该分区。驱动、CUDA、Hub 及后续开发构建另需空间。

### 2.2 系统信息检查

在 Ubuntu 桌面按 Ctrl+Alt+T 打开系统终端。使用 Ctrl+Shift+V 粘贴命令，按 Enter 执行。复制时仅选取命令内容。若出现错误，应先排除故障再继续。执行 `sudo` 时，终端默认不显示输入的密码字符。

```bash
cat /etc/os-release | grep PRETTY_NAME
uname -m
echo "$DISPLAY"
df -h "$HOME" /var/lib
free -h
nvidia-smi
```

**检查要求**　系统架构应为 `x86_64`，`DISPLAY` 应返回非空的显示地址，`nvidia-smi` 应列出 NVIDIA 显卡及驱动信息。检查主目录和 Docker 数据分区的可用空间。

若显示地址为空，应在本机图形桌面中重新打开终端。`aarch64` 架构无法直接使用本版本的 x86_64 镜像。若显卡查询失败，请参照 [NVIDIA Ubuntu 驱动指南](https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/ubuntu.html) 检查驱动，重启后复查。

### 2.3 基础工具安装与 CUDA 检查

在系统终端安装基础工具，并检查 CMake、C++ 编译器和 CUDA 编译器的版本。

```bash
sudo apt-get update
sudo apt-get install -y git python3 curl less unzip xz-utils build-essential cmake libssl-dev patchelf
cmake --version
g++ --version
if command -v nvcc >/dev/null; then nvcc --version; else /usr/local/cuda/bin/nvcc --version; fi
```

`nvidia-smi` 所列 CUDA 版本反映驱动的支持能力。CUDA Toolkit 的安装情况应通过 `nvcc --version` 核实。若未找到 `nvcc`，请参照 [NVIDIA CUDA Toolkit 安装指南](https://docs.nvidia.com/cuda/cuda-installation-guide-linux/) 选择与系统、显卡、驱动和编译器兼容的版本，安装后重新打开终端验证。

**完成条件**　显卡查询正常，`cmake`、`g++` 和 `nvcc` 均可输出版本信息。本次试装使用已配置驱动及图形环境的计算机，未覆盖空白系统的全部安装过程。

### 2.4 安装目录与文件清单

默认安装目录为 `~/Diff-Exec-v1.0`。`~` 和 `$HOME` 均表示当前用户的主目录。首次部署应使用独立的空目录，避免覆盖已有工程和配置。

```bash
mkdir -p "$HOME/Diff-Exec-v1.0"/{downloads,models/qwen3.5-2b,results}
cd "$HOME/Diff-Exec-v1.0/downloads"
pwd
```

将表 2-2 中标为“必需”的七项文件复制到 `downloads` 目录，保留原文件名。六个安装文件合计约 7.78 GB，另附一份校验表。ModelScope 公开下载地址尚未开放。

**表 2-2　v1.0 安装文件**

| 文件 | 用途及大小 | 要求 |
|---|---|---|
| Diff-Exec-source-v1.0.tar.gz | 源码、脚本和样例，约 10 MB | 必需 |
| diff-exec-developer-v1.0.tar.gz | 预编译开发镜像，约 1.04 GB | 必需 |
| Diff-Exec-Unity-Project-v1.0.zip | 基础场景工程，约 4.01 GB | 必需 |
| llama-d4adfb4.git.tar.gz | 模型服务源码，约 41 MB | 必需 |
| Qwen3.5-2B-Q8_0.gguf | 语言模型权重，约 2.01 GB | 必需 |
| mmproj-BF16.gguf | 视觉投影文件，约 671 MB | 必需 |
| SHA256SUMS-install | 安装文件校验表 | 必需 |
| diff-exec-examples-v3.zip | 独立样例包，约 8 MB | 可选 |

Unity Editor 需从官方渠道单独获取，详见第 3.2 节。源码包已包含样例。为保证版本一致，本手册使用固定源码归档。[上游开发分支](https://github.com/zhywwyzh/DiffExec/tree/open-diff-exec-open-planner)的公开访问状态尚待确认。

### 2.5 文件完整性校验与解压

在系统终端执行以下命令，按照校验表逐项比对文件的 SHA256 摘要。

```bash
cd "$HOME/Diff-Exec-v1.0/downloads"
sha256sum -c SHA256SUMS-install
```

六个文件均应显示 `OK` 或“成功”。如出现 `FAILED`，请核对文件名和版本，重新获取对应文件并复查。全部通过后执行以下命令。开发镜像保留压缩格式，在第 3.1 节中导入。

**已有源码工作区**　使用 cleaned 分支时跳过下方第一个 `tar` 命令，保持现有工作区独立。末行的 `Diff-Exec/` 改为当前源码路径。模型脚本默认从源码的父目录寻找权重和 llama.cpp。若两者位于以下示例的解压目录，请在编译和启动模型的终端中设置 `export DIFF_EXEC_ROOT="$HOME/Diff-Exec-v1.0"`。Unity 路径可按第 3.6 节单独设置。

```bash
cd "$HOME/Diff-Exec-v1.0"
tar -xzf downloads/Diff-Exec-source-v1.0.tar.gz
unzip -q downloads/Diff-Exec-Unity-Project-v1.0.zip
tar -xzf downloads/llama-d4adfb4.git.tar.gz
cp -i downloads/Qwen3.5-2B-Q8_0.gguf downloads/mmproj-BF16.gguf models/qwen3.5-2b/
ls Diff-Exec/scripts/start_diff_exec.sh Diff-Exec-Unity-Project/ProjectSettings/ProjectVersion.txt
```

末行命令应列出启动脚本和工程版本文件。若路径不存在，检查解压目录是否重复嵌套。完成第 3.2～3.4 节后的目录结构如下。

```text
~/Diff-Exec-v1.0/
├── Diff-Exec/                    源码根目录及脚本工作目录
├── Diff-Exec-Unity-Project/      工程根目录，包含 Assets、Packages、ProjectSettings
├── Unity/Editor/Unity           第 3.2 节安装的可执行文件
├── llama-d4adfb4.git/           本地源码镜像
├── llama.cpp/                   第 3.4 节自动生成
├── models/qwen3.5-2b/           模型权重和视觉投影
├── downloads/                   安装文件
└── results/                     截图、日志或评分结果
```

## 第 3 章 系统部署与验证

依次导入开发镜像、安装 Unity、启动模型服务并检查仿真配置。已有可用 Docker 服务时，可跳过 Docker Engine 安装。第 3.6 节检查通过后再启动仿真。

### 3.1 Docker 安装与镜像导入

**检查服务**

使用普通用户账户执行以下命令。尚未安装 Docker Engine 时，按下文完成安装。

```bash
docker version
docker info --format '{{.DockerRootDir}}'
```

若输出同时包含 Client 和 Server 版本，且第二条命令返回数据目录，可直接转至本节“导入并验证开发镜像”。若仅显示 Client 或提示权限不足，参见第 6.1 节。

**安装 Docker Engine**

安装方法参见 [Docker 官方 Ubuntu 安装说明](https://docs.docker.com/engine/install/ubuntu/)。在新安装的 Ubuntu 26.04.1 上，也可使用项目提供的安装脚本。执行前请检查脚本内容。已有容器服务或存在软件包冲突时，应先与系统管理员确认。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
less simulation/scripts/install_docker_host.sh
```

按 `q` 退出查看。脚本将添加 Docker 软件源、安装服务并把当前用户加入 `docker` 组。该组具有较高的系统权限，仅应授予可信账户。本分支的安装脚本未设置 `DOCKER_SETUP_PROXY` 时使用 `http://127.0.0.1:7890`。请根据实际环境填写代理地址。下面的命令显式清空该变量，适用于直接联网的主机。上游安装验证尚未覆盖 Ubuntu 20.04。

```bash
sudo env DOCKER_SETUP_PROXY= bash simulation/scripts/install_docker_host.sh
```

保存当前工作，注销桌面并重新登录。使用普通用户账户重新执行本节开头的两条检查命令。后续项目启动命令无需添加 `sudo`。

**导入并验证开发镜像**

```bash
cd "$HOME/Diff-Exec-v1.0"
docker load -i downloads/diff-exec-developer-v1.0.tar.gz
docker image inspect diff-exec-simulation:developer-v1.0-gt3 --format '{{.Id}}'
```

**预期结果**　导入完成后显示 `Loaded image: diff-exec-simulation:developer-v1.0-gt3`。上游配套镜像 ID 为 `sha256:202ee05b63cece273814b3ac0ad7f646ddbb8b608f5b5d3ec493fd335cf6ac48`。镜像 ID 和第 2 章的归档文件摘要分别用于核对镜像内容与压缩文件。

第 4.1 节的启动脚本将自动创建开发容器并挂载源码。当前源码使用 `diff_exec_fsm` 和 `exec.launch`。若镜像里的预编译程序仍用旧名称，请在完成环境配置后按[第 6.5 节](#65-开发配置与重新编译)重新编译，并使用 `--install local` 启动各组件。

### 3.2 Unity Editor 安装与兼容性检查

**安装与版本校验**

从 [Unity 官方版本页](https://unity.cn/tuanjie/releases?u_release_type=lts) 选择 **2022.3.60f1c1、Linux、Editor**，或下载[对应版本的官方安装包](https://download.unitychina.cn/download_unity/469b28c2de88/LinuxEditorInstaller/Unity-2022.3.60f1c1.tar.xz)。版本号应包含末尾的 `c1`。将文件保存为 `downloads/Unity-2022.3.60f1c1.tar.xz`，执行以下校验命令。

```bash
cd "$HOME/Diff-Exec-v1.0/downloads"
echo 'bc3ff8167452a6007e5a6b8612ddbb3081e1134227ecdbe964e73f1c7f2ea908  Unity-2022.3.60f1c1.tar.xz' | sha256sum -c -
```

校验通过后，在用户目录中解压并检查 Editor。解压期间终端可能暂时无输出。

**注意**　若安装目录 `~/Diff-Exec-v1.0/Unity` 已存在，应跳过创建目录和解压操作，直接进入源码目录执行下方的 `check` 命令。核对版本后再决定是否另行安装。

```bash
cd "$HOME/Diff-Exec-v1.0"
mkdir Unity
tar -xJf downloads/Unity-2022.3.60f1c1.tar.xz -C Unity
cd Diff-Exec
bash simulation/scripts/editor_compat.sh check "$HOME/Diff-Exec-v1.0/Unity/Editor/Unity"
```

**预期结果**　输出版本号 `2022.3.60f1c1` 后，按第 3.3 节导入工程。

**缺少 libxml2.so.2 时的处理**

仅在检查结果提示缺少 `libxml2.so.2` 时执行以下兼容性处理。确认第 3.1 节的镜像验证已通过，且目标文件位于当前用户独立安装的 Editor 目录。关闭 Editor 后执行以下命令。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash simulation/scripts/editor_compat.sh apply "$HOME/Diff-Exec-v1.0/Unity/Editor/Unity"
bash simulation/scripts/editor_compat.sh check "$HOME/Diff-Exec-v1.0/Unity/Editor/Unity"
```

脚本从开发镜像提取三个依赖库，在指定 Editor 目录中安装并记录来源和校验值。系统库保持原状。若仍有依赖缺失，按第 6.4 节保存完整错误信息。撤销操作时，先关闭 Editor，将第一条脚本命令中的 `apply` 改为 `undo` 后单独执行。

### 3.3 Unity Hub 配置与工程导入

Unity Hub 用于管理 Editor 版本、工程和许可证。工程包不包含 Editor 或个人许可证。

1. 安装并打开 [Unity Hub](https://unity.com/download)。登录 Unity 账户，在许可证管理页面按所持授权完成激活。
2. 在 **Installs（安装）** 页面选择 **Locate（定位）**，按[官方添加 Editor 说明](https://docs.unity.com/en-us/hub/add-editor)选择可执行文件 `~/Diff-Exec-v1.0/Unity/Editor/Unity`。
3. 打开 **Projects（项目）** 页面，选择从磁盘添加现有项目。选择 `Diff-Exec-Unity-Project` 工程根目录，该目录应直接包含 `Assets`、`Packages` 和 `ProjectSettings`。
4. 确认工程使用 `2022.3.60f1c1`，打开工程并等待资源导入和脚本编译完成。如出现升级提示，取消操作并复核 Editor 版本，避免改变工程格式。
5. 检查 Console 中是否存在阻止编译的错误。确认工程加载完成后，从菜单正常退出 Editor，等待工程锁释放。Hub 可保持运行。

**首次导入说明**　工程内置四个 Git 依赖，首次加载仍可能需要访问 Unity 包注册服务。在已激活且具有全局缓存的测试机上，两次不含原 `Library` 目录的工程导入分别耗时约 205 秒和 151 秒。实际耗时受网络和缓存状态影响。

**完成条件**　工程已成功导入，脚本编译通过，Editor 已退出。后续由启动脚本加载工程，无需手动进入 Play 模式或构建 Player。

### 3.4 模型服务编译与启动

**编译 llama.cpp**

模型服务在宿主机上运行。完成第 2 章的源码解压和权重配置后，在终端 A 编译服务程序。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash simulation/model/setup.sh
```

脚本优先读取与 `Diff-Exec` 同级的 `llama-d4adfb4.git`。若该目录不存在，脚本将尝试从 [llama.cpp 固定提交](https://github.com/ggml-org/llama.cpp/tree/d4adfb478e8f217a971686ed37a8cedd7c9cc7dd) 获取源码。脚本创建 `llama.cpp` 目录，检测显卡架构并使用 CUDA 构建 `llama-server`。运行时需要同目录下的动态库，应保留完整的构建目录。

**预期结果**　终端显示 `Built target llama-server` 及版本信息。测试机使用 4 个并行任务首次编译约需 19 分钟。CUDA 编译阶段的进度显示可能较长时间不变。若内存不足，可在当前编译进程结束后执行 `BUILD_JOBS=2 bash simulation/model/setup.sh` 降低并行度。相关诊断见第 6.2 节。

**加载模型并启动服务**

在终端 A 启动模型服务，后续运行期间保持该终端开启。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash simulation/model/start.sh
```

服务加载 Qwen3.5-2B Q8_0 权重和 BF16 视觉投影，模型别名为 `qwen35-2b`。两份文件校验通过后，终端应显示 `listening on http://127.0.0.1:2231`。服务默认仅监听本机地址。

### 3.5 模型接口与图像问答验证

新建终端 B，依次验证 HTTP 接口及模型名称、指定格式的工具调用和图像问答。图像问答使用 `office_027` 的起始帧，参考图见第 5.4 节。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
python3 simulation/model/check.py
```

**参考输出**

```text
[通过] HTTP 与模型名称 ['qwen35-2b']
[通过] 工具调用 get_label(17)
[通过] 收到图片回答 书籍
[通过] office_027 参考答案匹配
```

“书”“书本”“图书”也属于该样例的有效答案。若已收到回答但参考答案匹配失败，应分别检查模型输出和标注。接口连通仅说明服务可响应请求。本项检查使用本地图像，不启动仿真或发送运动指令。

### 3.6 仿真参数配置与启动前检查

**生成配置文件**

在终端 B 执行以下命令。脚本按第 2 章的目录结构生成 `docker/.env.unity`。若文件已存在，脚本将报错并保留已有内容，此时直接核对配置即可。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
python3 simulation/scripts/configure.py
```

采用自定义目录时，可在首次配置命令中使用 `--editor` 指定 Editor 可执行文件，使用 `--project` 指定工程根目录。修改已有配置时，可在文件管理器中按 Ctrl+H 显示隐藏文件。

**路径要求**　`UNITY_EDITOR` 和 `UNITY_PROJECT` 均应使用实际绝对路径。配置值中不得使用 `~`、`$HOME` 或示例占位符。

**Editor 模式**　默认配置为 `UNITY_EDITOR_MODE=gui`。一键启动时会打开 Editor 窗口。若已有配置仍指定 `batch`，请将该字段改为 `gui` 或在启动命令中传入 `--editor-mode gui`。使用 `--editor-mode batch` 可在无窗口的情况下渲染观测。切换模式前请先关闭该工程的 Editor。

**端口与会话**

| 用途 | 默认端口 | 配置项 | 命令行参数 |
|---|---:|---|---|
| ROS Master | 11311 | `ROS_MASTER_PORT` | `--master-port` |
| Unity 与 ROS-TCP-Endpoint | 10000 | `TCP_PORT` | `--tcp-port` |
| 仿真模型 | 2231 | `MODEL_URL` | `--model-url` |
| 本机预览网页 | 8765 | 由 Viewer 管理 | `viewer.py --port` |

启动器按命令行、环境变量、`docker/.env.unity`、默认值的顺序确定各项配置。ROS 与 TCP 端口须互不相同。若默认端口已占用，可在配置文件中设置 `ROS_MASTER_PORT=11331` 和 `TCP_PORT=10031`，也可在各条命令中显式传入同一对端口。以下命令只显示计划和执行预检。

```bash
bash scripts/start_diff_exec.sh --env unity --scene office --master-port 11331 --tcp-port 10031 --dry-run
bash scripts/start_diff_exec.sh --env unity --scene office --master-port 11331 --tcp-port 10031 --doctor
```

一键启动、分步运行、观测检查与单例评分应使用同一配置。由启动器打开的 Editor 会接收 `-diffVlnTcpPort`。自行启动 Editor 时须把桥接组件的端口设为相同的值。若另选模型端口，先以 `MODEL_PORT` 指定服务监听端口，再同步修改 `MODEL_URL` 中的端口和 `python3 simulation/model/check.py --port` 的参数，保留 URL 的 `/v1` 路径。

**执行启动前检查**

在终端 B 的源码根目录中执行启动前检查。

```bash
bash scripts/start_diff_exec.sh --env unity --scene office --doctor
```

**预期结果**　输出“启动前检查通过”。检查项包括 Docker、镜像、路径、版本、工程锁、桌面环境、端口和模型连接。`--dry-run` 仅显示启动计划。图像、距离观测和地图数据需在第 4.1 节启动仿真后验证。

如检查失败，优先处理首条 `[失败]` 记录，修正后重新执行 `--doctor`。

- `[失败] UNITY_PROJECT 与工程版本`　按第 3.3 节核对工程根目录和版本。路径错误也可能导致后续场景检查失败。
- `[失败] 模型健康接口`　确认终端 A 中的模型进程仍在运行，按第 3.5 节复查服务。
- `[失败] 工程锁`　关闭占用该工程的 Editor，等待进程完全退出。运行期间不得删除锁文件。

**路径复核**　在终端 B 中执行以下命令。若安装位置已变更，应将命令中的默认路径替换为实际路径。

```bash
realpath -e "$HOME/Diff-Exec-v1.0/Unity/Editor/Unity"
realpath -e "$HOME/Diff-Exec-v1.0/Diff-Exec-Unity-Project"
```

将两行输出分别填入 `UNITY_EDITOR=` 和 `UNITY_PROJECT=` 后，保留其他配置项并重新检查。

## 第 4 章 仿真运行与控制

首次运行按第 4.1～4.4 节完成启动、预览与基本运动验证。物体导航见第 4.5 节。完成实验后按第 4.6 节退出。

### 4.1 启动办公室仿真

**前提条件**　终端 A 中的模型服务已就绪，Unity 工程已关闭，第 3.6 节的检查通过。本节以 Office 场景为例，在终端 B 执行以下命令。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash scripts/start_diff_exec.sh --env unity --scene office
```

**启动状态**　启动日志依次给出以下状态信息。

1. `Model ready; existing service reused`　启动程序已连接终端 A 中的模型服务。
2. `Opening Unity office (gui)`　Unity 正在打开 Editor 窗口并加载 Office 场景。此时不得通过 Hub 重复打开该工程。
3. `PASS: fresh SO3`　状态信息、传感器观测及非空地图检查通过。
4. `All components ready`　组件初始化完成。出现 `Diff-Exec>` 提示符后，终端 B 进入交互模式。

首次加载场景可能需要数分钟。终端 B 进入交互模式后仅接收仿真指令。请另开终端执行 Ubuntu 命令。

**异常处理**　若长时间停留在 `Opening Unity`，检查 `unity-editor.log`。若已显示 `PASS` 但未出现交互提示符，检查 `vln.log`。日志位置见第 6.4 节。排查期间避免重复启动。

### 4.2 实时预览与数据保存

宿主机需支持 Linux `pidfd_open`，并使用 Python 3.9 或更高版本。新建终端 C，执行以下命令启动预览服务。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
python3 simulation/scripts/viewer.py
```

使用同一台计算机的浏览器访问[仿真实时预览](http://127.0.0.1:8765/)，并保持终端 C 运行。页面左侧为 640 × 480 像素的相机图像，右侧显示位置、航向和预览启动后记录的水平轨迹。预览页面仅用于监测，交互指令在终端 B 中输入。

Viewer 默认读取当前后端登记的场景与两项 ROS 通信端口。也可执行 `python3 simulation/scripts/viewer.py --master-port 11331 --tcp-port 10031 --port 8766` 显式指定。此时浏览器与 `--snapshot` 使用 `8766`。若启动时指定了容器名或安装模式，预览服务也应传入相同的 `--container` 或 `--install`。

通过页面左下方的刷新频率和图像时间确认数据正在更新。若数据中断，应先停止当前任务，按第 6.3 节排查。

**数据保存**　选择“保存当前画面”可保存图像。若需同时保存状态信息，在另一系统终端执行以下命令。每次执行均生成独立的结果目录。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
python3 simulation/scripts/viewer.py --snapshot "$HOME/Diff-Exec-v1.0/results/view-$(date +%Y%m%d-%H%M%S)"
```

`camera.jpg` 保存仿真相机帧，`state.json` 保存场景、时间戳、位姿、采样频率和轨迹。图像和位姿分别取自最近收到的两路消息，分析时应注意时间差。按终端 C 中的 Ctrl+C 可停止预览服务，主仿真继续运行。

### 4.3 状态查询与视觉问答

在终端 B 出现 `Diff-Exec>` 后逐条输入指令，输入内容不包含提示符。每项任务结束后再发送下一条指令。需中止任务时输入 `/stop`，等待软制动完成。

```text
/status
```

确认状态为“等待指令”“监控正常”后，输入图像问答指令。

```text
/chat 请用一句话描述当前画面。
```

**预期结果**　终端 B 输出当前画面的文字描述，无人机保持悬停。`/chat` 用于问答，运动指令应直接输入中文内容。实测回答包含书架、灰色柜子和玻璃窗，其中左侧玻璃门被识别为窗。识别结果应与对应时刻的相机图像核对。

### 4.4 原地旋转与定距平移

**原地旋转**

在 Office 默认起点输入以下指令，观察图像和航向变化。

```text
向左旋转20度
```

**预期结果**　终端显示“已完成”。书架向图像右侧移动，左侧玻璃门的可见范围增大。以下图像由第 4.2 节的预览工具在同一次实验中保存。

**转动前**　航向约为 −125.92°。

![图 4-1　Office 场景左转前的相机图像](assets/office-before.jpg)

**左转后**　航向约为 −105.97°。

![图 4-2　Office 场景左转后的相机图像](assets/office-left.jpg)

两次位置均约为 (−5.20, 9.00, 1.80) 米，航向变化量约为 19.95°，与原地左转 20° 的指令相符。实际读数可能存在小幅波动。

**恢复航向并平移**

完成左转后，依次执行右转、前进和后退指令。每次均应等待终端显示“已完成”。

```text
向右旋转20度
```

```text
向前移动0.2米
```

```text
向后移动0.2米
```

**结果分析**　右转后航向恢复至初始值附近。实测前进后位置约为 (−5.317, 8.838, 1.800) 米，水平位移约 0.20 米，后退后返回起点附近。前进方向由当前航向决定，X、Y 坐标可能同时变化。

短距离平移引起的图像变化较小，应结合水平轨迹和坐标读数判断运动结果，避免重复发送指令。图 4-3 为前进后、后退前的观测画面。

![图 4-3　沿当前航向前进约 0.20 米后的相机图像](assets/office-forward.jpg)

### 4.5 物体导航

仿真在 [exec.yaml](../simulation/config/exec.yaml) 中设置 `policy.vlm.grounding_mode: bbox_or_false`。模型在一次视觉请求中返回目标框或 `false`。只有显式配置 `two_stage` 才会分开请求可见性和目标框。协议要求和请求次数见[视觉定位说明](grounding-modes.md)。

**功能说明**　物体导航需要完成目标识别、距离估计、路径规划和运动控制。按第 4.6 节退出当前会话，再按第 4.7 节从 Office 默认起点启动。确认正前方书柜清晰可见后输入以下指令。

```text
移动到正前方的书柜前1米处
```

**判定依据**　检查无人机接近的物体、实际停靠距离及最终稳定状态。模型判断和停靠距离可能存在偏差。若目标错误或运动异常，立即输入 `/stop`，确认无人机停止。本例采用与固定样例 `office_002` 相同的指令。独立评分前应按第 4.6 节退出交互仿真，运行方法和判定条件见第 5.2、5.3 节。

### 4.6 停止任务与退出系统

1. 在终端 B 输入 `/stop`。“已发送紧急停止请求”表示请求已发出。等待“急停完成”“软制动已完成”或“已停止”，并确认画面稳定。
2. 若预览服务正在运行，在终端 C 按 Ctrl+C。随后在终端 B 输入 `/quit`，等待“本次管理的组件已退出”。若仍提示任务执行中，应先按提示确认停止。
3. 启动脚本将关闭由其启动的导航主控和仿真后端，保留容器、日志和数据卷。当前 cleaned 分支在会话结束或执行 `bash scripts/start_simulation.sh --stop` 时，也会关闭本会话启动的 GUI 或批处理 Editor。手动打开的 Editor 不受影响。终端 A 手动启动的模型服务独立运行。切换场景或执行第 5.2 节时应保留该服务。全部实验结束后，在终端 A 按 Ctrl+C 停止模型。

**退出状态检查**　终端 B 返回系统命令行后，执行以下命令。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash scripts/start_simulation.sh --status
```

当前分支正常退出后，`sim`、`vln` 和 `editor` 均应为 `null`。原版 v1.0 启动器在 GUI 模式下只退出 Play，此时 `editor` 仍显示为 `running`。外部模型运行期间，脚本返回的 `model` 仍可能为 `null`。交互任务状态应在运行期间通过 `/status` 查询。

### 4.7 重新启动与切换场景

已完成部署的环境无需重复安装或编译。若模型服务已停止，在终端 A 执行以下命令，等待服务监听 2231 端口。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash simulation/model/start.sh
```

在终端 B 切换至源码根目录，然后根据目标场景选择一条启动命令。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
```

**办公室 Office**

```bash
bash scripts/start_diff_exec.sh --env unity --scene office
```

**室外街区 Neighborhood**

```bash
bash scripts/start_diff_exec.sh --env unity --scene neighborhood
```

**精装木屋 TimberHouse**

```bash
bash scripts/start_diff_exec.sh --env unity --scene timber_house
```

切换场景前，按第 4.6 节结束当前仿真及预览，再启动新场景，按第 4.2 节恢复预览。场景和默认起点随启动参数改变。`timber_house` 加载精装木屋。默认起点与固定评测样例的起点可能不同。

## 第 5 章 样例评测与实验分析

本章以办公室场景的原地旋转为实测示例，并说明物体导航的判定条件。固定样例由程序设置起点并独立评分。离线实验见第 5.4 节。

### 5.1 样例集与完整性校验

GT v3 包含 100 条固定任务。按场景划分，Office 34 条、Neighborhood 33 条、TimberHouse 33 条。按任务类型划分，物体导航 73 条、视觉问答 9 条、原地旋转 9 条、定距平移 9 条。

**版本核对**　工程根目录 `diff-exec-project.json` 的 `gt_version` 应为 `diff-exec-examples-v3`。同时核对 `gt_data_sha256` 与[样例清单](../simulation/examples/manifest.json)中的 `data_sha256`。v3 保留 Office 和 Neighborhood 的 67 条样例，更新了精装木屋的 33 条样例。复现 v2 结果时需同时使用旧工程和旧样例。

`artifact_sha256` 记录 608 个冻结文件的原始字节摘要。[.gitattributes](../.gitattributes) 禁用样例 CSV 的文本换行转换。请保留文件原始编码和行尾。每个样例的 `ground_truth.json` 都记录了场景文件摘要 `scene_sha256` 和资源依赖指纹 `asset_dependency_hash`。

**离线浏览**　使用浏览器打开源码目录中的 `simulation/examples/index.html`。使用独立样例包时，解压后打开 `diff-exec-examples-v3/index.html`。应保留完整目录结构，以便索引加载起始图像。

**数据校验**　在系统终端中查询指定样例，并检查全部样例的完整性。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
python3 simulation/examples/run.py list --case office_029
python3 simulation/examples/run.py validate
```

查询应返回 `office_029 rotate 向左原地旋转90度`。校验结果应包含 `"cases": 100` 和 `"unique_start_positions": 100`。两项操作均不运行模型，校验结果不代表导航成功率。

**样例文件**　目录 `simulation/examples/cases/office_029/` 中，`start.jpg` 为起始帧，`case.json` 定义起点和指令，`ground_truth.json` 给出评测条件。该样例要求无人机从 −90° 左转至 0°，最终位置容差为 0.20 米，航向容差为 5°。

![图 5-1　固定样例 office_029 的起始图像](assets/office-029.jpg)

第 4.4 节使用默认起点，左转角度为 20°。固定样例具有独立起点和评测条件，直接在交互终端中输入相同指令无法生成该样例的独立评分。

物体导航样例的目标在起始图像中可见。`reference_path.csv` 提供经过几何检查的参考折线。该路径仅表示一种可行方案，不保证最短，实际运行轨迹另行记录。

### 5.2 单条样例运行与结果文件

**前提条件**　完成第 2、3 章的配置。若交互仿真正在运行，按第 4.6 节结束终端 B、C 中的服务，保留终端 A 的模型进程。单例评分要求批处理模式。若仍有 Editor 打开该工程，请先关闭该窗口。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash scripts/start_diff_exec.sh --env unity --editor-mode batch --case office_029
```

程序自动选择场景、加载工程、核对场景与资源指纹、设置起点、执行指令并检查轨迹。指纹是用于核对场景和资源版本的标识。运行过程中无需手动输入旋转指令。

**基线记录**　该办公室样例从 v2 沿用，以下为原工程实测。一次 `office_029` 实验耗时约 54 秒，输出 `RESULT office_029 True []`，独立评分为 1/1。每次实验均生成新的结果目录，路径为 `~/Diff-Exec-v1.0/results/office_029-时间戳/`。以终端输出的实际路径为准。

- `summary.json`　`attempted` 表示尝试次数，`passed` 表示通过次数。
- `office_029/evaluation.json`　`success` 为综合判定结果。若为 `false`，检查 `failed_checks` 或 `error`。
- 同一子目录中的 `start.jpg`、`episode.json`、`odometry.csv` 和 `geometry_audit.json` 分别保存起始图像、任务记录、实测位姿和几何检查结果。

“已完成”表示任务执行流程结束。样例是否通过，以独立评测结果为准。初始化失败时可能尚未生成评分文件，应检查首条错误信息。评测工具不会自动重试。

**物体导航复验**　如需复核第 4.5 节的书柜导航，在上述启动命令中将 `office_029` 替换为 `office_002`。进入本次结果目录的 `office_002/` 子目录，按第 5.3 节检查各项结果。本版未收录该导航样例的实测评分。

### 5.3 评测指标与结果判读

本次 `office_029` 的最终航向约为 0.19°，与目标航向 0° 的偏差约为 0.19°，在 5° 容差内。此次实验通过了起点、终点、稳定性、轨迹和几何等九项检查。该结果仅适用于本次旋转任务，尚未对全部 100 条样例执行算法评测。

**书柜导航的判定条件**　`office_002` 采用表 5-1 所列三项导航条件。距离基准为目标碰撞体的最近表面。碰撞体是仿真中表示物体几何边界的模型。同一参考终点到书柜中心约 2.11 米，到最近表面约 1.10 米。评分使用后者。这两个值取自参考路径，并非模型实测值。

**表 5-1　书柜导航的三项判定条件**

| 检查项 | 数据字段 | 允许范围 |
|---|---|---|
| 目标定位误差 | grounding_min_distance | 0～0.35 米 |
| 终点停靠距离 | target_distance_3d | 0.65～1.35 米 |
| 结束高度 | z | 1.22～2.00 米 |

前两项读取 `geometry_audit.json`，结束高度读取 `odometry.csv` 末行。缺少有效定位点时，定位检查不通过。三项均满足后，仍需检查起点、轨迹、活动范围、碰撞与停稳等条件。最终以 `evaluation.json` 的 `success` 为准。

**常见失败项**

- `episode_not_started` 或 `initialization`　检查启动日志和工程指纹，确认任务是否进入执行阶段。
- `correct_start_heading`　核对起点和场景是否匹配，按第 5.2 节重新初始化固定起点。
- `correct_final_heading`　核对最终航向与目标航向的偏差。`odometry.csv` 中的 `qx,qy,qz,qw` 为表示姿态的四元数，不能将 `qz` 直接作为航向角。可先查阅 `evaluation.json` 中的判定结果。
- `settled`　检查运行末段的运动记录，确认无人机是否稳定停止。保留本次结果及日志以供复核。

### 5.4 离线数据分析实验

以下四项实验可使用给定图像与数据独立完成。复现实验时，应注明数据来源，区分参考标注、教学假设和仿真实测。

**实验一　视觉问答与标注匹配**

![图 5-2　样例 office_027 的起始图像](assets/office-027.jpg)

**实验要求**　根据图 5-2 确定正前方架子上主要物品的类别，分析回答与参考标注的匹配关系。

**参考结果**　样例接受“书”“书籍”“书本”或“图书”。“书架”指承载物品的家具，与问题要求的物品类别不符。第 3.5 节使用此图验证模型，其视角与 Office 默认起点不同。

**实验二　水平位移计算**

**实验条件**　高度均为 1.80 米。起点、前进后和后退后的平面坐标依次为 (−5.20, 9.00)、(−5.3173, 8.8380) 和 (−5.20, 9.00)，单位为米。计算第一段位移与全程净位移的大小。

**计算方法**　平面位移大小为 √(ΔX² + ΔY²)。第一段坐标变化量为 −0.1173 米和 −0.1620 米，位移约为 0.20 米。最终位置接近起点，净位移接近零。净位移无法反映实际经过的路程。

**实验三　航向误差与综合判定**

**实验条件**　`office_029` 目标航向为 0°，容差为 5°。假设两次任务均显示“已完成”，最终航向分别为 3° 和 8°。判定两次实验的航向是否合格。

**参考结果**　第一次满足航向要求，第二次超出容差。综合判定还需检查位置、轨迹和稳定性等条件。以上数据为设定值，实际运行记录见第 5.3 节。

**实验四　物体导航停靠距离**

**实验要求**　以 `neighborhood_002` 和 `timber_house_001` 为例，确定无人机与目标物体之间的距离基准及合格范围。

**判定依据**　采用无人机位置至目标碰撞体表面的最短三维距离。距离基准的计算示例见第 5.3 节。两例目标距离均为 1 米，容差为 0.35 米，允许范围为 0.65～1.35 米。还需检查目标类别、高度、轨迹和停稳状态。

**实验记录**　注明场景、起点或样例编号、指令、数据来源、实测值、判定依据和实验限制。图像观察、假设数据与仿真实测结果应分别标注。

## 第 6 章 故障诊断与开发参考

根据最后一项成功的检查确定故障阶段。重新启动前按第 6.4 节导出日志。仅在需要修改或重新编译软件时使用第 6.5、6.6 节。

### 6.1 安装路径、Docker 与 Unity 故障

- **No such file or directory**　执行 `pwd` 检查工作目录。项目脚本应在 `~/Diff-Exec-v1.0/Diff-Exec` 中运行。按第 2.5 节核对路径层级和文件名大小写。
- **Docker permission denied / Cannot connect**　以普通用户执行 `docker version`。新安装后应重新登录。使用 `systemctl status docker` 查看服务状态，按 `q` 退出。权限问题由管理员处理，不应向所有用户开放 Docker 套接字。
- **镜像缺失或版本冲突**　按第 3.1 节核对镜像。若出现 `Container image differs` 或 `Image tag was rebuilt`，保留原容器及数据卷。结束旧会话后，可在启动、预检、预览及状态查询命令中统一指定新的容器名，例如 `--container diff-exec-test2`。
- **缺少 libxml2.so.2**　按第 3.2 节处理。若工程无法加载，应检查版本后缀 `c1`、账户激活状态、网络、软件包管理器及 Console 中的首条编译错误。
- **工程锁或 UnityLockfile**　关闭占用工程的 Editor，确认进程退出后重新执行第 3.6 节。仅打开 Hub 不代表工程已加载。Editor 运行期间不得删除锁文件。

### 6.2 模型编译与服务异常

- **未找到 nvcc**　按第 2.3 节核对 Toolkit。自定义安装时可将 `CUDACXX` 设为编译器的绝对路径，再执行 `setup.sh`。若显卡架构或宿主编译器不受支持，核对 Toolkit 的兼容范围。
- **Git early EOF 或 TLS 错误**　确认已按第 2.5 节解压 `llama-d4adfb4.git.tar.gz`。本地源码匹配时无需从 GitHub 临时获取。保留证书验证。已有其他版本的 `llama.cpp` 时，使用独立目录部署。
- **权重缺失或校验失败**　核对 `models/qwen3.5-2b` 下的模型权重和视觉投影文件名称及摘要。
- **CUDA out of memory / cudaMalloc failed**　执行 `nvidia-smi` 检查可用显存及进程。正常退出当前用户其他占用显存的程序，待显存释放后按第 3.4 节的“加载模型并启动服务”重启模型。不得终止其他用户的进程。
- **模型健康检查失败或 2231 端口占用**　查看终端 A 的服务日志。已有服务运行时，按第 3.5 节核对模型及接口。连接失败时检查 `MODEL_URL=http://127.0.0.1:2231/v1`。图像问答异常时检查视觉投影和模板参数。

### 6.3 仿真、预览与评测异常

在独立的系统终端中查询组件及端口状态。启动前应检查端口冲突，服务正常运行时则会占用相应端口。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash scripts/start_simulation.sh --status
ss -ltnp | grep -E ':(2231|10000|11311|8765) '
```

- **11311 或 10000 端口冲突**　两个端口分别用于 ROS 和 Unity 通信。优先检查原会话。若原终端已关闭，确认会话由本目录启动后，执行 `bash scripts/start_simulation.sh --stop`。如端口属于其他项目，可按第 3.6 节指定一对空闲端口，并将本节排查命令中的端口改为实际值。
- **预览页面无法连接**　确认终端 C 中的服务仍在运行，且浏览器与仿真位于同一台主机。若 8765 已占用，可指定其他空闲端口。例如执行 `python3 simulation/scripts/viewer.py --port 8766` 后访问 `http://127.0.0.1:8766/`。保存快照时也应指定 `--port 8766`。
- **未出现 PASS、画面冻结或刷新率过低**　检查工程和模型日志、图形资源、传感器及地图状态。GUI 窗口失去焦点时，刷新率可能降至约 1 Hz。如需无窗口运行，请结束会话并关闭 Editor，再用 `--editor-mode batch` 启动。
- **目标识别错误或任务超时**　在终端 B 输入 `/stop`，确认停止后核对画面、航向和任务状态。保留运行记录，避免连续发送运动指令。
- **反馈故障锁定**　在终端 B 明确执行 `/stop`。待观测与反馈恢复、旧规划指令结束并确认无人机停稳后，方可在其他系统终端检查并复位。以下命令适用于 Office 场景。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
python3 simulation/scripts/launch.py --component check --scene office
```

检查通过且确认停稳后，在同一系统终端执行复位命令。检查未通过时保留日志并停止本节操作。

```bash
bash scripts/start_simulation.sh --scene office --reset-fault
```

若复位请求被拒绝，应继续检查反馈并保存日志。确认 `success: true` 后方可下发新指令。复位不会重放原任务。

- **样例指纹不匹配**　按第 5.1 节核对版本。工程的 `gt_data_sha256` 应与 `simulation/examples/manifest.json` 的 `data_sha256` 一致。请更换为配套工程，保留原始标注及失败记录。

### 6.4 日志导出与故障记录

新会话可能覆盖上一轮日志。应在重新启动前执行以下命令，导出本目录当前会话中部分日志的末尾内容。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
bash scripts/start_simulation.sh --export-logs "$HOME/Diff-Exec-v1.0/results"
```

终端输出 ZIP 路径和日志数量。可在 `.simulation/sessions/容器名/` 中查阅 `sim.log`、`vln.log` 和 `unity-editor.log`。手动启动的模型日志位于终端 A。

**信息保护**　日志可能包含用户目录、内部地址和指令内容。提交前应检查并隐去敏感信息，避免提交密码、访问令牌或完整配置目录。

**故障记录格式**

```text
场景、版本和手册章节
系统、显卡、驱动、Docker 与 Editor 版本
操作命令及预期结果
首条完整错误信息、实际结果及复现条件
已执行的检查及脱敏日志片段
```

### 6.5 开发配置与重新编译

**模型服务自动管理**

通过第 3.5 节的验证后，可在 `docker/.env.unity` 的 `MODEL_START_SCRIPT=` 字段中填写本机 `simulation/model/start.sh` 的绝对路径。使用以下命令获取路径。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
realpath simulation/model/start.sh
```

再次启动时，如健康检查接口可用，启动程序将复用现有模型服务。仅在服务不可用且已配置启动脚本时，程序才会尝试启动并管理模型。脚本应保持前台运行。此模式下 `--doctor` 仅核查脚本文件是否存在，功能验证仍按第 3.5 节执行。

**分步启动与重新编译**

为独立查看仿真后端或导航主控的日志，先结束统一启动的会话，保留外部模型服务。另开三个系统终端，分别进入 `~/Diff-Exec-v1.0/Diff-Exec`，按下列顺序启动各组件。

**仿真后端**　传入 `--with-unity` 时同时启动 Editor，默认显示 GUI 窗口。省略该参数时只启动后端，需另行提供 Unity Play。执行后等待 `READY: sim`。

```bash
bash scripts/start_simulation.sh --env unity --scene office --with-unity
```

**Diff-Exec 导航主控**　执行后等待 `READY: vln`。

```bash
bash scripts/run_exec_runtime_release.sh --env unity --scene office
```

**交互终端**　出现 `Diff-Exec>` 后可执行第 4 章的指令。

```bash
bash scripts/run_exec_runtime_release.sh --env unity --scene office --terminal
```

**退出顺序**　输入 `/stop` 并确认停稳，再输入 `/quit`。分步模式下该命令仅退出交互终端，随后需分别在导航主控和仿真后端的终端中按 Ctrl+C。

**重新编译**　修改 C++ 源码、安装至 ROS 的 Python 节点或 launch 文件后，停止导航主控和仿真后端，再执行以下命令。

```bash
cd "$HOME/Diff-Exec-v1.0/Diff-Exec"
python3 simulation/scripts/launch.py --component build
```

首次运行默认使用镜像内的 `/opt/diff-exec`。本地构建成功后，`auto` 模式优先使用容器构建卷中的 `/build/install`。如需临时切换至镜像版本，在启动命令中添加 `--install prebuilt`。要验证当前分支的 C++ 定位实现，请先完成本地构建，再显式指定 `--install local`。分步启动的各组件应采用相同的安装模式。

### 6.6 源码结构与技术资料

**源码结构与功能定位**

开发前应保存第 5.2 节的结果作为对照。每次修改一项参数或功能，并使用相同的场景、起点和指令复测。保留成功和失败记录。

**表 6-1　主要功能与源码路径**

| 功能 | 相对源码根目录的路径 |
|---|---|
| 模型、Editor 与容器的启动管理 | simulation/scripts/launch.py |
| 启动条件检查 | simulation/scripts/preflight.py |
| 相机图像与轨迹采集 | simulation/scripts/viewer.py |
| 图像问答及工具调用验证 | simulation/model/check.py |
| 样例采集与评分 | simulation/examples/episode.py 和 simulation/examples/corpus.py |
| 场景参数及环境配置模板 | simulation/config/ 和 docker/.env.unity.example |
| 生产与社区共用的 C++ 节点、视觉客户端 | [diff_exec/src/](../ros_ws/ros_utils/src/diff_exec/src/) |
| 生产版导航主控配置源 | [diff_exec/config/exec_fsm/](../ros_ws/ros_utils/src/diff_exec/config/exec_fsm/) |

修改环境配置后应重新启动相应组件。场景几何的变化可能导致原样例的目标和路径失效，应保留原工程和原始 GT，在独立副本中重新验证。

**技术资料与授权说明**

开发说明见[快速开始](../simulation/DEVELOPER_QUICKSTART.md)、[仿真构建](../simulation/README.md)和[固定样例](../simulation/examples/README.md)。维护者使用的 `release-v1.0.json` 和 `SHA256SUMS` 记录第三方组件版本、文件大小及校验值。镜像 ID、文件摘要和源码提交标识应分别核对。

v1.0 仿真配套包为内部试用版，其对外分发条款待定。生产部署和设备授权请遵循[生产发布说明](../doc/vln_runtime_release.md)。第三方组件及场景资源各有适用条件，公开分发前应逐项核实。
