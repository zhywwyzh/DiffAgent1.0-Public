import rospy
from sensor_msgs.msg import Image
from cv_bridge import CvBridge
import cv2

def callback(msg):
    print("111")
    bridge = CvBridge()
    cv_image = bridge.imgmsg_to_cv2(msg, "bgr8")
    cv2.imshow("ROS Image", cv_image)
    cv2.waitKey(1)
    pass

rospy.init_node("test_node_gwq")

sub = rospy.Subscriber("/camera/color/image_raw", 
                       Image,
                       callback=callback)

if __name__ == "__main__":
    rospy.spin()