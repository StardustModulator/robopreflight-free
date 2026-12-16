# ROS 2 rules for coding agents (RoboPreflight)

<!-- Drop-in for AGENTS.md (Codex and other AGENTS.md readers) or CLAUDE.md. Keep it near the top. -->

## Never invent interfaces
- Do not invent topic, service, action, parameter or frame names, message types or message fields.
  Verify first: `ros2 interface show <pkg>/msg/<Type>`, `ros2 topic list -t`, `ros2 topic info -v /topic`,
  `ros2 param list /node`, or find the `.msg`/`.srv`/`.yaml` in the source tree. If you cannot verify,
  say so and ask; write the assumption in a comment.
- Check the distro (`echo $ROS_DISTRO`; Humble/Jazzy/Kilted/Rolling differ in APIs, Nav2 parameter
  names, Gazebo Classic vs `gz`). Do not mix distro-specific code.

## Workspace and build
- Edit sources under `src/` only. Never edit `build/`, `install/` or `log/` — colcon regenerates them.
- `colcon build --symlink-install --packages-select <pkg>`; then `source install/setup.bash` in every new shell.
  `--symlink-install` only symlinks Python modules and files that are *installed* (setup.py `data_files`,
  CMake `install(DIRECTORY|FILES)`): C++ always needs a rebuild, and a new launch/config file needs an
  install rule plus one rebuild. After switching symlink ↔ copy installs, delete `build/<pkg>` and `install/<pkg>`.
- New dependency → update `package.xml` **and** `CMakeLists.txt` (`find_package` + target linking) or
  `setup.py`; install with `rosdep install --from-paths src -y --ignore-src`.
- Use `FindPackageShare`/`get_package_share_directory` in launch files; never absolute paths.

## Parameters, launch, time
- YAML parameter blocks must match the node's full name (`/ns/node: ros__parameters:` or `node:`);
  a mismatch is silently ignored. Declare parameters before reading them.
- Timestamps come from the node clock (`node.get_clock().now()`, `this->now()`), never `time.time()`.
  `use_sim_time` is true only in simulation and is passed to every node from one launch argument.
- Do not block in callbacks (`sleep`, busy loops); use timers and executors.

## QoS, frames, units
- Sensors: best-effort / `SensorDataQoS`; a *reliable* subscriber gets nothing from a *best-effort*
  publisher. Latched data (`/map`, `/robot_description`, `/tf_static`): transient_local.
  Check with `ros2 topic info -v`.
- SI units and radians (REP-103: x forward, y left, z up). Frames per REP-105: `map → odom → base_link`.
  Every frame has exactly one parent and one publisher; static transforms go on `/tf_static`.
- ros2_control: joint names must match in URDF `<ros2_control>`, controller YAML and spawner args.

## Safety
- Never raise velocity/effort/acceleration limits, lengthen or disable watchdogs/timeouts, or
  bypass e-stops without explicit user approval.
- Never run anything that moves real hardware unless the user confirmed the robot is in a safe state
  (on blocks/tethered, e-stop in hand).

## Before you say "done"
- Build, then `colcon test --packages-select <pkg>` and `colcon test-result --verbose`.
- Run the RoboPreflight checks for what you changed (`RPF="python3 <path-to-robopreflight>/lib/rpf.py"`):
  URDF/xacro → `$RPF urdf <file>`; package.xml/CMake/setup.py → `$RPF pkg <pkg_dir>`;
  launch → `$RPF launch <file>`; TF → `$RPF tf <launch/urdf>`; ros2_control → `$RPF ros2c <dir>`;
  QoS → `$RPF qos <ws/src>`; Nav2 params → `$RPF nav2 <yaml> --distro <distro>`; MuJoCo → `$RPF mjcf <scene.xml>`;
  before hardware → `$RPF s2r <repo>`. (Some checks are Pro-only; skip what is not installed.)
- Report what you verified and what you could not (e.g. "not run: no ROS installed here").
