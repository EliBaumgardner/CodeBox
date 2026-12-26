"""What the compiler knows about a name: the type it really has, and whether that type is one a
parameter should take by value."""

import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

from ..workspace import DEFAULT_WORKSPACE, ROOT, SOURCES, Refusal, is_cxx
from .index import project_database

LIBCLANG = ("/opt/homebrew/opt/llvm/lib/libclang.dylib",
            "/usr/local/opt/llvm/lib/libclang.dylib")

MODULE_FILE = "-fmodule-file="
MODULE_OUTPUT = "-fmodule-output"

VALUED_OUTPUTS = ("-o", "-MT", "-MF", "-MQ")
PLAIN_OUTPUTS = ("-c", "-MD", "-MMD", "-MP")

BY_VALUE_KINDS = set()
_cindex = None


def shipped_bindings(library):
    """The Python bindings that ship beside that libclang for the running Python, loaded from their
    own file, or None when it ships none.

    The bindings name every cursor kind the library can report, by number. Bindings older than the
    library raise on a kind they have no name for (an attribute in a system header is enough), so
    every walk of a unit that reaches one fails; the bindings beside the library always match it.
    They are loaded by path, under a name of their own, so an installed `clang` package that
    something imported first cannot stand in for them."""
    found = os.path.join(os.path.dirname(library), "python%d.%d" % sys.version_info[:2],
                         "site-packages", "clang", "cindex.py")
    if not os.path.exists(found):
        return None
    spec = importlib.util.spec_from_file_location("refactor_shipped_cindex", found)
    bindings = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = bindings
    spec.loader.exec_module(bindings)
    return bindings


def cindex():
    """The libclang bindings bound to the Homebrew LLVM the compile database was written for: the
    bindings that LLVM ships when it ships them, the installed `libclang` package otherwise."""
    global _cindex, BY_VALUE_KINDS
    if _cindex is not None:
        return _cindex
    library = next((path for path in LIBCLANG if os.path.exists(path)), None)
    ci = None
    if library is not None:
        ci = shipped_bindings(library)
    if ci is None:
        try:
            import clang.cindex as ci
        except ImportError:
            raise Refusal("the libclang Python bindings are missing - run 'pip install libclang'")
    if library is not None:
        try:
            ci.Config.set_library_file(library)
        except Exception:
            pass
    BY_VALUE_KINDS = {ci.TypeKind.BOOL, ci.TypeKind.CHAR_S, ci.TypeKind.CHAR_U, ci.TypeKind.INT,
                      ci.TypeKind.UINT, ci.TypeKind.LONG, ci.TypeKind.ULONG, ci.TypeKind.SHORT,
                      ci.TypeKind.USHORT, ci.TypeKind.FLOAT, ci.TypeKind.DOUBLE,
                      ci.TypeKind.LONGLONG, ci.TypeKind.ULONGLONG, ci.TypeKind.ENUM,
                      ci.TypeKind.POINTER, ci.TypeKind.SCHAR, ci.TypeKind.UCHAR}
    _cindex = ci
    return ci


