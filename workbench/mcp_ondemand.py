"""An MCP server that starts with every session, run only once a session uses it (the owner,
2026-12-16: "start PhotoCraft only when one of its tools is actually used").

    wb mcp run NAME -- PROGRAM [ARG...]

A server in a config every session loads (Claude Code's user scope, OpenCode's global config)
is started by every session at its start, and by each of workbench's own `claude -p` runs: a
web-chat turn, a schedule's fire. One that opens an app (a Flatpak, a GPU process) then runs all
day: KDE showed each windowless ArtCraft Flatpak as a tray icon, back after every quit while a
session stayed open (FilmCraft and SoundCraft, then PhotoCraft, 2026-12-16). `wb mcp on-demand
NAME` puts this stand-in in front of the server's command, in the config where it is (and `wb
mcp always NAME` takes it out): the entry then runs `wb mcp run NAME -- <its old command>`.

The stand-in speaks MCP's stdio transport on both sides: one JSON-RPC message a line, UTF-8. A
session opens with `initialize` (the 2025 revisions) or with `server/discover` and no handshake,
each request carrying its protocol version in `_meta` (revision 2026-07-28: Claude Code 2.1.345).
- With a saved copy of the server's answers for the way the session opened and its protocol
  version (`$WB_HOME/mcp-on-demand/NAME.json`, written from an earlier session's live server,
  for this exact command), the stand-in answers what a session asks at its start itself: the
  opening (a discover's refusal too, after which the session falls back to `initialize`),
  `tools/list`, `prompts/list`, `resources/list`, `resources/templates/list`, `ping`, and under
  the 2025 revisions `logging/setLevel`. A list the server's capabilities don't name is "Method
  not found", as the server's own answer.
- Any other request (a tool call, a resource read) starts the server. Under the 2025 revisions
  the stand-in sends it the session's own `initialize` and `notifications/initialized` first,
  holding the session's lines until it answers; under 2026-07-28 the request goes at once. Then
  every line passes through both ways, verbatim. The stand-in asks the server's tools once more
  and saves them when they changed (the app was updated); under the 2025 revisions it also tells
  the session `notifications/tools/list_changed`, which its replayed `initialize` said it would
  send. Under 2026-07-28 the session lists again when its list's `ttlMs` runs out.
- With nothing saved for the way the session opened, the server starts at once and every line
  passes through; the answers are saved for the next session.
- The server's own requests to the session (sampling, roots, elicitation) and its notifications
  pass through. A server that exits leaves each request it owed answered: a tool call as the
  tool's failure (`isError`), any other request with a JSON-RPC error. The next request starts
  it again.
- The session's end (stdin closed, SIGTERM, SIGHUP) closes the server's stdin, then terminates it.

Nothing but JSON-RPC lines is ever written to stdout; the server's stderr is the stand-in's.
The saved copy holds what the server said about itself (its tools and their schemas), never the
session's own messages, and is keyed by the command, so a changed command starts afresh.
bin/wb runs `wb mcp run` without importing the CLI: a session starts it with every server."""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading

VERB = ("mcp", "run")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")  # a file name: Claude Code's and OpenCode's names
CACHE = "mcp-on-demand"
# what a session asks at its start, answered from the saved copy; the capability each needs
REPLAYED = {"tools/list": "tools", "prompts/list": "prompts", "resources/list": "resources",
            "resources/templates/list": "resources"}
OWN = "wb-on-demand-"  # the ids of the stand-in's own requests: a string no client's int id equals
STOP_WAIT = 3.0


# --- a config entry ---------------------------------------------------------------------------

def argv_of(entry) -> list[str] | None:
    """A stdio entry's program and arguments, in either driver's shape (Claude Code's
    {"command": str, "args": [str]}, args left out when empty; OpenCode's {"command": [str]}),
    or None: a url entry, or one this can't read. Never raises: an entry is the user's file."""
    if not isinstance(entry, dict) or entry.get("url"):
        return None
    cmd = entry.get("command")
    if isinstance(cmd, list):
        return list(cmd) if cmd and all(isinstance(x, str) for x in cmd) else None
    if isinstance(cmd, str) and cmd:
        args = entry.get("args", [])
        if isinstance(args, list) and all(isinstance(x, str) for x in args):
            return [cmd, *args]
    return None


