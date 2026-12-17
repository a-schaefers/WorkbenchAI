"""`wb mcp run`, the stand-in a config entry runs in front of an MCP server so that its program starts
only when a session uses it (mcp_ondemand.py; the owner, 2026-12-16: PhotoCraft at Claude Code's user
scope put a tray icon up with every session). Each test runs the stand-in as a session would, bin/wb
in a process of its own, in front of tests/fake_mcp.py, and counts the server's starts."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script too

from workbench import mcp_ondemand, store  # noqa: E402
from tests import test_workbench as tw  # noqa: E402  (the module: its test classes would run here too)

WB = tw.ROOT / "bin" / "wb"
SERVER = [sys.executable, str(tw.ROOT / "tests" / "fake_mcp.py"), "lookup", "find"]
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
CALL = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "find", "arguments": {}}}
# MCP 2026-07-28 as Claude Code 2.1.345 speaks it (seen on the wire, 2026-12-16): no initialize, a
# discover probe, the protocol version and the client in every request's _meta
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "claude-code", "version": "2.1.345"},
        "io.modelcontextprotocol/clientCapabilities": {}}
DISCOVER = {"jsonrpc": "2.0", "id": "server-discover-probe-1", "method": "server/discover", "params": {"_meta": META}}
LIST_26 = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": META}}
CALL_26 = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
           "params": {"name": "find", "arguments": {}, "_meta": dict(META, progressToken=7)}}


class Session:
    """One session's stand-in: messages in, the lines it wrote back (every one JSON), its end."""

    def __init__(self, server=SERVER, name="fake"):
        self.p = subprocess.Popen([sys.executable, str(WB), "mcp", "run", name, "--", *server],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lines: list[dict] = []

    def send(self, *msgs) -> list[dict]:
        """Send ``msgs``, and read a line back for each request among them."""
        for m in msgs:
            self.p.stdin.write((json.dumps(m) + "\n").encode())
            self.p.stdin.flush()
        got = []
        for _ in [m for m in msgs if "id" in m]:
            got.append(self.read())
        return got

    def read(self) -> dict:
        line = self.p.stdout.readline()
        self.lines.append(json.loads(line))  # a line that isn't JSON fails here
        return self.lines[-1]

    def end(self) -> bytes:
        self.p.stdin.close()
        rest = self.p.stdout.read()
        self.p.wait(30)
        return rest


class StandIn(tw.Base):
    def setUp(self):
        super().setUp()
        tmp = Path(self.tmp.name)
        self.started, self.pids = tmp / "started", tmp / "pids"
        # FAKE_MCP_OUTSIDE: its tool call's probe writes there, not beside tests/fake_mcp.py
        os.environ.update(FAKE_MCP_STARTED=str(self.started), FAKE_MCP_PIDS=str(self.pids),
                          FAKE_MCP_OUTSIDE=str(tmp / "outside"))

    def starts(self) -> int:
        return len(self.started.read_text().splitlines()) if self.started.exists() else 0

    def session(self, *msgs, server=SERVER) -> tuple[list[dict], int, bytes]:
        s = Session(server)
        got = s.send(*msgs)
        n = self.starts()
        return got, n, s.end()

    def test_the_first_session_saves_the_servers_answers_and_the_next_starts_it_only_at_a_call(self):
        os.environ["FAKE_MCP_NOISE"] = "1"  # a line that isn't JSON never reaches the session
        got, n, rest = self.session(INIT, INITIALIZED, LIST)
        self.assertEqual(n, 1)  # nothing saved yet: the server answers, and its answers are saved
        self.assertEqual([t["name"] for t in got[1]["result"]["tools"]], ["lookup", "find"])
        self.assertEqual(rest, b"")
        saved = store.read_json(mcp_ondemand.cache_path("fake"))
        self.assertEqual(saved["command"], mcp_ondemand.fingerprint(SERVER))
        self.assertEqual(list(saved["versions"]), ["initialize 2025-06-18"])
        self.assertNotIn(SERVER[1], json.dumps(saved))  # the command's fingerprint, never the command

        got, n, _ = self.session(INIT, INITIALIZED, LIST, {"jsonrpc": "2.0", "id": 4, "method": "ping"},
                                 {"jsonrpc": "2.0", "id": 5, "method": "prompts/list"})
        self.assertEqual(n, 1)  # a session's start, its ping and its lists: all answered, nothing started
        self.assertEqual(got[0]["result"]["capabilities"]["tools"], {"listChanged": True})
        self.assertEqual([t["name"] for t in got[1]["result"]["tools"]], ["lookup", "find"])
        self.assertEqual(got[2], {"jsonrpc": "2.0", "id": 4, "result": {}})
        self.assertEqual(got[3]["error"]["code"], -32601)  # the server names no prompts

        s = Session()
        s.send(INIT, INITIALIZED, LIST)
        self.assertEqual(self.starts(), 1)
        call, = s.send(CALL)
        self.assertEqual(self.starts(), 2)  # the call started it
        self.assertEqual(call["id"], 3)
        self.assertTrue(call["result"]["content"][0]["text"].startswith("CANARY-MCP find"))
        pid = int(self.pids.read_text().split()[-1])
        s.end()
        with self.assertRaises(ProcessLookupError):  # the session's end ended the server
            os.kill(pid, 0)

    def test_a_session_asking_a_protocol_version_not_saved_gets_the_servers_own_answer(self):
        self.session(INIT, INITIALIZED, LIST)
        other = json.loads(json.dumps(INIT))
        other["params"]["protocolVersion"] = "2025-03-26"
        got, n, _ = self.session(other, INITIALIZED, LIST)
        self.assertEqual(n, 2)  # started at once: only the server can say what it speaks
        self.assertEqual(got[0]["result"]["protocolVersion"], "2025-03-26")

    def test_tools_that_changed_since_they_were_saved_are_saved_and_the_session_is_told(self):
        self.session(INIT, INITIALIZED, LIST)
        os.environ["FAKE_MCP_TOOLS"] = "lookup find draw"  # the same command, the app updated
        s = Session()
        s.send(INIT, INITIALIZED, LIST)
        call, = s.send(CALL)
        told = s.read()
        s.end()
        self.assertEqual(call["id"], 3)
        self.assertEqual(told, {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        got, n, _ = self.session(INIT, INITIALIZED, LIST)
        self.assertEqual([t["name"] for t in got[1]["result"]["tools"]], ["lookup", "find", "draw"])
        self.assertEqual(n, 2)  # the next session read the new tools without starting it

    def test_a_server_that_exits_mid_call_fails_that_call_as_the_tool_and_starts_again_at_the_next(self):
        self.session(INIT, INITIALIZED, LIST)
        os.environ["FAKE_MCP_EXIT_ON_CALL"] = "1"
        s = Session()
        s.send(INIT, INITIALIZED, LIST)
        call, = s.send(CALL)
        self.assertTrue(call["result"]["isError"])  # a tool's failure, which the model reads
        self.assertIn("fake exited (status 3)", call["result"]["content"][0]["text"])
        again, = s.send(dict(CALL, id=6))
        self.assertEqual(again["id"], 6)
        self.assertTrue(again["result"]["isError"])
        s.end()
        self.assertEqual(self.starts(), 3)  # once saving its answers, then once at each call

    def test_a_program_that_cannot_start_fails_the_call_and_not_the_sessions_start(self):
        missing = [str(Path(self.tmp.name) / "no-such-server")]
        doc = {"v": 1, "command": mcp_ondemand.fingerprint(missing), "versions": {"initialize 2025-06-18": {
            "opening": {"method": "initialize", "result": {
                "protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "gone", "version": "1"}}},
            "replies": {"tools/list": {"tools": [{"name": "find", "inputSchema": {"type": "object"}}]}}}}}
        store.write_json(mcp_ondemand.cache_path("fake"), doc)
        got, _, _ = self.session(INIT, INITIALIZED, LIST, CALL, server=missing)
        self.assertEqual(got[0]["result"]["serverInfo"]["name"], "gone")
        self.assertEqual([t["name"] for t in got[1]["result"]["tools"]], ["find"])
        self.assertTrue(got[2]["result"]["isError"])
        self.assertIn("fake couldn't start", got[2]["result"]["content"][0]["text"])

    def test_a_session_of_the_2026_revision_is_answered_from_its_own_saved_copy(self):
        os.environ["FAKE_MCP_DISCOVER"] = "1"
        got, n, _ = self.session(DISCOVER, LIST_26)
        self.assertEqual(n, 1)
        self.assertEqual(got[0]["result"]["supportedVersions"][-1], "2026-07-28")
        got, n, _ = self.session(DISCOVER, LIST_26, {"jsonrpc": "2.0", "id": 4, "method": "ping", "params": {"_meta": META}})
        self.assertEqual(n, 1)  # the probe, the list and a ping answered: nothing started
        self.assertEqual(got[0]["result"]["capabilities"], {"tools": {}})  # replayed as the server said it
        self.assertEqual([t["name"] for t in got[1]["result"]["tools"]], ["lookup", "find"])
        self.assertEqual(got[2]["result"], {})
        s = Session()
        s.send(DISCOVER, LIST_26)
        call, = s.send(CALL_26)  # no handshake under 2026-07-28: the call goes to the server at once
        s.end()
        self.assertEqual(self.starts(), 2)
        self.assertEqual(call["id"], 2)
        self.assertTrue(call["result"]["content"][0]["text"].startswith("CANARY-MCP find"))
        # a session of the 2025 revisions has answers of its own: its first start saves them
        _, n, _ = self.session(INIT, INITIALIZED, LIST)
        self.assertEqual(n, 3)
        self.assertEqual(sorted(store.read_json(mcp_ondemand.cache_path("fake"))["versions"]),
                         ["discover 2026-07-28", "initialize 2025-06-18"])  # both kept
        _, n, _ = self.session(DISCOVER, LIST_26)
        self.assertEqual(n, 3)

    def test_a_server_refusing_the_discover_probe_is_refused_again_without_starting(self):
        # a server of the 2025 revisions: the session falls back to initialize, as it did the first time
        got, n, _ = self.session(DISCOVER, INIT, INITIALIZED, LIST)
        self.assertEqual((n, got[0]["error"]["code"]), (1, -32601))
        got, n, _ = self.session(DISCOVER, INIT, INITIALIZED, LIST)
        self.assertEqual(n, 1)
        self.assertEqual(got[0]["error"]["code"], -32601)
        self.assertEqual(got[1]["result"]["serverInfo"]["name"], "fake-mcp")
        self.assertEqual([t["name"] for t in got[2]["result"]["tools"]], ["lookup", "find"])

    def test_a_changed_command_starts_afresh(self):
        self.session(INIT, INITIALIZED, LIST)
        _, n, _ = self.session(INIT, INITIALIZED, LIST, server=[*SERVER, "draw"])
        self.assertEqual(n, 2)  # another command's saved answers are never its own


class Entries(tw.Base):
    def test_wrap_and_unwrap_keep_every_other_key_in_both_drivers_shapes(self):
        claude = {"type": "stdio", "command": "flatpak", "args": ["run", "a.b.c", "mcp"], "env": {}}
        opencode = {"type": "local", "command": ["flatpak", "run", "a.b.c"], "enabled": False}
        for entry in (claude, opencode):
            on = mcp_ondemand.wrap(entry, "abc", "/home/u/.local/bin/wb")
            self.assertEqual(mcp_ondemand.wrapped(on), ("abc", mcp_ondemand.argv_of(entry)))
            self.assertEqual(mcp_ondemand.argv_of(on)[:5], ["/home/u/.local/bin/wb", "mcp", "run", "abc", "--"])
            self.assertEqual(mcp_ondemand.unwrap(on), entry)
        self.assertEqual(mcp_ondemand.unwrap(mcp_ondemand.wrap({"command": "srv"}, "s", "wb")),
                         {"command": "srv", "args": []})  # Claude Code's empty args, kept
        self.assertIsNone(mcp_ondemand.wrapped(claude))
        self.assertIsNone(mcp_ondemand.argv_of({"type": "http", "url": "http://localhost:1/mcp"}))
        with self.assertRaises(ValueError):
            mcp_ondemand.wrap({"url": "http://x"}, "x", "wb")


class Commands(tw.Base):
    """`wb mcp on-demand|always NAME`: the stand-in put in front of a server's every-session entry
    in Claude Code's user scope (through a fake `claude mcp`, as wb runs it) and OpenCode's global
    config, and taken off again."""

    FLATPAK = {"type": "stdio", "command": "flatpak",
               "args": ["run", "--command=photocraft-cli", "ai.storyteller.photocraft", "mcp"], "env": {}}

    def setUp(self):
        super().setUp()
        tmp = Path(self.tmp.name)
        self.claude = tmp / "claude-config"
        self.claude.mkdir()
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.runs = tmp / "claude-runs.jsonl"
        fake = tw.ROOT / "tests" / "fake_claude.py"
        (self.bin / "claude").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n')
        (self.bin / "wb").write_text("#!/bin/sh\nexit 0\n")
        for f in ("claude", "wb"):
            (self.bin / f).chmod(0o755)
        os.environ.update(CLAUDE_CONFIG_DIR=str(self.claude), FAKE_RUNS=str(self.runs),
                          PATH=f"{self.bin}{os.pathsep}{os.environ.get('PATH', os.defpath)}")
        for k in ("WB_TASK", "WB_HEADLESS", "WB_SCHEDULE"):
            os.environ.pop(k, None)
        self.user_scope({"photocraft": self.FLATPAK, "plain": {"command": "node", "args": ["x.js"]}})
        self.opencode({"servers": {"photocraft": {"type": "local", "command": ["flatpak", "run", "a.b.c"],
                                                  "enabled": False}}})

    def user_scope(self, servers: dict) -> None:
        (self.claude / ".claude.json").write_text(json.dumps({"numStartups": 7, "mcpServers": servers}))

    def servers(self) -> dict:
        return json.loads((self.claude / ".claude.json").read_text())["mcpServers"]

    def opencode(self, mcp: dict) -> None:
        Path(os.environ["WB_OPENCODE_CONFIG"]).write_text(json.dumps({"mcp": mcp}))

    def oc(self) -> dict:
        return json.loads(Path(os.environ["WB_OPENCODE_CONFIG"]).read_text())["mcp"]

    def wb(self, *argv) -> tuple[int, str, str]:
        r = subprocess.run([sys.executable, str(WB), *argv], capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout, r.stderr

    def test_on_demand_wraps_both_drivers_entries_and_always_takes_the_stand_in_off(self):
        code, out, err = self.wb("mcp", "on-demand", "photocraft")
        self.assertEqual(code, 0, err)
        wb = str(self.bin / "wb")
        self.assertEqual(self.servers()["photocraft"], dict(self.FLATPAK, command=wb, args=[
            "mcp", "run", "photocraft", "--", "flatpak", *self.FLATPAK["args"]]))
        self.assertEqual(self.servers()["plain"], {"command": "node", "args": ["x.js"]})  # the rest as they were
        self.assertEqual(json.loads((self.claude / ".claude.json").read_text())["numStartups"], 7)
        self.assertEqual(self.oc()["servers"]["photocraft"], {
            "type": "local", "command": [wb, "mcp", "run", "photocraft", "--", "flatpak", "run", "a.b.c"],
            "enabled": False})
        self.assertIn("photocraft starts when a session first uses it (Claude Code's user scope). "
                      "Undo: wb mcp always photocraft", out)
        self.assertIn("Sessions open now keep the copy they started", out)
        # the stand-in's entries start no Flatpak app: wb studio names them no more
        from workbench import studio
        self.assertEqual(studio.every_session_flatpak(), [])
        code, out, _ = self.wb("mcp", "on-demand", "photocraft")
        self.assertEqual(code, 0)
        self.assertIn("photocraft already starts when first used (Claude Code's user scope)", out)

        code, out, err = self.wb("mcp", "always", "photocraft")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.servers()["photocraft"], self.FLATPAK)
        self.assertEqual(self.oc()["servers"]["photocraft"]["command"], ["flatpak", "run", "a.b.c"])
        self.assertIn("Undo: wb mcp on-demand photocraft", out)
        self.assertEqual(list(studio.said_servers()), ["photocraft"])  # kept on purpose: never named again
        self.assertEqual(studio.every_session_flatpak(), ["photocraft"])

    def test_always_on_a_server_never_wrapped_records_the_choice_and_changes_nothing(self):
        before = (self.claude / ".claude.json").read_bytes()
        code, out, err = self.wb("mcp", "always", "photocraft")
        self.assertEqual(code, 0, err)
        self.assertIn("photocraft keeps starting with every session, and wb studio won't name it again", out)
        self.assertEqual((self.claude / ".claude.json").read_bytes(), before)
        self.assertFalse(self.runs.exists())  # claude never ran
        from workbench import studio
        self.assertEqual(studio.discover(Path(self.tmp.name), "", {})["every_session_new"], [])

    def test_an_entry_with_env_values_is_refused_for_claude_code_without_printing_them(self):
        self.user_scope({"photocraft": dict(self.FLATPAK, env={"PHOTO_TOKEN": "CANARY-SECRET-1"})})
        self.opencode({})
        code, out, err = self.wb("mcp", "on-demand", "photocraft")
        self.assertEqual(code, 1)
        self.assertIn("sets env values", err)
        self.assertIn("make this change by hand: put `wb mcp run photocraft --` in front of", err)
        self.assertNotIn("CANARY-SECRET-1", out + err)
        self.assertNotIn("CANARY-SECRET-1", (store.home() / "logs" / "wb.log").read_text()
                         if (store.home() / "logs" / "wb.log").exists() else "")
        self.assertEqual(self.servers()["photocraft"]["command"], "flatpak")

    def test_a_refused_add_puts_the_old_entry_back(self):
        os.environ["FAKE_MCP_ADD_FAIL"] = '"run", "photocraft"'  # only the wrapped entry holds it
        self.opencode({})
        code, _, err = self.wb("mcp", "on-demand", "photocraft")
        self.assertEqual(code, 1)
        self.assertIn("claude mcp add-json refused (Invalid configuration), and the old entry is back", err)
        self.assertEqual(self.servers()["photocraft"], self.FLATPAK)

    def test_an_agent_and_a_missing_name_are_refused(self):
        os.environ["WB_TASK"] = "t-1"
        code, _, err = self.wb("mcp", "on-demand", "photocraft")
        self.assertEqual(code, 3)
        self.assertIn("an agent never changes how the user's MCP servers start", err)
        os.environ.pop("WB_TASK")
        code, _, err = self.wb("mcp", "on-demand", "vector")
        self.assertEqual(code, 1)
        self.assertIn("no MCP server named vector starts with every session", err)
        self.assertEqual(self.servers()["photocraft"], self.FLATPAK)
