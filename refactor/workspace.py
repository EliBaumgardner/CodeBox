"""The project tree the tool edits, the settings that project keeps for it, and the refusal it
raises instead of guessing.

The tool lives in its own repository and serves any project. The project is the nearest directory
at or above the working directory holding `.claude/refactor.toml`, `.refactor.toml` or `.git` -
the search stops at the first git repository, so a sibling repository or a submodule is its own
project - else `CLAUDE_PROJECT_DIR`, else the working directory. The file names the project's
source tree, its build and the gate scripts the edits are passed through; every setting it leaves
out takes the default below. A project with no file gets its source tree guessed: the first of
`Source`, `src` and a folder named after the project that exists. A `refactor.local.toml` beside
it, kept out of git, overrides it key by key with what belongs to one person or one machine."""

from dataclasses import dataclass
import os
import subprocess

from codebox_core.config import load_layered_toml, overlay

TOOL = os.path.dirname(os.path.abspath(__file__))

CONFIG_NAMES = (os.path.join(".claude", "refactor.toml"), ".refactor.toml")

DEFAULTS = {
    "sources": "Source",
    "edit_roots": ["Source", "Tests"],
    "build_dir": "cmake-build-debug",
    "build_trees": ["cmake-build-debug", "cmake-build-release"],
    "build_target": "",
    "test_targets": {},
    "gates_dir": "",
    "history": "",
}

SESSION_VARIABLES = ("CLAUDE_CODE_SESSION_ID", "TREEJEV_SESSION")


class Refusal(Exception):
    pass


def find_root(start=None):
    """The project the command works on, and the config file found there, if any."""
    here = os.path.realpath(start or os.getcwd())
    probe = here
    while True:
        for name in CONFIG_NAMES:
            if os.path.isfile(os.path.join(probe, name)):
                return probe, os.path.join(probe, name)
        if os.path.exists(os.path.join(probe, ".git")):
            return probe, None
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    chosen = os.environ.get("CLAUDE_PROJECT_DIR") or here
    for name in CONFIG_NAMES:
        if os.path.isfile(os.path.join(chosen, name)):
            return chosen, os.path.join(chosen, name)
    return chosen, None


def load_config(path):
    """The project's settings over the defaults, and its local settings over both."""
    return load_layered_toml(path, DEFAULTS)


def guess_sources(root):
    """The source tree of a project with no refactor.toml: the first of Source, src and a folder
    named after the project that exists, else the project itself."""
    for candidate in ("Source", "src", os.path.basename(root)):
        if os.path.isdir(os.path.join(root, candidate)):
            return candidate
    return "."


def current_session():
    """The agent session this command runs in, or None: Claude Code's own id in its shell and
    hooks, else the id TreeJev hands every flow step, which is the only one an Antigravity hook
    carries."""
    for variable in SESSION_VARIABLES:
        if os.environ.get(variable):
            return os.environ[variable]
    return None


