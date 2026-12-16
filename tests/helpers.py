import argparse


def run_check(mod, argv):
    """Run a check module in-process with CLI-style arguments."""
    p = argparse.ArgumentParser()
    mod.add_arguments(p)
    return mod.run(p.parse_args(argv))
