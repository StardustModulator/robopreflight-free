---
name: ros2-agent-rules
description: Working rules for coding agents in ROS 2 robotics repos. Use whenever writing or editing ROS 2 code or config (rclpy/rclcpp nodes, launch files, package.xml/CMakeLists/setup.py, parameter YAML, URDF/xacro, ros2_control, Nav2, QoS), and when the user asks to install "ROS rules" for Claude Code, Cursor or Codex. Prevents invented topics/fields, edits in build/install, symlink-install surprises, QoS and frame/unit mistakes, sim-time bugs, unsafe limit changes, and "done" claims without running builds, tests and preflight checks.
---

# ROS 2 agent rules

Apply these rules while working in any ROS 2 repo. The same text, ready to drop into other agents'
rule files, is in `references/AGENTS.md`.

## Rules (short form)

1. **Never invent interfaces.** Topic/service/action/param/frame names, message types and fields must be
   verified: `ros2 interface show pkg/msg/Type`, `ros2 topic list -t`, `ros2 topic info -v /t`, or the
   `.msg`/YAML in the source tree. If unverifiable: say so, ask, and mark the assumption in a comment.
   Check `$ROS_DISTRO` before using distro-specific APIs/params.
2. **Edit `src/` only** — never `build/`, `install/`, `log/`. Rebuild with
   `colcon build --symlink-install --packages-select <pkg>` and source `install/setup.bash`.
   Symlink-install covers Python and *installed* data files only; C++ and newly added launch/config
   files need a rebuild (and an install rule); after switching install modes, remove that package's
   `build/` and `install/` dirs.
3. **Dependencies in both places**: `package.xml` and `CMakeLists.txt` (`find_package` + linking) or
   `setup.py`; `rosdep install --from-paths src -y --ignore-src`.
4. **Parameters**: YAML node keys must match the full node name or values are silently ignored;
   declare before use. **Time**: stamps from the node clock, never `time.time()`; `use_sim_time` from one
   launch argument, true only in simulation; no sleeping in callbacks.
5. **QoS**: sensor topics best-effort (`SensorDataQoS`); reliable sub + best-effort pub = no data;
   transient_local for `/map`, `/robot_description`, `/tf_static`.
6. **Frames/units**: SI, radians, REP-103 axes, REP-105 `map → odom → base_link`; one parent and one
   publisher per frame. ros2_control joint names identical in URDF, controller YAML and spawners.
7. **Safety**: never raise limits, lengthen/disable watchdogs, or bypass e-stops without explicit
   approval; never move real hardware unless the user confirmed a safe state.
8. **Evidence before "done"**: build, `colcon test` + `colcon test-result --verbose`, and the matching
   preflight checks below. Say what was not verified.

## Preflight checks to run before claiming done

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/lib/rpf.py" urdf robot.urdf.xacro       # URDF/xacro edits
python3 "${CLAUDE_PLUGIN_ROOT}/lib/rpf.py" pkg src/my_pkg              # package.xml / CMake / setup.py
python3 "${CLAUDE_PLUGIN_ROOT}/lib/rpf.py" s2r .                       # before running on hardware
```

Pro checks when installed: `launch`, `tf`, `ros2c`, `qos`, `nav2`, `mjcf` (see their skills). Run
`python3 "${CLAUDE_PLUGIN_ROOT}/lib/rpf.py" list` to see what this installation has.

## Installing these rules for other agents

Copy `references/AGENTS.md` (in this skill's directory) — ask the user before writing into their repo:

- **Claude Code**: installing the RoboPreflight plugin already loads this skill on ROS work. To make the
  rules always-on, append `references/AGENTS.md` to the repo's `CLAUDE.md` (project) or
  `~/.claude/CLAUDE.md` (all projects).
- **Cursor**: save `references/ros2.mdc` as `.cursor/rules/ros2.mdc` in the repo (it scopes itself to
  ROS file globs).
- **Codex CLI / other AGENTS.md readers**: copy `references/AGENTS.md` to `AGENTS.md` at the repo root
  (merge with an existing one; nested `AGENTS.md` in a subdirectory applies to that subtree).

Outside the Claude Code plugin, run `./install.sh --agents --project DIR` from the plugin / download root.
It copies skills to `DIR/.agents/skills`, fills in the install path, and prints the Cursor and Codex MCP + rules
snippets. In manually copied text, replace `<path-to-robopreflight>` with the real install path (or delete the
preflight section if the checks are not installed).

## Do NOT

- Do not silently overwrite an existing `AGENTS.md`, `CLAUDE.md` or Cursor rule — merge and show the diff.
- Do not present these rules as ROS/OSRF guidance; they are this pack's conventions with REP references.