def macos_sdk():
    """The macOS SDK's path from xcrun, or "" where there is none: on Linux the compiler and
    libclang find the system headers themselves."""
    if shutil.which("xcrun") is None:
        return ""
    proc = subprocess.run(["xcrun", "--show-sdk-path"], capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def database_entries():
    """Every entry of the project's compile database, refused when the project has none."""
    database = project_database()
    if database is None:
        raise Refusal("no compile_commands.json - reconfigure with "
                      "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON")
    with open(database) as fh:
        return json.load(fh)


def nearest_entry(entries, target, fallback):
    """The database entry whose file sits closest to the target in the tree, for its flags; of
    entries equally close, the one searching the most include paths."""
    best = fallback
    best_rank = (len(os.path.commonpath([ROOT, target])), 0)
    for entry in entries:
        if not is_cxx(entry["file"]):
            continue
        shared = len(os.path.commonpath([entry["file"], target]))
        searched = len(re.findall(r"(?:^|\s)-(?:I|isystem)", entry["command"]))
        if (shared, searched) > best_rank:
            best = entry
            best_rank = (shared, searched)
    return best


def module_file(word, directory):
    """A -fmodule-file flag with its file named in full, since the build writes it relative to the
    directory the compiler runs in."""
    name, named, path = word[len(MODULE_FILE):].rpartition("=")
    return MODULE_FILE + name + named + os.path.normpath(os.path.join(directory, path))


def compile_flags(words, directory, source):
    """The flags of one compile command: its output, its input and its dependency file left out,
    and what it wrote relative to its own directory named in full.

    A build that compiles module units lists each unit's module files in a response file, named
    with @ and written relative to the build directory. libclang runs from the project and finds
    neither the response file nor the module files in it, so each response file is read here.
    Without them the unit's own module is not found and every class it declares comes back
    unknown."""
    source = os.path.realpath(os.path.join(directory, source))
    flags = []
    pending = list(words)
    while pending:
        word = pending.pop(0)
        if word in VALUED_OUTPUTS:
            pending[:1] = []
            continue
        if word in PLAIN_OUTPUTS or word.startswith(MODULE_OUTPUT):
            continue
        if word.startswith("@"):
            listed = os.path.join(directory, word[1:])
            if not os.path.isfile(listed):
                raise Refusal("the build's response file %s is missing - build the project first" % listed)
            with open(listed) as fh:
                pending[:0] = shlex.split(fh.read())
            continue
        if word.startswith(MODULE_FILE):
            flags.append(module_file(word, directory))
            continue
        if not word.startswith("-") and os.path.realpath(os.path.join(directory, word)) == source:
            continue
        flags.append(word)
    return flags


def loads_modules(args):
    """Whether the unit these flags compile loads a module file. Delayed template parsing crashes
    clang in such a unit, so a parse that would ask for it checks here first."""
    return any(word.startswith(MODULE_FILE) for word in args)


def unit_arguments(rel):
    """(the compile flags for the file, the file to parse them with).

    A file the compile database holds is parsed as itself with its own flags, whatever its suffix:
    a source file, a module unit, a header compiled as a header unit. A file the database lacks
    borrows the flags of the entry nearest to it and is parsed as itself; a header is then named
    as C++, since its suffix alone says nothing to the compiler.

    The database's compiler finds the macOS SDK and its own built-in headers by itself, and
    libclang finds neither, so both are named when the database leaves them out: the SDK from
    xcrun, the built-in headers from the clang beside the libclang in use. Without them a parse
    stops at the first system include and every function body comes back empty."""
    entries = database_entries()
    target = os.path.realpath(os.path.join(ROOT, rel))
    chosen = None
    for entry in entries:
        if os.path.realpath(entry["file"]) == target:
            chosen = entry
            break
    borrowed = chosen is None
    if borrowed:
        sample = None
        for entry in entries:
            if os.sep + SOURCES + os.sep in entry["file"]:
                sample = entry
                break
        if sample is None:
            raise Refusal("the compile database holds no %s/ entry to take flags from" % SOURCES)
        chosen = nearest_entry(entries, target, sample)
    words = shlex.split(chosen["command"])[1:]
    args = compile_flags(words, chosen["directory"], chosen["file"])
    if borrowed and os.path.splitext(rel)[1] in DEFAULT_WORKSPACE.suffixes("headers"):
        args += ["-x", "c++"]

    clang = "clang"
    for path in LIBCLANG:
        if os.path.exists(path):
            clang = os.path.join(os.path.dirname(os.path.dirname(path)), "bin", "clang")
            break

    sdk = macos_sdk()
    resources = subprocess.run([clang, "-print-resource-dir"], capture_output=True, text=True)

    if "-isysroot" not in args and sdk:
        args += ["-isysroot", sdk]
    if "-resource-dir" not in args and resources.returncode == 0 and resources.stdout.strip():
        args += ["-resource-dir", resources.stdout.strip()]
    return args, target


def parse_unit(rel):
    """(the bindings, the parsed translation unit) for the file, refused when clang stopped on a
    fatal error: a parse that stops at a missing header reads every function body as empty, and
    an answer drawn from that is wrong rather than merely incomplete."""
    ci = cindex()
    args, unit = unit_arguments(rel)
    tu = ci.Index.create().parse(unit, args=args)
    for diagnostic in tu.diagnostics:
        if diagnostic.severity >= ci.Diagnostic.Fatal:
            raise Refusal("clang cannot parse %s, so the compiler's view of it is unavailable: %s"
                          % (rel, diagnostic.spelling))
    return ci, tu


class TypeFacts:
    """One local's declared type, and what the compiler says about passing it."""

    def __init__(self, spelling, by_value, is_reference, is_const):
        self.spelling = spelling
        self.by_value = by_value
        self.is_reference = is_reference
        self.is_const = is_const


def local_types(rel, low, high):
    """{name: TypeFacts} for every variable declared or parameter visible in that line span.

    The span is the enclosing function's, not the selection's, so a name declared above the lifted
    range is described just as one inside it is. Each name of a structured binding is described
    too: libclang reports it as an unexposed declaration spelled as the name, carrying the type of
    the element it is bound to."""
    ci, tu = parse_unit(rel)
    wanted = os.path.realpath(os.path.join(ROOT, rel))
    found = {}
    for cursor in tu.cursor.walk_preorder():
        named_binding = (cursor.kind == ci.CursorKind.UNEXPOSED_DECL
                         and re.fullmatch(r"[A-Za-z_]\w*", cursor.spelling or "") is not None)
        if cursor.kind not in (ci.CursorKind.VAR_DECL, ci.CursorKind.PARM_DECL) and not named_binding:
            continue
        where = cursor.location
        if where.file is None or os.path.realpath(where.file.name) != wanted:
            continue
        if not (low <= where.line <= high):
            continue
        kind = cursor.type
        canonical = kind.get_canonical()
        stripped = canonical
        is_reference = canonical.kind == ci.TypeKind.LVALUEREFERENCE
        if is_reference:
            stripped = canonical.get_pointee()
        spelling = kind.spelling
        if "__" in spelling or "tuple_element" in spelling:
            spelling = canonical.spelling.replace("std::__1::", "std::")
        found[cursor.spelling] = TypeFacts(spelling,
                                           stripped.kind in BY_VALUE_KINDS,
                                           is_reference,
                                           stripped.is_const_qualified())
    return found


ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="}
STEP_OPS = {"++", "--"}


def rooted_name(cursor):
    """The variable an lvalue is ultimately built from, so `a.b[i]` answers `a`."""
    ci = cindex()
    current = cursor
    while current is not None:
        if current.kind == ci.CursorKind.DECL_REF_EXPR:
            return current.spelling
        children = list(current.get_children())
        if not children:
            return None
        current = children[0]
    return None


def root_is_const(cursor):
    """True when the variable an lvalue is built from is const, so its address cannot write it."""
    ci = cindex()
    for inner in cursor.walk_preorder():
        if inner.kind != ci.CursorKind.DECL_REF_EXPR:
            continue
        kind = inner.type.get_canonical()
        if kind.kind == ci.TypeKind.LVALUEREFERENCE:
            kind = kind.get_pointee()
        return kind.is_const_qualified()
    return False


def operator_tokens(cursor, children):
    """The tokens standing between a binary operator's two sides."""
    left = children[0].extent.end.offset
    right = children[1].extent.start.offset
    return [t.spelling for t in cursor.get_tokens()
            if left <= t.extent.start.offset < right]


def written_by_call(cursor, found):
    """Record every argument a call binds to a non-const reference, which it may write through."""
    ci = cindex()
    callee = cursor.referenced
    if callee is None:
        return
    params = [p.type for p in callee.get_arguments()] if hasattr(callee, "get_arguments") else []
    if not params:
        params = [a.type for a in callee.get_children()
                  if a.kind == ci.CursorKind.PARM_DECL]
    args = list(cursor.get_arguments())
    for index, arg in enumerate(args):
        if index >= len(params):
            break
        kind = params[index].get_canonical()
        if kind.kind != ci.TypeKind.LVALUEREFERENCE:
            continue
        if kind.get_pointee().is_const_qualified():
            continue
        name = rooted_name(arg)
        if name:
            found.add(name)


def mutated_names(rel, low, high):
    """Every variable the line span writes to: assigned, stepped, address-taken, or handed to a
    call through a non-const reference.

    The compiler answers what a regular expression cannot - that `newNote.role = role` writes
    `newNote` and only reads `role`."""
    ci, tu = parse_unit(rel)
    wanted = os.path.realpath(os.path.join(ROOT, rel))
    found = set()
    for cursor in tu.cursor.walk_preorder():
        where = cursor.location
        if where.file is None or os.path.realpath(where.file.name) != wanted:
            continue
        if not (low <= where.line <= high):
            continue
        if cursor.kind == ci.CursorKind.CALL_EXPR:
            written_by_call(cursor, found)
            continue
        children = list(cursor.get_children())
        assigns = (ci.CursorKind.BINARY_OPERATOR, ci.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR)
        if cursor.kind in assigns and len(children) == 2:
            if set(operator_tokens(cursor, children)) & ASSIGN_OPS:
                name = rooted_name(children[0])
                if name:
                    found.add(name)
            continue
        if cursor.kind in (ci.CursorKind.UNARY_OPERATOR, ci.CursorKind.CXX_UNARY_EXPR):
            spelt = [t.spelling for t in cursor.get_tokens()]
            takes_address = bool(spelt) and spelt[0] == "&"
            if takes_address and root_is_const(cursor):
                continue
            if set(spelt) & STEP_OPS or takes_address:
                name = rooted_name(cursor)
                if name:
                    found.add(name)
    return found


def referenced_after(rel, low, high, names):
    """Names from `names` declared in `low..high` that a reference after `high` resolves to."""
    ci, tu = parse_unit(rel)
    wanted = os.path.realpath(os.path.join(ROOT, rel))
    targets = set(names)
    found = set()
    for cursor in tu.cursor.walk_preorder():
        if cursor.kind != ci.CursorKind.DECL_REF_EXPR:
            continue
        where = cursor.location
        if where.file is None or os.path.realpath(where.file.name) != wanted:
            continue
        if where.line <= high:
            continue
        ref = cursor.referenced
        if ref is None:
            continue
        ref_where = ref.location
        if ref_where.file is None or os.path.realpath(ref_where.file.name) != wanted:
            continue
        if low <= ref_where.line <= high and ref.spelling in targets:
            found.add(ref.spelling)
    return found


JUMP_NAMES = {"BREAK_STMT": "break", "CONTINUE_STMT": "continue", "RETURN_STMT": "return",
              "GOTO_STMT": "goto", "INDIRECT_GOTO_STMT": "goto"}
LOOP_NAMES = {"FOR_STMT", "WHILE_STMT", "DO_STMT", "CXX_FOR_RANGE_STMT"}
CALLABLE_NAMES = {"LAMBDA_EXPR", "FUNCTION_DECL", "CXX_METHOD", "FUNCTION_TEMPLATE",
                  "CONSTRUCTOR", "DESTRUCTOR", "CONVERSION_FUNCTION"}


class Jump:
    """One break, continue, return or goto, and whether the construct it hands control to lies
    outside the lifted range."""

    def __init__(self, kind, start, end, has_value, escapes):
        self.kind = kind
        self.start = start
        self.end = end
        self.has_value = has_value
        self.escapes = escapes


def binding_construct(kind, binders):
    """The construct a jump hands control to: its loop, its switch, or the callable it leaves.

    A break or a continue cannot cross a lambda, so meeting a callable first answers nothing."""
    for entry in reversed(binders):
        if entry[0] == "callable":
            if kind == "return":
                return entry
            return None
        if kind == "return":
            continue
        if entry[0] == "loop":
            return entry
        if entry[0] == "switch" and kind == "break":
            return entry
    return None


def push_binder(cursor, binders):
    """The binder stack a cursor's children see, one deeper when the cursor binds a jump."""
    name = cursor.kind.name
    if name in LOOP_NAMES:
        return binders + [("loop", cursor.extent)]
    if name == "SWITCH_STMT":
        return binders + [("switch", cursor.extent)]
    if name in CALLABLE_NAMES:
        return binders + [("callable", cursor.extent)]
    return binders


def collect_jumps(cursor, binders, wanted, low, high, out):
    """Walk the subtree, recording every jump statement whose keyword sits in the line span."""
    binders = push_binder(cursor, binders)
    kind = JUMP_NAMES.get(cursor.kind.name)
    where = cursor.location
    if kind and where.file is not None and os.path.realpath(where.file.name) == wanted \
            and low <= where.line <= high:
        target = binding_construct(kind, binders)
        escapes = True
        if target is not None:
            span = target[1]
            escapes = not (low <= span.start.line and span.end.line <= high)
        extent = cursor.extent
        out.append(Jump(kind,
                        (extent.start.line, extent.start.column),
                        (extent.end.line, extent.end.column),
                        any(True for _ in cursor.get_children()),
                        escapes))
    for child in cursor.get_children():
        collect_jumps(child, binders, wanted, low, high, out)


def escaping_jumps(rel, low, high):
    """Every jump statement in the line span, each saying whether its target is outside it.

    The compiler answers what a regular expression cannot - that a continue below a loop the
    range itself opened and closed still belongs to the loop the range sits in.

    A declaration is placed by its location, never by its extent, until it is known to be in this
    file: libclang lexes the file to measure an extent, and for a declaration read from a module
    file whose source has changed since that file was built it lexes past the end of the source
    and the process dies (a segmentation fault in clang_getCursorExtent)."""
    ci, tu = parse_unit(rel)
    wanted = os.path.realpath(os.path.join(ROOT, rel))
    seen = False
    found = []
    for top in tu.cursor.get_children():
        where = top.location.file
        if where is None or os.path.realpath(where.name) != wanted:
            continue
        seen = True
        collect_jumps(top, [], wanted, low, high, found)
    if not seen:
        raise Refusal("libclang parsed no declaration of %s - its compile flags are missing"
                      % rel)
    found.sort(key=lambda jump: jump.start)
    return found
