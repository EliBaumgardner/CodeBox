"""Reading what is selected in the editor: the IDE socket, the watcher that follows it, and
the range or function name a selection resolves to."""

import base64
import bisect
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time

from .workspace import ROOT, SOURCES, TOOL, Refusal, cxx_suffixes, read
from .reading.cxx_text import KEYWORDS, line_offsets

IDE_LOCK_DIR = os.path.expanduser("~/.claude/ide")
CLI = os.path.join(TOOL, "refactor.py")


def ide_lock():
    """The lock file of the most recently touched IDE window open on this project."""
    if not os.path.isdir(IDE_LOCK_DIR):
        raise Refusal("no IDE is connected - %s does not exist" % IDE_LOCK_DIR)
    newest = None
    for name in os.listdir(IDE_LOCK_DIR):
        if not name.endswith(".lock"):
            continue
        path = os.path.join(IDE_LOCK_DIR, name)
        try:
            with open(path) as fh:
                info = json.load(fh)
            stamp = os.path.getmtime(path)
        except (OSError, ValueError):
            continue
        folders = info.get("workspaceFolders") or []
        if not any(os.path.realpath(f) == os.path.realpath(ROOT) for f in folders):
            continue
        info["port"] = int(name[:-len(".lock")])
        if newest is None or stamp > newest[0]:
            newest = (stamp, info)
    if newest is None:
        raise Refusal("no IDE window is open on %s" % ROOT)
    return newest[1]


class WebSocket:
    """A client socket speaking the IDE's JSON-RPC over framed WebSocket messages."""

    def __init__(self, port, token):
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.sock.sendall((
            "GET / HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "Sec-WebSocket-Protocol: mcp\r\n"
            "x-claude-code-ide-authorization: %s\r\n"
            "\r\n" % (port, key, token)).encode())
        self.buf = bytearray()
        while b"\r\n\r\n" not in self.buf:
            self.fill()
        head, _, rest = bytes(self.buf).partition(b"\r\n\r\n")
        if b" 101" not in head.split(b"\r\n")[0]:
            raise Refusal("the IDE refused the connection: %s"
                          % head.split(b"\r\n")[0].decode("utf-8", "replace"))
        self.buf = bytearray(rest)
        self.sock.settimeout(None)

    def fill(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise ConnectionError("the IDE closed the connection")
        self.buf += chunk

    def take(self, count):
        while len(self.buf) < count:
            self.fill()
        out = bytes(self.buf[:count])
        del self.buf[:count]
        return out

    def send(self, message):
        payload = json.dumps(message).encode()
        frame = bytearray([0x81])
        size = len(payload)
        if size < 126:
            frame.append(0x80 | size)
        elif size < 65536:
            frame.append(0x80 | 126)
            frame += struct.pack(">H", size)
        else:
            frame.append(0x80 | 127)
            frame += struct.pack(">Q", size)
        frame_mask = os.urandom(4)
        frame += frame_mask
        frame += bytes(byte ^ frame_mask[i % 4] for i, byte in enumerate(payload))
        self.sock.sendall(bytes(frame))

    def receive(self):
        body = b""
        while True:
            first, second = self.take(2)
            final, opcode, size = first & 0x80, first & 0x0F, second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self.take(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self.take(8))[0]
            frame_mask = b""
            if second & 0x80:
                frame_mask = self.take(4)
            payload = self.take(size)
            if frame_mask:
                payload = bytes(b ^ frame_mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise ConnectionError("the IDE closed the connection")
            if opcode == 0x9:
                self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if opcode == 0xA:
                continue
            body += payload
            if final:
                return json.loads(body.decode("utf-8", "replace"))


def selection_state(port):
    return os.path.join(tempfile.gettempdir(),
                        "claude-refactor-selection-%d.json" % port)


def watcher_alive(pidfile):
    try:
        with open(pidfile) as fh:
            pid = int(fh.read().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    return True


def watch_selection():
    """Follow the IDE's selection_changed notifications, recording the latest to a state file."""
    lock = ide_lock()
    state = selection_state(lock["port"])
    pidfile = state + ".pid"
    if watcher_alive(pidfile):
        return 0
    with open(pidfile, "w") as fh:
        fh.write(str(os.getpid()))
    try:
        socket_to_ide = WebSocket(lock["port"], lock["authToken"])
        socket_to_ide.send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2024-11-05",
                                       "capabilities": {},
                                       "clientInfo": {"name": "refactor.py",
                                                      "version": "1"}}})
        socket_to_ide.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        while True:
            message = socket_to_ide.receive()
            if message.get("method") == "ping" and "id" in message:
                socket_to_ide.send({"jsonrpc": "2.0", "id": message["id"], "result": {}})
                continue
            if message.get("method") != "selection_changed":
                continue
            params = message.get("params") or {}
            if params.get("filePath"):
                opened = state + ".file"
                with open(opened + ".tmp", "w") as fh:
                    json.dump({"filePath": params["filePath"], "at": time.time()}, fh)
                os.replace(opened + ".tmp", opened)
            if not params.get("text"):
                continue
            pending = state + ".tmp"
            with open(pending, "w") as fh:
                json.dump({"filePath": params.get("filePath"),
                           "selection": params.get("selection"),
                           "text": params["text"],
                           "at": time.time()}, fh)
            os.replace(pending, state)
    except (OSError, ValueError, ConnectionError, Refusal):
        return 0
    finally:
        try:
            os.remove(pidfile)
        except OSError:
            pass


