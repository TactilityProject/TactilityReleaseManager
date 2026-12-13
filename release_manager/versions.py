"""Versions as Tactility uses them (see ADR 0023 of the Tactility repository)."""

import re

VERSION_PATTERN = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def parse(version):
    """The (major, minor, patch) tuple of a version without a suffix, or None"""
    match = VERSION_PATTERN.match(version or "")
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def is_newer(version, other):
    """Whether version is newer than other. False when either is invalid."""
    a, b = parse(version), parse(other)
    return a is not None and b is not None and a > b


def next_minor(version):
    major, minor, _ = parse(version)
    return f"{major}.{minor + 1}.0"


def next_major(version):
    major, _, _ = parse(version)
    return f"{major + 1}.0.0"


def catalog_folder(version):
    """The folder of the app catalog: the major version, or major and minor before 1.0.0"""
    major, minor, _ = parse(version)
    return f"{major}.{minor}" if major == 0 else f"{major}"


def tag(version):
    return f"v{version}"
