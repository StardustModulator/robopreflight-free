import glob
import os

import pytest
from conftest import FIXTURES
from helpers import run_check

from robopreflight.checks import urdf

from conftest import HAVE_XACRO

NEEDS_XACRO = pytest.mark.skipif(not HAVE_XACRO, reason="needs the optional xacro Python module")

U = os.path.join(FIXTURES, "urdf")
PKGS = os.path.join(U, "pkgs")


def check(path, *extra):
    return run_check(urdf, [path, "--pkg-path", PKGS, *extra])


def bad_file(rule):
    files = glob.glob(os.path.join(U, "bad", rule + ".*"))
    assert files, f"no trigger fixture for {rule}"
    return files[0]


@pytest.mark.parametrize("rule", sorted(urdf.RULES))
def test_rule_triggers(rule):
    if bad_file(rule).endswith(".xacro") and not HAVE_XACRO:
        pytest.skip("xacro fixture needs the optional xacro Python module")
    r = check(bad_file(rule))
    assert rule in r.rule_ids(), [(f.rule_id, f.message) for f in r.findings]
    for f in r.findings:
        assert f.rule_id in urdf.RULES and f.severity == urdf.RULES[f.rule_id].severity or f.rule_id == rule


def test_good_robot_is_clean():
    r = check(os.path.join(U, "good.urdf"))
    assert r.findings == [], [(f.rule_id, f.message) for f in r.findings]
    assert r.exit_code() == 0
    tree = dict(r.sections)["Link/joint tree"]
    assert "base_link" in tree and "wheel  [continuous wheel_joint]" in tree


@pytest.mark.parametrize("rule", sorted(urdf.RULES))
def test_rule_not_triggered_by_ok_fixture(rule):
    ok = os.path.join(U, "ok", rule + ".urdf")
    r = check(ok if os.path.exists(ok) else os.path.join(U, "good.urdf"))
    assert rule not in r.rule_ids(), [(f.rule_id, f.message) for f in r.findings]


def test_findings_have_required_fields():
    for path in glob.glob(os.path.join(U, "bad", "*")):
        for f in check(path).findings:
            assert f.check == "urdf" and f.rule_id and f.severity and f.message and f.fix
            assert f.file


@NEEDS_XACRO
def test_xacro_find_resolves_install_layout_and_maps_lines():
    x = os.path.join(PKGS, "rpf_fixture_description", "description", "urdf", "robot.urdf.xacro")
    r = check(x)
    ids = r.rule_ids()
    assert "URDF003" not in ids  # $(find)/urdf/parts.xacro resolved through install(DIRECTORY description/urdf)
    dup = [f for f in r.findings if f.rule_id == "URDF009"]
    assert dup and dup[0].file.endswith("parts.xacro") and dup[0].line == 4
    assert "URDF025" not in ids and "URDF027" not in ids  # plate_m.stl resolves and is metres


@NEEDS_XACRO
def test_xacro_arg_mapping():
    x = os.path.join(PKGS, "rpf_fixture_description", "description", "urdf", "robot.urdf.xacro")
    r = check(x, "--xacro-arg", "prefix:=left_")
    assert any("left_plate" in f.message for f in r.findings)


def test_missing_file_is_tool_error():
    r = check(os.path.join(U, "nope.urdf"))
    assert r.exit_code() == 3


def test_line_numbers_plain_urdf():
    r = check(bad_file("URDF018"))
    f = [f for f in r.findings if f.rule_id == "URDF018"][0]
    with open(bad_file("URDF018")) as fh:
        lines = fh.read().splitlines()
    assert 'name="j1"' in lines[f.line - 1]


@NEEDS_XACRO
def test_xacro_error_messages_are_actionable(tmp_path):
    x = tmp_path / "a.urdf.xacro"
    x.write_text('<robot name="x" xmlns:xacro="http://www.ros.org/wiki/xacro">\n'
                 '<link name="$(arg foo)"/>\n<xacro:include filename="$(find nopkg)/a.xacro"/>\n</robot>\n')
    r = run_check(urdf, [str(x), "--pkg-path", str(tmp_path)])
    # a required arg gets a placeholder (noted); the missing external package is a warning, not an error
    assert any("foo:='foo'" in n and "--xacro-arg" in n for n in r.notes)
    f = r.findings[0]
    assert (f.rule_id, f.severity) == ("URDF003", "warn")
    assert "package 'nopkg' is not under the search roots" in f.message and "--pkg-path" in f.fix
    r = run_check(urdf, [str(x), "--pkg-path", str(tmp_path), "--xacro-arg", "foo:=base"])
    assert not any("placeholder" in n for n in r.notes)
    assert "nopkg" in r.findings[0].message


def test_xacro_missing_degrades_with_clear_message(tmp_path, monkeypatch):
    """Without the optional xacro module/CLI a .xacro input gives an actionable message, not a crash."""
    import builtins
    import shutil

    real_import = builtins.__import__

    def no_xacro(name, *a, **kw):
        if name == "xacro" or name.startswith("xacro."):
            raise ImportError("no xacro")
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_xacro)
    monkeypatch.setattr(shutil, "which", lambda *_a, **_k: None)
    x = tmp_path / "r.urdf.xacro"
    x.write_text('<robot name="r" xmlns:xacro="http://www.ros.org/wiki/xacro"><link name="a"/></robot>\n')
    r = check(str(x))
    blob = " ".join([r.tool_error or ""] + list(r.notes) + [f.message for f in r.findings])
    assert "pip install xacro" in blob


def test_directory_argument_explains_and_lists_candidates(tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "r.urdf.xacro").write_text("<robot/>")
    (tmp_path / "a.urdf").write_text("<robot/>")
    r = run_check(urdf, [str(tmp_path)])
    assert r.exit_code() == 3
    assert "is a directory" in r.tool_error and "a.urdf, b/r.urdf.xacro" in r.tool_error