def ide_selection():
    """The latest recorded editor selection, starting the watcher when none is running."""
    lock = ide_lock()
    state = selection_state(lock["port"])
    pidfile = state + ".pid"
    if not watcher_alive(pidfile):
        subprocess.Popen([sys.executable, CLI, "watch-selection"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        deadline = time.time() + 5.0
        while time.time() < deadline and not watcher_alive(pidfile):
            time.sleep(0.1)
    try:
        with open(state) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        raise Refusal("no editor selection has reached the watcher yet - it has "
                      "only just started, so re-select in the editor and run this again")


def current_file():
    """The file the editor is on, whichever of the last click and the last selection is newer."""
    lock = ide_lock()
    state = selection_state(lock["port"])
    records = []
    try:
        records.append(ide_selection())
    except Refusal:
        pass
    try:
        with open(state + ".file") as fh:
            records.append(json.load(fh))
    except (OSError, ValueError):
        pass
    dated = [r for r in records if r.get("filePath")]
    if not dated:
        raise Refusal("no editor file has reached the watcher yet - it has only just "
                      "started, so click in the file you want and run this again")
    return max(dated, key=lambda r: r.get("at", 0))["filePath"]


def names_a_range(text):
    """True when an encap argument is a file range rather than a return type."""
    if re.fullmatch(r"[^:]+:\d+(:\d+)?-\d+(:\d+)?", text):
        return True
    return "/" in text or text.split(":", 1)[0].endswith(cxx_suffixes())


def range_from_selection(record):
    """The recorded selection as <file>:<line>:<column>-<line>:<column>, whitespace trimmed."""
    where = record.get("filePath") or ""
    inside = os.path.realpath(ROOT) + os.sep
    if not os.path.realpath(where).startswith(inside):
        raise Refusal("the editor selection is in %s, outside the project" % where)
    rel = os.path.relpath(os.path.realpath(where), os.path.realpath(ROOT))
    text = read(rel)
    offs = line_offsets(text)
    span = record.get("selection") or {}

    def offset_of(point):
        line = (point or {}).get("line", 0)
        if line >= len(offs) - 1:
            raise Refusal("the editor selection is past the end of %s - "
                          "save the file and re-select" % rel)
        return offs[line] + (point or {}).get("character", 0)

    start, stop = offset_of(span.get("start")), offset_of(span.get("end"))
    if stop <= start:
        raise Refusal("nothing is selected in the editor")
    if text[start:stop] != record.get("text"):
        raise Refusal("the editor selection does not match %s on disk - "
                      "save the file and re-select" % rel)
    while stop > start and text[stop - 1] in " \t\r\n":
        stop -= 1
    while start < stop and text[start] in " \t\r\n":
        start += 1
    if stop <= start:
        raise Refusal("only whitespace is selected in the editor")
    first = bisect.bisect_right(offs, start) - 1
    last = bisect.bisect_right(offs, stop - 1) - 1
    return "%s:%d:%d-%d:%d" % (rel, first + 1, start - offs[first] + 1,
                               last + 1, stop - 1 - offs[last] + 1)


def qualified_from_selection(record, funcs):
    """The <Class>::<name> a selection points at, by name on one line or by what encloses it."""
    loc = range_from_selection(record)
    where = re.fullmatch(r"([^:]+):(\d+):\d+-(\d+):\d+", loc)
    rel, first, last = where.group(1), int(where.group(2)), int(where.group(3))
    text = record.get("text") or ""

    if first == last:
        qualified = re.search(r"([A-Za-z_]\w*)\s*::\s*(~?[A-Za-z_]\w*)", text)
        if qualified:
            return "%s::%s" % (qualified.group(1), qualified.group(2))
        words = re.findall(r"(~?[A-Za-z_]\w*)\s*\(", text)
        solo = re.fullmatch(r"\s*(~?[A-Za-z_]\w*)\s*", text)
        if solo:
            words.insert(0, solo.group(1))
        for word in words:
            if word in KEYWORDS:
                continue
            owners = sorted({f.owner for f in funcs if f.name == word})
            if not owners:
                continue
            if len(owners) > 1:
                raise Refusal("%s is defined in %s - select its definition instead, or "
                              "name it as <Class>::%s"
                              % (word, ", ".join(o or "<free>" for o in owners), word))
            if owners[0]:
                return "%s::%s" % (owners[0], word)
            return word
        if solo:
            raise Refusal("%s names no function defined under %s/" % (solo.group(1), SOURCES))

    holders = [f for f in funcs if f.file == rel and f.start <= first and last <= f.end]
    if not holders:
        raise Refusal("the editor selection names no function defined under %s/, and "
                      "lines %d-%d of %s are not inside one either" % (SOURCES, first, last, rel))
    enclosing = min(holders, key=lambda f: f.end - f.start)
    if enclosing.owner:
        return "%s::%s" % (enclosing.owner, enclosing.name)
    return enclosing.name