@dataclass(frozen=True)
class Workspace:
    """Explicit, injectable project context so callers and tests need not rely on import-time globals."""

    root: str
    config_file: str | None
    config: dict
    sources: str
    edit_roots: tuple[str, ...]
    build_dir: str
    build_trees: tuple[str, ...]
    gates: str
    gated_roots: tuple[str, ...] = ()

    @classmethod
    def from_root(cls, root, config_file=None):
        root = os.path.realpath(root)
        if config_file is None:
            for name in CONFIG_NAMES:
                candidate = os.path.join(root, name)
                if os.path.isfile(candidate):
                    config_file = candidate
                    break
        config = load_config(config_file)
        if config_file is None:
            config["sources"] = guess_sources(root)
            config["edit_roots"] = [config["sources"], "Tests"]
        gates = os.path.join(os.path.dirname(TOOL), "bin")
        if config["gates_dir"]:
            gates = os.path.join(root, config["gates_dir"])
        return cls(
            root=root,
            config_file=config_file,
            config=config,
            sources=config["sources"],
            edit_roots=tuple(config["edit_roots"]),
            build_dir=config["build_dir"],
            build_trees=tuple(config["build_trees"]),
            gates=gates,
            gated_roots=tuple(config.get("gates", {}).get("roots", [config["sources"]])),
        )

    @classmethod
    def from_cwd(cls, start=None):
        root, config_file = find_root(start)
        return cls.from_root(root, config_file)

    def gate(self, name):
        path = os.path.join(self.gates, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
        return None

    def build_targets(self, paths):
        targets = []
        if self.config["build_target"]:
            targets.append(self.config["build_target"])
        for tree, extra in self.config["test_targets"].items():
            if any(rel.startswith(tree + os.sep) for rel in paths):
                targets += [t for t in extra if t not in targets]
        return targets

    def core_purpose_api(self):
        pairs = []
        for entry in self.config.get("gates", {}).get("core_purpose_api", []):
            path, _, name = entry.rpartition(":")
            pairs.append((os.path.splitext(path)[0], name))
        return pairs

    def read(self, rel):
        with open(os.path.join(self.root, rel), "r") as fh:
            return fh.read()

    def write(self, rel, text):
        session = current_session()
        recorder = self.gate("turn-scope.sh")
        if session and recorder:
            subprocess.run([recorder, "--record", os.path.join(self.root, rel), session],
                           cwd=self.root, capture_output=True)
        with open(os.path.join(self.root, rel), "w") as fh:
            fh.write(text)

    def source_files(self):
        return self.files_under((self.sources,))

    def gated_files(self):
        return self.files_under(self.gated_roots or (self.sources,))

    def in_gated_root(self, rel):
        return any(rel.startswith(folder.rstrip("/") + "/") for folder in self.gated_roots or (self.sources,))

    def files_under(self, folders):
        found = []
        for folder in folders:
            for base, _, names in os.walk(os.path.join(self.root, folder)):
                for nm in names:
                    if nm.endswith((".cpp", ".h")):
                        found.append(os.path.relpath(os.path.join(base, nm), self.root))
        return sorted(found)


DEFAULT_WORKSPACE = Workspace.from_cwd()
ROOT = DEFAULT_WORKSPACE.root
CONFIG_FILE = DEFAULT_WORKSPACE.config_file
CONFIG = DEFAULT_WORKSPACE.config
SOURCES = DEFAULT_WORKSPACE.sources
EDIT_ROOTS = DEFAULT_WORKSPACE.edit_roots
GATED_ROOTS = DEFAULT_WORKSPACE.gated_roots or (DEFAULT_WORKSPACE.sources,)
GATED_PATTERN = "(%s)" % "|".join(folder.rstrip("/") for folder in GATED_ROOTS)
BUILD_DIR = DEFAULT_WORKSPACE.build_dir
BUILD_TREES = DEFAULT_WORKSPACE.build_trees
GATES = DEFAULT_WORKSPACE.gates


def gate(name):
    """The path of one of the gate scripts, or None when there is no such script."""
    return DEFAULT_WORKSPACE.gate(name)


def build_targets(paths):
    """The targets that prove a rewrite still compiles."""
    return DEFAULT_WORKSPACE.build_targets(paths)


def core_purpose_api():
    """The functions the project declares as their class's core purpose, as (file, name) pairs."""
    return DEFAULT_WORKSPACE.core_purpose_api()


def read(rel):
    return DEFAULT_WORKSPACE.read(rel)


def write(rel, text):
    """Write one project file, first handing its old text to the turn snapshot."""
    return DEFAULT_WORKSPACE.write(rel, text)


def source_files():
    """Every .cpp and .h under the project's source tree, as paths relative to the project root."""
    return DEFAULT_WORKSPACE.source_files()


def gated_files():
    """Every .cpp and .h under the folders the design-rule gates check: `roots` under [gates],
    else the source tree alone."""
    return DEFAULT_WORKSPACE.gated_files()


def in_gated_root(rel):
    """Whether a project-relative path lies under a folder the design-rule gates check."""
    return DEFAULT_WORKSPACE.in_gated_root(rel)
