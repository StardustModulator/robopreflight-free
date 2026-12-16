# Sim2real checklist (prioritized)

P1 = can hurt people/hardware or invalidate the test; P2 = makes sim results misleading; P3 = hygiene.
"Scan" = what `rpf s2r` looks for (rule ID). "Ask" = facts only the user/hardware can provide.

## P1 — before any powered motion

| # | Item | Why | Scan | Ask / verify on hardware |
|---|---|---|---|---|
| 1 | Hardware e-stop + software stop path | Software can hang; only a power cut is certain | S2R003 | Who holds the e-stop? Does it cut motor power? Is its state visible to software? |
| 2 | Command watchdog / timeout | A crashed teleop/planner must not leave the last velocity applied | S2R001, S2R023 | Kill the command node while the robot is on blocks: wheels/joints must stop within the timeout |
| 3 | Velocity/acceleration limits in the command path | Planners can output anything; limits must be enforced downstream | S2R002 | First-test limits (20–30 % of spec), not datasheet maxima |
| 4 | Actuator effort/current limits | Sim torque ≠ real motor; mis-set limits = broken gearboxes or no motion | S2R009 | Continuous vs peak torque, driver current limit |
| 5 | Sim time vs wall time | A real robot with `use_sim_time: true` waits forever for /clock | S2R005, S2R022, S2R020, S2R021 | Which launch file is used on the robot? |
| 6 | Staged rollout plan | Find mistakes at the lowest energy | S2R019 | mock hardware → on blocks / tethered → slow in empty area → normal |
| 7 | Domain randomization (if a policy was trained) | Policies overfit sim parameters | S2R014 | Which params are uncertain (friction, payload, motor strength, latency)? |

## P2 — sim fidelity and observability

| # | Item | Why | Scan | Ask / verify |
|---|---|---|---|---|
| 8 | Control rate and jitter | Controllers tuned at 1 kHz in sim may run at 200 Hz with jitter on the robot | S2R007 | Measure loop period histogram on the target computer |
| 9 | Latency (sensing → actuation) | Unmodelled delay destabilises high-gain control | S2R008 | Measure it (timestamp a command, watch the encoder) |
| 10 | Timestamps from the ROS clock at acquisition | Wrong stamps break TF, fusion and replay | S2R006, S2R020 | Driver stamps at acquisition or publish time? |
| 11 | Sensor noise and bias in sim | Noise-free sim hides estimator problems | S2R012 | Datasheet values or a static recording |
| 12 | Sensor dropout / stale-data handling | Cables and Wi-Fi drop; decide stop vs degrade | S2R013 | Unplug a sensor on blocks: what happens? |
| 13 | Calibration (camera intrinsics/extrinsics, IMU, joint zeros) | Sim is perfectly calibrated, hardware is not | S2R011 | Where are calibration results stored and versioned? |
| 14 | Logging for replay | You cannot debug what you did not record | S2R018 | Record every hardware run (commands, joint states, TF, sensors) |
| 15 | Safe state on shutdown/deactivate | Process exit must not leave motors energised with a stale command | S2R004 | Do drivers brake or coast when the ROS process dies? |

## P3 — model and system hygiene

| # | Item | Why | Scan | Ask / verify |
|---|---|---|---|---|
| 16 | Friction/damping/armature identified | Default zero damping makes sim joints too lively | S2R015 | Free-swing / chirp test results |
| 17 | Frames and units (REP-103/105, SI) | deg/rad and NED/ENU mix-ups are silent | S2R010, S2R024 | Driver units and IMU convention |
| 18 | QoS for real networks | Wi-Fi + reliable QoS for high-rate sensors = latency spikes | S2R016 | Multi-machine? Wi-Fi? (run the `qos` check) |
| 19 | Power/thermal | Brown-outs and thermal derating look like control bugs | S2R017 | Battery runtime, motor temperature limits |

## Staged rollout template (fill in with the user)

1. **Mock hardware** (ros2_control `mock_components/GenericSystem` or equivalent): full stack runs,
   commands are sane, no hardware moves.
2. **On blocks / lifted / tethered**, reduced limits, e-stop in hand: verify watchdog (kill the
   command source), e-stop, direction signs of every joint/wheel, units.
3. **Reduced speed in a cleared area** (20–30 % limits), recording a bag.
4. **Nominal limits**, still recording; compare logs against the sim run of the same scenario.

Each stage has an explicit go/no-go criterion agreed with the user before starting.
