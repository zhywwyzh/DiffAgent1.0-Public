# Diff-Exec

Diff-Exec 在 Unity 仿真中通过自然语言控制无人机。宿主机运行 Unity Editor 和模型服务，Docker 提供 ROS Noetic、导航状态机、Diff-Planner、SO3 控制器及四旋翼动力学。

[开发者快速开始](simulation/DEVELOPER_QUICKSTART.md) · [源码构建](simulation/README.md) · [架构](doc/architecture.md) · [视觉定位](docs/grounding-modes.md) · [100 条参考样例](simulation/examples/README.md)

## 场景与定位

- Mesh 支持 `office`、`neighborhood`、`timber_house`、`industrial_factory`、`logistics_warehouse`、`city_park`、`science_museum`。
- 3DGS 支持 `scene14`、`scene39`、`scene55`、`scene58`、`scene63`，需要 Vulkan。
- 两类场景均可使用 `--output-mode 2d`（默认，目标框）或 `--output-mode 3d`（候选点编号和三维导航终点）。

## 启动

请先按[开发者快速开始](simulation/DEVELOPER_QUICKSTART.md)准备配套工程、模型及镜像。终端 A 运行模型服务。

```bash
bash simulation/model/start.sh
```

模型监听本机 2231 端口后，在终端 B 执行检查并启动。

```bash
python3 simulation/model/check.py
bash scripts/start_diff_exec.sh --env unity --scene office --doctor
bash scripts/start_diff_exec.sh --env unity --scene office --output-mode 2d
```

一键启动默认打开 Unity Editor 窗口（`gui`）。如需无窗口运行，添加 `--editor-mode batch`。分步启动时，`scripts/start_simulation.sh` 仅在传入 `--with-unity` 时启动 Editor。

出现 `Diff-Exec>` 后可输入 `/chat 请用一句话描述当前画面。`。另开终端运行 `python3 simulation/scripts/viewer.py`，在同一台电脑打开[本机预览](http://127.0.0.1:8765/)。退出时先输入 `/stop`，确认停稳后输入 `/quit`。结束一键会话或执行 `bash scripts/start_simulation.sh --stop` 时，启动器会关闭本会话启动的 GUI 或 batch Editor。手动打开的 Editor 不受影响。实验结束后，在终端 A 用 Ctrl+C 关闭手动启动的模型。

更换场景前先退出当前会话。以下示例在 3DGS 场景中使用三维航点。

```bash
bash scripts/start_diff_exec.sh --env unity --scene scene58 --output-mode 3d
```
