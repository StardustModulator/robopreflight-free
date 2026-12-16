# Changelog

All notable changes to RoboPreflight. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow semver. The Pro
licence includes updates released within 12 months of purchase; a licence key never
stops working.

## [1.0.2] — 2026-12-16

Rules and findings for real inputs are unchanged.

### Changed
- `tf` with no transforms or frame parameters in its inputs, `ros2c` with no ros2_control setup at
  all and `msg` with no checkable Python file now exit 3 ("nothing audited") instead of CLEAN. When
  `tf` comes out empty because `xacro` is not installed, or because xacro expansion failed, the
  message says so (and suggests `--xacro-arg`). The skills explain the new exit 3.
- The Claude Code plugin declares its MCP server in `.claude-plugin/plugin.json` instead of a root
  `.mcp.json` (which `claude` also read as a broken project MCP config when started inside a clone).
- The MCP server rejects a non-string `path` argument with a clear tool error.
- Licences, site and READMEs name the licensor (Shiva Karri) and the support e-mail; the terms and
  privacy pages say who sells the licence and who is responsible for buyer data.
- Site: names the `LAUNCH39` code next to the launch price (and drops the launch price once the
  window ends); accessibility pass (the skip link no longer skips the main heading, keyboard-focusable
  terminal scroll region, table header scopes, visible focus ring).

### Fixed
- **`install.sh` could delete user files.** `--lib-dir ~` (or any existing folder) replaced that folder's
  `lib/` and `mcp/` on install, and `--uninstall` then removed the **whole folder**. The installer now
  refuses a non-empty folder it did not create, marks its own folder, and on uninstall removes only what
  it installed (the folder itself only if that leaves it empty).
- No more hangs on special files: a fifo/socket/device given as input is a tool error, and one inside a
  scanned directory is skipped (before, `urdf` hung on a fifo next to the URDF, and `tf`, `ros2c`,
  `nav2`, `bag`, `sdf` hung on one given directly or inside the tree).
- An unreadable input file is a tool error ("permission denied") instead of CLEAN; a symlink loop or
  dangling symlink says "broken symlink" instead of "not found".
- Deep models: a 1500-link serial chain (`tf`) or 1500 nested MJCF bodies (`mjcf`) are checked
  instead of failing with `RecursionError`; absurd nesting gets a "nested too deeply" message. Where
  a bigger-stack worker thread cannot start, the check runs inline instead of failing.
- `urdf`: the bound on the "who includes this file" scan now covers the whole walk.
- `s2r` says when it skipped files larger than 1 MB.
- `mjcf` on MuJoCo ≥ 4 models with multi-control actuators (e.g. `<orientation>`) failed with
  "internal error: IndexError" (it assumed one control per actuator).
- Printing to a non-UTF-8 stdout (Windows consoles when output is piped, Latin-1 locales) crashed
  with a `UnicodeEncodeError` traceback and exit 1 ("warnings"); characters that cannot be encoded
  are now escaped. `-o` also copes with file names that are not valid UTF-8.
- Numeric options are validated: a negative or zero `--duration`/`--max-steps` (mjcf), `--gap-factor`/
  `--max-messages` (bag) etc. silently skipped work and still reported CLEAN, and `nan`/`inf` ended in
  "internal error". They are now usage errors (exit 3); the MCP tool schemas publish the same bounds.
- Markdown reports: code spans and fences survive backticks in file names and section text.

## [1.0.1] — 2026-12-15

Rules, findings and exit codes for real inputs are unchanged.

### Changed
- **Nothing to audit is now an error, not a clean pass.** `pkg`, `tf`, `ros2c`, `qos`, `msg`, `sdf`
  and `bag` given an empty directory (or a path without anything they can check) exit 3 with a hint
  on what to pass, instead of reporting CLEAN / exit 0, which an agent would read as "audited, no issues".
- **Free edition: asking for a Pro check explains itself.** `rpf.py nav2 …` in the free edition, and
  the MCP tool `rpf_nav2` on the free server, now say it is a Pro check and where to get Pro (exit 3 /
  a tool result with `isError`), instead of argparse's "invalid choice" or a bare "unknown tool".
  Unknown tool names are still a JSON-RPC protocol error.
