"""Embedded lookup tables for the `pkg` check (no network, no rosdep needed).

Keys are rosdep keys / ROS package names as they appear in package.xml.
These are hints: verify with `rosdep resolve <key>` when ROS is available.
"""

from __future__ import annotations

# header prefix -> (package.xml key, find_package name or None)
# Longest prefix wins. ~70 common headers/libraries.
HEADER_HINTS: list[tuple[str, str, str | None]] = [
    ("rclcpp/", "rclcpp", "rclcpp"),
    ("rclcpp_action/", "rclcpp_action", "rclcpp_action"),
    ("rclcpp_components/", "rclcpp_components", "rclcpp_components"),
    ("rclcpp_lifecycle/", "rclcpp_lifecycle", "rclcpp_lifecycle"),
    ("lifecycle_msgs/", "lifecycle_msgs", "lifecycle_msgs"),
    ("rcutils/", "rcutils", "rcutils"),
    ("rcpputils/", "rcpputils", "rcpputils"),
    ("rmw/", "rmw", "rmw"),
    ("rcl/", "rcl", "rcl"),
    ("rcl_interfaces/", "rcl_interfaces", "rcl_interfaces"),
    ("builtin_interfaces/", "builtin_interfaces", "builtin_interfaces"),
    ("std_msgs/", "std_msgs", "std_msgs"),
    ("std_srvs/", "std_srvs", "std_srvs"),
    ("geometry_msgs/", "geometry_msgs", "geometry_msgs"),
    ("sensor_msgs/", "sensor_msgs", "sensor_msgs"),
    ("nav_msgs/", "nav_msgs", "nav_msgs"),
    ("visualization_msgs/", "visualization_msgs", "visualization_msgs"),
    ("trajectory_msgs/", "trajectory_msgs", "trajectory_msgs"),
    ("diagnostic_msgs/", "diagnostic_msgs", "diagnostic_msgs"),
    ("shape_msgs/", "shape_msgs", "shape_msgs"),
    ("action_msgs/", "action_msgs", "action_msgs"),
    ("control_msgs/", "control_msgs", "control_msgs"),
    ("tf2_msgs/", "tf2_msgs", "tf2_msgs"),
    ("tf2/", "tf2", "tf2"),
    ("tf2_ros/", "tf2_ros", "tf2_ros"),
    ("tf2_geometry_msgs/", "tf2_geometry_msgs", "tf2_geometry_msgs"),
    ("tf2_eigen/", "tf2_eigen", "tf2_eigen"),
    ("tf2_sensor_msgs/", "tf2_sensor_msgs", "tf2_sensor_msgs"),
    ("message_filters/", "message_filters", "message_filters"),
    ("cv_bridge/", "cv_bridge", "cv_bridge"),
    ("image_transport/", "image_transport", "image_transport"),
    ("image_geometry/", "image_geometry", "image_geometry"),
    ("camera_info_manager/", "camera_info_manager", "camera_info_manager"),
    ("laser_geometry/", "laser_geometry", "laser_geometry"),
    ("pcl_conversions/", "pcl_conversions", "pcl_conversions"),
    ("pcl/", "libpcl-all-dev", "PCL"),
    ("opencv2/", "libopencv-dev", "OpenCV"),
    ("Eigen/", "eigen", "Eigen3"),
    ("eigen3/", "eigen", "Eigen3"),
    ("unsupported/Eigen/", "eigen", "Eigen3"),
    ("yaml-cpp/", "yaml-cpp", "yaml-cpp"),
    ("boost/", "boost", "Boost"),
    ("urdf/", "urdf", "urdf"),
    ("urdf_parser/", "urdfdom", "urdfdom"),
    ("kdl_parser/", "kdl_parser", "kdl_parser"),
    ("kdl/", "orocos_kdl_vendor", "orocos_kdl"),
    ("srdfdom/", "srdfdom", "srdfdom"),
    ("hardware_interface/", "hardware_interface", "hardware_interface"),
    ("controller_interface/", "controller_interface", "controller_interface"),
    ("controller_manager/", "controller_manager", "controller_manager"),
    ("realtime_tools/", "realtime_tools", "realtime_tools"),
    ("transmission_interface/", "transmission_interface", "transmission_interface"),
    ("pluginlib/", "pluginlib", "pluginlib"),
    ("class_loader/", "class_loader", "class_loader"),
    ("ament_index_cpp/", "ament_index_cpp", "ament_index_cpp"),
    ("angles/", "angles", "angles"),
    ("diagnostic_updater/", "diagnostic_updater", "diagnostic_updater"),
    ("rosbag2_cpp/", "rosbag2_cpp", "rosbag2_cpp"),
    ("rosbag2_storage/", "rosbag2_storage", "rosbag2_storage"),
    ("interactive_markers/", "interactive_markers", "interactive_markers"),
    ("rviz_common/", "rviz_common", "rviz_common"),
    ("rviz_rendering/", "rviz_rendering", "rviz_rendering"),
    ("rviz_default_plugins/", "rviz_default_plugins", "rviz_default_plugins"),
    ("moveit/move_group_interface/", "moveit_ros_planning_interface", "moveit_ros_planning_interface"),
    ("moveit/planning_scene_interface/", "moveit_ros_planning_interface", "moveit_ros_planning_interface"),
    ("moveit/planning_scene_monitor/", "moveit_ros_planning", "moveit_ros_planning"),
    ("moveit/robot_model_loader/", "moveit_ros_planning", "moveit_ros_planning"),
    ("moveit/", "moveit_core", "moveit_core"),
    ("nav2_util/", "nav2_util", "nav2_util"),
    ("nav2_core/", "nav2_core", "nav2_core"),
    ("nav2_costmap_2d/", "nav2_costmap_2d", "nav2_costmap_2d"),
    ("nav2_msgs/", "nav2_msgs", "nav2_msgs"),
    ("behaviortree_cpp_v3/", "behaviortree_cpp_v3", "behaviortree_cpp_v3"),
    ("behaviortree_cpp/", "behaviortree_cpp", "behaviortree_cpp"),
    ("gazebo_ros/", "gazebo_ros", "gazebo_ros"),
    ("gz/sim/", "gz_sim_vendor", "gz_sim_vendor"),
    ("tinyxml2.h", "tinyxml2_vendor", "tinyxml2_vendor"),
    ("fmt/", "fmt", "fmt"),
    ("spdlog/", "spdlog_vendor", "spdlog"),
    ("nlohmann/", "nlohmann-json-dev", "nlohmann_json"),
    ("ceres/", "libceres-dev", "Ceres"),
    ("octomap/", "octomap", "octomap"),
    ("ompl/", "ompl", "ompl"),
    ("fcl/", "fcl", "fcl"),
    ("GeographicLib/", "geographiclib", "GeographicLib"),
    ("sophus/", "sophus", "Sophus"),
    ("gtest/", "ament_cmake_gtest", "ament_cmake_gtest"),
    ("gmock/", "ament_cmake_gmock", "ament_cmake_gmock"),
    ("libusb-1.0/", "libusb-1.0-dev", None),
    ("Python.h", "python3-dev", "Python3"),
    ("pybind11/", "pybind11_vendor", "pybind11"),
    ("tf/", "(ROS 1 header: use tf2_ros / tf2_geometry_msgs)", None),
    ("ros/", "(ROS 1 header: port to rclcpp)", None),
]