def wrapped(entry) -> tuple[str, list[str]] | None:
    """(the name, the server's own command) of an entry that runs this stand-in, else None."""
    argv = argv_of(entry)
    if (argv and os.path.basename(argv[0]) == "wb" and tuple(argv[1:3]) == VERB and len(argv) > 5
            and argv[4] == "--" and NAME.match(argv[3])):
        return argv[3], argv[5:]
    return None


def _with_argv(entry: dict, argv: list[str]) -> dict:
    out = dict(entry)
    if isinstance(entry.get("command"), list):
        out["command"] = argv
    else:
        out["command"], out["args"] = argv[0], argv[1:]
    return out


def wrap(entry: dict, name: str, wb: str) -> dict:
    """``entry`` running ``wb mcp run NAME -- <its command>``, every other key as it was."""
    argv = argv_of(entry)
    if argv is None or wrapped(entry):
        raise ValueError("not a stdio entry of its own")
    return _with_argv(entry, [wb, *VERB, name, "--", *argv])


def unwrap(entry: dict) -> dict:
    """``entry`` as it was before wrap (Claude Code's `args` kept, empty or not)."""
    hit = wrapped(entry)
    if hit is None:
        raise ValueError("not the stand-in's entry")
    return _with_argv(entry, hit[1])


def fingerprint(argvs) -> str:
    """12 hex digits naming ``argvs`` (a command, or one per driver): a changed command, a new
    fingerprint. Never the command itself, which can hold a token, in a file or a line."""
    return hashlib.sha256(json.dumps(argvs, ensure_ascii=False).encode()).hexdigest()[:12]


# --- the saved copy ----------------------------------------------------------------------------

META = "io.modelcontextprotocol/"  # the 2026-07-28 revision's request _meta keys
OPENINGS = ("initialize", "server/discover")  # a session's first request: the 2025 revisions', 2026-07-28's
SESSION_META = ("protocolVersion", "clientInfo", "clientCapabilities")  # what the stand-in's own requests carry


def cache_path(name: str):
    from . import store
    return store.home() / CACHE / f"{name}.json"


def _opening_ok(saved) -> bool:
    """Whether a saved opening can answer a session's: an initialize's or a discover's result
    with its capabilities, or a discover's error (a server of an older revision refuses it, and
    the session falls back to initialize)."""
    if not isinstance(saved, dict) or saved.get("method") not in OPENINGS:
        return False
    if isinstance(saved.get("error"), dict):
        return saved["method"] == "server/discover"
    return isinstance(saved.get("result"), dict) and isinstance(saved["result"].get("capabilities"), dict)


def load(name: str, argv: list[str]) -> dict:
    """The saved copy for this exact command, the answers of each way a session opened kept apart
    (StandIn._session): {"v": 1, "command": fingerprint, "versions": {"initialize 2025-06-18":
    {"opening": {"method", "result" or "error"}, "replies": {key: result}}}}. One without a usable
    opening is left out, and no copy at all is an empty one."""
    from . import store
    out = {"v": 1, "command": fingerprint(argv), "versions": {}}
    doc = store.read_json(cache_path(name))
    if isinstance(doc, dict) and doc.get("v") == 1 and doc.get("command") == out["command"] \
            and isinstance(doc.get("versions"), dict):
        for ver, saved in doc["versions"].items():
            if isinstance(saved, dict) and isinstance(saved.get("replies"), dict) and _opening_ok(saved.get("opening")):
                out["versions"][ver] = saved
    return out


def _key(i) -> str:
    return json.dumps(i, sort_keys=True)


def reply_key(method: str, params) -> str:
    cursor = params.get("cursor") if isinstance(params, dict) else None
    return f"{method}#{cursor}" if isinstance(cursor, str) and cursor else method


