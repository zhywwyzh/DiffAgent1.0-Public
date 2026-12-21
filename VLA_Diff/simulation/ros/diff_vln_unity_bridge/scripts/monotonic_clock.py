#!/usr/bin/env python3
"""Real-time-paced ROS clock immune to host NTP wall-clock steps.

Only this simulation's master uses /use_sim_time. Time continues outside Unity
Play, so an actual missing camera/heartbeat still triggers the existing timeout.
"""
import math
import time
import rospy
from rosgraph_msgs.msg import Clock


class MonotonicClock:
    def __init__(self,epoch,monotonic):
        self.epoch=float(epoch);self.origin=float(monotonic)
    def seconds(self,monotonic):return self.epoch+max(0.,float(monotonic)-self.origin)


def main():
    rospy.init_node('simulation_clock')
    rate=float(rospy.get_param('~rate',500.))
    if not math.isfinite(rate) or not 50<=rate<=1000:raise ValueError('clock rate must be in [50, 1000] Hz')
    # Start near zero, as a simulation clock. Starting at a Unix epoch while
    # legacy ROS timers initialize at zero creates an enormous catch-up queue.
    clock=MonotonicClock(0.,time.monotonic());publisher=rospy.Publisher('/clock',Clock,queue_size=1)
    while not rospy.is_shutdown():
        publisher.publish(Clock(clock=rospy.Time.from_sec(clock.seconds(time.monotonic()))))
        # rospy.Rate would depend on the clock being published by this process.
        time.sleep(1./rate)


if __name__=='__main__':main()