- `urdf` given a directory, and `nav2` given a directory of params files, name the candidate files.
- `--help` on `rpf` and every `rpf <check>` lists the exit codes.

### Fixed
- `rpf.py <check> … -o missing/dir/report.json` crashed with a traceback and exit 1 (which means
  "warnings"); it is now `rpf: cannot write --output …` with exit 3.
- Pro README: added the "Licence key" section (key file or `$RPF_LICENSE_KEY`, `license status`,
  works offline, never blocks a check).
- The MCP demo transcript understated the Pro server's tool count; it now shows all 12.

## [1.0.0] — 2026-12-11

First public release.

### Added
- **12 deterministic, offline checks** (`python3 lib/rpf.py <check>`; Markdown, JSON or text;
  exit codes 0 clean · 1 warnings · 2 errors · 3 tool/usage error), 280 rules with stable ids:
  - Free: `urdf` (URDF/xacro tree, inertia, limits, axes, meshes, ros2_control refs), `pkg`
    (package.xml/CMake/setup.py audit + colcon build-log classifier), `s2r` (sim2real evidence scan).
  - Pro: `tf` (merged static TF tree), `launch` (launch/params audit; launch files are parsed, never
    executed), `ros2c` (ros2_control URDF ⇄ controller YAML ⇄ spawners), `qos` (static pub/sub QoS
    compatibility), `nav2` (Nav2 params, BT XML, distro migrations), `mjcf` (MuJoCo static lint,
    explained compile errors, settle/timestep/nudge probes), `msg` (message/service/action types and
    fields used in Python), `sdf` (Gazebo SDF + ros_gz_bridge consistency), `bag` (rosbag2 sqlite3 +
    MCAP triage with the standard library only).
- **13 skills**: free `urdf-preflight`, `colcon-build-doctor`, `sim2real-checklist`,
  `ros2-agent-rules`; Pro `tf-tree-audit`, `launch-audit`, `ros2-control-consistency`, `qos-audit`,
  `nav2-params-audit`, `mjcf-sim-stability`, `ros-msg-field-check`, `gazebo-sdf-scenario`,
  `rosbag-triage`.
- **MCP server in both editions** (stdlib, stdio): the free edition exposes the 3 free checks, Pro
  exposes all 12. Path allow-list (`--root`), protocol versions 2024-11-05 … 2026-07-28.
- Claude Code plugin + single-plugin marketplace in each edition; `install.sh` for Cursor, Codex and
  other agents (skills copy + MCP/rules snippets, `--dry-run`, `--uninstall`).
- Offline licence keys for Pro (`rpf.py license status|verify`): Ed25519 signatures verified in pure
  Python, no network, no telemetry. Honour system: without a key, Pro checks print one stderr line
  and work normally; findings and exit codes are never changed.
- Reproducible release archives (zip + tar.gz per edition, SHA256SUMS).

### Fixed (since the 0.x release candidates)
- `pkg`: findings that depend on "the first file that imports X" (PKG026/PKG027) no longer depend
  on filesystem directory order, so reports are identical across machines.
- YAML without PyYAML: deeply nested flow collections give a clear "nesting too deep" message
  instead of an internal RecursionError.

### Calibration
- Every rule calibrated on public repositories (44 cloned as fixtures, incl. Nav2, TurtleBot3,
  ros2_control_demos, MoveIt resources, MuJoCo Menagerie, gz-sim, rosbag2); 57 reproducible demos
  with recorded commit SHAs.

## Pre-1.0 history (condensed; never released)

- 0.3 (2026-12-04): `msg`, `sdf` and `bag` checks + skills; plugin icon.
- 0.2 (2026-12-04): hardening sweep on 18 unseen public repos (0 crashes, every noisy rule fixed or
  downgraded to warn/info), crash fixes for deeply nested YAML and unreadable files.
- 0.1 (2026-12-03): core (Finding/Report, renderers, exit codes), `urdf`, `pkg`, `tf`, `launch`,
  `ros2c`, `qos`, `nav2`, `mjcf`, `s2r`; stdlib MCP server; plugin packaging; `install.sh`.
