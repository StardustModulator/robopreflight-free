"""`s2r` check: sim-to-real readiness scan.

Scans a repository (Python, C++, YAML, launch, URDF/xacro/SDF, MJCF) for *evidence* of each item of the
sim2real checklist (command watchdog, velocity/effort limits, e-stop, sim-time handling, sensor noise, domain
randomization, calibration, logging, ...) and prints PASS / MISSING / UNKNOWN with file:line references.

It is a heuristic evidence finder, not a proof: PASS means "a plausible implementation was found here, go look",
MISSING means "the repo does the thing this item protects against, and no evidence was found", UNKNOWN means
"cannot be inferred from code — ask the user". Comment-only lines and docs (*.md, *.rst) never count.
"""

from __future__ import annotations

import os
import re

from ..core import INFO, NONNEG_INT, WARN, Report, rules_table
from ..core import walk as _walk

TIER = "free"
NAME = "s2r"
SUMMARY = "Sim2real checklist: scan a repo for evidence of watchdogs, limits, e-stop, sim time, noise, DR, logging"

PASS, MISSING, UNKNOWN = "PASS", "MISSING", "UNKNOWN"

RULES = rules_table(
    ("S2R001", INFO, "No command watchdog / timeout found for motion commands"),
    ("S2R002", INFO, "No velocity/acceleration limits found for motion commands"),
    ("S2R003", INFO, "No e-stop / safety-stop path found"),
    ("S2R004", INFO, "No safe-state-on-shutdown/deactivate hook found"),
    ("S2R005", WARN, "use_sim_time is not a launch argument although the repo runs in simulation"),
    ("S2R006", INFO, "No ROS-clock timestamping found (header stamps from node clock)"),
    ("S2R007", INFO, "No control-loop rate / timer period found"),
    ("S2R008", INFO, "Actuation/sensing latency is not modelled in simulation"),
    ("S2R009", INFO, "No actuator effort/torque limits found"),
    ("S2R010", INFO, "Frames/units conventions (REP-103/105) not evident"),
    ("S2R011", INFO, "No calibration data/procedure found"),
    ("S2R012", INFO, "Simulated sensors have no noise model"),
    ("S2R013", INFO, "No handling of sensor dropouts / stale data found"),
    ("S2R014", INFO, "Learning setup without domain randomization"),
    ("S2R015", INFO, "Joint friction/damping not identified (all zero / absent)"),
    ("S2R016", INFO, "QoS never set explicitly"),
    ("S2R017", INFO, "No power/thermal monitoring found"),
    ("S2R018", INFO, "No logging for replay (rosbag/mcap) found"),
    ("S2R019", INFO, "No staged-rollout switch (mock hardware, speed scaling, safe mode) found"),
    ("S2R020", INFO, "Wall-clock time used in ROS node code (ignores sim time)"),
    ("S2R021", INFO, "Wall timers/rates in a repo that runs in simulation"),
    ("S2R022", WARN, "use_sim_time: true hard-coded in a non-simulation parameter file"),
    ("S2R023", WARN, "Command timeout nonpositive or longer than 2 s (review controller units)"),
    ("S2R024", INFO, "Degree-valued parameter names (ROS uses radians)"),
)

SKIP_DIRS = {".git", "build", "install", "log", "node_modules", ".venv", "venv", "__pycache__", ".tox",
             ".mypy_cache", ".pytest_cache", "dist", "site-packages",
             # tests, benchmarks and docs are not evidence that the robot stack does something
             "test", "tests", "testing", "benchmark", "benchmarks", "doc", "docs",
             # vendored code is somebody else's stack
             "third_party", "third-party", "thirdparty", "vendor", "external", "external_deps"}
SKIP_FILES = {"stale.yml", "stale.yaml", "codecov.yml", "mergify.yml", ".pre-commit-config.yaml", "mkdocs.yml",
              "dependabot.yml", "docker-compose.yml", "docker-compose.yaml", "environment.yml", "conda.yaml",
              ".readthedocs.yaml", ".clang-format", "setup.py", "conftest.py"}
MAX_BYTES = 1_000_000


def kind_of(path: str) -> str | None:
    p = path.lower()
    if p.endswith((".launch.py", ".launch.xml", ".launch.yaml", ".launch.yml", ".launch")):
        return "launch"
    if p.endswith(".py"):
        return "py"
    if p.endswith((".cpp", ".cc", ".cxx", ".hpp", ".h", ".hh", ".hxx")):
        return "cpp"
    if p.endswith((".yaml", ".yml")):
        return "yaml"
    if p.endswith((".urdf", ".xacro", ".sdf", ".world", ".gazebo")):
        return "urdf"
    if p.endswith(".xml"):
        return "xml"
    return None