def header_hint(header: str):
    """Return (key, find_package_name) for a header, longest prefix match."""
    best = None
    for prefix, key, fp in HEADER_HINTS:
        if header == prefix or header.startswith(prefix):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, key, fp)
    if best:
        return best[1], best[2]
    # ROS-2 style generated interface header: <pkg>/msg/<x>.hpp
    parts = header.split("/")
    if len(parts) >= 3 and parts[1] in ("msg", "srv", "action"):
        return parts[0], parts[0]
    return None, None


# CMake find_package() name -> acceptable package.xml keys (system libraries)
SYSTEM_FIND_PACKAGES: dict[str, list[str]] = {
    "Eigen3": ["eigen", "eigen3_cmake_module", "libeigen3-dev"],
    "Eigen": ["eigen", "eigen3_cmake_module"],
    "Boost": ["boost", "libboost-dev", "libboost-all-dev"],
    "OpenCV": ["libopencv-dev", "opencv", "cv_bridge", "image_geometry", "python3-opencv",
               "libopencv-core-dev", "libopencv-imgproc-dev"],
    "PCL": ["libpcl-all-dev", "libpcl-dev", "pcl", "pcl_conversions", "pcl_ros", "perception_pcl",
            "libpcl-common", "libpcl-all"],
    "yaml-cpp": ["yaml-cpp", "yaml_cpp_vendor", "libyaml-cpp-dev"],
    "yaml_cpp_vendor": ["yaml_cpp_vendor", "yaml-cpp"],
    "GTest": ["gtest", "gtest_vendor", "ament_cmake_gtest", "libgtest-dev"],
    "GMock": ["gmock", "gmock_vendor", "ament_cmake_gmock"],
    "Ceres": ["libceres-dev", "ceres-solver"],
    "fmt": ["fmt", "libfmt-dev", "rcpputils"],
    "spdlog": ["spdlog_vendor", "spdlog", "libspdlog-dev"],
    "nlohmann_json": ["nlohmann-json-dev", "nlohmann_json"],
    "tinyxml2": ["tinyxml2_vendor", "tinyxml2", "libtinyxml2-dev"],
    "TinyXML2": ["tinyxml2_vendor", "tinyxml2", "libtinyxml2-dev"],
    "tinyxml2_vendor": ["tinyxml2_vendor"],
    "orocos_kdl": ["orocos_kdl", "orocos_kdl_vendor", "liborocos-kdl-dev", "orocos-kdl"],
    "GeographicLib": ["geographiclib", "libgeographic-dev", "geographiclib-tools"],
    "ompl": ["ompl"],
    "fcl": ["fcl", "libfcl-dev"],
    "octomap": ["octomap", "liboctomap-dev"],
    "Sophus": ["sophus"],
    "SDL2": ["sdl2", "libsdl2-dev"],
    "Qt5": ["qtbase5-dev", "libqt5-core", "libqt5-widgets", "libqt5-gui", "qt5-qmake"],
    "Qt6": ["qt6-base-dev"],
    "glog": ["libgoogle-glog-dev", "glog"],
    "gflags": ["libgflags-dev", "gflags"],
    "benchmark": ["google_benchmark_vendor", "libbenchmark-dev"],
    "pybind11": ["pybind11_vendor", "pybind11-dev", "python3-pybind11"],
    "Protobuf": ["protobuf-dev", "libprotobuf-dev"],
    "CURL": ["libcurl-dev", "curl"],
    "OpenSSL": ["libssl-dev", "openssl"],
    "ZLIB": ["zlib"],
    "xtensor": ["xtensor"],
    "xsimd": ["xsimd"],
    "lz4": ["liblz4-dev"],
    "Bullet": ["bullet"],
    "urdfdom": ["urdfdom", "liburdfdom-dev", "urdf"],
    "urdfdom_headers": ["urdfdom_headers", "liburdfdom-headers-dev", "urdf"],
    "glfw3": ["glfw3", "libglfw3-dev"],
}

