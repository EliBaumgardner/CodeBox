"""CMake build-tree and target discovery shared by refactor.init and lib/new_config.py."""

import os
import re

UTILITY_TARGETS = {
    "test",
    "edit_cache",
    "rebuild_cache",
    "list_install_components",
    "install",
    "package",
    "package_source",
    "Continuous",
    "Experimental",
    "Nightly",
    "NightlyMemoryCheck",
}
TEST_ROOT_NAMES = ("Tests", "tests", "test")


def configured_trees(root="."):
    """Every directory directly under root that CMake has configured, debug trees first."""
    found = [
        name
        for name in sorted(os.listdir(root))
        if os.path.isfile(os.path.join(root, name, "CMakeCache.txt"))
    ]
    found.sort(key=lambda name: "debug" not in name.lower())
    return found


def declared_targets(tree, root="."):
    """The targets the project's top-level CMakeLists declares, in the order CMake lists them."""
    listing = os.path.join(root, tree, "CMakeFiles", "TargetDirectories.txt")
    if not os.path.isfile(listing):
        return []
    top = os.path.realpath(os.path.join(root, tree, "CMakeFiles"))
    names = []
    with open(listing) as fh:
        for line in fh:
            path = os.path.realpath(line.strip())
            name = os.path.basename(path)[:-len(".dir")]
            if os.path.dirname(path) == top and path.endswith(".dir") and name not in UTILITY_TARGETS:
                names.append(name)
    return names


def ctest_targets(tree, declared, root="."):
    """The declared targets CTest runs: those a test-discovery include file or add_test names."""
    base = os.path.join(root, tree)
    named = []
    for entry in os.listdir(base):
        found = re.match(r"(.+?)(-[0-9a-f]+|\[\d+\])_include\.cmake$", entry)
        if found:
            named.append(found.group(1))
    ctest = os.path.join(base, "CTestTestfile.cmake")
    if os.path.isfile(ctest):
        with open(ctest) as fh:
            text = fh.read()
        for found in re.finditer(r'add_test\((?:\[=*\[.*?\]=*\]|\S+)\s+"([^"]+)"', text):
            named.append(os.path.basename(found.group(1)))
    return [name for name in declared if name in named]


def project_name(tree, root="."):
    """The name the top-level project() call gave, from the tree's CMake cache."""
    with open(os.path.join(root, tree, "CMakeCache.txt")) as fh:
        for line in fh:
            if line.startswith("CMAKE_PROJECT_NAME:"):
                return line.split("=", 1)[1].strip()
    return ""


def main_target(declared, tests, project):
    """A JUCE Standalone if present, else the target named after the project, else the first."""
    candidates = [name for name in declared if name not in tests]
    for name in candidates:
        if name.endswith("_Standalone"):
            return name
    if project in candidates:
        return project
    if candidates:
        return candidates[0]
    return ""
