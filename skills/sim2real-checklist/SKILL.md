---
name: sim2real-checklist
description: Sim-to-real readiness review for a robot repo (ROS 2 / ros2_control / Nav2 / MuJoCo / Gazebo / Isaac / RL). Use before the first run on real hardware, before deploying a policy or controller trained/tuned in simulation, when the user asks "is this ready for the real robot?", or after a robot behaved differently on hardware than in sim. Scans code and configs for evidence of command watchdogs, velocity/effort limits, e-stop, sim-time handling, latency, sensor noise, domain randomization, calibration, logging and staged rollout, prints PASS/MISSING/UNKNOWN with file:line refs, then asks the user for what code cannot show.
---

# Sim2real checklist

Two parts: a **scanner** that finds evidence in the repo, and a **conversation** for everything code
cannot prove (hardware e-stop, measured latency, motor limits, who holds the e-stop). Neither part
alone is enough; never declare a robot "ready" from the scan.

## When to run

- Before the first power-on with new software, before moving from sim to hardware, before a demo.
- After "works in sim, fails on the robot": jitter, drift, falls, runaway, timing differences.
- When reviewing a PR that touches command paths, controllers, timing, or sim configs.

## Command

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/lib/rpf.py" s2r path/to/repo_or_ws/src [more paths] [--format md|json]
```

Scans `.py .cpp/.hpp .yaml launch .urdf/.xacro/.sdf/.world` and MJCF; skips build/install/log,
test/benchmark/doc dirs and CI files; comment-only lines never count as evidence.

## Read the output

- `PASS` — evidence found at the listed file:line. **Open the reference and confirm it is actually
  wired in** (a `cmd_vel_timeout` in an unused YAML is not a watchdog).
- `MISSING` (mostly info findings) — the repo does what the item protects against (sends motion
  commands, runs in simulation, trains a policy...) and no evidence was found. Absence of evidence is
  not proof (a watchdog can live in motor firmware), so these are info: the exit code stays 0 and the
  checklist section is what you act on. A note "library/framework view" means no launch/config file
  commands motion (physics engine, planner, description package): the item applies to the
  application that uses the repo, not to the repo itself.
- `UNKNOWN` (info finding) — not inferable; the finding's evidence holds the question to ask.
- Extra findings S2R020–S2R024 are concrete anti-patterns (wall-clock time in nodes, wall timers in
  sim, hard-coded `use_sim_time: true`, disabled/long command timeouts, degree-valued params).
- JSON: `meta.checklist[]` = {id, title, priority, status, refs, ask_user}.

## Then do this

1. Summarise the checklist by priority (P1 first): MISSING items with the fix from the finding.
2. **Ask the user** every `ask_user` question for MISSING/UNKNOWN P1 items (watchdog, limits,
   e-stop, sim time, effort limits, domain randomization, staged rollout) — in one message, short.
   Do not guess answers (e.g. motor torque limits, measured latency, whether the drivers brake).
3. Propose concrete code/config changes only for items the user confirms; run the relevant deep
   checks: `ros2c` (controllers/limits), `qos`, `launch` (use_sim_time), `mjcf` (sim model),
   `urdf` (limits/inertia) — whichever exist in this pack.
4. Walk through `references/checklist.md` for the staged rollout plan and the hardware-only items.

## Do NOT

- Do not mark anything PASS that the scan reported MISSING/UNKNOWN without the user's confirmation
  or a code reference you verified.
- Do not add an e-stop/watchdog that silently changes behaviour (e.g. shorter timeouts) without
  telling the user; safety changes need their review and a test on blocks/tether.
- Do not tell the user it is safe to run on hardware. Say what was checked, what was not, and
  recommend the staged rollout (mock hardware → on blocks/tethered → reduced speed → full speed),
  with a person on the hardware e-stop.
- Do not invent sensor noise levels, latencies or randomization ranges; ask for measured values or
  label your numbers as placeholders.

Rules: `references/rules.md`. Full checklist with rationale: `references/checklist.md`.
