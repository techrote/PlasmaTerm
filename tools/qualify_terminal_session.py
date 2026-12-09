"""Exercise real interactive sessions through POSIX PTY or Windows ConPTY.

This checks terminal attachment, keyboard input, pause, save, resize and cleanup.
It is not a physical display or throughput benchmark. Windows uses the documented
CreatePseudoConsole lifecycle without an additional package dependency:
https://learn.microsoft.com/windows/console/creating-a-pseudoconsole-session
"""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qualify_reactive import source_identity
from reactive_document import load_document


class Capture:
    """A bounded, continuously drained output channel, including during teardown."""
    def __init__(self):
        self.lock = threading.Lock()
        self.data = bytearray()
        self.total = 0
        self.limit = 16 * 1024 * 1024

    def append(self, data):
        with self.lock:
            self.total += len(data)
            room = max(0, self.limit - len(self.data))
            self.data.extend(data[:room])

    def snapshot(self):
        with self.lock:
            return bytes(self.data)

    def count(self):
        with self.lock:
            return self.total


class PosixTerminal:
    def __init__(self, command, cwd, cols=80, rows=26):
        import fcntl
        import pty
        import termios
        self.capture = Capture()
        self.master, slave = pty.openpty()
        self.resize(cols, rows)

        def attach():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        try:
            self.process = subprocess.Popen(command, cwd=cwd, stdin=slave,
                                            stdout=slave, stderr=slave, preexec_fn=attach)
        finally:
            os.close(slave)
        self.reader = threading.Thread(target=self._drain, daemon=True)
        self.reader.start()

    def _drain(self):
        while True:
            try:
                chunk = os.read(self.master, 65536)
            except OSError:
                return
            if not chunk:
                return
            self.capture.append(chunk)

    def send(self, data):
        os.write(self.master, data)

    def resize(self, cols, rows):
        import fcntl
        import struct
        import termios
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def wait(self, seconds=5):
        return self.process.wait(timeout=seconds)

    def poll(self):
        return self.process.poll()

    def close(self):
        if self.poll() is None:
            self.process.terminate()
            try:
                self.wait(2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.wait(2)
        self.reader.join(2)
        os.close(self.master)


class WindowsTerminal:
    def __init__(self, command, cwd, cols=80, rows=26):
        from ctypes import wintypes as W
        self.capture = Capture()
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.hp = W.HANDLE()
        self.process = W.HANDLE()
        self.input = W.HANDLE()
        self.output = W.HANDLE()
        self.attr = None
        self.reader = None

        class COORD(ctypes.Structure):
            _fields_ = [("X", W.SHORT), ("Y", W.SHORT)]

        class STARTUPINFO(ctypes.Structure):
            _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR),
                        ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR),
                        ("dwX", W.DWORD), ("dwY", W.DWORD),
                        ("dwXSize", W.DWORD), ("dwYSize", W.DWORD),
                        ("dwXCountChars", W.DWORD), ("dwYCountChars", W.DWORD),
                        ("dwFillAttribute", W.DWORD), ("dwFlags", W.DWORD),
                        ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
                        ("lpReserved2", ctypes.POINTER(W.BYTE)),
                        ("hStdInput", W.HANDLE), ("hStdOutput", W.HANDLE),
                        ("hStdError", W.HANDLE)]

        class STARTUPINFOEX(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFO), ("lpAttributeList", W.LPVOID)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE),
                        ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]

        self.Coord = COORD
        K = self.k
        signatures = {
            "CreatePipe": ([ctypes.POINTER(W.HANDLE), ctypes.POINTER(W.HANDLE), W.LPVOID, W.DWORD], W.BOOL),
            "CreatePseudoConsole": ([COORD, W.HANDLE, W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)], ctypes.c_long),
            "ResizePseudoConsole": ([W.HANDLE, COORD], ctypes.c_long),
            "ClosePseudoConsole": ([W.HANDLE], None),
            "CloseHandle": ([W.HANDLE], W.BOOL),
            "ReadFile": ([W.HANDLE, W.LPVOID, W.DWORD, ctypes.POINTER(W.DWORD), W.LPVOID], W.BOOL),
            "WriteFile": ([W.HANDLE, W.LPVOID, W.DWORD, ctypes.POINTER(W.DWORD), W.LPVOID], W.BOOL),
            "InitializeProcThreadAttributeList": ([W.LPVOID, W.DWORD, W.DWORD, ctypes.POINTER(ctypes.c_size_t)], W.BOOL),
            "UpdateProcThreadAttribute": ([W.LPVOID, W.DWORD, ctypes.c_size_t, W.LPVOID, ctypes.c_size_t, W.LPVOID, W.LPVOID], W.BOOL),
            "DeleteProcThreadAttributeList": ([W.LPVOID], None),
            "CreateProcessW": ([W.LPCWSTR, W.LPWSTR, W.LPVOID, W.LPVOID, W.BOOL,
                                W.DWORD, W.LPVOID, W.LPCWSTR, ctypes.POINTER(STARTUPINFOEX),
                                ctypes.POINTER(PROCESS_INFORMATION)], W.BOOL),
            "WaitForSingleObject": ([W.HANDLE, W.DWORD], W.DWORD),
            "GetExitCodeProcess": ([W.HANDLE, ctypes.POINTER(W.DWORD)], W.BOOL),
            "TerminateProcess": ([W.HANDLE, W.UINT], W.BOOL),
        }
        for name, (args, result) in signatures.items():
            function = getattr(K, name)
            function.argtypes, function.restype = args, result

        read_input, write_output = W.HANDLE(), W.HANDLE()
        try:
            self._check(K.CreatePipe(ctypes.byref(read_input), ctypes.byref(self.input), None, 0))
            self._check(K.CreatePipe(ctypes.byref(self.output), ctypes.byref(write_output), None, 0))
            result = K.CreatePseudoConsole(COORD(cols, rows), read_input, write_output, 0, ctypes.byref(self.hp))
            if result != 0:
                raise OSError("CreatePseudoConsole HRESULT 0x%08x" % (result & 0xffffffff))
            self.reader = threading.Thread(target=self._drain, daemon=True)
            self.reader.start()
            required = ctypes.c_size_t()
            K.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(required))
            self.attr = ctypes.create_string_buffer(required.value)
            self._check(K.InitializeProcThreadAttributeList(self.attr, 1, 0, ctypes.byref(required)))
            self._check(K.UpdateProcThreadAttribute(self.attr, 0, 0x00020016,
                        self.hp, ctypes.sizeof(W.HANDLE), None, None))
            startup = STARTUPINFOEX()
            startup.StartupInfo.cb = ctypes.sizeof(startup)
            # Explicit null standard handles prevent Windows from duplicating
            # this CI parent's redirected stdout/stderr into the child. ConPTY
            # supplies fresh console handles during attachment instead.
            # https://github.com/microsoft/terminal/issues/11276
            startup.StartupInfo.dwFlags = 0x00000100  # STARTF_USESTDHANDLES
            startup.lpAttributeList = ctypes.cast(self.attr, W.LPVOID)
            info = PROCESS_INFORMATION()
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(x) for x in command]))
            self._check(K.CreateProcessW(None, line, None, None, False, 0x00080000,
                                        None, str(cwd), ctypes.byref(startup), ctypes.byref(info)))
            self.process = W.HANDLE(info.hProcess)
            K.CloseHandle(info.hThread)
        except BaseException:
            self.close()
            raise
        finally:
            for handle in (read_input, write_output):
                if handle:
                    K.CloseHandle(handle)

    @staticmethod
    def _check(value):
        if not value:
            raise ctypes.WinError(ctypes.get_last_error())

    def _drain(self):
        from ctypes import wintypes as W
        buffer = ctypes.create_string_buffer(65536)
        count = W.DWORD()
        while self.k.ReadFile(self.output, buffer, len(buffer), ctypes.byref(count), None):
            if not count.value:
                break
            self.capture.append(buffer.raw[:count.value])

    def send(self, data):
        from ctypes import wintypes as W
        count = W.DWORD()
        buffer = ctypes.create_string_buffer(data)
        self._check(self.k.WriteFile(self.input, buffer, len(data), ctypes.byref(count), None))
        if count.value != len(data):
            raise OSError("short pseudoconsole input write")

    def resize(self, cols, rows):
        result = self.k.ResizePseudoConsole(self.hp, self.Coord(cols, rows))
        if result != 0:
            raise OSError("ResizePseudoConsole HRESULT 0x%08x" % (result & 0xffffffff))

    def poll(self):
        from ctypes import wintypes as W
        if not self.process or self.k.WaitForSingleObject(self.process, 0) == 258:
            return None
        code = W.DWORD()
        self._check(self.k.GetExitCodeProcess(self.process, ctypes.byref(code)))
        return code.value

    def wait(self, seconds=5):
        if self.k.WaitForSingleObject(self.process, int(seconds * 1000)) == 258:
            raise TimeoutError("pseudoconsole child did not exit")
        return self.poll()

    def close(self):
        if self.process:
            if self.poll() is None:
                self.k.TerminateProcess(self.process, 1)
                self.k.WaitForSingleObject(self.process, 2000)
            self.k.CloseHandle(self.process)
            self.process = None
        if self.hp:
            # Keep the output reader alive: ClosePseudoConsole can flush a final
            # screen and must not deadlock on a full synchronous output pipe.
            self.k.ClosePseudoConsole(self.hp)
            self.hp = None
        if self.input:
            self.k.CloseHandle(self.input)
            self.input = None
        if self.reader:
            self.reader.join(2)
        if self.output:
            self.k.CloseHandle(self.output)
            self.output = None
        if self.attr is not None:
            self.k.DeleteProcThreadAttributeList(self.attr)
            self.attr = None


