from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    use_sim_time = LaunchConfiguration("use_sim_time")
    return LaunchDescription([
        DeclareLaunchArgument("use_sim_time", default_value="false"),
        DeclareLaunchArgument("use_mock_hardware", default_value="false"),
        ExecuteProcess(cmd=["ros2", "bag", "record", "-a", "-s", "mcap"]),
        Node(package="demo_bot", executable="safety_node", parameters=[{"use_sim_time": use_sim_time}]),
    ])
