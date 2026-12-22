# Adapter -> planner: request with an empty trajectory. Planner -> executor:
# each committed PolyTraj carries the complete action, including on replans.
uint64 action_id
uint8 motion_kind
uint8 yaw_policy
float64 yaw_reference
geometry_msgs/Point target
# ROTATE uses target as its position anchor and has no translation polynomial.
bool final_segment
bool stationary_hold
traj_utils/PolyTraj trajectory
