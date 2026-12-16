# Contributing

Thanks for helping make RoboPreflight better.

- **False positive or missed problem?** Open an issue with the "False positive / missed finding"
  template. A minimal, self-written input file that reproduces it is the most useful thing you can
  attach (please do not paste proprietary robot code).
- **Bug in the tool itself** (crash, exit code 3, wrong path): use the "Bug report" template and
  include `python3 lib/rpf.py --version`, your Python version and the full command.
- **Pull requests**: keep checks deterministic and static (no network, never execute user code),
  stdlib-only (optional deps must degrade gracefully), and add a minimal synthetic fixture that
  triggers the rule plus one that does not. Run `python3 -m pytest -q` before submitting.

This repository is generated from the maintainer's source tree for each release, so a merged PR is
ported there and appears here with the next release.
