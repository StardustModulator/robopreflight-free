import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")


def _have_xacro() -> bool:
    import importlib.util

    # the CLI fallback resolves $(find) through a sourced ROS env, not our resolver: tests need the module
    return importlib.util.find_spec("xacro") is not None


HAVE_XACRO = _have_xacro()