CODE = ("py", "cpp", "launch")
CFG = ("yaml", "launch", "py", "cpp", "urdf", "xml")
ALL = ("py", "cpp", "launch", "yaml", "urdf", "xml")


def _rx(s, flags=re.I):
    return re.compile(s, flags)


# signals that decide whether an item is relevant
SIGNALS = {
    "motion": (ALL, _rx(r"\b(cmd_vel|Twist(Stamped)?|JointTrajectory|joint_trajectory_controller|diff_drive_controller|"
                        r"forward_command_controller|velocity_controllers|effort_controllers|command_interfaces?|"
                        r"MotorCommand|set_velocity|set_torque)\b")),
    "sim": (ALL, _rx(r"(\bgazebo_ros\w*|gz_ros2_control|ign_ros2_control|ros_gz_\w+|ros_ign_\w+|\bgz_sim\b|"
                     r"libgazebo_\w+|<mujoco\b|mujoco_ros\w*|\bimport mujoco\b|\bmj_step\b|MjModel|isaacsim|"
                     r"omni\.isaac|isaaclab|webots_ros2\w*|stage_ros\w*|<gazebo\b)", 0)),
    "rl": (("py", "yaml"), _rx(r"(\bgymnasium\b|\bimport gym\b|stable_baselines3|\brsl_rl\b|legged_gym|isaaclab|"
                              r"omni\.isaac|\bbrax\b|mujoco_playground|\bskrl\b|\bPPO\()")),
    "ros": (CODE, _rx(r"\b(rclpy|rclcpp)\b")),
    "sensors": (ALL, _rx(r"\b(LaserScan|PointCloud2|Imu|Image|CameraInfo|NavSatFix|Range)\b|<sensor\b|"
                         r"\b(lidar|camera|imu)_\w*", 0)),
    "model": (("urdf", "xml"), _rx(r"<(robot|mujoco)\b")),
}

