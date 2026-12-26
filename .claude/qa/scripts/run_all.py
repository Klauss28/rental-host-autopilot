"""Run the whole app check in one go: unit tests and lint, then the four QA scripts against two
servers started here, on free ports and with throwaway databases.

Usage: python .claude/qa/scripts/run_all.py [--keep] [--skip-unit]
  --keep       keep the temporary folder (databases, logs, results) even when everything passes
  --skip-unit  only the running-app checks

Never touches data/hostpilot.db or port 8020, and sends nothing outside this computer. Exit code 0
means every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
# The day the expected figures in the scripts were worked out for.
TODAY = "2026-12-26"
LEAVE_OUT = ("HOSTPILOT_", "WHATSAPP_", "EASYPOS_", "ANTHROPIC_")


def environment(**extra: str) -> dict[str, str]:
    """This computer's environment without the app's own settings, so no real key is used."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(LEAVE_OUT)}
    env.update(PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1", HOSTPILOT_BOT="offline",
               HOSTPILOT_PROVIDER="fake", HOSTPILOT_TODAY=TODAY, **extra)
    return env


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(tmp: Path, name: str, **extra: str) -> tuple[subprocess.Popen, str]:
    port = free_port()
    log = (tmp / f"server-{name}.log").open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "hostpilot", "serve", "--port", str(port)], cwd=ROOT,
        env=environment(HOSTPILOT_DB=str(tmp / f"{name}.db"), **extra),
        stdout=log, stderr=subprocess.STDOUT)
    return process, f"http://127.0.0.1:{port}"


def wait_ready(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"the server stopped with exit code {process.returncode}")
        try:
            with urllib.request.urlopen(base, timeout=2) as page:
                if page.status == 200:
                    return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("the server did not answer within 30 seconds")


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":  # a venv's python.exe starts a second process; end both
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    else:
        process.terminate()
    process.wait(timeout=10)


def report(name: str, passed: int, total: int, problems: list[str]) -> bool:
    ok = total > 0 and passed == total and not problems
    print(f"{'PASS' if ok else 'FAIL'}  {name:<16} {passed}/{total}")
    for line in problems:
        print(f"      {line}")
    return ok


def qa_script(tmp: Path, name: str, *args: str) -> bool:
    results = tmp / f"{name}.json"
    run = subprocess.run([sys.executable, str(HERE / f"{name}.py"), *args, str(results)], cwd=HERE,
                         env=environment(), capture_output=True, text=True, encoding="utf-8")
    (tmp / f"{name}.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    checks = json.loads(results.read_text(encoding="utf-8")) if results.exists() else []
    problems = [f"{c['id']} {c['what']}  [{c['detail']}]" for c in checks if not c["ok"]]
    if run.returncode:
        problems.append(f"the script stopped early: {(run.stderr.strip() or '?').splitlines()[-1]}")
    return report(name, sum(c["ok"] for c in checks), len(checks), problems)


def app_checks(tmp: Path) -> bool:
    servers = []
    try:
        servers.append(start(tmp, "main", WHATSAPP_VERIFY_TOKEN="qa-verify-token",
                             WHATSAPP_APP_SECRET="qa-app-secret"))
        servers.append(start(tmp, "empty"))  # no WhatsApp settings and no data
        for process, base in servers:
            wait_ready(process, base)
        main, empty, db = servers[0][1], servers[1][1], str(tmp / "main.db")
        # The order matters: each script uses the data the one before it left.
        done = [qa_script(tmp, "host_path", main, db), qa_script(tmp, "bot_probe", main, db),
                qa_script(tmp, "security_probe", main, db, empty)]
        shutil.copy(db, tmp / "copy.db")
        done.append(qa_script(tmp, "private_window", str(tmp / "copy.db")))
        return all(done)
    finally:
        for process, _ in servers:
            stop(process)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--skip-unit", action="store_true")
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="hostpilot-verify-"))
    commands = {} if args.skip_unit else {
        "pytest": ["pytest", "-q"], "ruff check": ["ruff", "check", "."],
        "ruff format": ["ruff", "format", "--check", "."]}
    unit = {name: subprocess.Popen([sys.executable, "-m", *command], cwd=ROOT, text=True,
                                   encoding="utf-8", stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT,
                                   env={**os.environ, "PYTHONUTF8": "1"})
            for name, command in commands.items()}
    ok = True
    try:
        ok = app_checks(tmp)
    except RuntimeError as error:
        print(f"FAIL  the app did not start: {error}")
        ok = False
    for name, process in unit.items():
        output = process.communicate()[0]
        (tmp / f"{name.replace(' ', '-')}.log").write_text(output, encoding="utf-8")
        last = (output.strip().splitlines() or ["no output"])[-1]
        print(f"{'FAIL' if process.returncode else 'PASS'}  {name:<16} {last}")
        ok = ok and process.returncode == 0

    if ok and not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        print(f"Logs and results: {tmp}")
    print("ALL PASSED" if ok else "SOMETHING FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