Terminal = WindowsTerminal if os.name == "nt" else PosixTerminal


def wait_for(terminal, predicate, description, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        if terminal.poll() is not None:
            raise RuntimeError("terminal exited before " + description)
        time.sleep(.02)
    raise RuntimeError("terminal did not reach " + description)


def observe(terminal, seconds):
    before = terminal.capture.count()
    time.sleep(seconds)
    return terminal.capture.count() - before


def reactive_case(command, cwd, out, label="reactive"):
    save = out / (label + "-saved.json")
    args = [*command, "--cols", "120", "--rows", "40", "--fps", "30",
            "--scene", "19", "--demo", "synthetic", "--hud", "--save-to", str(save)]
    terminal = Terminal(args, cwd)
    result = {"case": label, "scope": "interactive pseudoterminal, no physical display",
              "backend": "ConPTY" if os.name == "nt" else "POSIX PTY"}
    try:
        wait_for(terminal, lambda: b"Spectral Relay" in terminal.capture.snapshot(), "initial HUD")
        result["playing_bytes"] = observe(terminal, .4)
        assert result["playing_bytes"] > 0, "playing session produced no updates"
        terminal.send(b" ")
        wait_for(terminal, lambda: b"PAUSED" in terminal.capture.snapshot(), "paused HUD")
        observe(terminal, .5)
        result["paused_bytes"] = observe(terminal, .4)
        assert result["paused_bytes"] == 0, "paused session kept emitting output"
        terminal.send(b"]is")
        wait_for(terminal, save.exists, "explicit save")
        document = load_document(save)
        original = load_document()
        expected = original["scenes"][20]["layers"][0]["f"] + .1
        assert document["scenes"][20]["layers"][0]["f"] == expected, "keyboard edit was not saved"
        result["saved_parameter"] = expected
        result["save_sha256"] = hashlib.sha256(save.read_bytes()).hexdigest()
        terminal.send(b" ")
        result["resumed_bytes"] = observe(terminal, .5)
        assert result["resumed_bytes"] > 0, "resume produced no output"
        terminal.resize(100, 32)
        result["resized_bytes"] = observe(terminal, .5)
        assert result["resized_bytes"] > 0, "resize produced no output"
        terminal.send(b"cc")
        observe(terminal, .3)
        terminal.send(b"q")
        result["exit_code"] = terminal.wait()
        assert result["exit_code"] == 0, "q did not exit cleanly"
        result["passed"] = True
    except BaseException as error:
        result["error"] = repr(error)
        raise
    finally:
        terminal.close()
        captured = terminal.capture.snapshot()
        result["captured_bytes"] = len(captured)
        result["truncated"] = terminal.capture.count() > len(captured)
        result["restored_alternate_screen"] = b"\x1b[?1049l" in captured
        result["ansi_sha256"] = hashlib.sha256(captured).hexdigest()
        result["passed"] = bool(result.get("passed") and not result["truncated"]
                                and result["restored_alternate_screen"])
        (out / (label + ".ansi")).write_bytes(captured)
        (out / (label + ".json")).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    assert not result["truncated"], "terminal capture exceeded its bound"
    assert result["restored_alternate_screen"], "alternate screen was not restored"
    return result


def interrupt_case(command, cwd, out, label="interrupt"):
    terminal = Terminal([*command, "--cols", "40", "--rows", "20"], cwd)
    result = {"case": label}
    try:
        wait_for(terminal, lambda: b"\x1b[" in terminal.capture.snapshot()
                 and terminal.capture.count() > 200, "terminal output")
        terminal.send(b"\x03")
        result["exit_code"] = terminal.wait()
        assert result["exit_code"] in (0, 130), "Ctrl+C did not exit cleanly"
    finally:
        terminal.close()
        captured = terminal.capture.snapshot()
        result["captured_bytes"] = len(captured)
        result["restored_alternate_screen"] = b"\x1b[?1049l" in captured
        (out / (label + ".ansi")).write_bytes(captured)
        result["passed"] = (result.get("exit_code") in (0, 130)
                            and b"Traceback" not in captured
                            and result["restored_alternate_screen"])
        (out / (label + ".json")).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    assert b"Traceback" not in captured, "interruption printed a traceback"
    assert result["restored_alternate_screen"], "Ctrl+C did not restore alternate screen"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", type=Path)
    parser.add_argument("--out", type=Path, default=Path("reactive-evidence/terminal"))
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    command = [str(args.executable.resolve())] if args.executable else [sys.executable, str(ROOT / "plasma_reactive.py")]
    with tempfile.TemporaryDirectory(prefix="PlasmaTerm terminal session ") as tmp:
        cases = [reactive_case(command, tmp, out), interrupt_case(command, tmp, out)]
    report = {"source": source_identity(), "cases": cases,
              "scope": "Actual executable input/output through a pseudoterminal; no physical terminal FPS claim."}
    (out / "terminal-session.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"terminal_cases": len(cases), "backend": cases[0]["backend"], "passed": True}))


if __name__ == "__main__":
    main()
