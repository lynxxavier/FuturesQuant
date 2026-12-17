"""Auto-detect, launch and wait for the local GoldMiner (掘金量化终端) terminal on Windows."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

_PROBE_SCRIPT = (
    "from gm import api\n"
    "from quantaalpha.futures.gm_data import credentials\n"
    "api.set_token(credentials()[0])\n"
    "d = api.get_trading_dates_by_year('SHFE', 2026, 2026)\n"
    "print('GM_READY' if d is not None and not d.empty else 'GM_EMPTY', flush=True)\n"
)


def find_gm_executable() -> Path | None:
    """Locate goldminer3.exe from env override, Windows registry, or common install directories."""
    override = os.environ.get("GM_TERMINAL_EXE", "").strip()
    if override:
        p = Path(override).expanduser()
        if p.is_file():
            return p

    if os.name == "nt":
        try:
            import winreg

            roots = (
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            )
            for hive, subkey in roots:
                try:
                    with winreg.OpenKey(hive, subkey) as root:
                        for idx in range(winreg.QueryInfoKey(root)[0]):
                            name = winreg.EnumKey(root, idx)
                            try:
                                with winreg.OpenKey(root, name) as entry:
                                    display_name = ""
                                    try:
                                        display_name = str(winreg.QueryValueEx(entry, "DisplayName")[0])
                                    except OSError:
                                        pass
                                    if not any(tok in display_name.lower() for tok in ("掘金", "goldminer", "myquant")):
                                        continue
                                    for field in ("DisplayIcon", "InstallLocation"):
                                        try:
                                            val = str(winreg.QueryValueEx(entry, field)[0]).strip().strip('"')
                                        except OSError:
                                            continue
                                        if not val:
                                            continue
                                        val = val.split(",", 1)[0].strip().strip('"')
                                        cand = Path(val)
                                        if cand.is_dir():
                                            cand = cand / "goldminer3.exe"
                                        if cand.is_file() and cand.name.lower().endswith(".exe") and "uninst" not in cand.name.lower():
                                            return cand
                            except OSError:
                                continue
                except OSError:
                    continue
        except ImportError:
            pass

    common = (
        Path(r"C:\Hongshu Goldminer3\goldminer3.exe"),
        Path(r"D:\Hongshu Goldminer3\goldminer3.exe"),
        Path(r"C:\Program Files\Hongshu Goldminer3\goldminer3.exe"),
        Path(r"C:\Program Files (x86)\Hongshu Goldminer3\goldminer3.exe"),
    )
    for cand in common:
        if cand.is_file():
            return cand
    return None


def is_gm_process_running() -> bool:
    if os.name != "nt":
        return False
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq goldminer3.exe", "/NH"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return "goldminer3.exe" in (res.stdout or "").lower()
    except OSError:
        return False


def launch_gm_terminal(exe: Path | None = None) -> Path:
    target = exe or find_gm_executable()
    if target is None or not target.is_file():
        raise RuntimeError("未找到本机掘金量化终端（goldminer3.exe），请手动安装或通过环境变量 GM_TERMINAL_EXE 指定路径")
    if os.name == "nt":
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
        )
        try:
            subprocess.Popen([str(target)], cwd=str(target.parent), creationflags=flags, close_fds=True)
        except OSError:
            os.startfile(str(target))
    else:
        subprocess.Popen([str(target)], cwd=str(target.parent), start_new_session=True)
    return target


async def probe_gm_ready(project_root: Path, timeout: float = 10.0) -> bool:
    """Run an isolated short-lived subprocess probe so gm's C extension never loads into the web server."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-u", "-c", _PROBE_SCRIPT,
        cwd=str(project_root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
        return False
    return "GM_READY" in stdout.decode("utf-8", errors="replace")


async def ensure_gm_ready(
    project_root: Path,
    *,
    on_status: Callable[[str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    wait_seconds: float = 180.0,
    poll_interval: float = 2.0,
) -> dict:
    """Verify GM terminal connectivity; auto-launch goldminer3.exe and wait for login if offline."""
    if await probe_gm_ready(project_root):
        return {"launched": False, "ready": True}

    already_running = is_gm_process_running()
    launched_path: Path | None = None
    if not already_running:
        if on_status:
            on_status("未检测到掘金终端，正在自动启动掘金量化终端…")
        launched_path = launch_gm_terminal()
        if on_status:
            on_status("已自动启动掘金量化终端，正在等待终端登录就绪（如未开启自动登录，请在弹出窗口中登录）…")
    else:
        if on_status:
            on_status("检测到掘金量化终端已打开，正在等待终端登录就绪…")

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if is_cancelled and is_cancelled():
            return {"launched": launched_path is not None, "ready": False, "cancelled": True}
        await asyncio.sleep(poll_interval)
        if is_cancelled and is_cancelled():
            return {"launched": launched_path is not None, "ready": False, "cancelled": True}
        if await probe_gm_ready(project_root):
            if on_status:
                on_status("掘金量化终端已就绪，开始执行掘金任务…")
            return {"launched": launched_path is not None, "exe": str(launched_path) if launched_path else None, "ready": True}

    raise RuntimeError(
        f"已{'自动打开' if launched_path else '检测到'}掘金量化终端，但在 {int(wait_seconds)} 秒内未连接成功。"
        "请在掘金终端完成登录后再试。"
    )
