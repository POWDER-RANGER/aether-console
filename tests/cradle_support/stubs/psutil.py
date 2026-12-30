"""Test stand-in for the two numbers Cradle's log lines carry."""

from types import SimpleNamespace


def cpu_percent(interval=None):
    return 0.0


def virtual_memory():
    return SimpleNamespace(percent=0.0)
