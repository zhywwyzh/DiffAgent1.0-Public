# Diff-Exec-owned contract; do not change shared ExecResult or planner messages.
uint8 NAVIGATE=0
uint8 ROTATE=1
uint8 STOP=2
uint8 HOLD=0
uint8 APPROACH=1
uint8 ALIGN_AT_END=2
std_msgs/Header header
uint64 action_id
uint8 kind
uint8 yaw_policy
geometry_msgs/Pose target_pose
