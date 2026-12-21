## 编译ros工作区
1. cd ros_ws/ros_utils
2. 添加权限 sudo chown -R $USER:$USER build devel
3. source ros环境 source /opt/ros/noetic/setup.bash
4. 编译 catkin_make
5. 最后可以source新的环境 初始化工作空间环境 source devel/setup.bash
## 终端1: 启动ROS Master
source /opt/ros/noetic/setup.bash
roscore
## 终端2： 启动RTK Publisher节点
pip install serial 
pip install pyserial
source /opt/ros/noetic/setup.bash
source /home/hj/hj/VLA_Diff/ros_ws/ros_utils/devel/setup.bash
rosrun rtk_publisher rtk_publisher_node.py \
    _device:=auto \
    _baudrate:=115200 \
    _save_to_file:=true \
    _save_path:=/home/hj/hj/CoPaw/data/rtk/navigate.txt \
    _quality_threshold:=0 \
    _publish_raw_nmea:=true
## 终端3: 监听ROS话题
source /opt/ros/noetic/setup.bash
source /home/hj/hj/VLA_Diff/ros_ws/ros_utils/devel/setup.bash
# 验证ROS Master连接
rostopic list
# 监听agent_prompt话题
rostopic echo /agent_prompt
# 监听gps定位数据
rostopic echo /GPSPosition
## 终端4: 启动CoPaw
cd /home/hj/CoPaw
# 启动CoPaw
source /opt/ros/noetic/setup.bash
source /home/hj/hj/VLA_Diff/ros_ws/ros_utils/devel/setup.bash
bash start_app.sh

## 智能导航路径预先输入
CoPaw/data/rtk/pre_navigate.json
环境变量开启预设路线模式：
export NAVIGATE_MODE=pre_navigation
