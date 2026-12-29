"""Strict post-login startup: Task Scheduler 'At log on' (per-user, interactive, delayed 5-10 s)
or the per-user Startup folder. No boot trigger, no service, no SYSTEM, no admin rights.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

from .paths import FROZEN, ROOT

TASK_NAME = "AvengersAssistant"
NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"


def _user() -> str:
    return f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".strip("\\")


def _launcher() -> str:
    exe = Path(sys.executable)
    if FROZEN:                         # packaged build: Avengers.exe itself
        return str(exe)
    w = exe.with_name("pythonw.exe")  # windowless
    return str(w if w.exists() else exe)


def _script_arg() -> str:
    """'"...\\main.py" ' in the source tree; nothing in the packaged build (the .exe is the program)."""
    return "" if FROZEN else f'"{ROOT / "main.py"}" '


def build_task_xml(delay_sec: int = 10, user: str | None = None) -> str:
    if not 5 <= delay_sec <= 10:
        raise ValueError("startup delay must be 5-10 seconds")
    u = escape(user or _user())
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Avengers assistant - starts only after you log in</Description></RegistrationInfo>
  <Triggers>
    <LogonTrigger><Enabled>true</Enabled><UserId>{u}</UserId><Delay>PT{delay_sec}S</Delay></LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><UserId>{u}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>false</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{escape(_launcher())}</Command><Arguments>{escape(_script_arg())}--startup --hud --voice</Arguments><WorkingDirectory>{escape(str(ROOT))}</WorkingDirectory></Exec>
  </Actions>
</Task>
"""


def validate_task_xml(xml: str) -> list[str]:
    """Returns a list of violations (empty = compliant with the strict post-login rule)."""
    bad = []
    try:
        root = ET.fromstring(xml.split("?>", 1)[1] if xml.startswith("<?xml") else xml)
    except ET.ParseError as e:
        return [f"XML does not parse: {e}"]
    trig = root.find(f"{NS}Triggers")
    kids = [c.tag.replace(NS, "") for c in trig] if trig is not None else []
    if kids != ["LogonTrigger"]:
        bad.append(f"triggers must be exactly one LogonTrigger, found {kids}")
    delay = root.findtext(f"{NS}Triggers/{NS}LogonTrigger/{NS}Delay", "")
    if not (delay.startswith("PT") and delay.endswith("S") and delay[2:-1].isdigit() and 5 <= int(delay[2:-1]) <= 10):
        bad.append(f"logon delay must be PT5S..PT10S, found {delay!r}")
    if root.findtext(f"{NS}Principals/{NS}Principal/{NS}LogonType") != "InteractiveToken":
        bad.append("LogonType must be InteractiveToken (runs only inside a logged-in session)")
    if root.findtext(f"{NS}Principals/{NS}Principal/{NS}RunLevel") != "LeastPrivilege":
        bad.append("RunLevel must be LeastPrivilege")
    uid = root.findtext(f"{NS}Principals/{NS}Principal/{NS}UserId", "")
    if not uid or uid.upper() in ("SYSTEM", "NT AUTHORITY\\SYSTEM"):
        bad.append("must run as the logged-in user, not SYSTEM")
    return bad


# ---- Startup-folder alternative (runs only after the user's shell starts)
def startup_folder_file() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Avengers.cmd"


def build_startup_cmd(delay_sec: int = 10) -> str:
    if not 5 <= delay_sec <= 10:
        raise ValueError("startup delay must be 5-10 seconds")
    return (f'@echo off\r\ntimeout /t {delay_sec} /nobreak >nul\r\n'
            f'start "" /min "{_launcher()}" {_script_arg()}--startup --hud --voice\r\n')


def install(method: str, delay_sec: int) -> str:
    if method == "folder":
        f = startup_folder_file()
        f.write_text(build_startup_cmd(delay_sec), encoding="ascii")
        return f"Installed Startup-folder launcher: {f}"
    xml = build_task_xml(delay_sec)
    problems = validate_task_xml(xml)
    if problems:
        raise RuntimeError("refusing to install, XML violates rules: " + "; ".join(problems))
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "task.xml"
        p.write_text(xml, encoding="utf-16")
        r = subprocess.run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(p), "/F"],
                           capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"schtasks failed: {(r.stderr or r.stdout).strip()}")
    return f"Installed Task Scheduler task '{TASK_NAME}' (At log on, {delay_sec}s delay)."


def remove() -> str:
    msgs = []
    r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], capture_output=True, text=True)
    msgs.append("task removed" if r.returncode == 0 else "no scheduled task found")
    f = startup_folder_file()
    if f.exists():
        f.unlink(); msgs.append("startup-folder launcher removed")
    return "; ".join(msgs)


def status() -> str:
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME], capture_output=True, text=True)
    return (f"Task '{TASK_NAME}': {'installed' if r.returncode == 0 else 'not installed'}; "
            f"Startup-folder launcher: {'installed' if startup_folder_file().exists() else 'not installed'}")


# ---- runtime guard used when launched with --startup
def session_is_interactive() -> bool:
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    sid = wintypes.DWORD()
    pid = ctypes.windll.kernel32.GetCurrentProcessId()
    return bool(ctypes.windll.kernel32.ProcessIdToSessionId(pid, ctypes.byref(sid))) and sid.value != 0


def shell_ready(wait_sec: int = 30) -> bool:
    """Waits for explorer.exe (the desktop shell exists only after a successful login)."""
    import time
    for _ in range(wait_sec):
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq explorer.exe", "/NH"], capture_output=True, text=True)
        if "explorer.exe" in r.stdout.lower():
            return True
        time.sleep(1)
    return False
