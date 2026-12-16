#include <chrono>
#include <memory>

#include <geometry_msgs/msg/twist_stamped.hpp>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/battery_state.hpp>
#include <sensor_msgs/msg/laser_scan.hpp>
#include <std_msgs/msg/bool.hpp>

using namespace std::chrono_literals;

class SafetyNode : public rclcpp::Node
{
public:
  SafetyNode() : Node("safety_node")
  {
    estop_sub_ = create_subscription<std_msgs::msg::Bool>(
      "/estop", 10, [this](std_msgs::msg::Bool::SharedPtr m) { stopped_ = m->data; });
    battery_sub_ = create_subscription<sensor_msgs::msg::BatteryState>(
      "battery", 10, [this](sensor_msgs::msg::BatteryState::SharedPtr m) { low_ = m->percentage < 0.15; });
    scan_sub_ = create_subscription<sensor_msgs::msg::LaserScan>(
      "scan", rclcpp::SensorDataQoS(), [this](sensor_msgs::msg::LaserScan::SharedPtr m) { last_scan_ = m; });
    cmd_pub_ = create_publisher<geometry_msgs::msg::TwistStamped>("cmd_vel", 10);
    timer_ = create_timer(10ms, [this]() { tick(); });
    status_timer_ = create_wall_timer(1s, []() {});
  }

  void tick()
  {
    geometry_msgs::msg::TwistStamped cmd;
    cmd.header.stamp = this->now();
    const double max_age = 0.2;
    bool scan_ok = last_scan_ && (this->now() - last_scan_->header.stamp).seconds() < max_age;
    if (stopped_ || low_ || !scan_ok) {
      cmd.twist.linear.x = 0.0;
    }
    cmd_pub_->publish(cmd);
  }

private:
  bool stopped_{false};
  bool low_{false};
  sensor_msgs::msg::LaserScan::SharedPtr last_scan_;
  rclcpp::Subscription<std_msgs::msg::Bool>::SharedPtr estop_sub_;
  rclcpp::Subscription<sensor_msgs::msg::BatteryState>::SharedPtr battery_sub_;
  rclcpp::Subscription<sensor_msgs::msg::LaserScan>::SharedPtr scan_sub_;
  rclcpp::Publisher<geometry_msgs::msg::TwistStamped>::SharedPtr cmd_pub_;
  rclcpp::TimerBase::SharedPtr timer_;
  rclcpp::TimerBase::SharedPtr status_timer_;
};

int main(int argc, char ** argv)
{
  rclcpp::init(argc, argv);
  auto node = std::make_shared<SafetyNode>();
  rclcpp::on_shutdown([node]() { node->tick(); });
  rclcpp::spin(node);
  rclcpp::shutdown();
  return 0;
}