# --- the stand-in --------------------------------------------------------------------------------

class StandIn:
    def __init__(self, name: str, argv: list[str], inp=None, out=None):
        self.name, self.argv = name, argv
        self.inp = inp if inp is not None else sys.stdin.buffer
        self.out = out if out is not None else sys.stdout.buffer
        self.events: queue.Queue = queue.Queue()
        self.cache = load(name, argv)
        self.touched: set[str] = set()      # the versions this session's answers changed
        self.child: subprocess.Popen | None = None
        self.gen = 0          # which child a reader thread reads: an old one's end isn't the new one's
        self.ready = False    # the child answers the session's requests now
        self.held: list[tuple[bytes, object]] = []  # the session's lines while the child's handshake runs
        self.pending: dict[str, str] = {}   # the session's requests the child owes an answer: id -> method
        self.capture: dict[str, tuple] = {}  # answers to save: id -> (version, key, method)
        self.own: dict[str, str] = {}       # the stand-in's own requests: id -> what for
        self.seq = 0
        self.init: dict | None = None       # the session's `initialize` params (the 2025 revisions)
        self.meta: dict | None = None       # its requests' protocol _meta (2026-07-28: no handshake)
        self.initialized = False            # the session sent notifications/initialized
        self.level: dict | None = None      # a logging/setLevel answered while the server was down

    # the two directions, read on threads; everything else happens on the main thread
    def _read(self, src: str, stream, gen: int = 0) -> None:
        try:
            for line in stream:
                line = line.rstrip(b"\r\n")
                if line:
                    self.events.put((src, gen, line))
        except (OSError, ValueError):
            pass
        self.events.put((src, gen, None))

    def _write(self, raw: bytes) -> None:
        self.out.write(raw + b"\n")
        self.out.flush()

    def _send(self, obj: dict) -> None:
        self._write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())

    def _answer(self, i, result) -> None:
        self._send({"jsonrpc": "2.0", "id": i, "result": result})

    def _error(self, i, code: int, message: str) -> None:
        self._send({"jsonrpc": "2.0", "id": i, "error": {"code": code, "message": message}})

    def _failed(self, i, method: str, why: str) -> None:
        if method == "tools/call":  # a tool's failure, which the model reads, not a broken protocol
            self._answer(i, {"content": [{"type": "text", "text": why}], "isError": True})
        else:
            self._error(i, -32603, why)

    def _to_child(self, raw: bytes) -> None:
        try:
            self.child.stdin.write(raw + b"\n")
            self.child.stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass  # it exited: its reader's end answers what it owed

    def _child_request(self, method: str, params, why: str) -> None:
        self.seq += 1
        i = f"{OWN}{self.seq}"
        self.own[_key(i)] = why
        msg = {"jsonrpc": "2.0", "id": i, "method": method}
        if params is not None:
            msg["params"] = params
        self._to_child(json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode())

    def run(self) -> int:
        def stop(signum, frame):
            raise SystemExit(0)
        for sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, stop)
        threading.Thread(target=self._read, args=("client", self.inp), daemon=True).start()
        try:
            while True:
                try:
                    src, gen, line = self.events.get(timeout=0.5)  # a timeout, so a signal is taken
                except queue.Empty:
                    continue
                if src == "client":
                    if line is None:
                        break
                    self._from_client(line)
                elif gen == self.gen:
                    if line is None:
                        self._child_gone()
                    else:
                        self._from_server(line)
        except BrokenPipeError:
            pass  # the session is gone
        finally:
            self._stop()
        return 0

    # --- the session's side
    def _seen(self, method: str, params: dict) -> str | None:
        """Note what a request says of the session's protocol, and return _session(): Claude Code
        2.1.345 sends `server/discover` and no initialize, the protocol version in every request's
        _meta (MCP revision 2026-07-28, seen on the wire 2026-12-16)."""
        if method == "initialize":
            self.init = params
        meta = params.get("_meta")
        if isinstance(meta, dict) and isinstance(meta.get(META + "protocolVersion"), str):
            self.meta = {META + k: meta[META + k] for k in SESSION_META if META + k in meta}
        return self._session()

    def _session(self) -> str | None:
        """What the session's answers are saved under: how it opened, and its protocol version
        ("initialize 2025-06-18", "discover 2026-07-28")."""
        if self.init is not None:
            how, ver = "initialize", self.init.get("protocolVersion")
        else:
            how, ver = "discover", (self.meta or {}).get(META + "protocolVersion")
        return f"{how} {ver}" if isinstance(ver, str) else None

    def _from_client(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            msg = None
        if self.ready:
            self._note(msg)
            self._to_child(raw)
            return
        if self.child is not None:  # its handshake is under way
            self.held.append((raw, msg))
            return
        if not isinstance(msg, dict):
            self._start(raw, msg)  # a batch: the server's to answer
            return
        method, params = msg.get("method"), msg.get("params")
        if not isinstance(method, str):
            return  # an answer to a request of a server that exited: nobody to take it
        if "id" not in msg:  # a notification: nothing runs to tell, but `initialized` is replayed
            if method == "notifications/initialized":
                self.initialized = True
            return
        i = msg["id"]
        params = params if isinstance(params, dict) else {}
        ver = self._seen(method, params)
        saved = self.cache["versions"].get(ver) if ver else None
        opening = (saved or {}).get("opening") or {}
        if method in OPENINGS:
            if opening.get("method") == method:
                self._replay(i, opening)
            else:  # nothing saved for this version: only the server can say what it speaks
                self._start(raw, msg, opening=True, why="nothing saved for this protocol version",
                            session=str(ver)[:48])
            return
        caps = (opening.get("result") or {}).get("capabilities")
        if saved is None or not isinstance(caps, dict):
            self._start(raw, msg)
        elif method == "ping":  # PhotoCraft answers {} under either revision
            self._answer(i, {})
        elif method == "logging/setLevel" and self.init is not None:
            self.level = params
            self._answer(i, {})
        elif method in REPLAYED and (k := reply_key(method, params)) in saved["replies"]:
            self._answer(i, saved["replies"][k])
        elif method in REPLAYED and REPLAYED[method] not in caps:
            self._error(i, -32601, f"Method not found: {method}")
        else:
            self._start(raw, msg)

    def _replay(self, i, opening: dict) -> None:
        if isinstance(opening.get("error"), dict):
            self._send({"jsonrpc": "2.0", "id": i, "error": opening["error"]})
            return
        res = json.loads(json.dumps(opening["result"]))
        tools = res.get("capabilities", {}).get("tools")
        if opening["method"] == "initialize" and isinstance(tools, dict):
            tools["listChanged"] = True  # the stand-in tells the session once the server has started
        self._answer(i, res)

    def _note(self, msg) -> None:
        """What a line passed to the child asks: a request owed an answer, one to save."""
        if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
            return
        method, params = msg["method"], msg.get("params")
        if "id" not in msg:
            if method == "notifications/initialized":
                self.initialized = True
            return
        ver = self._seen(method, params if isinstance(params, dict) else {})
        k = _key(msg["id"])
        self.pending[k] = method
        if method in OPENINGS:
            self.capture[k] = (ver, "opening", method)
        elif method in REPLAYED:
            self.capture[k] = (ver, reply_key(method, params), method)

    # --- the server's side
    def _start(self, raw: bytes, msg, opening: bool = False, why: str = "started on its first use",
               **fields) -> None:
        """Start the server for ``msg``. A session's opening, and any request under the
        2026-07-28 revision (no handshake: each request carries its _meta), go to it at once;
        under the 2025 revisions the session's own initialize goes first, its lines held."""
        method = msg.get("method") if isinstance(msg, dict) else "batch"
        handshake = not opening and self.init is not None
        if handshake:
            self.held.append((raw, msg))
        if not self._spawn(why, method=str(method)[:64], **fields):
            if not handshake and isinstance(msg, dict) and "id" in msg and isinstance(msg.get("method"), str):
                self._failed(msg["id"], msg["method"], f"{self.name} couldn't start")
            return
        if handshake:
            self.ready = False
            self._child_request("initialize", self.init, "initialize")
            return
        self.ready = True
        self._note(msg)
        self._to_child(raw)
        if not opening:
            self._ask_tools()

    def _spawn(self, why: str, **fields) -> bool:
        self.gen += 1
        try:
            # buffered both ways: a raw pipe's readline reads a byte a call, and a tool's answer
            # can be megabytes (an image)
            self.child = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except OSError as e:
            self.child = None
            self._say("couldn't start", err=type(e).__name__)
            self._refuse_held(f"{self.name} couldn't start: {e.strerror or e}")
            return False
        threading.Thread(target=self._read, args=("server", self.child.stdout, self.gen), daemon=True).start()
        self._say(why, **fields)
        return True

    def _ask_tools(self) -> None:
        """Ask the started server its tools, to save them when the app changed them."""
        ver = self._session()
        opening = (self.cache["versions"].get(ver) or {}).get("opening") or {}
        caps = (opening.get("result") or {}).get("capabilities")
        if isinstance(ver, str) and isinstance(caps, dict) and "tools" in caps:
            self._child_request("tools/list", {"_meta": self.meta} if self.init is None and self.meta else None,
                                f"tools {ver}")

    def _from_server(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            return  # stdout carries JSON-RPC alone: a stray line would break the session's reader
        if isinstance(msg, dict) and "method" not in msg and "id" in msg:
            k = _key(msg["id"])
            if k in self.own:
                self._own_answer(self.own.pop(k), msg)
                return
            self.pending.pop(k, None)
            if what := self.capture.pop(k, None):
                ver, key, method = what
                if isinstance(msg.get("result"), dict):
                    self._keep(ver, key, {"method": method, "result": msg["result"]} if key == "opening"
                               else msg["result"])
                elif key == "opening" and method == "server/discover" and isinstance(msg.get("error"), dict):
                    self._keep(ver, key, {"method": method, "error": msg["error"]})
        self._write(raw)

    def _own_answer(self, why: str, msg: dict) -> None:
        result = msg.get("result")
        if why == "initialize":
            if not isinstance(result, dict):
                self._say("refused its start", err="initialize")
                self._refuse_held(f"{self.name} refused to start")
                self._kill()
                return
            # its instructions may have changed with the app
            self._keep(self._session(), "opening", {"method": "initialize", "result": result})
            if self.initialized:
                self._to_child(b'{"jsonrpc":"2.0","method":"notifications/initialized"}')
            if self.level is not None:
                self._child_request("logging/setLevel", self.level, "level")
            self.ready = True
            held, self.held = self.held, []
            for raw, m in held:
                self._note(m)
                self._to_child(raw)
            self._ask_tools()
        elif why.startswith("tools ") and isinstance(result, dict):
            ver = why[len("tools "):]
            before = (self.cache["versions"].get(ver) or {}).get("replies", {}).get("tools/list")
            self._keep(ver, "tools/list", result)
            # the 2025 revisions' notification; under 2026-07-28 the session lists again when
            # its copy's ttlMs runs out, and the running server answers that
            if before is not None and before != result and self.init is not None and self.initialized:
                self._say("its tools changed since they were saved: the session was told")
                self._send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

    def _keep(self, ver, key: str, value: dict) -> None:
        """Save an answer under its protocol version for the next session, merged into the copy on
        disk (another session may have saved another version meanwhile)."""
        if not isinstance(ver, str):
            return
        saved = self.cache["versions"].setdefault(ver, {"opening": None, "replies": {}})
        if key == "opening":
            saved["opening"] = value
        else:
            saved["replies"][key] = value
        self.touched.add(ver)
        mine = {v: self.cache["versions"][v] for v in self.touched
                if _opening_ok(self.cache["versions"][v].get("opening"))}
        if not mine:
            return
        from . import store
        doc = load(self.name, self.argv)
        if all(doc["versions"].get(v) == s for v, s in mine.items()):
            return
        doc["versions"].update(mine)
        try:
            store.write_json(cache_path(self.name), doc)
        except OSError as e:
            self._say("its answers couldn't be saved", err=type(e).__name__)

    def _refuse_held(self, why: str) -> None:
        held, self.held = self.held, []
        for _, m in held:
            if isinstance(m, dict) and "id" in m and isinstance(m.get("method"), str):
                self._failed(m["id"], m["method"], why)

    def _child_gone(self) -> None:
        """The server exited: what it owed is answered, and the next request starts it again."""
        code = self.child.wait() if self.child is not None else None
        self._say("exited", code=code)
        why = f"{self.name} exited (status {code})"
        for k, method in self.pending.items():
            self._failed(json.loads(k), method, why)
        self._refuse_held(why)
        self.pending, self.capture, self.own = {}, {}, {}
        self.child, self.ready = None, False

    def _kill(self) -> None:
        child, self.child, self.ready = self.child, None, False
        self.gen += 1  # its reader's end is no longer news
        if child is None:
            return
        try:
            child.stdin.close()
        except OSError:
            pass
        try:
            child.wait(STOP_WAIT)
        except subprocess.TimeoutExpired:
            child.terminate()
            try:
                child.wait(STOP_WAIT)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()

    def _stop(self) -> None:
        self._kill()

    def _say(self, text: str, **fields) -> None:
        try:
            from . import console
            console.say("mcp", text, server=self.name, **fields)
        except Exception:  # the log never stops the server  # noqa: BLE001
            pass


# --- wb mcp on-demand | always: the entry changed where the server is -------------------------

WHERE = {"Claude Code": "Claude Code's user scope", "OpenCode": "OpenCode's global config"}


def _change(driver: str, name: str, on: bool) -> str:
    """The change, to make by hand when wb can't: never the command itself, which can hold a token."""
    return (f"{'put' if on else 'take'} `wb mcp run {name} --` {'in front of' if on else 'off the front of'} "
            f"{name}'s command in {WHERE[driver]}")


def _claude_set(name: str, old: dict, new: dict, change: str) -> None:
    """Claude Code's user-scope entry replaced through its own CLI (wb reads ~/.claude.json and
    never writes it, while Claude Code rewrites it all day). `add-json -` reads the entry from
    stdin, but a Claude Code session refuses that, so its permission prompt shows the server
    (2.1.x, 2026-12-16): the entry goes on the command line, which other users of this machine can
    read, so one with env values is refused."""
    env = new.get("env")
    if env and (not isinstance(env, dict) or any(v not in ("", None) for v in env.values())):
        raise RuntimeError(f"{name} sets env values, which `claude mcp add-json` would put on a command line "
                           f"other users of this machine can read: make this change by hand: {change}")
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError(f"claude isn't on PATH: make this change by hand: {change}")

    def mcp(*args):
        try:
            r = subprocess.run([claude, "mcp", *args], stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            return 1, type(e).__name__
        said = [x for x in (r.stderr + "\n" + r.stdout).splitlines() if x.strip()]
        return r.returncode, (said[-1].strip()[:160] if said else f"exit {r.returncode}")

    code, said = mcp("remove", "-s", "user", name)
    if code:
        raise RuntimeError(f"claude mcp remove refused ({said}): make this change by hand: {change}")
    code, said = mcp("add-json", "-s", "user", name, json.dumps(new, ensure_ascii=False))
    if code:
        back, _ = mcp("add-json", "-s", "user", name, json.dumps(old, ensure_ascii=False))
        raise RuntimeError(f"claude mcp add-json refused ({said}), "
                           f"{'and the old entry is back' if back == 0 else 'and the old entry could not be put back'}"
                           f": make this change by hand: {change}")


def _opencode_set(name: str, fn, change: str) -> bool:
    """OpenCode's global entry changed in its own file (models.own_config), ``fn`` applied to the
    entry there; False when it already was so. Refused when another layer sets it, or sets it later."""
    from . import models
    with models.own_config(change, f"mcp server {name}") as (target, own):
        mcp = own.get("mcp")
        servers = mcp.get("servers") if isinstance(mcp, dict) else None
        if isinstance(servers, dict) and isinstance(servers.get(name), dict):
            holder = servers
        elif isinstance(mcp, dict) and name != "servers" and isinstance(mcp.get(name), dict):
            holder = mcp
        else:
            raise RuntimeError(f"{name} isn't in {target} itself (another of OpenCode's config files sets it): "
                               f"make this change by hand: {change}")
        later = (models.set_elsewhere(target, "mcp", "servers", name, later=True)
                 + models.set_elsewhere(target, "mcp", name, later=True))
        if later:
            raise RuntimeError(f"{name} is also set in {' and '.join(later)}, which wins over {target}: "
                               f"make this change there by hand: {change}")
        new = fn(holder[name])
        if new is None:
            return False
        holder[name] = new
    return True


def cmd_mcp(a) -> None:
    """wb mcp run|on-demand|always."""
    from . import console, store, studio
    from .cli import die
    if a.mcp_cmd == "run":
        cmd = list(a.command or [])
        sys.exit(main([a.name, *(cmd if cmd[:1] == ["--"] else ["--", *cmd])]))
    if store.caller_kind() == "agent":
        console.say("mcp", "refused: an agent never changes how the user's servers start", what=a.mcp_cmd)
        die("an agent never changes how the user's MCP servers start", 3)
    if not NAME.match(a.name):
        die(f"{a.name!r}: a server's name is letters, digits, '-', '_' and '.'", 2)
    studio.user_decides("How an MCP server starts changes", f"wb mcp {a.mcp_cmd} {a.name}")
    found = studio.every_session_servers().get(a.name) or {}
    if not found:
        die(f"no MCP server named {a.name} starts with every session "
            f"(Claude Code's user scope, OpenCode's global config)", 1)
    on = a.mcp_cmd == "on-demand"
    wb = shutil.which("wb") if on else ""
    if on and not wb:
        die("wb isn't on PATH, so a session couldn't start the stand-in: put bin/wb on PATH first", 1)
    lines, failed, changed = [], [], False
    for driver in sorted(found):
        entry = found[driver]
        if on and argv_of(entry) is None:
            lines.append(f"{a.name} in {WHERE[driver]} is a remote server: it starts nothing on this machine")
            continue
        if bool(wrapped(entry)) == on:
            if on:
                lines.append(f"{a.name} already starts when first used ({WHERE[driver]})")
            continue

        def fn(e, name=a.name):
            if bool(wrapped(e)) == on or argv_of(e) is None:
                return None
            return wrap(e, name, wb) if on else unwrap(e)
        change = _change(driver, a.name, on)
        try:
            if driver == "Claude Code":
                _claude_set(a.name, entry, fn(entry), change)
            elif not _opencode_set(a.name, fn, change):
                continue
        except RuntimeError as e:
            failed.append(str(e))
            continue
        changed = True
        console.say("mcp", "starts when first used" if on else "starts with every session again",
                    server=a.name, where=driver, by=studio._by())
        lines.append(f"{a.name} starts when a session first uses it ({WHERE[driver]}). Undo: wb mcp always {a.name}"
                     if on else f"{a.name} starts with every session again ({WHERE[driver]}). "
                     f"Undo: wb mcp on-demand {a.name}")
    if on and changed:
        lines.append("Sessions open now keep the copy they started until they close.")
    if not on and not failed:
        studio.mark_said([a.name])
        if not changed:
            lines.append(f"{a.name} keeps starting with every session, and wb studio won't name it again")
    if lines:
        print("\n".join(lines))
    if failed:
        die("\n".join(failed), 1)


def main(args: list[str]) -> int:
    """`wb mcp run NAME -- PROGRAM [ARG...]` (bin/wb's fast path, and cli's parser)."""
    if len(args) >= 3 and args[1] == "--" and NAME.match(args[0]):
        return StandIn(args[0], args[2:]).run()
    sys.stderr.write("usage: wb mcp run NAME -- PROGRAM [ARG...]\n")
    return 2
