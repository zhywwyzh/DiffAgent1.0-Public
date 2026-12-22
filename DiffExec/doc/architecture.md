# Diff-Exec 仿真架构

## 运行入口

`scripts/start_diff_exec.sh` 调用 Unity 启动器，容器通过 [exec.launch](../simulation/ros/diff_exec_unity_bridge/launch/exec.launch) 启动导航主控和规划器适配器。

- `diff_exec_terminal` 收集操作指令并显示状态。文本任务经 `/exec/input/request` 发送 `quadrotor_msgs/ExecRequest`。
- Diff-Exec 导航主控 `diff_exec_fsm`，负责指令解释、传感器处理和任务调度。`/exec/output/result` 上的 `quadrotor_msgs/ExecResult` 用于诊断。
- `diff_exec_planner_adapter` 负责对接 Diff-Planner 并反馈实际运动状态。

[diff_exec 包](../ros_ws/ros_utils/src/diff_exec)按职责组织源码。头文件位于 `include/diff_exec/`，实现位于 `src/`。

| 目录 | 职责 |
| --- | --- |
| `types/` | 只含头文件，定义只读图像和解析后的指令 |
| `algorithms/` | 几何、航点、相机投影、像素转世界坐标、目标顶部估计及搜索策略 |
| `inference/` | 负责本地操作指令和文本、视觉模型调用 |
| [src/nodes/](../ros_ws/ros_utils/src/diff_exec/src/nodes/) | 主控、规划器适配器和终端的可执行入口 |
| [exec_fsm/](../ros_ws/ros_utils/src/diff_exec/src/exec_fsm/) | 导航状态机、请求处理、任务生命周期、搜索、飞行动作、执行与监控 |
| [sensors/](../ros_ws/ros_utils/src/diff_exec/src/sensors/) | `SensorFusion` 负责图像、点云和里程计融合 |

构建步骤见[仿真说明](../simulation/README.md)。

## 导航状态机与模型调用

[主控入口](../ros_ws/ros_utils/src/diff_exec/src/nodes/exec_fsm_node.cpp)创建导航状态机 [DiffExecFsm](../ros_ws/ros_utils/src/diff_exec/include/diff_exec/exec_fsm/state_machine.hpp)。ROS 定时器驱动 [lifecycle.cpp](../ros_ws/ros_utils/src/diff_exec/src/exec_fsm/lifecycle.cpp) 中的 `workerCallback()`，根据指令、传感器观测和动作反馈推进任务。状态机按需调用文本模型解析指令、调用视觉语言模型定位目标，并通过规划器适配器下发动作。同一文件负责急停、指令和任务状态重置、指令完成与任务失败处理。

起飞、降落和急停由 [operator_commands.cpp](../ros_ws/ros_utils/src/diff_exec/src/inference/operator_commands.cpp) 本地识别。其他文本请求进入 [text_command_planner.cpp](../ros_ws/ros_utils/src/diff_exec/src/inference/text_command_planner.cpp)，只接受一个通过参数校验的模型工具调用。任务替换或急停会使未完成的推理结果失效。问答使用独立的 `/exec/chat/request` 和 `/exec/chat/response`，只返回文本。

Unity 发布 RGB、深度、点云和观测里程计。二维模式根据目标框结合点云定位，三维模式为候选点生成标记和世界坐标，模型同时返回编号和三维终点。

## Planner 动作与反馈

[`diff_exec/MotionCommand`](../ros_ws/ros_utils/src/diff_exec/msg/MotionCommand.msg) 和 [`diff_exec/MotionStatus`](../ros_ws/ros_utils/src/diff_exec/msg/MotionStatus.msg) 分别走 `/exec/adapter/command` 和 `/exec/adapter/status`，通过 `action_id` 关联 NAVIGATE、ROTATE、STOP 的请求和反馈。

- Adapter 向 `/exec/planner/request` 发送 [PlannerExecution](../ros_ws/ros_utils/src/diff_exec/msg/PlannerExecution.msg) 请求。规划器把动作编号、类型、朝向策略、参考角、实际目标和本段 `PolyTraj` 一起发布到 `/exec/planner/execution`。纯旋转用里程计位置作锚点，平移轨迹为空。
- `APPROACH` 在下发时取起终点的水平连线方向，重规划沿用同一方向。`HOLD` 保持航向。`ALIGN_AT_END` 在最后一段结束后对齐目标，`ROTATE` 原地转向。后两种动作要求实测 yaw 误差达标。
- STOP 独立请求沿当前轨迹减速。无法构造可行段时，规划器将当前位置写成定点轨迹。两种路径都清除原任务并回到 `WAIT_TARGET`，制动期间参考角速度减至零。
- Adapter 根据同一动作的轨迹、心跳和实测运动状态报告完成。运动制动要等轨迹结束，定点接管可以立即开始判断实测稳定。旧任务取消和 STOP 成功是两个独立的反馈。

默认话题与容差见 [adapter 配置](../simulation/config/adapter.yaml)。导航参数见 [exec.yaml](../simulation/config/exec.yaml)。
