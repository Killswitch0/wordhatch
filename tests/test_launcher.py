"""./vocab with stand-ins for Docker, the network and the assistants. Nothing real is started, stopped or downloaded."""

import os
from pathlib import Path
import pty
import re
import shutil
import subprocess
from time import sleep

import pytest

SCRIPT = Path(__file__).parents[1] / "vocab"
pytestmark = pytest.mark.skipif(not SCRIPT.exists(), reason="the test image has no launcher")
QWEN = "huggingface.co/unsloth/qwen3.5-9b-gguf:ud-q4_k_xl"
STUBS = {
    "docker": """echo "docker $*" >>"$LOG"
case "$1 $2" in
"model list") echo "MODEL NAME"; cat "$STATE/local" 2>/dev/null ;;
"model status") [ ! -f "$STATE/no-runner" ] ;;
"model pull") echo "$3" | sed 's/^hf.co/huggingface.co/' >"$STATE/local" ;;
esac""",
    "curl": """echo "curl $*" >>"$LOG"
while [ $# -gt 0 ]; do case "$1" in -o) out=$2 ;; esac; url=$1; shift; done
case "$url" in http*//127.0.0.1*) exit 0 ;; esac
basename "$url" >"$out"
""",
    # Every file is right as soon as it exists.
    "shasum": """name=$(basename "$3" .part)
[ "$name" != engine.zip ] || { echo "$ZIP  $3"; exit; }
case "$name" in sd-server) echo "$ENGINE  $3" ;; *.dylib) echo "$LIBRARY  $3" ;; *) grep -m1 "/$name|" "$SCRIPT" | cut -d "|" -f 2 ;; esac""",
    "unzip": 'touch models/image/sd-server models/image/libstable-diffusion.dylib',
    "uname": "echo Darwin arm64", "open": 'echo "open $*" >>"$LOG"', "lsof": "exit 1",
    "df": 'printf "x\\nx x x 99999\\n"',
    "claude": '[ "$*" = "auth status" ] && [ ! -f "$STATE/claude-out" ]',
    "codex": '[ "$*" = "login status" ] && [ ! -f "$STATE/codex-out" ]',
}


