"""What counts as a C++ file, by suffix, and what a file's module line says it holds.

Three kinds of suffix: headers, module units and source files. The lists are the ones the
compilers and build systems in use recognise, so a project names nothing unless it invents a
suffix of its own, which it adds under [files] in its refactor.toml. A suffix says what a file is
unless the file says so itself: a module line decides whether a module unit or a source file
declares for others or implements. Nothing here reads a project, so every tool - the refactor
commands, the gates, the unit checks and the claim checker - can take the lists from this one
place."""

import re

HEADER_SUFFIXES = (".h", ".hh", ".hpp", ".hxx", ".h++", ".H", ".inl", ".ipp", ".tpp", ".tcc")
MODULE_SUFFIXES = (".cppm", ".ixx", ".ccm", ".cxxm", ".c++m", ".mpp")
SOURCE_SUFFIXES = (".cpp", ".cc", ".cxx", ".c++", ".C", ".mm")

KINDS = ("headers", "modules", "sources")
SHIPPED = {"headers": HEADER_SUFFIXES, "modules": MODULE_SUFFIXES, "sources": SOURCE_SUFFIXES}

MODULE_LINE = re.compile(r"^[ \t]*(export[ \t]+)?module[ \t]+[A-Za-z_][\w.]*[ \t]*(:[ \t]*[A-Za-z_][\w.]*)?[ \t]*;", re.M)


def kind_suffixes(kind, settings):
    """The suffixes of one kind with the ones a project's settings add under [files]."""
    return SHIPPED[kind] + tuple(settings.get("files", {}).get(kind, []))


def all_suffixes(settings):
    """Every suffix a C++ file may carry under the settings: headers, module units, sources."""
    return tuple(suffix for kind in KINDS for suffix in kind_suffixes(kind, settings))


def module_part(text):
    """What a file's module line says it is: "interface" for an exported module or any partition,
    "implementation" for a unit of the module alone, None when the text has no module line."""
    line = MODULE_LINE.search(text)
    if line is None:
        return None
    if line.group(1) or line.group(2):
        return "interface"
    return "implementation"
