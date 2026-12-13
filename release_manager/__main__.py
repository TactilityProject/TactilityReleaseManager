import argparse
import sys

from . import __version__
from . import config as config_module


def dump(config):
    """Prints the plan without the interface. Only reads."""
    from .planner import plan
    from .state import Gatherer

    result = plan(Gatherer(config).gather())
    print(f"Cycle {result.version} → {result.next_version} · {result.stage}")
    for finding in result.findings:
        print(f"  [{finding.level}] {finding.text}")
        for action in finding.actions:
            print(f"      action: {action.title}")
            for command in action.commands:
                print(f"        $ {command.display()}")
    for index, step in enumerate(result.steps):
        marker = ">" if index == result.current else " "
        print(f"{marker} {index + 1}. [{step.status}] {step.repo}: {step.title} · {step.status_text}")
        for ok, text in step.checks:
            print(f"      {'✓' if ok else '✗' if ok is False else '•'} {text}")
        for action in step.actions:
            print(f"      action: {action.title}")
            for command in action.commands:
                print(f"        $ {command.display()}")


def main():
    parser = argparse.ArgumentParser(prog="release_manager", description="Release manager for Tactility and TactilityApps")
    parser.add_argument("--tactility", help="Path of the Tactility checkout (saved in the config)")
    parser.add_argument("--apps", help="Path of the TactilityApps checkout (saved in the config)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--dump", action="store_true", help="Print the state and the steps, without the interface")
    args = parser.parse_args()

    config = config_module.load()
    if args.tactility or args.apps:
        config.tactility_path = args.tactility or config.tactility_path
        config.apps_path = args.apps or config.apps_path
        config_module.save(config)

    if args.dump:
        problems = config.problems()
        if problems:
            print("\n".join(problems), file=sys.stderr)
            sys.exit(1)
        dump(config)
        return

    from .ui import run

    run(config)


if __name__ == "__main__":
    main()