# find_package names that never need a package.xml entry
IGNORED_FIND_PACKAGES = {
    "Threads", "PkgConfig", "Python3", "Python", "PythonInterp", "PythonLibs", "OpenMP", "CUDA",
    "CUDAToolkit", "X11", "OpenGL", "Doxygen", "Git", "Java", "MPI", "ament_cmake_core",
    "ament_cmake_test", "PythonExtra",
}

# python top-level module -> rosdep key (for ModuleNotFoundError)
PY_MODULE_KEYS: dict[str, str] = {
    "catkin_pkg": "python3-catkin-pkg",
    "em": "python3-empy",
    "lark": "python3-lark",
    "numpy": "python3-numpy",
    "yaml": "python3-yaml",
    "setuptools": "python3-setuptools",
    "cv2": "python3-opencv",
    "scipy": "python3-scipy",
    "transforms3d": "python3-transforms3d",
    "serial": "python3-serial",
    "requests": "python3-requests",
    "jinja2": "python3-jinja2",
    "netifaces": "python3-netifaces",
    "psutil": "python3-psutil",
    "matplotlib": "python3-matplotlib",
    "PIL": "python3-pil",
    "pytest": "python3-pytest",
    "pandas": "python3-pandas",
    "shapely": "python3-shapely",
    "smbus": "python3-smbus",
    "usb": "python3-usb",
    "pexpect": "python3-pexpect",
    "lxml": "python3-lxml",
    "tf_transformations": "tf_transformations",
}