# id, title, priority (1 = highest), relevance signal (None = always), evidence [(kinds, regex)], question, fix
ITEMS = [
    ("S2R001", "Command watchdog / timeout", 1, "motion",
     [(CFG, _rx(r"\b\w*(cmd_vel_timeout|cmd_timeout|command_timeout|velocity_timeout|input_timeout|watchdog\w*|"
                r"deadman\w*|stale_cmd\w*|last_cmd_(time|stamp)\w*|receive_timeout|keepalive\w*)\b"))],
     "What happens on the real robot if the command stream stops (node crash, Wi-Fi drop)? Is there a hardware "
     "watchdog in the motor drivers?",
     "zero the command if no new command arrived within ~2-5 control periods (diff_drive_controller: "
     "cmd_vel_timeout; custom nodes: compare now() - last_cmd_stamp in the control loop); test it by killing the "
     "teleop node while the robot moves on blocks"),
    ("S2R002", "Velocity / acceleration limits", 1, "motion",
     [(CFG, _rx(r"\b(max_vel\w*|max_velocity|max_speed\w*|max_accel\w*|max_acceleration|velocity_limits?|"
                r"acceleration_limits?|has_velocity_limits|has_acceleration_limits|max_linear_\w+|max_angular_\w+|"
                r"speed_limit\w*|vel_limit\w*)\b")),
      (("urdf",), _rx(r"<limit\b[^>]*\bvelocity=\"(?!0(\.0*)?\")[\d.eE+-]+\""))],
     "What are the real robot's safe max speeds/accelerations for first tests (often 20-30% of spec)?",
     "enforce limits in the command path (controller has_velocity_limits/has_acceleration_limits, Nav2 "
     "velocity_smoother, or a clamp in your node), not only in the planner"),
    ("S2R003", "E-stop / safety stop", 1, "motion",
     [(ALL, _rx(r"(\be_?stop\w*|\bemergency_?stop\w*|\brun_?stop\w*|\bsafety_?stop\w*|\bsoft_?stop\w*|\bkill_?switch\w*|"
                r"\bprotective_stop\b|\bhalt_motors\b|\bstop_motors\b|\bsafety_controller\b|/emergency\w*)"))],
     "Is there a hardware e-stop (cuts motor power) and who holds it during tests? Does software see its state?",
     "add a software stop path that latches zero commands (subscribe to an e-stop topic / service, gate the "
     "command mux), in addition to the hardware e-stop; never rely on software alone"),
    ("S2R004", "Safe state on shutdown / deactivate", 2, "motion",
     [(CODE, _rx(r"\b(on_deactivate|on_shutdown|add_on_shutdown|on_cleanup|signal\.signal\s*\(\s*signal\.SIG(INT|TERM)"
                 r"|rclcpp::on_shutdown|context\.on_shutdown|atexit\.register)\b"))],
     "Do the motor drivers brake or coast when the ROS process dies?",
     "on deactivate/shutdown write zero velocity/hold-position commands before releasing the hardware"),
    ("S2R005", "Sim time configurable (use_sim_time launch arg)", 1, "sim+ros",
     [(("launch", "py"), _rx(r"(DeclareLaunchArgument\s*\(\s*(name\s*=\s*)?['\"]use_sim_time['\"]|"
                            r"<arg\s+name=\"use_sim_time\"|LaunchConfiguration\s*\(\s*['\"]use_sim_time['\"]|"
                            # use_sim_time driven by a variable/arg (e.g. SetParameter(name="use_sim_time",
                            # value=use_sim) or {'use_sim_time': use_sim}), not a literal
                            r"use_sim_time['\"]?\s*(:|,\s*value\s*=)\s*(?!(True|False|true|false)\b)[A-Za-z_])"))],
     "Does the same launch file start both sim and real robot?",
     "declare use_sim_time as a launch argument (default false) and pass it to every node, so sim uses /clock "
     "and the real robot never waits for it"),
    ("S2R006", "Timestamps from the ROS clock", 2, "ros",
     [(CODE, _rx(r"(get_clock\(\)\s*\.\s*now\(\)|->now\(\)|this->now\(\)|\bnow\(\)\.to_msg\(\)|"
                 r"header\.stamp\s*=)"))],
     "Are sensor timestamps taken at acquisition (driver) or at publish time?",
     "stamp messages with the node clock (node.get_clock().now()) at acquisition time; never time.time()"),
    ("S2R007", "Control-loop rate / timer periods", 2, None,
     [(("yaml", "launch", "py", "cpp"), _rx(r"\b(update_rate|controller_frequency|publish_rate|publish_frequency|loop_rate|rate_hz|"
                r"control_frequency|create_timer|create_wall_timer|create_rate|WallRate)\b"))],
     "What control rate does the real hardware loop achieve (measure jitter on the target computer)?",
     "make the control rate an explicit parameter and measure it on the target hardware"),
    ("S2R008", "Latency modelled in simulation", 2, "sim",
     [(("py", "yaml"), _rx(r"\b(action_delay\w*|obs(ervation)?_delay\w*|latency_(steps|ms|s|sec|range)\w*|"
                           r"sim(ulated)?_latency\w*|control_delay\w*|delay_steps|lag_steps|actuator_delay\w*|"
                           r"action_latency\w*|obs_latency\w*)\b"))],
     "What is the measured sensing-to-actuation latency on the real robot (incl. network, drivers)?",
     "add an action/observation delay (and its randomization) to the simulation matching measured latency"),
    ("S2R009", "Actuator effort / torque limits", 1, "model",
     [(("urdf",), _rx(r"<limit\b[^>]*\beffort=\"(?!0(\.0*)?\")[\d.eE+-]+\"")),
      (("xml",), _rx(r"\b(forcerange|actuatorfrcrange)=\"")),
      (CFG, _rx(r"\b(effort_limit\w*|max_effort|torque_limit\w*|current_limit\w*|max_torque|max_current)\b"))],
     "What are the motor drivers' continuous and peak torque/current limits?",
     "set effort limits from the motor datasheet (continuous, not peak) in URDF <limit effort> / MJCF forcerange, "
     "and configure the driver's current limit"),
    ("S2R010", "Frames and units (REP-103/105)", 3, None,
     [(CFG, _rx(r"\b(base_link|base_footprint|odom|map)\b"))],
     "Which units/conventions do the drivers use (rad vs deg, ENU vs NED IMU, encoder ticks)?",
     "use SI units and REP-103 (x forward, y left, z up; ENU) / REP-105 frame names (map -> odom -> base_link)"),
    ("S2R011", "Calibration", 2, None,
     [(ALL, _rx(r"\b(camera_matrix|distortion_coefficients|extrinsic\w*|hand_eye\w*|calib\w*|joint_offsets?|"
                r"zero_offsets?|homing_offset\w*|encoder_offset\w*)\b"))],
     "Are cameras, IMU and joint zero offsets calibrated on this robot, and where are the results stored?",
     "version calibration files (camera_info yaml, extrinsics, joint zero offsets) and load them at bringup"),
    ("S2R012", "Sensor noise in simulation", 2, "sim+sensors",
     [(("urdf", "xml", "yaml", "py", "launch"), _rx(r"(<noise\b|\bnoise_std\w*|\bnoise_stddev\w*|\bstddev\b|\bgaussian_noise\w*|\bnoise_scale\w*|"
                r"\badd_noise\b|\bnoise=\"[0-9.]*[1-9]|\bimu_noise\w*|\bnoise_level\w*)"))],
     "What noise/bias levels do the real sensors have (datasheet or a recorded static bag)?",
     "add noise models to simulated sensors (Gazebo <noise>, MJCF sensor noise, Isaac noise) at measured levels"),
    ("S2R013", "Sensor dropouts / stale data", 2, "sensors",
     [(CFG, _rx(r"\b(message_filters|TimeSynchronizer|ApproximateTime\w*|transform_tolerance|sensor_timeout|"
                r"data_timeout|max_age|stale_(data|msg|message|sensor|threshold|timeout)\w*|expected_update_rate|diagnostic_updater|FrequencyStatus|"
                r"TopicDiagnostic|msg_timeout|timeout_sec)\b"))],
     "What should the robot do if a sensor stops publishing (stop, degrade, continue)?",
     "check message age before using it (stamp vs now), and stop or degrade when a sensor goes stale; publish "
     "diagnostics"),
    ("S2R014", "Domain randomization", 1, "rl",
     [(("py", "yaml"), _rx(r"\b(randomiz\w*|domain_rand\w*|friction_range|mass_range|added_mass\w*|push_robots|"
                           r"push_interval\w*|random_(friction|mass|gains|delay)\w*|dr_\w+)\b"))],
     "Which physical parameters are uncertain on the real robot (friction, payload, motor gains, latency)?",
     "randomize friction, masses/COM, motor strength/gains, latency and sensor noise around identified values"),
    ("S2R015", "Friction / damping identified", 3, "model",
     [(("urdf",), _rx(r"<dynamics\b[^>]*\b(damping|friction)=\"(?!0(\.0*)?\")[\d.eE+-]+\"")),
      (("xml",), _rx(r"\b(damping|frictionloss|armature)=\"(?!0(\.0*)?\")[\d.eE+-]")),
      (CFG, _rx(r"\b(sysid|system_identification|identified_\w+)\b"))],
     "Were joint friction/damping/rotor inertia identified on hardware?",
     "identify joint damping/friction/armature (e.g. from free-swing or chirp tests) and put them in the model"),
    ("S2R016", "QoS set explicitly", 3, "ros",
     [(CODE, _rx(r"\b(QoSProfile|rclcpp::QoS|SensorDataQoS|qos_profile_sensor_data|ReliabilityPolicy|"
                 r"DurabilityPolicy|SystemDefaultsQoS|ServicesQoS|KeepLast)\b"))],
     "Does the real network (Wi-Fi, multiple machines) differ from the sim machine?",
     "use sensor-data QoS for high-rate sensors and transient_local for latched data; run the `qos` check"),
    ("S2R017", "Power / thermal monitoring", 3, "motion",
     [(ALL, _rx(r"\b(BatteryState|battery\w*|motor_temp\w*|temperature\w*|thermal\w*|overheat\w*|over_?current\w*|"
                r"voltage\w*)\b"))],
     "What are the battery runtime and motor thermal limits for the planned tests?",
     "monitor battery voltage and motor temperature; stop or derate before limits"),
    ("S2R018", "Logging for replay", 2, None,
     [(("launch", "py", "yaml", "cpp"), _rx(r"(ros2\s+bag\s+record|['\"]bag['\"]\s*,\s*['\"]record['\"]|\brosbag2\w*|"
                                            r"\bmcap\b|\brecord_bag\w*|\bbag_record\w*)"))],
     "Is every hardware test recorded (which topics, where are bags stored)?",
     "record a rosbag (mcap) of commands, joint states, TF and sensors on every hardware run (launch arg "
     "record:=true) so failures can be replayed"),
    ("S2R019", "Staged rollout (mock hardware, speed scaling, safe mode)", 1, "motion",
     [(CFG, _rx(r"\b(use_mock_hardware|mock_components|mock_sensor_commands|(use_)?fake_hardware|"
                r"max_velocity_scaling_factor|max_acceleration_scaling_factor|speed_scale(_factor)?|"
                r"velocity_scale_factor|slow_mode|safe_mode|dry_run|reduced_speed|tether(ed)?)\b"))],
     "What is the rollout plan: mock hardware -> robot on blocks/tethered -> reduced speed in an empty area -> "
     "full speed? Who holds the e-stop?",
     "add a mock-hardware launch option (ros2_control mock_components/GenericSystem) and a speed-scale parameter "
     "for first runs"),
]

