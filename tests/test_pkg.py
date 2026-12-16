import glob
import os

import pytest
from conftest import FIXTURES
from helpers import run_check

from robopreflight.checks import pkg

P = os.path.join(FIXTURES, "pkg")
L = os.path.join(FIXTURES, "logs")
PKG_RULES = sorted(r for r in pkg.RULES if r.startswith("PKG"))
LOG_RULES = sorted(r for r in pkg.RULES if r.startswith("LOG"))


def ids(r):
    return [(f.rule_id, f.message) for f in r.findings]


@pytest.mark.parametrize("rule", PKG_RULES)
def test_pkg_rule_triggers(rule):
    d = os.path.join(P, "bad", rule)
    assert os.path.isdir(d), f"no trigger fixture for {rule}"
    r = run_check(pkg, [d])
    assert rule in r.rule_ids(), ids(r)


@pytest.mark.parametrize("rule", PKG_RULES)
def test_pkg_rule_not_triggered(rule):
    d = os.path.join(P, "ok", rule)
    r = run_check(pkg, [d if os.path.isdir(d) else os.path.join(P, "good_ws")])
    assert rule not in r.rule_ids(), ids(r)


def test_good_ws_is_clean():
    r = run_check(pkg, [os.path.join(P, "good_ws")])
    assert r.findings == [], ids(r)
    assert r.exit_code() == 0


@pytest.mark.parametrize("rule", LOG_RULES)
def test_log_rule_triggers(rule):
    r = run_check(pkg, ["--log", os.path.join(L, rule + ".log")])
    assert rule in r.rule_ids(), ids(r)
    for f in r.findings:
        assert f.fix and f.line


def test_clean_log():
    r = run_check(pkg, ["--log", os.path.join(L, "ok.log")])
    assert r.findings == [], ids(r)


def test_log_attributes_package_and_hint():
    r = run_check(pkg, ["--log", os.path.join(L, "LOG001.log")])
    f = [f for f in r.findings if f.rule_id == "LOG001"][0]
    assert "demo_cpp" in f.message and "<depend>tf2_ros</depend>" in f.fix and f.line == 3
    r = run_check(pkg, ["--log", os.path.join(L, "LOG003.log")])
    assert "yaml-cpp" in r.findings[0].fix


def test_fields_present_everywhere():
    for d in glob.glob(os.path.join(P, "bad", "*")):
        for f in run_check(pkg, [d]).findings:
            assert f.check == "pkg" and f.rule_id in pkg.RULES and f.message and f.fix and f.file


def test_package_filter_and_bad_path():
    r = run_check(pkg, [os.path.join(P, "good_ws"), "--package", "demo_py"])
    assert r.meta["packages"] == 1
    assert run_check(pkg, [os.path.join(P, "nope")]).exit_code() == 3


def test_header_table_size():
    from robopreflight.pkg_tables import HEADER_HINTS, header_hint

    assert len(HEADER_HINTS) >= 60
    assert header_hint("Eigen/Dense") == ("eigen", "Eigen3")
    assert header_hint("my_interfaces/msg/foo.hpp") == ("my_interfaces", "my_interfaces")


def test_empty_dir_is_a_tool_error_not_clean(tmp_path):
    r = run_check(pkg, [str(tmp_path)])
    assert r.exit_code() == 3 and "no ROS 2 package" in r.tool_error


def test_missing_path_is_a_tool_error(tmp_path):
    r = run_check(pkg, [str(tmp_path / "nope")])
    assert r.exit_code() == 3 and "not a directory" in r.tool_error
