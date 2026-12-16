---
name: colcon-build-doctor
description: Diagnose and prevent ROS 2 colcon build/install failures. Use when `colcon build` fails or warns (missing header, "Could not find a package configuration file", undefined reference, ModuleNotFoundError, setuptools/--symlink-install errors, rosidl errors), when `ros2 run`/`ros2 launch` cannot find an executable, launch file or config after building, and BEFORE committing new/edited package.xml, CMakeLists.txt, setup.py or setup.cfg. Static audit + log classifier with file:line evidence; no ROS install needed.
---

# colcon build doctor

Two modes of the `pkg` check:
1. **Static audit** of a workspace (package.xml ⇄ CMakeLists.txt ⇄ setup.py/setup.cfg ⇄ files on disk).
2. **Log classifier** (`--log`) that maps colcon/CMake/compiler/Python errors to a cause and the exact package.xml / CMake line to add.

## When to run

- A build failed: save the output (`colcon build 2>&1 | tee build.log`, or use `log/latest_build/<pkg>/stdout_stderr.log`) and run the log mode first.
- After adding a dependency, node, launch/config/urdf directory, message type, or Python entry point.
- When `ros2 run <pkg> <exe>` says "No executable found" or `ros2 launch` / `get_package_share_directory()` cannot find a file that exists in the source tree.
- Before handing package changes back to the user.

## Commands

```bash
# static audit (one or more workspace/src dirs; --package limits the audit)
python3 "${CLAUDE_PLUGIN_ROOT}/lib/rpf.py" pkg path/to/ws/src [--package my_pkg] [--format md|json]

# classify a build log (optionally together with the audit)
python3 "${CLAUDE_PLUGIN_ROOT}/lib/rpf.py" pkg --log build.log [path/to/ws/src]
```

Exit code: 0 clean (info only), 1 warnings, 2 errors, 3 tool error.

## Reading the output

`file:line: severity RULE: message` + `fix:`. PKG rules point into package.xml / CMakeLists.txt /
setup.py / the offending source file; LOG rules point at the log line and name the package from
colcon's `--- stderr: <pkg>` block. In log mode, fix the **first** error of the earliest failing
package; later failures are usually knock-on. Rule list: `references/rules.md`.

## How to fix, by class

- **Missing dependency (PKG002/003/026, LOG001/002/003/004/015)**: add the key to package.xml (`<depend>` for C++ libs used in headers, `<exec_depend>` for Python/launch runtime, `<test_depend>` inside `if(BUILD_TESTING)`), plus `find_package(X REQUIRED)` and `ament_target_dependencies(target X)` / `target_link_libraries` for C++. Then `rosdep install --from-paths src -y --ignore-src`. The suggested keys come from an embedded table; when ROS is available confirm with `rosdep resolve <key>`.
- **Not installed (PKG006/009/017/008)**: CMake → `install(DIRECTORY launch config DESTINATION share/${PROJECT_NAME})` (no trailing slash unless you want the files flattened). Python → `(os.path.join('share', package_name, 'launch'), glob('launch/*'))` in data_files (files, not directories: PKG028).
- **ros2 run cannot find executable (PKG010/011/012/013/014/007/016)**: entry point module/function must exist; `resource/<pkg>` marker must exist; setup.cfg needs `script_dir=$base/lib/<pkg>` and `install_scripts=$base/lib/<pkg>`; names must match package.xml; CMake-installed scripts need a shebang and `chmod +x` (required with `--symlink-install`).
- **Interfaces (PKG022-024, LOG008)**: `<buildtool_depend>rosidl_default_generators</buildtool_depend>`, `<exec_depend>rosidl_default_runtime</exec_depend>`, `<member_of_group>rosidl_interface_packages</member_of_group>`.
- **Environment (LOG005/009/010/011/012)**: source `/opt/ros/$ROS_DISTRO/setup.bash`; deactivate conda/venv that lack `catkin_pkg`/`em`; `empy==3.3.4`; delete `build/<pkg> install/<pkg>` after moving a workspace or switching setuptools; `--parallel-workers 1` on OOM.
- **Info rules (PKG004/015/017/027/029, LOG014/017)**: report, but only change them if the user wants cleanup.

## Do NOT

- Do not add dependencies the code does not use just to silence a finding; fix the code or the finding's cause.
- Do not delete `build/ install/ log/` as a first resort — only for LOG010/LOG005-type stale-state errors.
- Do not `pip install` ROS packages (rclpy, launch_ros, *_msgs); they come from the ROS install/rosdep.
- Do not call findings in third-party repositories "bugs"; they are lint findings with evidence.
- Re-run the audit (and the build) after fixing; finish when errors are gone and warnings are explained.
