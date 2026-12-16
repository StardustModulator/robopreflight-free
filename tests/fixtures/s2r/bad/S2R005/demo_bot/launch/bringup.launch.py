from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("use_mock_hardware", default_value="false"),
        ExecuteProcess(cmd=["ros2", "bag", "record", "-a", "-s", "mcap"]),
        Node(package="demo_bot", executable="safety_node", parameters=[{"use_sim_time": False}]),
    ])
