#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/string.hpp"
int main(int argc, char ** argv) { rclcpp::init(argc, argv); rclcpp::shutdown(); }
#include <Eigen/Dense>
#include <nanoflann.hpp>
