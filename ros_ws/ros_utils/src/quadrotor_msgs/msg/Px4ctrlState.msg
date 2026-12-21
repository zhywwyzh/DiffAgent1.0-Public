# px4ctrl finite-state-machine status.
# Keep these numeric values aligned with the deployed px4ctrl message.
std_msgs/Header header
uint8 state

uint8 MANUAL_CTRL=1
uint8 AUTO_HOVER=2
uint8 CMD_CTRL=3
uint8 AUTO_TAKEOFF=4
uint8 AUTO_LAND=5
