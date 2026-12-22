# 工程包附带的上游声明

`ROS-TCP-Connector.LICENSE` 原样来自 Unity-Technologies/ROS-TCP-Connector 提交
`c27f00c6cf750d2d0564349b3039d19aa3925e7c` 的仓库根 `LICENSE`：
https://raw.githubusercontent.com/Unity-Technologies/ROS-TCP-Connector/c27f00c6cf750d2d0564349b3039d19aa3925e7c/LICENSE

Unity 的该子包快照没有携带仓库根许可证，因此制作嵌入式工程包时补入此副本。
其他嵌入包随源目录保留其 LICENSE 文件。此目录不代替整个场景资产、模型及项目的发布许可核对。

## 三场景候选包补充声明

- `UnitySensors.LICENSE` 取自 [UnitySensors c33247d 根 LICENSE](https://github.com/Field-Robotics-Japan/UnitySensors/blob/c33247ddf20b836cfd6db0099c54ee733f109625/LICENSE)。两个嵌入子包中的 LICENSE.md 原文件均为空，工程根目录 THIRD_PARTY 另附上游 Apache-2.0 全文。保留 Livox、Nmea 和其他嵌套声明。
- `diff_planner.LICENSE` 取自 [diff_planner 130bc20](https://github.com/DifferentialRobotics/diff_planner/blob/130bc209b396483e968a697472073f9000eae999/LICENSE) 的仓库根目录。ROS 子包中的 TODO 不替代 GPLv3 原文。
- `uav_utils.LGPL-3` 为 Ubuntu 的 /usr/share/common-licenses/LGPL-3 文本，对应 [utils 的 uav_utils/package.xml](https://github.com/DifferentialRobotics/utils/blob/cf5d705dd978fa3c54a7493bb151ae0863430bb8/uav_utils/package.xml)。SO3 子包只标 BSD，具体声明待权利人确认。
- Docker 内 /opt/diff-exec-deps 保存实际使用的补丁后依赖、清单和校验值，见 simulation/scripts/prepare_navigation.py。改动涉及安装规则、初始航向、点云接口和 ROS-TCP-Endpoint 同配置重复注册。保留上游声明及对应源码，不将项目自身的商业授权要求套用到这些组件。
