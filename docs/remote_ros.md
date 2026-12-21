# CoPaw 连接固定远端 ROS Master 指南（已验证版）

这份文档是基于本仓库当前代码和一次完整排障过程重新整理的“可执行版”指南。
目标是让读者按固定顺序执行，最快把环境配通；遇到问题再去看后面的说明和排查。

适用场景：

- 本地电脑运行 CoPaw Web UI
- 远端电脑继续运行 ROS master 和无人机侧策略节点
- CoPaw 通过 `/agent_prompt` 发布 `quadrotor_msgs/AgentPrompt`

本文假设：

- CoPaw 仓库路径：`/home/diff/CoPaw`
- 远端 ROS master：`http://192.168.111.162:11311`
- 本机用于和远端互通的 IP：`192.168.111.243`

如果你的实际路径或 IP 不同，请替换成你自己的值。

旧说明请继续参考 [README_remote_ros.md](/home/diff/CoPaw/README_remote_ros.md)（保留不删）。

## 1. 安装依赖（先做这个）

### 1.1 安装系统包（apt）

```bash
sudo apt update
sudo apt install \
  ros-noetic-ros-base \
  python3-rosdep \
  python3-rosinstall-generator \
  build-essential \
  python3-empy
```

说明：

- 安装后应存在 `/opt/ros/noetic/setup.bash`；如果没有，说明 ROS Noetic 没装成功（或你的系统版本/源不匹配）
- Ubuntu 24.04 上可能找不到 `python3-rosinstall` / `python3-wstool`，不是必需项
- `python3-empy` 必须在系统环境存在，ROS Noetic 的 `catkin/genmsg/gencpp` 需要它（且需要 3.x 系列 API）

### 1.2 安装 CoPaw 虚拟环境运行依赖（uv/pip）

```bash
cd /home/diff/CoPaw
source .copaw_new/bin/activate
uv pip install rospkg catkin_pkg
```

说明：

- 这是 CoPaw 运行时需要的，不是给 `catkin_make` 用的
- 如果你后面看到 `No module named 'rospkg'`，基本就是这里没装

## 2. 编译 ros_utils（生成 quadrotor_msgs/AgentPrompt）

CoPaw 发布的消息类型是 `quadrotor_msgs/AgentPrompt`，这不是系统 ROS 默认消息，需要从本仓库的 `ros_utils` 生成出来。

关键点：**编译必须在系统环境做，不要激活 `.copaw_new`。**

```bash
deactivate 2>/dev/null || true

cd /home/diff/CoPaw/ros_utils
rm -rf build devel
source /opt/ros/noetic/setup.zsh
catkin_make --only-pkg-with-deps quadrotor_msgs
```

编译完成后，在当前终端验证：

```bash
source /opt/ros/noetic/setup.zsh
source /home/diff/CoPaw/ros_utils/devel/setup.zsh
python3 -c "from quadrotor_msgs.msg import AgentPrompt; print('AgentPrompt OK')"
```

看到 `AgentPrompt OK` 才算这一步成功。

## 3. 启动 CoPaw（标准步骤）

每次开新终端后，按下面顺序执行。

```bash
cd /home/diff/CoPaw
source .copaw_new/bin/activate

# 避免外部环境污染（尤其是把系统 dist-packages 顶到前面的 PYTHONPATH）
unset PYTHONPATH

export ROS_MASTER_URI=http://192.168.111.162:11311
export ROS_IP=192.168.111.243
unset ROS_HOSTNAME

# 推荐用脚本启动：脚本内部会激活 venv、固定用当前仓库源码、
# 并自动 source /opt/ros/noetic + 本仓库 ros_utils 的 setup.bash（如果存在）
bash start_app.sh
```

说明：

- `start_app.sh` 是 `bash` 脚本。你当前交互 shell 是 `bash` 还是 `zsh` 都不重要，直接 `bash start_app.sh` 即可
- 不要 `source start_app.sh`（脚本会直接 `exec python ...`，并且 zsh 下会报错）

### 3.1 启动成功的关键日志

看到这行，说明 CoPaw 的 ROS bridge 已经真正启动了：

```text
Flight ROS bridge started: task_topic=agent_prompt agent_log_topic=/agent_run/log
```

如果你仍然看到：

```text
Skipping flight task publish because ROS bridge is disabled
```

说明运行环境里仍然缺 ROS Python 依赖或 `quadrotor_msgs/AgentPrompt`。

