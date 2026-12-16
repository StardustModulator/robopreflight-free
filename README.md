# RoboPreflight (free)

Preflight checks for robot code — your AI agent runs them before it says "done".

RoboPreflight is a pack for AI coding agents working on ROS 2 / robot code: **deterministic, static
checks** that print evidence (`file:line`, stable rule id, severity, a concrete fix; text, Markdown or
JSON) plus **skills** that tell the agent *when* to run which check and *how* to act on the findings.
No ROS install needed, no network access, no telemetry, and it never executes your code.

This repository is the free edition (MIT): 3 checks (`pkg`, `s2r`, `urdf`),
4 skills (`colcon-build-doctor`, `ros2-agent-rules`, `sim2real-checklist`, `urdf-preflight`) and the MCP server.

## Install

**Claude Code (plugin)**

```
/plugin marketplace add StardustModulator/robopreflight-free
/plugin install robopreflight@robopreflight
```

**Any agent / no plugin system** (Cursor, Codex, …): clone this repo and, from its root:

```bash
./install.sh --help                  # usage only; installs nothing
./install.sh --agents --project .    # skills -> ./.agents/skills (pass your project dir instead of .)
# shared runtime (lib/ + mcp/) defaults to ${XDG_DATA_HOME:-$HOME/.local/share}/robopreflight
RPF="${XDG_DATA_HOME:-$HOME/.local/share}/robopreflight/lib/rpf.py"
python3 "$RPF" urdf tests/fixtures/urdf/good.urdf; echo "exit $?"         # exit 0: clean
python3 "$RPF" urdf tests/fixtures/urdf/bad/URDF007.urdf; echo "exit $?"  # exit 2: unattached link
```

The installer also prints the MCP and rules snippets for Cursor and Codex.

Requires `python3` >= 3.10. Optional, used when importable: `xacro`, `PyYAML`, `lxml`.

## MCP server (free)

`mcp/server.py` is a stdlib-only stdio MCP server. The plugin registers it automatically
(`mcpServers` in `.claude-plugin/plugin.json`); elsewhere run `python3 mcp/server.py --root .`. It exposes 3 tools:

| tool | what it checks |
|---|---|
| `rpf_urdf` | URDF / xacro: tree, joints, limits, inertias, meshes, `$(find pkg)` resolution |
| `rpf_pkg` | package.xml / CMakeLists.txt / setup.py consistency; explains failed colcon build logs |
| `rpf_s2r` | sim-to-real readiness evidence checklist |

List them with `python3 mcp/server.py --root . --list-tools` (`rpf_pkg`, `rpf_s2r`, `rpf_urdf`).

## Use it directly

```bash
python3 lib/rpf.py list
python3 lib/rpf.py urdf path/to/robot.urdf.xacro
python3 lib/rpf.py pkg src/
python3 lib/rpf.py pkg --log log/latest_build/events.log
python3 lib/rpf.py s2r .
python3 lib/rpf.py urdf robot.urdf --format json
```

Exit codes: 0 clean · 1 warnings · 2 errors · 3 tool/usage error.

## Pro

RoboPreflight Pro adds 9 checks and skills (`bag`, `launch`, `mjcf`, `msg`, `nav2`, `qos`, `ros2c`, `sdf`, `tf`): TF trees,
launch files and parameters, ros2_control consistency, QoS compatibility, Nav2 params, MuJoCo sim
stability, ROS message fields, Gazebo SDF + ros_gz bridges and rosbag2 triage.
US$49 one-time, 12 months of updates.

## Development

```bash
python3 -m pip install pytest
python3 -m pytest -q
```

Bug reports and false positives: please open an issue (templates provided). See CONTRIBUTING.md.

## License

MIT — see LICENSE.md (Copyright (c) 2026 Shiva Karri). Version 1.0.2. Changes: CHANGELOG.md.
Questions about Pro or licensing: chakradharihomeshwarashiva@gmail.com.
