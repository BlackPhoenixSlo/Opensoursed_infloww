#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os

import runtime_switches


def case_env_below_minimum_falls_back_to_default() -> None:
    checked = 0
    for sw in runtime_switches.SWITCHES:
        if sw.kind != "number" or sw.minimum is None:
            continue
        checked += 1
        prev = os.environ.get(sw.env)
        try:
            os.environ[sw.env] = str(sw.minimum - 1)
            got, from_env = runtime_switches._env(sw)
            assert got == sw.default and from_env is False, (sw.env, got, from_env)
        finally:
            if prev is None:
                os.environ.pop(sw.env, None)
            else:
                os.environ[sw.env] = prev
    assert checked >= 2


def case_env_above_maximum_falls_back_to_default() -> None:
    checked = 0
    for sw in runtime_switches.SWITCHES:
        if sw.kind != "number" or sw.maximum is None:
            continue
        checked += 1
        prev = os.environ.get(sw.env)
        try:
            os.environ[sw.env] = str(sw.maximum + 1)
            got, from_env = runtime_switches._env(sw)
            assert got == sw.default and from_env is False, (sw.env, got, from_env)
        finally:
            if prev is None:
                os.environ.pop(sw.env, None)
            else:
                os.environ[sw.env] = prev
    assert checked >= 2


if __name__ == "__main__":
    _harness.run()