## 4. 说明、验证与注意事项（遇到问题再看）

### 4.1 如何验证 CoPaw 真的在发消息

另开一个“联调终端”（建议只做 ROS 调试，不跑 CoPaw）：

```bash
cd /home/diff/CoPaw
source .copaw_new/bin/activate
source /opt/ros/noetic/setup.zsh
source /home/diff/CoPaw/ros_utils/devel/setup.zsh

export ROS_MASTER_URI=http://192.168.111.162:11311
export ROS_IP=192.168.111.243
unset ROS_HOSTNAME
```

先看注册信息：

```bash
rostopic info /agent_prompt
```

再看消息内容（注意：要先开 echo，再去 CoPaw 页面发一条新指令）：

```bash
rostopic echo /agent_prompt
```

为什么 `rostopic info` 正常但 `rostopic echo` 不一定有输出：

- `info` 只读 ROS master 注册信息
- `echo` 只会输出“之后新发出来的消息”（topic 不是 latched，不会回放旧消息）

### 4.2 `bash` vs `zsh`：手工 source 的正确姿势

如果你的终端是 `zsh`：

- 手工调试时应使用 `setup.zsh`
- 不要在 `zsh` 里 source `setup.bash`，否则可能出现：

```text
.../setup.bash:.:8: 没有那个文件或目录: .../setup.sh
```

推荐：

```bash
source /opt/ros/noetic/setup.zsh
source /home/diff/CoPaw/ros_utils/devel/setup.zsh
```

### 4.3 如何选择 ROS_IP（尤其是你有虚拟局域网时）

`ROS_IP` 必须填“远端 ROS 节点能回连到你”的那个 IP。

经验规则：

- 远端 ROS master 是 `192.168.111.162`，优先选你本机同网段的 `192.168.111.*`（例如 Wi‑Fi 的 `192.168.111.243`）
- 如果你有 ZeroTier/Tailscale 等虚拟网卡（例如 `192.168.123.10`），只有在远端机器也能访问这个虚拟网 IP 时才用它

### 4.4 远端电脑怎么验证

远端电脑只看 topic 拓扑：

```bash
rostopic info /agent_prompt
```

远端电脑想 `echo` 消息内容：它自己的 shell 也必须能 import `quadrotor_msgs/AgentPrompt`，否则会报：

```text
Cannot load message class for [quadrotor_msgs/AgentPrompt]
```

这通常不是 CoPaw 没发，而是远端缺消息定义/没 source 对应 workspace。

### 4.5 多个 publisher 的排查建议

如果你看到 `/agent_prompt` 上同时出现多个 `/copaw_flight_bridge_*` publisher，排查会很混乱。

联调链路时建议：

- 只保留一个 CoPaw 实例在跑
- 其余机器上的 CoPaw 全停掉

## 5. 常见报错速查

### 5.1 `No module named 'rospkg'`

```bash
cd /home/diff/CoPaw
source .copaw_new/bin/activate
uv pip install rospkg catkin_pkg
```

### 5.2 `No module named 'quadrotor_msgs'`

先确认 `ros_utils` 已编译并且当前 shell 已加载：

```bash
source /opt/ros/noetic/setup.zsh
source /home/diff/CoPaw/ros_utils/devel/setup.zsh
python3 -c "from quadrotor_msgs.msg import AgentPrompt; print('AgentPrompt OK')"
```

如果 CoPaw 进程里缺这个消息，通常是：

- `ros_utils/devel/setup.bash` 没被 CoPaw source 到（检查你是否用 `bash start_app.sh` 启动）

### 5.3 `module 'em' has no attribute 'RAW_OPT'`

你在虚拟环境里跑 `catkin_make` 了，并且 venv 里装了 `empy 4.x`。

处理方式：

```bash
deactivate 2>/dev/null || true
cd /home/diff/CoPaw/ros_utils
rm -rf build devel
source /opt/ros/noetic/setup.zsh
catkin_make --only-pkg-with-deps quadrotor_msgs
```

### 5.4 `rostopic info` 正常但 `rostopic echo` 没输出

按这个顺序排：

1. 先开 `rostopic echo /agent_prompt`
2. 再去 CoPaw 页面发一条新指令
3. 再检查 `rostopic info /agent_prompt` 里的 publisher 地址是不是你当前机器的正确 `ROS_IP`
