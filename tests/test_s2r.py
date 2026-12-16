import json
import os
import subprocess
import sys

import pytest
from conftest import FIXTURES, ROOT
from helpers import run_check

from robopreflight.checks import s2r
from robopreflight.core import Report

D = os.path.join(FIXTURES, "s2r")
GOOD = os.path.join(D, "good")


def ids(r):
    return [(f.rule_id, f.severity, f.message) for f in r.findings]


@pytest.mark.parametrize("rule", sorted(s2r.RULES))
def test_rule_triggers(rule):
    d = os.path.join(D, "bad", rule)
    assert os.path.isdir(d), f"no trigger fixture for {rule}"
    r = run_check(s2r, [d])
    assert r.tool_error is None, r.tool_error
    assert rule in r.rule_ids(), ids(r)


@pytest.mark.parametrize("rule", sorted(s2r.RULES))
def test_bad_fixture_is_specific(rule):
    r = run_check(s2r, [os.path.join(D, "bad", rule)])
    assert [x for x in ids(r) if x[0] != rule] == []


def test_good_is_clean_and_all_pass():
    r = run_check(s2r, [GOOD])
    assert r.findings == [], ids(r)
    assert {e["status"] for e in r.meta["checklist"]} == {"PASS"}
    assert [e["id"] for e in r.meta["checklist"]] == [f"S2R{i:03d}" for i in range(1, 20)]


def test_missing_vs_unknown_depends_on_relevance(tmp_path):
    # a pure perception repo: no motion commands -> watchdog/e-stop are UNKNOWN (ask), not MISSING
    (tmp_path / "node.py").write_text("import rclpy\nfrom sensor_msgs.msg import Image\n")
    r = run_check(s2r, [str(tmp_path)])
    st = {e["id"]: e["status"] for e in r.meta["checklist"]}
    assert st["S2R001"] == "UNKNOWN" and st["S2R003"] == "UNKNOWN"
    assert all(f.severity == "info" for f in r.findings)
    f = next(f for f in r.findings if f.rule_id == "S2R001")
    assert f.evidence.startswith("ask the user:")


def test_comments_are_not_evidence(tmp_path):
    (tmp_path / "ctl.yaml").write_text("diff_drive_controller:\n  ros__parameters:\n    # TODO cmd_vel_timeout\n"
                                       "    left_wheel_names: [l]\n")
    r = run_check(s2r, [str(tmp_path)])
    st = {e["id"]: e["status"] for e in r.meta["checklist"]}
    assert st["S2R001"] == "MISSING"


def test_test_dirs_and_ci_files_are_skipped(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "t.yaml").write_text("cmd_vel_timeout: 0.5\n")
    (tmp_path / "stale.yml").write_text("staleLabel: stale\nmax_age: 3\n")
    (tmp_path / "ctl.yaml").write_text("diff_drive_controller:\n  ros__parameters:\n    left_wheel_names: [l]\n")
    st = {e["id"]: e["status"] for e in run_check(s2r, [str(tmp_path)]).meta["checklist"]}
    assert st["S2R001"] == "MISSING"


def test_sim_time_consistent_true_is_info(tmp_path):
    (tmp_path / "params.yaml").write_text("a:\n  ros__parameters:\n    use_sim_time: true\n")
    f = next(f for f in run_check(s2r, [str(tmp_path)]).findings if f.rule_id == "S2R022")
    assert f.severity == "info" and f.line == 3
    (tmp_path / "params.yaml").unlink()
    (tmp_path / "gazebo_params.yaml").write_text("a:\n  ros__parameters:\n    use_sim_time: true\n")
    assert "S2R022" not in run_check(s2r, [str(tmp_path)]).rule_ids()


