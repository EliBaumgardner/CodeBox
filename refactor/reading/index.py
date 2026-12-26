"""The clangd index: everywhere a symbol is named, and what renaming it would rewrite, answered by
the compiler rather than by a regular expression."""

import json
import os
import shutil
import subprocess
import threading
import time

from ..workspace import BUILD_TREES, ROOT, SOURCES, Refusal, declares, read, source_files

LLVM_BINS = ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin")
MIRROR = os.path.expanduser("~/.cache/refactor-clangd")
COLD_INDEX = 420.0
QUIESCENT = 4.0
INDEXING_ANNOUNCED = 3.0
POLL_GAP = 1.0
STABLE_POLLS = 2


def clangd_binary():
    """The clangd to drive, preferring the Homebrew LLVM that matches the compile database."""
    for base in LLVM_BINS:
        candidate = os.path.join(base, "clangd")
        if os.path.exists(candidate):
            return candidate
    return shutil.which("clangd")


def project_database():
    """The build tree holding compile_commands.json, or None when no tree has one."""
    for tree in BUILD_TREES:
        found = os.path.join(ROOT, tree, "compile_commands.json")
        if os.path.exists(found):
            return found
    return None


def mirror_database():
    """A copy of the compile database outside the project.

    clangd persists its background index beside the directory it was given, so handing it a copy
    keeps a 36MB index out of the tree while still letting it survive between commands."""
    source = project_database()
    if source is None:
        raise Refusal("no compile_commands.json in %s - reconfigure with "
                      "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON" % " or ".join(BUILD_TREES))
    folder = os.path.join(MIRROR, os.path.basename(os.path.realpath(ROOT)))
    os.makedirs(folder, exist_ok=True)
    copy = os.path.join(folder, "compile_commands.json")
    if not os.path.exists(copy) or os.path.getmtime(copy) < os.path.getmtime(source):
        shutil.copyfile(source, copy)
    return folder


def index_weight(folder):
    """(file count, total bytes) of the persisted index, the signal that indexing has settled."""
    store = os.path.join(folder, ".cache", "clangd", "index")
    if not os.path.isdir(store):
        return (0, 0)
    count = 0
    size = 0
    for name in os.listdir(store):
        count += 1
        try:
            size += os.path.getsize(os.path.join(store, name))
        except OSError:
            pass
    return (count, size)


def uri_of(rel):
    return "file://" + os.path.join(ROOT, rel)


def rel_of(uri):
    return os.path.relpath(uri[len("file://"):], ROOT)


