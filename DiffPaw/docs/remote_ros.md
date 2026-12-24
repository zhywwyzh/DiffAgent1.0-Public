# DiffPaw 连接远端 ROS 1 Master

本机运行 DiffPaw，远端运行 ROS Master 和 DiffExec。两端使用同一版本的 [DiffExec/ros_ws/ros_utils/src/quadrotor_msgs](../../DiffExec/ros_ws/ros_utils/src/quadrotor_msgs)，这是消息定义的唯一主源。请从仓库根目录执行下面的 Bash 命令。手动使用 Zsh 时将 `setup.bash` 换成 `setup.zsh`。

## 1. 在本机生成消息

准备 ROS Noetic、catkin、系统 Python 的 EmPy、Eigen3 和消息包依赖。只连接远端执行端时，本机可以只构建消息包。

```bash
source /opt/ros/noetic/setup.bash
catkin_make -C DiffExec/ros_ws/ros_utils --only-pkg-with-deps quadrotor_msgs -DPYTHON_EXECUTABLE=/usr/bin/python3
source DiffExec/ros_ws/ros_utils/devel/setup.bash
python3 -c 'from quadrotor_msgs.msg import ExecRequest, ExecResult, Px4ctrlState; print(ExecRequest._type, ExecResult._type, Px4ctrlState._type)'
```

预期输出为 `quadrotor_msgs/ExecRequest quadrotor_msgs/ExecResult quadrotor_msgs/Px4ctrlState`。上述命令会把包白名单写入构建缓存。已有完整 DiffExec 工作区时直接加载其 setup 脚本即可。

## 2. 配置网络并启动 DiffPaw

示例中的 `192.168.111.162` 是远端 Master 地址，`192.168.111.243` 是远端节点可以回连的本机地址。两端的 `ROS_MASTER_URI` 相同，各自的 `ROS_IP` 指向该机可达的接口。使用 VPN 时确认节点可以通过所选地址双向通信。

```bash
export ROS_MASTER_URI=http://192.168.111.162:11311
export ROS_IP=192.168.111.243
unset ROS_HOSTNAME
export COPAW_FLIGHT_TASK_TOPIC=/exec/input/request
export COPAW_EXEC_TASK_EVENT_TOPIC=/monitor/task_event
cd DiffPaw
copaw app
```

使用已安装本项目的 Python 环境启动 `copaw app`。从源码运行时，CLI 默认按以下顺序加载存在的脚本。

1. `/opt/ros/noetic/setup.bash`
2. `DiffExec/ros_ws/ros_utils/devel/setup.bash`

设置 `COPAW_SOURCE_SETUP_SCRIPTS` 可替换整个列表。Linux 上用冒号分隔，配置的相对路径以 DiffPaw 根目录为基准。任何指定脚本不存在，启动即报错并显示缺失路径。以下示例显式指定系统和消息工作区的加载顺序。

```bash
export COPAW_SOURCE_SETUP_SCRIPTS="/opt/ros/noetic/setup.bash:../DiffExec/ros_ws/ros_utils/devel/setup.bash"
```

## 3. 验证请求和回执

在调试终端加载同一套 ROS 环境，设置相同的本机网络变量。先确认发布者、订阅者和消息类型。

```bash
rostopic info /exec/input/request
rostopic info /monitor/task_event
```

| 话题 | 类型 | 方向 |
| --- | --- | --- |
| `/exec/input/request` | `quadrotor_msgs/ExecRequest` | DiffPaw → 远端 FSM |
| `/monitor/task_event` | `std_msgs/String` | 远端 FSM → DiffPaw |

分别在两个终端执行 `rostopic echo /exec/input/request` 和 `rostopic echo /monitor/task_event`，再观察一次已批准的任务。两个话题都不会回放旧消息。检查请求 `prompt` 中 v1 JSON 的 `id` 与事件 JSON 的 `request_id` 是否相同。完成或失败由对应事件的 `done` 或 `fail` 判定。

更改请求名时，同步配置 DiffPaw 的 `COPAW_FLIGHT_TASK_TOPIC` 和 FSM 的 `ros.topics.vln_request_topic`。更改事件名时，在 FSM、DiffPaw、终端和仿真脚本进程设置相同的非空 `COPAW_EXEC_TASK_EVENT_TOPIC`。未设置时默认使用 `/monitor/task_event`。仅 DiffPaw 可用显式空串接入旧监控，其他三个进程遇到空串会报错退出。

## 4. 常见问题

| 现象 | 检查方法 |
| --- | --- |
| 无法导入 `quadrotor_msgs` | 在启动应用的 Python 环境中执行上面的导入命令，用 `python3 -c 'import quadrotor_msgs; print(quadrotor_msgs.__file__)'` 核对加载位置 |
| 缺少 `rospkg` 或 `catkin_pkg` | 在 DiffPaw 运行环境中安装相应 Python 依赖 |
| EmPy 报 `RAW_OPT` 错误 | 核对 catkin 使用的系统 Python 和 Noetic 配套的 `python3-empy` |
| 能看到话题但没有新消息 | 核对 `ROS_IP`、回连地址、两端话题名和连接方向。多个发布者共用一个话题时，按请求 ID 区分来源 |
| 收到目标位姿但步骤未结束 | `/exec/output/result` 用于目标诊断。查看同一请求的 `/monitor/task_event` 终态 |

详见[单步执行契约](ros_agent_prompt_interface.md)。
