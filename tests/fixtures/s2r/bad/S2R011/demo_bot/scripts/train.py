"""Training entry point (synthetic fixture)."""
import gymnasium as gym


def make_env():
    return gym.make("DemoBot-v0")
