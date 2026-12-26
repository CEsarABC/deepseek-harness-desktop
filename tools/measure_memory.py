#!/usr/bin/env python3
"""Compare the desktop shell's frontend memory with Firefox for the same DSH UI.

Both frontends are pointed at one running DSH host, so the host process is not
double-counted.  The host's own PSS is measured separately and printed as
well, which lets you see both the UI overhead and the full-stack total.

Linux only.  Requires psutil and a graphical session.  Firefox is started with
a throwaway profile and --new-instance; it does not touch your normal profile.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dsh_desktop.host import HostManager, HostSpec  # noqa: E402


def pss_mb(pid: int) -> tuple[float, list[dict]]:
    """Sum proportional set size for *pid* and all descendants."""

    process = psutil.Process(pid)
    total = 0
    rows = []
    for child in [process] + process.children(recursive=True):
        try:
            info = child.memory_full_info()
            pss = getattr(info, "pss", 0) or 0
            total += pss
            rows.append(
                {
                    "pid": child.pid,
                    "name": child.name(),
                    "pss_mb": round(pss / 1024 / 1024, 1),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return total / 1024 / 1024, rows


def command_line(pid: int) -> str:
    try:
        return subprocess.list2cmdline(psutil.Process(pid).cmdline())[:180]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return ""


def wait_processes(seconds: float) -> None:
    time.sleep(seconds)


def launch_app(url: str) -> tuple[subprocess.Popen, str]:
    log = tempfile.NamedTemporaryFile(prefix="dsh-desktop-memory-", delete=False)
    log.close()
    env = os.environ.copy()
    env.update({"DISPLAY": os.environ.get("DISPLAY", ":0"), "GDK_BACKEND": "x11"})
    with open(log.name, "wb") as stderr_file:
        process = subprocess.Popen(
            [str(ROOT / "bin" / "dsh-desktop"), "--url", url],
            stdout=subprocess.DEVNULL,
            stderr=stderr_file,
            start_new_session=True,
            env=env,
        )
    try:
        # A plain launch has no test hook.  Wait for the page and its WebKit
        # child to settle; verify that a WebKitWebProcess actually exists.
        wait_processes(18)
        children = psutil.Process(process.pid).children(recursive=True)
        if process.poll() is not None or not any("WebKitWebProcess" in c.name() for c in children):
            stderr = Path(log.name).read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"desktop app did not start a WebKit page:\n{stderr[-2000:]}")
    except Exception:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        raise
    return process, log.name


def stop_group(process: subprocess.Popen | None) -> None:
    if process is None:
        return
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
    time.sleep(2)


def launch_firefox(url: str) -> tuple[subprocess.Popen, str]:
    profile = tempfile.mkdtemp(prefix="dsh-desktop-firefox-")
    Path(profile, "user.js").write_text(
        "\n".join(
            [
                'user_pref("browser.shell.checkDefaultBrowser", false);',
                'user_pref("browser.startup.homepage_override.mstone", "ignore");',
                'user_pref("datareporting.healthreport.uploadEnabled", false);',
                'user_pref("datareporting.policy.dataSubmissionEnabled", false);',
                'user_pref("toolkit.telemetry.enabled", false);',
                'user_pref("browser.sessionstore.resume_from_crash", false);',
            ]
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.update(
        {
            "DISPLAY": os.environ.get("DISPLAY", ":0"),
            "MOZ_ENABLE_WAYLAND": "0",
        }
    )
    process = subprocess.Popen(
        [
            "firefox",
            "--new-instance",
            "--no-remote",
            "--profile",
            profile,
            url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    wait_processes(22)
    return process, profile


def find_firefox_root(profile: str, fallback: subprocess.Popen) -> int:
    matches = []
    for process in psutil.process_iter(["pid", "cmdline"]):
        try:
            if profile in " ".join(process.info["cmdline"] or []):
                matches.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    ids = {process.pid for process in matches}
    roots = [process for process in matches if process.ppid() not in ids]
    if roots:
        return roots[0].pid
    return fallback.pid


def looks_like_desktop_process(cmdline: list[str] | None) -> bool:
    args = cmdline or []
    if "-m" in args and "dsh_desktop" in args:
        return True
    return any(Path(arg).name == "dsh-desktop" for arg in args)


def measure_once(server_url: str, server_pid: int) -> dict:
    app_process = None
    firefox_process = None
    firefox_profile = None
    app_log = None
    try:
        app_process, app_log = launch_app(server_url)
        app_pss, app_rows = pss_mb(app_process.pid)
        stop_group(app_process)
        app_process = None

        firefox_process, firefox_profile = launch_firefox(server_url)
        root_pid = find_firefox_root(firefox_profile, firefox_process)
        firefox_pss, firefox_rows = pss_mb(root_pid)
        ff_meta = [{"pid": r["pid"], "name": r["name"], "pss_mb": r["pss_mb"]} for r in firefox_rows]

        server_pss, _ = pss_mb(server_pid)
        return {
            "app_frontend_mb": round(app_pss, 1),
            "firefox_frontend_mb": round(firefox_pss, 1),
            "host_mb": round(server_pss, 1),
            "app_total_mb": round(app_pss + server_pss, 1),
            "firefox_total_mb": round(firefox_pss + server_pss, 1),
            "saved_mb": round(firefox_pss - app_pss, 1),
            "saved_percent": round((firefox_pss - app_pss) / firefox_pss * 100, 1) if firefox_pss else 0,
            "app_processes": app_rows,
            "firefox_processes": ff_meta,
        }
    finally:
        stop_group(app_process)
        stop_group(firefox_process)
        if app_log:
            try:
                os.unlink(app_log)
            except OSError:
                pass
        if firefox_profile:
            shutil.rmtree(firefox_profile, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=1, help="number of paired measurements")
    parser.add_argument("--json", type=Path, help="write raw results to this file")
    args = parser.parse_args()

    if not shutil.which("firefox"):
        print("firefox was not found on PATH", file=sys.stderr)
        return 1
    for other in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmdline = other.info["cmdline"] or []
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if looks_like_desktop_process(cmdline) and other.pid != os.getpid():
            print(
                "Close any running DeepSeek Harness Desktop window before measuring "
                f"(found PID {other.pid}).",
                file=sys.stderr,
            )
            return 1

    manager = HostManager(HostSpec(cwd=Path("/tmp"), startup_timeout=30))
    try:
        url = manager.start()
        results = []
        for index in range(args.runs):
            print(f"run {index + 1}/{args.runs}…", flush=True)
            results.append(measure_once(url, manager.pid))
        keys = [
            "app_frontend_mb",
            "firefox_frontend_mb",
            "host_mb",
            "app_total_mb",
            "firefox_total_mb",
            "saved_mb",
            "saved_percent",
        ]
        summary = {}
        for key in keys:
            values = [result[key] for result in results]
            summary[key] = round(statistics.median(values), 1) if len(values) > 1 else values[0]

        print()
        print(f"DSH host (shared, PSS):        {summary['host_mb']:>7.1f} MB")
        print(f"Desktop frontend (PSS):        {summary['app_frontend_mb']:>7.1f} MB")
        print(f"Firefox 1-tab frontend (PSS):  {summary['firefox_frontend_mb']:>7.1f} MB")
        print(f"Desktop + host:                {summary['app_total_mb']:>7.1f} MB")
        print(f"Firefox + host:                {summary['firefox_total_mb']:>7.1f} MB")
        print(
            f"Frontend saved vs Firefox:     {summary['saved_mb']:>7.1f} MB "
            f"({summary['saved_percent']}%)"
        )
        if args.json:
            args.json.write_text(
                json.dumps({"summary": summary, "runs": results}, indent=2) + "\n",
                encoding="utf-8",
            )
    finally:
        manager.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