# python modules that are ROS packages (import name == package name)
ROS_PY_PACKAGES = {
    "rclpy", "launch", "launch_ros", "launch_xml", "launch_yaml", "launch_testing", "launch_testing_ros",
    "ament_index_python", "tf2_ros", "tf2_py", "tf2_geometry_msgs", "tf2_kdl", "cv_bridge",
    "message_filters", "rosbag2_py", "rosidl_runtime_py", "rclpy_message_converter", "image_geometry",
    "sensor_msgs_py", "nav2_simple_commander", "nav2_common", "xacro", "laser_geometry",
    "interactive_markers", "ros2cli", "ros2topic", "ros2param", "rosidl_parser", "ament_copyright",
    "ament_flake8", "ament_pep257", "ament_xmllint", "osrf_pycommon", "tf_transformations",
    "rqt_gui", "rqt_gui_py", "python_qt_binding", "moveit_configs_utils", "controller_manager",
    "ros_gz_bridge", "builtin_interfaces", "angles", "diagnostic_updater", "rcl_interfaces",
}

# CMake commands that are only defined after find_package(<provider>)
CMAKE_COMMAND_PROVIDERS = {
    "ament_target_dependencies": "ament_cmake",
    "ament_package": "ament_cmake",
    "ament_export_dependencies": "ament_cmake",
    "ament_python_install_package": "ament_cmake_python",
    "rosidl_generate_interfaces": "rosidl_default_generators",
    "rosidl_get_typesupport_target": "rosidl_default_generators",
    "ament_auto_find_build_dependencies": "ament_cmake_auto",
    "ament_auto_add_executable": "ament_cmake_auto",
    "ament_auto_add_library": "ament_cmake_auto",
    "ament_auto_package": "ament_cmake_auto",
    "ament_add_gtest": "ament_cmake_gtest",
    "ament_add_gmock": "ament_cmake_gmock",
    "ament_add_pytest_test": "ament_cmake_pytest",
    "ament_lint_auto_find_test_dependencies": "ament_lint_auto",
    "rclcpp_components_register_nodes": "rclcpp_components",
    "rclcpp_components_register_node": "rclcpp_components",
    "pluginlib_export_plugin_description_file": "pluginlib",
    "add_launch_test": "launch_testing_ament_cmake",
    "generate_parameter_library": "generate_parameter_library",
}

# symbol namespace prefix -> package/library likely missing from linking
SYMBOL_HINTS = [
    ("rclcpp_action::", "rclcpp_action"),
    ("rclcpp_lifecycle::", "rclcpp_lifecycle"),
    ("rclcpp_components::", "rclcpp_components"),
    ("rclcpp::", "rclcpp"),
    ("rcutils_", "rcutils"),
    ("rcl_", "rcl"),
    ("tf2_ros::", "tf2_ros"),
    ("tf2::", "tf2"),
    ("cv_bridge::", "cv_bridge"),
    ("cv::", "OpenCV (libopencv-dev)"),
    ("pcl::", "PCL (libpcl-all-dev)"),
    ("YAML::", "yaml-cpp"),
    ("boost::", "Boost"),
    ("KDL::", "orocos_kdl"),
    ("urdf::", "urdf"),
    ("pluginlib::", "pluginlib"),
    ("class_loader::", "class_loader"),
    ("image_transport::", "image_transport"),
    ("message_filters::", "message_filters"),
    ("hardware_interface::", "hardware_interface"),
    ("controller_interface::", "controller_interface"),
    ("realtime_tools::", "realtime_tools"),
    ("ament_index_cpp::", "ament_index_cpp"),
    ("moveit::", "moveit_core"),
    ("nav2_util::", "nav2_util"),
    ("BT::", "behaviortree_cpp"),
    ("rosidl_typesupport", "the interface package (rosidl_get_typesupport_target)"),
]