class Clangd:
    """One clangd process, spoken to over stdio, shut down when the command it serves is done."""

    def __init__(self):
        self.proc = None
        self.folder = None
        self.next_id = 1
        self.replies = {}
        self.opened = set()
        self.last_error = None
        self.indexing = threading.Event()
        self.indexed = threading.Event()

    def start(self, report_progress=False):
        """Launch clangd on the mirrored compile database.

        With report_progress, clangd is told the client follows work-done progress, so it announces
        when background indexing ends - the signal await_ready waits on. The default keeps the
        capabilities the rewriting commands were written against."""
        binary = clangd_binary()
        if binary is None:
            raise Refusal("clangd is not installed - run 'brew install llvm', which ships it")
        self.folder = mirror_database()
        self.proc = subprocess.Popen(
            [binary, "--compile-commands-dir=" + self.folder, "--background-index",
             "--limit-results=0", "--log=error", "-j", "8"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=ROOT)
        threading.Thread(target=self.pump, daemon=True).start()
        capabilities = {}
        if report_progress:
            capabilities = {"window": {"workDoneProgress": True},
                            "textDocument": {"references": {"container": True}}}
        self.call("initialize", {"processId": os.getpid(), "rootUri": uri_of(""),
                                 "capabilities": capabilities})
        self.send({"jsonrpc": "2.0", "method": "initialized", "params": {}})

    def send(self, message):
        body = json.dumps(message).encode()
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def pump(self):
        """Read framed messages until clangd closes, parking the replies for call to collect."""
        stream = self.proc.stdout
        while True:
            header = b""
            while not header.endswith(b"\r\n\r\n"):
                byte = stream.read(1)
                if not byte:
                    return
                header += byte
            length = 0
            for line in header.decode().split("\r\n"):
                if line.lower().startswith("content-length:"):
                    length = int(line.split(":")[1])
            payload = stream.read(length)
            if not payload:
                return
            message = json.loads(payload)
            if "id" in message and "method" not in message:
                self.replies[message["id"]] = message
            elif "id" in message:
                self.send({"jsonrpc": "2.0", "id": message["id"], "result": None})
            elif message.get("method") == "$/progress":
                value = message.get("params", {}).get("value", {})
                if value.get("kind") == "begin":
                    self.indexing.set()
                if value.get("kind") == "end":
                    self.indexed.set()

    def call(self, method, params, timeout=120.0):
        ident = self.next_id
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        deadline = time.time() + timeout
        while time.time() < deadline:
            if ident in self.replies:
                reply = self.replies.pop(ident)
                self.last_error = reply.get("error")
                return reply.get("result")
            if self.proc.poll() is not None:
                raise Refusal("clangd exited before answering %s" % method)
            time.sleep(0.01)
        raise Refusal("clangd did not answer %s within %.0fs" % (method, timeout))

    def open(self, rel):
        if rel in self.opened:
            return
        self.opened.add(rel)
        self.send({"jsonrpc": "2.0", "method": "textDocument/didOpen",
                   "params": {"textDocument": {"uri": uri_of(rel), "languageId": "cpp",
                                               "version": 1, "text": read(rel)}}})

    def await_index(self):
        """Block until the persisted index stops growing.

        Without report_progress clangd sends no progress notifications, so the index store on disk
        is the signal: while it is still being written its file count and size climb, and a spell
        with neither changing means the crawl is done."""
        weight = index_weight(self.folder)
        settled = time.time()
        deadline = time.time() + COLD_INDEX
        while time.time() < deadline:
            time.sleep(0.5)
            current = index_weight(self.folder)
            if current != weight:
                weight = current
                settled = time.time()
                continue
            if time.time() - settled >= QUIESCENT:
                return

    def await_ready(self, rel):
        """Block until background indexing has loaded the index and caught up with every file
        edited since, which clangd announces by ending its indexing progress.

        The index is only loaded once a file of the project is open, so one is opened first. When
        no indexing is announced within INDEXING_ANNOUNCED seconds there is nothing to catch up on.
        A session started without report_progress hears neither, and is taken as ready."""
        self.open(rel)
        if not self.indexing.wait(INDEXING_ANNOUNCED):
            return
        if not self.indexed.wait(COLD_INDEX):
            raise Refusal("clangd was still indexing after %.0fs" % COLD_INDEX)

    def symbols(self, name):
        """Every symbol the index names exactly `name`, as the LSP SymbolInformation records."""
        found = self.call("workspace/symbol", {"query": name}) or []
        return [item for item in found if item.get("name") == name]

    def references_at(self, rel, line, column):
        """The references clangd reports for the symbol at that 0-based position, answered once,
        for a session await_ready has already settled. The file is opened first, since clangd
        can only say which symbol a position names in a document it has open."""
        self.open(rel)
        return self.call("textDocument/references",
                         {"textDocument": {"uri": uri_of(rel)},
                          "position": {"line": line, "character": column},
                          "context": {"includeDeclaration": True}}) or []

    def incoming_calls(self, rel, line, column):
        """(caller item, [0-based call lines]) for every function calling the one at that
        position, through clangd's call hierarchy, from a document opened for the question."""
        self.open(rel)
        items = self.call("textDocument/prepareCallHierarchy",
                          {"textDocument": {"uri": uri_of(rel)},
                           "position": {"line": line, "character": column}}) or []
        out = []
        for item in items:
            for call in self.call("callHierarchy/incomingCalls", {"item": item}) or []:
                out.append((call["from"], [span["start"]["line"] for span in call["fromRanges"]]))
        return out

    def outgoing_calls(self, item):
        """(callee item, [0-based call lines]) for every function the item's body calls, calls
        written inside its lambdas included, through clangd's call hierarchy. The callees are
        complete; a callee's line list can leave out a repeated call inside a lambda."""
        self.open(rel_of(item["uri"]))
        out = []
        for call in self.call("callHierarchy/outgoingCalls", {"item": item}) or []:
            out.append((call["to"], [span["start"]["line"] for span in call["fromRanges"]]))
        return out

    def overrides(self, item):
        """The call hierarchy items of every function overriding the item's, through clangd's
        implementations, so a call of a virtual reaches each body it can land on. A function no
        other overrides has none."""
        self.open(rel_of(item["uri"]))
        places = self.call("textDocument/implementation",
                           {"textDocument": {"uri": item["uri"]},
                            "position": item["selectionRange"]["start"]}) or []
        found = []
        for place in places:
            self.open(rel_of(place["uri"]))
            found += self.call("textDocument/prepareCallHierarchy",
                               {"textDocument": {"uri": place["uri"]},
                                "position": place["range"]["start"]}) or []
        return found

    def references(self, rel, line, column):
        """Every reference to the symbol at that 1-based line and 0-based column, as
        (file, line, column) triples with the line 1-based.

        The answer is polled until it repeats, because a query served while the index is still
        filling comes back short rather than empty."""
        self.open(rel)
        self.await_index()
        previous = None
        repeats = 0
        found = []
        deadline = time.time() + COLD_INDEX
        while time.time() < deadline:
            found = self.call("textDocument/references",
                              {"textDocument": {"uri": uri_of(rel)},
                               "position": {"line": line - 1, "character": column},
                               "context": {"includeDeclaration": True}}) or []
            if len(found) == previous:
                repeats += 1
                if repeats >= STABLE_POLLS:
                    break
            else:
                repeats = 0
            previous = len(found)
            time.sleep(POLL_GAP)
        out = []
        for item in found:
            start = item["range"]["start"]
            out.append((rel_of(item["uri"]), start["line"] + 1, start["character"]))
        return out

    def stop(self):
        if self.proc is None:
            return
        try:
            self.send({"jsonrpc": "2.0", "method": "exit", "params": None})
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
        self.proc = None


def ready_session():
    """A clangd session whose index has caught up with every file edited since it was written,
    for commands that ask one question after another and need every answer complete."""
    session = Clangd()
    session.start(report_progress=True)
    anchor = next((rel for rel in source_files() if declares(rel)), None)
    if anchor is None:
        anchor = next(iter(source_files()), None)
    if anchor is None:
        session.stop()
        raise Refusal("no C++ file under %s/ to open, so clangd would never load its index" % SOURCES)
    try:
        session.await_ready(anchor)
    except Refusal:
        session.stop()
        raise
    return session
