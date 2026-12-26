"""The console commands `pip install` puts on PATH: one per subcommand, each spelt refactor.<name>,
each running the dispatcher as if that subcommand had been typed first."""

import sys

from refactor.refactor import main

COMMANDS = ("init", "encap", "decap", "replace", "rewrite", "move", "layers", "edit", "undo", "smell", "tidy", "find",
            "refs", "callers", "reach", "show", "turn", "help", "const_exper", "constexpr", "order", "units", "grouping", "decompose")


def command(name):
    """The entry point for one subcommand."""
    def run():
        sys.argv[1:1] = [name]
        return main()
    run.__name__ = name
    return run


for name in COMMANDS:
    globals()[name] = command(name)
