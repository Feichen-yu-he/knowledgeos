#!/usr/bin/env python3
"""Fail closed unless a pytest JUnit artifact proves the requested quality limits."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


class JunitFormatError(ValueError):
    """JUnit input is missing, malformed, empty, or internally inconsistent."""


@dataclass(frozen=True, slots=True)
class JunitTotals:
    tests: int
    failures: int
    errors: int
    skipped: int


def inspect_junit(path: Path, *, require_tests: bool = False) -> JunitTotals:
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as error:
        raise JunitFormatError(f"JUnit XML cannot be read: {path}: {error}") from error
    if root.tag == "testsuite":
        suites = [root]
    elif root.tag == "testsuites":
        suites = list(root.iter("testsuite"))
    else:
        raise JunitFormatError(
            f"JUnit XML root must be testsuite or testsuites: {root.tag}"
        )
    leaves = [suite for suite in suites if not list(suite.findall("testsuite"))]
    if not leaves:
        raise JunitFormatError("JUnit XML contains no leaf test suites")
    counters = [_suite_counters(suite) for suite in leaves]
    totals = JunitTotals(
        tests=sum(item.tests for item in counters),
        failures=sum(item.failures for item in counters),
        errors=sum(item.errors for item in counters),
        skipped=sum(item.skipped for item in counters),
    )
    if require_tests and totals.tests == 0:
        raise JunitFormatError("JUnit XML contains zero tests")
    return totals


def _suite_counters(suite: ET.Element) -> JunitTotals:
    values: dict[str, int] = {}
    for name in ("tests", "failures", "errors", "skipped"):
        raw = suite.get(name)
        try:
            value = int(raw) if raw is not None else 0
        except ValueError as error:
            raise JunitFormatError(
                f"JUnit suite has non-integer {name}: {raw!r}"
            ) from error
        if value < 0:
            raise JunitFormatError(f"JUnit suite has negative {name}")
        values[name] = value
    if values["tests"] < values["failures"] + values["errors"] + values["skipped"]:
        raise JunitFormatError("JUnit suite counters are inconsistent")
    return JunitTotals(**values)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--require-tests", action="store_true")
    parser.add_argument("--max-failures", type=int)
    parser.add_argument("--max-errors", type=int)
    parser.add_argument("--max-skips", type=int)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        totals = inspect_junit(args.file, require_tests=args.require_tests)
    except JunitFormatError as error:
        print(f"invalid JUnit evidence: {error}", file=sys.stderr)
        return 2
    exceeded = [
        name
        for name, maximum in (
            ("failures", args.max_failures),
            ("errors", args.max_errors),
            ("skips", args.max_skips),
        )
        if maximum is not None
        and getattr(totals, "skipped" if name == "skips" else name) > maximum
    ]
    if exceeded:
        print(
            "JUnit limits failed: "
            f"tests={totals.tests} failures={totals.failures} errors={totals.errors} "
            f"skips={totals.skipped}; exceeded={','.join(exceeded)}",
            file=sys.stderr,
        )
        return 1
    print(
        "JUnit evidence accepted: "
        f"tests={totals.tests} failures={totals.failures} errors={totals.errors} "
        f"skips={totals.skipped}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
