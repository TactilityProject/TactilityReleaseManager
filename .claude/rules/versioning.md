# Versioning

The version is `__version__` in `release_manager/__init__.py` and follows [semantic versioning](https://semver.org):

- Patch (`1.0.1`): bug fixes that don't change behaviour otherwise.
- Minor (`1.1.0`): new features, steps or checks that keep existing behaviour and the config working.
- Major (`2.0.0`): breaking changes, e.g. a config format that older versions can't read, removed command line options, or a changed release process.

Bump the version with every change to the tool, once per change set (not once per commit). Changes that only touch tests, `.claude/` or documentation need no bump.
