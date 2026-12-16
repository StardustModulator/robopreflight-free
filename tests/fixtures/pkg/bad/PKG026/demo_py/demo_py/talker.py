import rclpy
from std_msgs.msg import String


def main(args=None):
    rclpy.init(args=args)
    print(String())
    rclpy.shutdown()
from geometry_msgs.msg import Twist
