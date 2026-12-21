#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RTK Test Subscriber - 测试订阅 RTK GPSPosition 消息。"""

import math

import rospy

from quadrotor_msgs.msg import GPSPosition


def callback(msg):
    heading_text = "N/A" if math.isnan(msg.heading) else f"{msg.heading:.2f}°"
    rospy.loginfo('\n%s', '=' * 60)
    rospy.loginfo('RTK Position Received')
    rospy.loginfo('  Time: %s', msg.header.stamp.to_sec())
    rospy.loginfo('  Latitude: %.8f°', msg.latitude)
    rospy.loginfo('  Longitude: %.8f°', msg.longitude)
    rospy.loginfo('  Altitude: %.2fm', msg.altitude)
    rospy.loginfo('  Heading: %s', heading_text)
    rospy.loginfo('  Quality: %s - %s', msg.quality, msg.quality_desc)
    rospy.loginfo('  Satellites: %s', msg.satellites)
    rospy.loginfo('  HDOP: %s', msg.hdop)
    rospy.loginfo('%s', '=' * 60)


def main():
    rospy.init_node('rtk_test_subscriber', anonymous=True)
    topic_name = rospy.get_param('~gps_topic', '/rtk/gps_position')
    rospy.loginfo('RTK Test Subscriber started')
    rospy.loginfo('Subscribing to %s', topic_name)
    rospy.Subscriber(topic_name, GPSPosition, callback)
    rospy.spin()


if __name__ == '__main__':
    try:
        main()
    except rospy.ROSInterruptException:
        pass
