# 导航视觉定位

Unity 仿真使用导航状态机 [DiffExecFsm](../ros_ws/ros_utils/src/diff_exec/include/diff_exec/exec_fsm/state_machine.hpp) 与 [VlmClient](../ros_ws/ros_utils/src/diff_exec/src/inference/vlm_client.cpp)。普通导航指令先经一次文本工具调用生成动作。需要视觉定位时，默认在同一次视觉推理中判断目标是否可见并定位。

| 当前画面的处理方式 | 目标可见 | 目标未见 |
|---|---|---|
| 默认 `bbox_or_false` | 文本 1 次 + 视觉 1 次 | 文本 1 次 + 视觉 1 次 |
| 兼容模式 `two_stage` | 文本 1 次 + 视觉 2 次 | 文本 1 次 + 视觉 1 次 |

上表仅统计普通指令解析和首次当前帧定位。模型发现 GET 不计入推理。启动预热、换视角搜索、临时接近时的重新识别和顶部确认可能另外请求模型。起飞、降落、急停和 `/chat` 的处理不变。

## 三维定位

启动时传入 `--output-mode 3d`。程序利用 RGB、深度与位姿准备编号候选点，将指令要求的偏移应用于世界坐标终点。模型返回 `visible`、`mark` 和 `waypoint`。解析器校验编号与坐标是否属于同一候选项，使用模型输出的厘米精度坐标。目标不可见时返回 `{"visible":false,"waypoint":null}`。格式正确仍可能选错物体。

## 二维定位配置

[仿真配置](../simulation/config/exec.yaml) 中的 `grounding_mode` 控制二维定位。

```yaml
policy:
  vlm:
    grounding_mode: bbox_or_false
```

只有显式选择 `two_stage` 才会先问可见性，再对可见目标取框。直接运行导航主控时，ROS 私有参数 `_grounding_mode:=two_stage` 覆盖 YAML。检查启动日志 `[diff-exec-fsm] ready:` 中的 `grounding_mode` 可以确认实际模式。

## 请求与校验

一条 user 消息先传图片，再传以下英文提示，目标名来自已解析的导航参数。相对方位和间距留在执行端。

```text
Target: {target}.
If the target is not visible, return false. Otherwise return its bounding box [x1,y1,x2,y2]. Output nothing else.
```

单次定位请求使用 llama.cpp 的 `grammar` 参数和 GBNF 约束，输出 JSON 布尔值 `false` 或四个 0–1000 整数的数组。响应须只有一个候选项，且 `finish_reason` 为 `stop`。文本工具、问答、预热和两阶段请求都不携带此语法。仅在两阶段模式下显式为导航主控设置 `DIFF_EXEC_IMAGE_PREFIX=1`，同一帧的可见性与定位请求才会启用 `cache_prompt`。更换模型服务时需确认其支持 `grammar`。

`false` 仅表示当前画面未见，按原搜索逻辑继续。有效框从 448 正方形画布裁去填充再映射至原图。截断、非法结构、越界、反向、退化或纯填充区的框按请求失败处理，同一次定位不重试、不自动回退。深度、限高、顶部净空、STOP 和指令代次检查保持原逻辑。

## 上游离线对比

下表来自上游 `39fc7d7d` 的历史实验，使用 Qwen3.5-2B Q8_0、BF16 mmproj、llama.cpp d4adfb4。auto_test_vlm 的 108 条历史标注中，正例要求 IoU ≥ 0.5，负例要求返回 false。数据包含用于选词的样本。独立的 [GT v3 仿真样例集](../simulation/examples/README.md) 包含 100 条任务，其评测口径见[用户手册第 5 章](Diff-Exec-v1.0.md#第-5-章-样例评测与实验分析)。

| 方案 | 正例 | 负例 | 合计 |
|---|---:|---:|---:|
| 原两阶段（历史结果） | 43/62 | 43/46 | 86/108 |
| 先前单次长提示 | 43/62 | 41/46 | 84/108 |
| 当前短提示，不带语法约束 | 39/62 | 44/46 | 83/108 |
| 当前短提示，带语法约束 | 41/62 | 44/46 | 85/108 |

新默认相对原两阶段减少一次可见目标的推理，正例少通过 2 条，负例多通过 1 条。格式约束不能保证框选对对象。以上结果不代表实飞表现。