WALL_PY = _rx(r"\b(time\.time\(\)|time\.sleep\(|datetime\.(datetime\.)?now\(\))", 0)
WALL_CPP = _rx(r"(std::chrono::system_clock::now\(\)|std::this_thread::sleep_for)", 0)  # steady_clock = durations
WALL_TIMER = _rx(r"\b(create_wall_timer|WallRate|WallTimer)\b", 0)
SIM_TIME_TRUE = _rx(r"^\s*use_sim_time\s*:\s*(true|True|TRUE)\b", 0)
SIM_TIME_FALSE = _rx(r"^\s*use_sim_time\s*:\s*(false|False|FALSE)\b", 0)
SIM_NAME = _rx(r"(sim|gazebo|\bgz|ign|mujoco|isaac|webots|stage)")
TIMEOUT_KEYS = ("cmd_vel_timeout", "cmd_timeout", "command_timeout")
# documented unit of cmd_vel_timeout, by controller package
TIMEOUT_UNITS = {"diff_drive_controller": "seconds", "tricycle_controller": "milliseconds"}
NUMBER = _rx(r"[-+]?(?:(?:0|[1-9][0-9]*)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?", 0)
# the whole comment must be a unit; prose that merely mentions ms says nothing reliable
MS_COMMENT = _rx(r"#\s*(?:in\s+|units?\s*[:=]?\s*)?[\[(]?\s*(?:ms|msecs?|millisec(?:ond)?s?)\s*[\])]?\.?\s*")
# one line of block YAML: indentation and "- " markers, optional key, rest of the line
YAML_LINE = _rx(r"(?P<pre> *(?:- +)*)"
                r"(?:(?:\"(?P<dq>[^\"\\]*)\"\s*|'(?P<sq>[^']*)'\s*|(?P<plain>[^\s\"'#\[\]{},&*!|>%@`-][^:#]*))"
                r":(?=\s|$))?\s*(?P<rest>.*)", 0)