class Mac:
    def __init__(self, path):
        self.home, self.state, self.bin, self.log = path / "app", path / "state", path / "bin", path / "log"
        for folder in (self.home, self.state, self.bin):
            folder.mkdir()
        shutil.copy2(SCRIPT, self.home / "vocab")
        for name in STUBS:
            if name not in ("claude", "codex"):
                self.install(name)
        text = SCRIPT.read_text(encoding="utf-8").replace("$IMAGES", "models/image").replace("$PICTURE_MODEL|", "models/image/flux-2-klein-4b-Q4_K_M.gguf|")
        (path / "script").write_text(text, encoding="utf-8")
        sums = {name: re.search(rf"^{key}=(\w+)", text, re.MULTILINE)[1] for name, key in (
            ("ENGINE", "ENGINE_SUM"), ("LIBRARY", "ENGINE_LIBRARY_SUM"), ("ZIP", "ENGINE_ZIP_SUM"))}
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(path), "LOG": str(self.log), "STATE": str(self.state),
                    "SCRIPT": str(path / "script"), "TMPDIR": str(path), **sums}

    def install(self, *names):
        for name in names:
            (self.bin / name).write_text("#!/bin/sh\n" + STUBS[name] + "\n", encoding="utf-8")
            (self.bin / name).chmod(0o755)

    def run(self, *arguments, answer=None):
        self.log.write_text("", encoding="utf-8")
        ours, theirs = pty.openpty() if answer is not None else (None, subprocess.DEVNULL)
        try:
            if answer is not None:
                os.write(ours, answer.encode())
            result = subprocess.run(["./vocab", *arguments], cwd=self.home, env=self.env, stdin=theirs, timeout=60,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        finally:
            if answer is not None:
                os.close(ours)
                os.close(theirs)
        self.calls = self.log.read_text(encoding="utf-8")
        return result.returncode, result.stdout


@pytest.fixture
def mac(tmp_path):
    mac = Mac(tmp_path)
    yield mac
    mac.run("stop")


@pytest.mark.parametrize("names,line", [(("claude",), "AI for the cards: Claude Code\n"), (("codex",), "AI for the cards: Codex\n"),
                                        (("claude", "codex"), "Claude Code or Codex. You choose on the page.")])
def test_with_an_assistant_setup_asks_nothing_and_skips_qwen(mac, names, line):
    mac.install(*names)
    code, text = mac.run("setup", answer="")
    assert code == 0 and line in text and "Ready." in text and "[y/N]" not in text
    assert "model pull" not in mac.calls and (mac.home / "models/image/flux-2-klein-4b-Q4_K_M.gguf").exists()
    code, text = mac.run()
    assert code == 0 and line in text and "Qwen" not in text and "Note" not in text
    said = mac.calls.index(f"X-Vocabulary-Assistants: {' '.join(names)}  http")
    assert "/describe/assistants" in mac.calls[said:].splitlines()[0] and said < mac.calls.index("open http")


def test_without_an_assistant_setup_asks_once_and_the_default_is_no(mac):
    code, text = mac.run("setup", answer="\n")
    assert code == 0 and text.count("[y/N]") == 1 and "model pull" not in mac.calls
    code, text = mac.run("setup")  # In a script nothing is asked.
    assert code == 0 and "[y/N]" not in text and "model pull" not in mac.calls and "./vocab setup offline" in text
    code, text = mac.run()
    assert code == 0 and "No AI is connected" in text and "open http" in mac.calls
    assert mac.run("setup", answer="y\n")[0] == 0 and "docker model pull hf.co/unsloth/Qwen3.5-9B" in mac.calls
    code, text = mac.run()
    assert code == 0 and "the local AI on this computer" in text and "No AI" not in text


def test_qwen_can_be_added_later_and_is_downloaded_once(mac):
    mac.install("claude")
    assert mac.run("setup")[0] == 0
    code, text = mac.run("setup", "offline")
    assert code == 0 and mac.calls.count("model pull") == 1 and "choose Local AI in Settings" in text
    code, text = mac.run("setup", "offline")
    assert code == 0 and "already installed" in text and "model pull" not in mac.calls
    assert mac.run("setup", "ofline")[0] == 1


def test_an_older_installation_keeps_its_qwen(mac):
    (mac.state / "local").write_text(QWEN + "\n", encoding="utf-8")
    code, text = mac.run("setup", answer="")
    assert code == 0 and "the local AI on this computer" in text and "[y/N]" not in text
    assert "model pull" not in mac.calls and "model rm" not in mac.calls


def test_a_missing_login_and_a_missing_model_runner_are_explained(mac):
    mac.install("claude", "codex")
    (mac.state / "claude-out").touch()
    (mac.state / "no-runner").touch()
    code, text = mac.run("setup")
    assert code == 0 and "claude is installed but not signed in. Run claude once" in text and "AI for the cards: Codex\n" in text
    code, text = mac.run("setup", "offline")
    assert code == 1 and "docker desktop enable model-runner" in text and "model pull" not in mac.calls


def test_three_writers_ask_for_work_and_all_of_them_stop(mac):
    mac.install("claude")
    assert mac.run("setup")[0] == 0 and mac.run()[0] == 0
    loop = (mac.home / "models/assistant.pid").read_text().strip()
    found = set()
    for _ in range(200):
        found = set(re.findall(r"X-Vocabulary-Worker: (\d) .*describe/next", mac.log.read_text(encoding="utf-8")))
        if len(found) == 3:
            break
        sleep(0.1)
    assert found == {"1", "2", "3"}
    writers = subprocess.run(["pgrep", "-P", loop], capture_output=True, text=True).stdout.split()
    assert len(writers) == 3
    mac.run("stop")
    for _ in range(100):
        left = subprocess.run(["ps", "-o", "pid=", "-p", ",".join([loop, *writers])], capture_output=True, text=True).stdout
        if not left:
            break
        sleep(0.1)
    assert left == ""
