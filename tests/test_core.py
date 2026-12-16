import json
import os
import subprocess
import sys

from conftest import FIXTURES, ROOT

from robopreflight import geom
from robopreflight.core import ERROR, INFO, WARN, Report, render, rules_table
from robopreflight.rospkg_lite import discover

RULES = rules_table(("T001", ERROR, "e"), ("T002", WARN, "w"), ("T003", INFO, "i"))


def test_exit_codes_and_renderers():
    r = Report("t", rules=RULES)
    assert r.exit_code() == 0
    r.add("T003", "info", file="a", line=1, fix="x")
    assert r.exit_code() == 0
    r.add("T002", "warn", file="a", line=2, fix="x")
    assert r.exit_code() == 1
    r.add("T001", "err|pipe", file="a", line=3, fix="x")
    assert r.exit_code() == 2
    d = json.loads(render(r, "json"))
    assert d["counts"] == {"error": 1, "warn": 1, "info": 1}
    assert d["findings"][0]["rule_id"] == "T001"
    assert "err\\|pipe" in render(r, "md")
    assert "a:3: error T001" in render(r, "text")
    r.tool_error = "boom"
    assert r.exit_code() == 3


def test_eigenvalues():
    ev = geom.sym_eigenvalues([[2, 1, 0], [1, 2, 0], [0, 0, 5]])
    assert [round(x, 6) for x in ev] == [1, 3, 5]


def test_rospkg_lite_resolution():
    idx = discover([os.path.join(FIXTURES, "urdf", "pkgs")])
    assert "rpf_fixture_description" in idx.packages
    p, why = idx.resolve_url("package://rpf_fixture_description/urdf/parts.xacro")
    assert why is None and p.endswith(os.path.join("description", "urdf", "parts.xacro"))
    p, why = idx.resolve_url("$(find rpf_fixture_description)/meshes/plate_m.stl")
    assert os.path.isfile(p)
    p, why = idx.resolve_url("$(find-pkg-share rpf_fixture_description)/meshes/plate_m.stl")
    assert os.path.isfile(p)
    p, why = idx.resolve_url("package://nope/x.stl")
    assert p is None and "nope" in why
    text, missing = idx.substitute("$(find rpf_fixture_description)/a $(find nope)/b")
    assert missing == ["nope"] and text.endswith("$(find nope)/b")


def test_colcon_ignore_respected(tmp_path):
    for n in ("a", "b"):
        d = tmp_path / n
        d.mkdir()
        (d / "package.xml").write_text(f"<package><name>{n}</name></package>")
    (tmp_path / "b" / "COLCON_IGNORE").write_text("")
    assert set(discover([str(tmp_path)]).packages) == {"a"}


def test_cli_end_to_end():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "rpf.py"), "urdf",
                          os.path.join(FIXTURES, "urdf", "bad", "URDF020.urdf"), "--format", "json"],
                         capture_output=True, text=True)
    assert out.returncode == 2
    assert json.loads(out.stdout)["findings"][0]["rule_id"] == "URDF020"
    out = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "rpf.py"), "nosuchcheck"],
                         capture_output=True, text=True)
    assert out.returncode == 3
    out = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "rpf.py"), "rules", "urdf"],
                         capture_output=True, text=True)
    assert out.returncode == 0 and "URDF001" in out.stdout


def test_check_modules_contract():
    from robopreflight.checks import iter_check_modules

    for name, mod in iter_check_modules():
        assert mod.TIER in ("free", "pro") and mod.NAME == name
        assert callable(mod.add_arguments) and callable(mod.run) and mod.RULES


def test_cli_output_to_unwritable_path_is_a_usage_error(tmp_path):
    """Buyer audit (session I-A): `-o missing/dir/x.json` used to crash with a traceback and exit 1."""
    good = os.path.join(FIXTURES, "urdf", "good.urdf")
    out = tmp_path / "no such dir" / "r.json"
    r = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "rpf.py"), "urdf", good, "-o", str(out)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 3 and "cannot write --output" in r.stderr and "Traceback" not in r.stderr
    ok = tmp_path / "r with space.json"
    r = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "rpf.py"), "urdf", good, "-o", str(ok),
                        "--format", "json"], capture_output=True, text=True, timeout=60)
    assert r.returncode in (0, 1, 2) and json.loads(ok.read_text())["check"] == "urdf"


def test_help_mentions_exit_codes():
    for argv in (["--help"], ["urdf", "--help"]):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "rpf.py"), *argv], capture_output=True,
                           text=True, timeout=60)
        assert r.returncode == 0 and "3 tool/usage error" in " ".join(r.stdout.split()), argv


def test_markdown_code_spans_survive_backticks_and_pipes():
    """Session J: a file named a|b`c.urdf ended the code span early and broke the table row."""
    from robopreflight.core import Report, render_markdown

    r = Report(check="urdf", targets=["a|b`c.urdf"])
    r.findings.append(__import__("robopreflight.core", fromlist=["Finding"]).Finding(
        check="urdf", rule_id="URDF007", severity="error", message="m", file="a|b`c.urdf", line=1, fix="f"))
    r.sections.append(("Tree", "x ``` y"))
    md = render_markdown(r)
    assert "**Targets:** ``a|b`c.urdf``" in md
    assert "| ``a\\|b`c.urdf:1`` |" in md
    assert "\n````\nx ``` y\n````\n" in md
    plain = Report(check="urdf", targets=["robot.urdf"])
    assert "**Targets:** `robot.urdf`" in render_markdown(plain)  # unchanged for normal names