def test_cli_json_checklist():
    out = subprocess.run([sys.executable, "lib/rpf.py", "s2r", os.path.relpath(os.path.join(D, "bad", "S2R001"), ROOT),
                          "--format", "json"], cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0  # absence-of-evidence checklist items are info since session F (FP calibration)
    rep = json.loads(out.stdout)
    e = next(e for e in rep["meta"]["checklist"] if e["id"] == "S2R001")
    assert e["status"] == "MISSING" and "ask_user" in e
    assert rep["sections"][0]["title"] == "Sim2real checklist"


def _timeouts(tmp_path, text):
    (tmp_path / "controllers.yaml").write_text(text)
    return [f for f in run_check(s2r, [str(tmp_path)]).findings if f.rule_id == "S2R023"]


def _block(owner, line):
    return f"{owner}:\n  ros__parameters:\n    {line}\n"


DIFF, TRI, OTHER = "diff_drive_controller", "tricycle_controller", "my_base"


@pytest.mark.parametrize("owner,line,assumption", [
    # seconds by convention, whatever the comment says
    (DIFF, "cmd_vel_timeout: 3.0  # seconds, not ms", "seconds (diff_drive_controller convention)"),
    (DIFF, "cmd_vel_timeout: 3.0  # ms", "seconds (diff_drive_controller convention)"),
    (DIFF, "cmd_vel_timeout: 500 # In milliseconds", "seconds (diff_drive_controller convention)"),
    (DIFF, '"cmd_vel_timeout": 3.0', "seconds (diff"),
    (DIFF, "'cmd_vel_timeout': 3.0", "seconds (diff"),
    (f'"/robot1/{DIFF}"', "cmd_vel_timeout: 3.0", "seconds (diff"),
    (DIFF, "cmd_vel_timeout: 2.001", "seconds (diff"),
    (DIFF, "cmd_vel_timeout: 3e0", "seconds (diff"),
    (DIFF, "cmd_vel_timeout: +2.5E+0", "seconds (diff"),
    # disabled / nonsensical in every unit
    (DIFF, "cmd_vel_timeout: 0", "seconds (diff"),
    (DIFF, "cmd_vel_timeout: -1.5", "seconds (diff"),
    (TRI, "cmd_vel_timeout: 0", "milliseconds (tricycle_controller convention)"),
    (OTHER, "command_timeout: 0.0  # ms", "milliseconds (unit comment"),
    # milliseconds
    (TRI, "cmd_vel_timeout: 2001", "milliseconds (tricycle_controller convention)"),
    (TRI, "cmd_vel_timeout: 3000  # seconds", "milliseconds (tricycle_controller convention)"),
    (OTHER, "cmd_timeout: 2500  # [ms]", "milliseconds (unit comment"),
    # unknown owner: the unit is a stated assumption; prose does not change it
    (OTHER, "cmd_vel_timeout: 3.0", "seconds (assumed"),
    (OTHER, "cmd_vel_timeout: 3.0  # seconds, not ms", "seconds (assumed"),
    (OTHER, "cmd_vel_timeout: 500  # the old driver used ms", "seconds (assumed"),
    # tricycle_controller only defines cmd_vel_timeout; other keys have no known unit there
    (TRI, "cmd_timeout: 3.0", "seconds (assumed"),
])
def test_timeout_is_reported(tmp_path, owner, line, assumption):
    found = _timeouts(tmp_path, _block(owner, line))
    assert [(f.line, f.severity, f.evidence) for f in found] == [(3, "warn", line.split("#")[0].rstrip())]
    assert f"unit: {assumption}" in found[0].message


@pytest.mark.parametrize("owner,line", [
    (DIFF, "cmd_vel_timeout: 2.0"),
    (DIFF, "cmd_vel_timeout: 5e-1"),
    (DIFF, "'cmd_vel_timeout': 0.5  # ms"),
    (TRI, "cmd_vel_timeout: 500 # In milliseconds"),
    (TRI, "cmd_vel_timeout: 500"),
    (TRI, '"cmd_vel_timeout": 2000'),
    (OTHER, "cmd_vel_timeout: 500  # ms"),
    (OTHER, "cmd_vel_timeout: 2000  # unit: milliseconds"),
    # not a whole numeric scalar under exactly this key
    (DIFF, "# cmd_vel_timeout: 3.0"),
    (DIFF, "cmd_vel_timeout: 3.0.1"),
    (DIFF, "cmd_vel_timeout: 3.0 seconds"),
    (DIFF, "cmd_vel_timeout: 3.0#ms"),
    (DIFF, "cmd_vel_timeout: 3e"),
    (DIFF, "cmd_vel_timeout: 010"),
    (DIFF, "cmd_vel_timeout: '3.0'"),
    (DIFF, "cmd_vel_timeout:3.0"),
    (DIFF, "cmd_vel_timeout: $(var timeout)"),
    (DIFF, "\"cmd_vel_timeout': 3.0"),
    (DIFF, "my_cmd_vel_timeout: 3.0"),
    (DIFF, "notes: |\n      cmd_vel_timeout: 3.0"),
])
def test_timeout_is_not_reported(tmp_path, owner, line):
    assert _timeouts(tmp_path, _block(owner, line)) == []


def test_timeout_units_are_per_controller_block(tmp_path):
    found = _timeouts(tmp_path, _block(TRI, "cmd_vel_timeout: 500") + _block(DIFF, "cmd_vel_timeout: 500")
                      + _block(OTHER, "cmd_vel_timeout: 500") + _block(TRI, "cmd_vel_timeout: 2500"))
    assert [f.line for f in found] == [6, 9, 12]
    assert "for 500 s" in found[0].message and "for 2.5 s" in found[2].message


def test_timeout_unit_follows_declared_controller_type(tmp_path):
    manager = ("controller_manager:\n  ros__parameters:\n"
               "    front:\n      type: tricycle_controller/TricycleController\n"
               "    rear:\n      type: 'diff_drive_controller/DiffDriveController'  # ms\n")
    found = _timeouts(tmp_path, manager + _block("front", "cmd_vel_timeout: 500")
                      + _block("/robot/rear", "cmd_vel_timeout: 500  # ms"))
    assert [f.line for f in found] == [12]
    assert "seconds (diff_drive_controller convention)" in found[0].message


def test_timeout_unit_is_assumed_when_declared_types_conflict(tmp_path):
    text = ("controller_manager:\n  ros__parameters:\n    base:\n"
            "      type: tricycle_controller/TricycleController\n"
            "base:\n  ros__parameters:\n    type: diff_drive_controller/DiffDriveController\n")
    found = _timeouts(tmp_path, text + _block("base", "cmd_vel_timeout: 500"))
    assert len(found) == 1 and "unit: seconds (assumed" in found[0].message


def test_named_controllers_are_scoped_to_robot_and_do_not_expose_notes(tmp_path):
    declarations = ("/r1/controller_manager:\n  ros__parameters:\n    base:\n"
                    "      type: tricycle_controller/TricycleController\n"
                    "/r2/controller_manager:\n  ros__parameters:\n    base:\n"
                    "      type: diff_drive_controller/DiffDriveController\n")
    text = (declarations + _block("/r1/base", "cmd_vel_timeout: 500")
            + _block("/r2/base", "cmd_vel_timeout: 3.0 # internal note: not ms")
            + _block("/r3/base", "cmd_vel_timeout: 500"))
    found = _timeouts(tmp_path, text)
    assert [f.line for f in found] == [14, 17]
    assert "diff_drive_controller convention" in found[0].message
    assert "internal note" not in str(found)
    assert "seconds (assumed" in found[1].message


def test_timeout_nonpositive_is_a_review_flag_not_a_runtime_claim(tmp_path):
    found = _timeouts(tmp_path, _block(OTHER, "cmd_vel_timeout: -1"))
    assert len(found) == 1 and "nonpositive" in found[0].message
    assert "disables" not in found[0].message


def test_timeout_unit_comes_from_the_scanned_snapshot(tmp_path):
    path = tmp_path / "controllers.yaml"
    path.write_text(_block(OTHER, "cmd_vel_timeout: 500  # ms"))
    srcs = s2r.collect([str(path)])
    path.write_text("changed: after the scan\n")
    rep = Report(check="s2r", targets=[str(path)], rules=s2r.RULES)
    s2r.anti_patterns(srcs, {}, rep, None)
    assert rep.findings == []


def test_cli_reports_long_timeout_despite_seconds_comment(tmp_path):
    path = tmp_path / "controllers.yaml"
    path.write_text(_block(DIFF, "'cmd_vel_timeout': 3.0  # seconds, not ms"))
    out = subprocess.run([sys.executable, "lib/rpf.py", "s2r", str(path), "--format", "json"], cwd=ROOT,
                         capture_output=True, text=True)
    found = [f for f in json.loads(out.stdout)["findings"] if f["rule_id"] == "S2R023"]
    assert out.returncode == 1 and [f["line"] for f in found] == [3]
    assert "for 3 s" in found[0]["message"] and "unit: seconds" in found[0]["message"]


def test_missing_path():
    assert run_check(s2r, [os.path.join(D, "nope")]).exit_code() == 3
