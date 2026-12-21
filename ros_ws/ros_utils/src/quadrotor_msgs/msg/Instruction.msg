# Routing and instruction type
uint8 robot_id
uint8[] to_drone_ids
std_msgs/Header header
uint8 instruction_type
uint8 source_task_id

# Position and waypoint navigation
geometry_msgs/Point[] goal
float32[] yaw
bool look_forward
bool goal_to_follower
geometry_msgs/Point[] nav_waypoint
float32[] nav_yaw

# Scene map save/load
string map_folder

# Keep the existing wire values for the supported instruction types.
uint8 TURN_GOAL = 5
uint8 TURN_WAYPOINT_NAV = 7
uint8 TURN_SAVE_SCENE_GRAPH = 9
uint8 TURN_LOAD_SCENE_GRAPH = 10