YAML_BLOCK_SCALAR = _rx(r"(?:[&!]\S*\s+)*[|>][0-9+-]*", 0)
DEG_PARAM = _rx(r"^\s*(\w+_(deg|degrees))\s*:", 0)


def add_arguments(p):
    p.add_argument("paths", nargs="+", help="repository / workspace directories (or individual files) to scan")
    p.add_argument("--max-refs", type=NONNEG_INT, default=3, help="file:line references shown per item (default 3)")


class Src:
    __slots__ = ("path", "kind", "lines", "raw", "is_ros")

    def __init__(self, path, kind, lines, raw=None):
        self.path, self.kind, self.lines = path, kind, lines
        self.raw = lines if raw is None else raw  # same line numbers, comments kept
        self.is_ros = kind in CODE and any(("rclpy" in ln or "rclcpp" in ln) for ln in lines)


def _strip_comments(kind, text):
    """Blank out comments (keeping line numbers) so TODO notes never count as evidence."""
    if kind in ("urdf", "xml") or (kind == "launch" and text.lstrip().startswith("<")):
        text = re.sub(r"<!--.*?-->", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    if kind == "cpp":
        text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    lines = text.splitlines()
    out = []
    for ln in lines:
        s = ln.lstrip()
        if kind == "cpp" and s.startswith("//"):
            ln = ""
        elif kind in ("py", "yaml", "launch") and s.startswith("#"):
            ln = ""
        elif kind in ("py", "launch") and (s.startswith('"""') or s.startswith("'''")) and len(s) > 3 and \
                (s.endswith('"""') or s.endswith("'''")):
            ln = ""  # one-line docstring
        elif kind == "yaml" and " #" in ln:
            ln = ln.split(" #", 1)[0]
        out.append(ln)
    return out


def collect(paths, stats: dict | None = None):
    stats = {} if stats is None else stats
    stats.setdefault("too_large", [])
    files = []
    for p in paths:
        if os.path.isfile(p):
            k = kind_of(p)
            if k:
                files.append((p, k))
            continue
        for dp, dns, fns in _walk(p):
            dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
            for fn in sorted(fns):
                if fn in SKIP_FILES or re.search(r"(^test_.*|_test)\.(py|cpp|cc)$", fn):
                    continue
                k = kind_of(fn)
                if k:
                    files.append((os.path.join(dp, fn), k))
    srcs = []
    for path, k in files:
        try:
            if os.path.getsize(path) > MAX_BYTES:
                stats["too_large"].append(path)
                continue
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        if k == "xml" and not re.search(r"<(robot|mujoco|launch|sdf)\b", text[:4096]):
            continue  # unrelated XML (package.xml, pluginlib descriptions, BT trees)
        if k == "xml" and re.search(r"<launch\b", text[:4096]):
            k = "launch"
        srcs.append(Src(path, k, _strip_comments(k, text), text.splitlines() if k == "yaml" else None))
    return srcs


def search(srcs, kinds, rx, limit=None):
    hits = []
    for s in srcs:
        if s.kind not in kinds:
            continue
        for i, ln in enumerate(s.lines, 1):
            m = rx.search(ln)
            if m:
                hits.append((s.path, i, ln.strip()[:120]))
                if limit and len(hits) >= limit:
                    return hits
    return hits


def _ref(hit):
    return f"{hit[0]}:{hit[1]}" if hit[1] else hit[0]


def _calib_files(srcs):
    return [(s.path, None, "calibration file") for s in srcs if re.search(r"calib", os.path.basename(s.path), re.I)]


def run(args) -> Report:
    rep = Report(check=NAME, targets=list(args.paths), rules=RULES)
    missing = [p for p in args.paths if not os.path.exists(p)]
    if missing:
        rep.tool_error = f"path not found: {', '.join(missing)}"
        return rep
    stats: dict = {}
    srcs = collect(args.paths, stats)
    big = stats["too_large"]
    if big:
        rep.notes.append(f"skipped {len(big)} file(s) larger than {MAX_BYTES // 1_000_000} MB (generated or "
                         f"data files): {', '.join(os.path.relpath(b) for b in big[:3])}"
                         + (" ..." if len(big) > 3 else ""))
    if not srcs:
        rep.tool_error = "no source/config files (py, cpp, yaml, launch, urdf/xacro/sdf, MJCF) found" + (
            f" (skipped {len(big)} file(s) larger than {MAX_BYTES // 1_000_000} MB)" if big else "")
        return rep
    signals = {}
    for name, (kinds, rx) in SIGNALS.items():
        h = search(srcs, kinds, rx, limit=1)
        signals[name] = h[0] if h else None
    if signals["sim"] is None:
        worlds = [s.path for s in srcs if s.path.endswith((".world", ".sdf"))]
        signals["sim"] = (worlds[0], None, "world file") if worlds else None
    rep.meta["files_scanned"] = len(srcs)
    rep.meta["signals"] = {k: (_ref(v) if v else None) for k, v in signals.items()}
    # a deployable stack commands motion from its launch/config files; a library or framework (physics engine,
    # planner, robot description) only has motion *code*: its MISSING items concern the application using it
    deploy = search(srcs, ("launch", "yaml"), SIGNALS["motion"][1], limit=1)
    rep.meta["deployment_evidence"] = _ref(deploy[0]) if deploy else None
    checklist = []
    for rid, title, prio, rel, evid, question, fix in ITEMS:
        refs = []
        for kinds, rx in evid:
            refs += search(srcs, kinds, rx, limit=50)
        if rid == "S2R011":
            refs = _calib_files(srcs) + refs
        rels = rel.split("+") if rel else []
        relevant = all(signals.get(r_) is not None for r_ in rels)
        if refs:
            status = PASS
        elif rel is not None and relevant:
            status = MISSING
        else:
            status = UNKNOWN
        entry = {"id": rid, "title": title, "priority": prio, "status": status,
                 "refs": [f"{p}:{ln}" if ln else p for p, ln, _ in refs[: args.max_refs]],
                 "n_refs": len(refs)}
        if status != PASS:
            entry["ask_user"] = question
        checklist.append(entry)
        if status == PASS:
            continue
        why = ("relevant because the repo has " + " and ".join(
            f"{r_} code (e.g. {_ref(signals[r_])})" for r_ in rels) if rels and relevant else
            "cannot be inferred from the code")
        if status == MISSING:
            lib = not deploy
            rep.add(rid, f"[P{prio}] {title}: MISSING — no evidence found; {why}"
                    + ("; no launch/config file commands motion (library/framework view), so reported as info"
                       if lib else ""), fix=fix, evidence=f"ask the user: {question}",
                    severity=INFO if lib else None)
        else:
            rep.add(rid, f"[P{prio}] {title}: UNKNOWN — {why}", fix=fix, evidence=f"ask the user: {question}",
                    severity=INFO)
    anti_patterns(srcs, signals, rep, args)
    rep.meta["checklist"] = checklist
    order = {MISSING: 0, UNKNOWN: 1, PASS: 2}
    lines = []
    for e in sorted(checklist, key=lambda e: (e["priority"], order[e["status"]], e["id"])):
        refs = (" — " + ", ".join(e["refs"]) + (f" (+{e['n_refs'] - len(e['refs'])} more)"
                                                if e["n_refs"] > len(e["refs"]) else "")) if e["refs"] else ""
        lines.append(f"[{e['status']:7s}] P{e['priority']} {e['id']} {e['title']}{refs}")
    c = {s: sum(1 for e in checklist if e["status"] == s) for s in (PASS, MISSING, UNKNOWN)}
    lines.append(f"\n{c[PASS]} PASS, {c[MISSING]} MISSING, {c[UNKNOWN]} UNKNOWN (UNKNOWN = ask the user; PASS = "
                 "evidence found, verify it is actually wired in)")
    rep.sections.append(("Sim2real checklist", "\n".join(lines)))
    rep.notes.append(f"scanned {len(srcs)} files; signals: " + ", ".join(
        f"{k}={'yes' if v else 'no'}" for k, v in signals.items()))
    return rep


def _yaml_entries(lines):
    """Yield (line number, parent keys, key, value, comment, text without comment) for block-style mappings.

    Not a YAML parser: flow mappings are ignored, literal/folded scalar bodies are skipped.
    """
    stack: list = []  # (column, key) of the open parent mappings
    scalar_col = None  # lines indented deeper than this belong to a literal/folded scalar
    for no, ln in enumerate(lines, 1):
        if not ln.strip():
            continue
        if scalar_col is not None and len(ln) - len(ln.lstrip(" ")) > scalar_col:
            continue
        scalar_col = None
        m = YAML_LINE.match(ln)
        pre, rest = m["pre"], m["rest"]
        hash_ = re.search(r"(?:^|\s)#", rest)
        value = (rest[:hash_.start()] if hash_ else rest).strip()
        comment = rest[hash_.start():].strip() if hash_ else ""
        key = next((k for k in m.group("dq", "sq", "plain") if k is not None), None)
        if key is None:
            if "-" in pre and YAML_BLOCK_SCALAR.fullmatch(value):
                scalar_col = pre.rindex("-")
            continue
        key, col = key.strip(), len(pre)
        while stack and stack[-1][0] >= col:
            stack.pop()
        yield no, tuple(k for _, k in stack), key, value, comment, (ln[:m.start("rest")] + value).strip()
        stack.append((col, key))
        if YAML_BLOCK_SCALAR.fullmatch(value):
            scalar_col = col


def _node_name(keys):
    """Fully qualified node name as a tuple: ("/robot", "base") and ("/robot/base",) are the same node."""
    return tuple(p for k in keys for p in k.split("/") if p not in ("", "*", "**"))


def _declared_types(entries):
    """{node name: controller packages declared for it} from controller managers and the controllers themselves."""
    types: dict = {}
    for _, parents, key, value, _, _ in entries:
        if key != "type" or not value:
            continue
        if parents[-1:] == ("ros__parameters",):
            node = _node_name(parents[:-1])
        elif parents[-2:-1] == ("ros__parameters",) and _node_name(parents[:-2])[-1:] == ("controller_manager",):
            node = _node_name(parents[:-2])[:-1] + _node_name(parents[-1:])
        else:
            continue
        types.setdefault(node, set()).add(value.strip("\"'").split("/")[0])
    return types


def _timeout_unit(parents, key, comment, types):
    """(unit, why). Heuristic: known controller convention, then a unit-only comment, then assumed seconds."""
    node = _node_name(parents[:-1] if parents[-1:] == ("ros__parameters",) else parents)
    if key == "cmd_vel_timeout" and node and "ros__parameters" not in node:
        # own namespace first, then a root controller manager, then the conventional controller name
        packages = types.get(node) or types.get(node[-1:]) or {node[-1]}
        package = next(iter(packages)) if len(packages) == 1 else None
        if package in TIMEOUT_UNITS:
            return TIMEOUT_UNITS[package], f"{package} convention"
    if MS_COMMENT.fullmatch(comment):
        return "milliseconds", "unit comment"
    return "seconds", "assumed, controller convention unknown"


def anti_patterns(srcs, signals, rep, args):
    # S2R020 wall clock in ROS nodes
    hits = []
    for s in srcs:
        if not s.is_ros:
            continue
        rx = WALL_PY if s.kind in ("py", "launch") else WALL_CPP if s.kind == "cpp" else None
        if rx is None:
            continue
        for i, ln in enumerate(s.lines, 1):
            if rx.search(ln):
                hits.append((s.path, i, ln.strip()[:100]))
    if hits:
        p, ln, txt = hits[0]
        rep.add("S2R020", f"{len(hits)} wall-clock call(s) in ROS node code (first: `{txt}`)", file=p, line=ln,
                evidence="; ".join(f"{h[0]}:{h[1]}" for h in hits[1:args.max_refs + 1]) or None,
                fix="use node.get_clock().now() / this->now() for stamps and node rates/timers for loops; wall "
                    "time ignores use_sim_time, so timing differs between sim (paused/slowed /clock) and real")
    # S2R021 wall timers in a sim repo
    if signals.get("sim"):
        hits = [h for h in search(srcs, CODE, WALL_TIMER)]
        if hits:
            p, ln, txt = hits[0]
            rep.add("S2R021", f"{len(hits)} wall timer/rate(s) (first: `{txt}`); with use_sim_time they keep "
                    "running on wall time while the simulation is paused or slower than real time", file=p, line=ln,
                    fix="use create_timer() (node clock) for control loops that must follow sim time; keep wall "
                        "timers only for watchdogs that must fire even when /clock stops, and for /clock publishers")
    # S2R022 use_sim_time hard-coded true in non-sim yaml
    for s in srcs:
        if s.kind != "yaml" or SIM_NAME.search(os.path.basename(s.path).lower()):
            continue
        trues = [i for i, ln in enumerate(s.lines, 1) if SIM_TIME_TRUE.search(ln)]
        if not trues:
            continue
        falses = sum(1 for ln in s.lines if SIM_TIME_FALSE.search(ln))
        mixed = falses > 0
        rep.add("S2R022", (f"use_sim_time: true at {len(trues)} place(s) while {falses} other section(s) of this "
                           "file say false — nodes started from it disagree about the clock" if mixed else
                           "use_sim_time: true is hard-coded in a parameter file that is not simulation-specific")
                + "; on the real robot (no /clock) those nodes never advance their timers, unless the launch file "
                  "overrides the key (e.g. Nav2 bringup's RewrittenYaml does)", file=s.path, line=trues[0],
                severity=None if mixed else INFO,
                evidence=", ".join(f"line {i}" for i in trues[1:4]) or None,
                fix="set false in the file and drive it from a use_sim_time launch argument, or move sim-only values "
                    "into a *_sim.yaml")
    # S2R023 timeout values
    for s in srcs:
        if s.kind != "yaml":
            continue
        if not any(key in ln for ln in s.lines for key in TIMEOUT_KEYS):
            continue
        entries = [e for e in _yaml_entries(s.raw) if e[2] == "type" or e[2] in TIMEOUT_KEYS]
        types = _declared_types(entries)  # per file: another file may configure another robot
        for i, parents, key, value, comment, text in entries:
            if key not in TIMEOUT_KEYS or not NUMBER.fullmatch(value):
                continue
            unit, why = _timeout_unit(parents, key, comment, types)
            v = float(value) / (1000.0 if unit == "milliseconds" else 1.0)
            if v <= 0 or v > 2.0:
                risk = ("is nonpositive; check for a disabled watchdog or rejected configuration"
                        if v <= 0 else f"may allow a stale command for {v:g} s")
                rep.add("S2R023", f"{key}: {value} {risk}; unit: {unit} ({why})",
                        file=s.path, line=i, evidence=text,
                        fix="use a timeout of a few control periods (diff_drive_controller default 0.5 s), in the "
                            "unit the controller expects")
    # S2R024 degree-named params
    hits = search(srcs, ("yaml",), DEG_PARAM)
    if hits:
        p, ln, txt = hits[0]
        rep.add("S2R024", f"{len(hits)} parameter(s) named *_deg/*_degrees (first: `{txt}`)", file=p, line=ln,
                fix="ROS interfaces use radians (REP-103); make sure the code converts exactly once")
