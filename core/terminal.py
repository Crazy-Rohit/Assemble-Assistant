"""Runs terminal commands for J.A.R.V.I.S. and brings back what they print. Only commands that LOOK: a fixed list, each with
the few options it may have. No shell is involved, so nothing can be chained on ("&", "|", ">"), and what is not on the
list never runs - a word heard wrongly must not be able to change this PC."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

from .storage import known_folder
from .text import norm

TIMEOUT, MOST = 40, 200_000              # seconds, characters
SYS32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")


class NotAllowed(Exception):
    pass


class Stopped(Exception):
    pass


# ---------------------------------------------------------------- 1. asked in plain words -> a ready command
# id: (first line of the answer, PowerShell). The script text is fixed; nothing the user says is ever put into it.
ASK = {
    "ip": ("Your IP address:", "Get-NetIPAddress -AddressFamily IPv4 | ? { $_.IPAddress -notlike '127.*' -and "
           "$_.AddressState -eq 'Preferred' } | % { \"$($_.InterfaceAlias): $($_.IPAddress)\" }"),
    "wifi": ("Your Wi-Fi:", "netsh wlan show interfaces | Select-String '^\\s+(SSID|State|Signal|Receive rate|Band)\\s' | "
             "% { ($_.Line.Trim() -replace '\\s+:\\s+', ': ') }"),
    "wifi_saved": ("Wi-Fi networks this laptop knows:", "netsh wlan show profiles | Select-String ':\\s+(\\S.*)$' | "
                   "% { $_.Matches[0].Groups[1].Value }"),
    "internet": ("What Windows says about your connection:", "$p = Get-NetConnectionProfile -ErrorAction SilentlyContinue; "
                 "if ($p) { $p | % { \"$($_.InterfaceAlias) ($($_.Name)): $($_.IPv4Connectivity)\" } } else { 'Not connected' }"),
    "ram_apps": ("Apps using the most memory:", "Get-Process | Group-Object ProcessName | % { [pscustomobject]@{N=$_.Name;"
                 "M=($_.Group | Measure-Object WorkingSet64 -Sum).Sum} } | ? { $_.N -ne 'Memory Compression' } | "
                 "Sort-Object M -Descending | Select-Object -First 12 | % { \"$($_.N): $([int]($_.M/1MB)) MB\" }"),
    "cpu_apps": ("Apps using the most processor right now:", "$n=[Environment]::ProcessorCount; $a=@{}; Get-Process | "
                 "% { $a[$_.Id]=$_.TotalProcessorTime.TotalSeconds }; Start-Sleep 2; Get-Process | ? { $a.ContainsKey($_.Id) } | "
                 "% { [pscustomobject]@{N=$_.ProcessName;C=($_.TotalProcessorTime.TotalSeconds-$a[$_.Id])/2/$n*100} } | "
                 "Group-Object N | % { [pscustomobject]@{N=$_.Name;C=($_.Group | Measure-Object C -Sum).Sum} } | "
                 "Sort-Object C -Descending | Select-Object -First 10 | % { \"$($_.N): $([math]::Round($_.C,1))%\" }"),
    "uptime": ("Your laptop has been on since:", "$b=(Get-CimInstance Win32_OperatingSystem).LastBootUpTime; $u=(Get-Date)-$b; "
               "\"$($b.ToString('dd-MM-yyyy HH:mm')) ($($u.Days) days $($u.Hours) hours)\""),
    "pc": ("About your laptop:", "$c=Get-CimInstance Win32_ComputerSystem; $o=Get-CimInstance Win32_OperatingSystem; "
           "\"Model: $($c.Manufacturer) $($c.Model)\"; \"Windows: $($o.Caption) ($($o.BuildNumber))\"; "
           "\"Processor: $((Get-CimInstance Win32_Processor | Select-Object -First 1).Name)\"; "
           "\"Memory: $([math]::Round($c.TotalPhysicalMemory/1GB,1)) GB\"; "
           "Get-CimInstance Win32_VideoController | % { \"Graphics: $($_.Name)\" }"),
    "startup": ("Apps that start with Windows:", "Get-CimInstance Win32_StartupCommand | Sort-Object Name -Unique | % { $_.Name }"),
    "updates": ("Last Windows updates:", "Get-HotFix | ? { $_.InstalledOn } | Sort-Object InstalledOn -Descending | "
                "Select-Object -First 10 | % { \"$($_.InstalledOn.ToString('dd-MM-yyyy'))  $($_.HotFixID)  $($_.Description)\" }"),
    "printers": ("Your printers:", "Get-CimInstance Win32_Printer | % { \"$($_.Name)$(if ($_.Default) {' (default)'})\" }"),
    "ports": ("Programs waiting for connections:", "Get-NetTCPConnection -State Listen | Sort-Object LocalPort -Unique | % { "
              "\"$($_.LocalPort): $((Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName)\" }"),
}
_APPS = r"\b(apps?|applications?|programs?|process(?:es)?|software|kaun\w*|kya|kis\w*|which|what|who)\b"
_MOST = r"\b(zyada|jyada|jada|most|kha\w*|using|le rah\w*|top|heavy|bhari|slow)\b"
_PLAIN = [(k, tuple(re.compile(p) for p in ps)) for k, *ps in (
    ("ram_apps", _APPS, _MOST, r"\b(ram|memory)\b"),
    ("cpu_apps", _APPS, _MOST, r"\b(cpu|processor)\b"),
    ("ip", r"\bip\b(?! ?config)", r"\b(address|mera|meri|my|kya|what|show|dikhao|batao)\b"),
    ("wifi_saved", r"\b(saved|purane|known|yaad)\b", r"\b(wifi|wi fi)\b"),
    ("wifi", r"\b(wifi|wi fi)\b", r"\b(naam|name|signal|speed|kaun\w*|konsa|which|details?|info|status)\b"),
    ("internet", r"\b(internet|net|network)\b", r"\b(chal rah\w*|chalu hai|working|connected|status|aa raha|check)\b"),
    ("uptime", r"\b(uptime|kab se (?:chalu|on|chal)|how long .*\b(?:on|running))\b"),
    ("pc", r"\b(laptop|pc|computer|system)\b", r"\b(model|details?|specs?|specifications?|configuration|config|info|information)\b"),
    ("startup", r"\b(startup|start up)\b|\bwindows ke saath\b", r"\b(apps?|programs?|list|kaun\w*|which|dikhao|show)\b"),
    ("updates", r"\bwindows\b", r"\bupdates?\b", r"\b(last|kab|when|list|history|dikhao|show|check)\b"),
    ("printers", r"\bprinters?\b", r"\b(list|kaun\w*|which|dikhao|show|connected)\b"),
    ("ports", r"\bports?\b", r"\b(open|listening|kaun\w*|which|dikhao|show|list)\b"),
)]
_FOLDERS = {"downloads": None, "download": None, "desktop": "Desktop", "documents": "Personal", "pictures": "My Pictures",
            "videos": "My Video", "music": "My Music"}
_INSIDE = re.compile(r"\b(downloads?|desktop|documents|pictures|videos|music)\b(?: folder)? (?:me|mein|ke andar|par|pe) "
                     r"(?:kya(?: kya)?|kaun\w*|konsi)\b|\b(?:what(?: is|'s)?|list|show)\b.*\b(?:in|inside) (?:my |the )?"
                     r"(downloads?|desktop|documents|pictures|videos|music)\b")
_CHANGE = re.compile(r"\b(band|bandh|off|on karo|chalu karo|connect karo|disconnect|delete|hata\w*|remove|update karo|install|"
                     r"uninstall|kill|close|restart|shutdown|kam karo|free karo|clear|saaf|clean)\b")


def folder(name: str) -> str:
    key = _FOLDERS.get(name)
    home = os.path.expanduser("~")
    path = known_folder(key) if key else os.path.join(home, "Downloads")
    return path if os.path.isabs(path) else os.path.join(home, name.capitalize())


def plain(text: str):
    """args for a request in plain words, or None."""
    t = norm(text)
    if _CHANGE.search(t):
        return None
    m = _INSIDE.search(t)
    if m:
        return {"folder": m[1] or m[2]}
    return next(({"ask": k} for k, ps in _PLAIN if all(p.search(t) for p in ps)), None)


# ---------------------------------------------------------------- 2. an exact command
_HERE = r"(?:terminal|cmd|command prompt|powershell|command line)"
_SAID = [re.compile(p, re.I) for p in (
    rf"^{_HERE}\s*(?::|(?:me|mein|main|par|pe|in)\b)\s*(?:(?:run|execute|chalao|command)\b\s*(?:karo\b|kar do\b)?\s*:?\s*)?(?P<c>.+)$",
    r"^(?:run|execute|chalao)\s+(?:the\s+|this\s+)?command\b\s*:?\s*(?P<c>.+)$",
    rf"^(?:run|execute|chalao)\s+(?P<c>.+?)\s+(?:in|on)\s+(?:the\s+)?{_HERE}$",
    rf"^(?:run\s+)?(?P<c>.+?)\s+{_HERE}\s+(?:me|mein|main|par|pe)\s+(?:run|execute|chala\w*|dikhao)\b.*$",
    r"^(?P<c>.+?)\s+command\s+(?:run|execute|chala\w*)\b.*$")]
_TAIL = re.compile(r"\s+(?:run|execute|chalao|chala do|dikhao|batao|karo|kar do|kar ke dikhao|chala kar dikhao|karke dikhao)\s*$", re.I)
_SPOKEN = ((r"^ip ?config\b", "ipconfig"), (r"^task ?list\b", "tasklist"), (r"^system ?info\b", "systeminfo"),
           (r"^net ?stat\b", "netstat"), (r"^who ?am ?i\b", "whoami"), (r"^host ?name\b", "hostname"), (r"^get ?mac\b", "getmac"),
           (r"^(python|node|npm|git|java|pip|docker|code) (?:ka )?version\b", r"\1 --version"))
_TOOLS = {"python", "node", "npm", "git", "java", "javac", "pip", "docker", "code", "conda", "dotnet", "go", "rustc", "gcc", "php",
          "ollama", "ffmpeg"}
_BAD = re.compile(r"[&|<>^%!`;\"'\r\n$]")
_OPTS = {"ipconfig": {"/all"}, "systeminfo": set(), "tasklist": {"/v", "/svc"}, "whoami": {"/user", "/groups"}, "hostname": set(),
         "getmac": {"/v"}, "netstat": {"-a", "-n", "-o", "-an", "-ano", "-r", "-s"}, "driverquery": set(), "arp": {"-a"},
         "quser": set()}
_NAMES = {"ls": "dir", "ver": "ver"}
EXAMPLES = "ipconfig, systeminfo, tasklist, netstat -an, whoami, dir C:\\folder, python --version"


def spoken_command(raw: str) -> str | None:
    """'terminal me ipconfig chalao' -> 'ipconfig'. None = no terminal command was asked for."""
    text = raw.strip().rstrip(".!?")
    for rx in _SAID:
        m = rx.match(text)
        if m:
            cmd = m["c"].strip()
            while _TAIL.search(cmd):
                cmd = _TAIL.sub("", cmd)
            cmd = cmd.strip(" :\"'`")
            for wrong, right in _SPOKEN:
                cmd = re.sub(wrong, right, cmd, flags=re.I)
            return cmd or None
    return None


def parse(raw: str, text: str):
    """args for intel.run, or None. raw keeps the case (paths); the agent's name is already gone from both."""
    cmd = spoken_command(raw)
    if cmd and norm(cmd) not in ("kholo", "khol", "open", "band", "close", "karo"):
        return plain(cmd) or {"cmd": cmd}
    return plain(text)


def argv_for(cmd: str) -> list:
    """The exact program and options for an allowed command; NotAllowed for everything else."""
    if _BAD.search(cmd.replace('"', "", 2) if cmd.count('"') == 2 else cmd):
        raise NotAllowed("special signs like & | > are not allowed")
    name, _, rest = cmd.strip().partition(" ")
    name, rest = _NAMES.get(name.lower(), name.lower()).removesuffix(".exe"), rest.strip()
    if name in _TOOLS:
        if rest.lower() not in ("--version", "-version", "-v", "version"):
            raise NotAllowed(f"with {name} I only show the version")
        exe = shutil.which(name)
        if not exe:
            raise NotAllowed(f"{name} is not installed (or not found)")
        flag = {"java": "-version", "javac": "-version", "go": "version"}.get(name, "--version")
        return [exe, flag]
    if name in ("dir", "tree"):
        path = os.path.expanduser(rest.strip('"') or "~")
        if path.startswith(("\\\\", "//", "/")) or not os.path.isabs(path) or not os.path.isdir(path):
            raise NotAllowed(f"'{rest}' is not a folder on this laptop; give the full path")
        return ["<list>", os.path.abspath(path), name]
    if name == "ver":
        return [os.path.join(SYS32, "cmd.exe"), "/d", "/c", "ver"]
    if name == "where" and re.fullmatch(r"[\w.+-]+", rest) and not rest.startswith("-"):
        return [os.path.join(SYS32, "where.exe"), rest]
    if name in _OPTS:
        opts = rest.lower().split()
        if not set(opts) <= _OPTS[name]:
            raise NotAllowed(f"I don't know '{rest}' as a safe option of {name}")
        if name == "arp" and not opts:
            opts = ["-a"]
        return [os.path.join(SYS32, name + ".exe"), *opts]
    raise NotAllowed("it is not on my list of commands that only look")


def listing(path: str, tree: bool = False) -> str:
    """Folder contents, newest first (our own 'dir': the same on every PC)."""
    rows = []
    with os.scandir(path) as it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=False)
                if st.st_file_attributes & 6 or e.name == "desktop.ini":          # hidden / system
                    continue
                rows.append((st.st_mtime, e.is_dir(), e.name, st.st_size))
            except OSError:
                continue
    rows.sort(reverse=not tree, key=(lambda r: (not r[1], r[2].lower())) if tree else (lambda r: r[0]))
    from .storage import human
    return "\n".join(f"{n}{' (folder)' if d else f' ({human(size)})'}  {time.strftime('%d-%m-%Y', time.localtime(t))}"
                     for t, d, n, size in rows)


def run(argv: list, stop=None, timeout: float = TIMEOUT) -> str:
    """Runs one allowed command without a window; returns what it printed."""
    env = {**os.environ, "NoDefaultCurrentDirectoryInExePath": "1", "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                         cwd=os.path.expanduser("~"), creationflags=0x08000000 | 0x4000)      # no window, below normal
    end = time.monotonic() + timeout
    try:
        while True:
            try:
                out, _ = p.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if stop is not None and stop.is_set():
                    raise Stopped from None
                if time.monotonic() > end:
                    raise TimeoutError(f"it did not finish within {timeout:.0f} seconds") from None
    finally:
        if p.poll() is None:
            subprocess.run([os.path.join(SYS32, "taskkill.exe"), "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                           creationflags=0x08000000)
            p.wait(5)
    return tidy(out)


def powershell(script: str) -> list:
    return [os.path.join(SYS32, "WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-NonInteractive", "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + script]


def tidy(out: bytes) -> str:
    try:
        text = out.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = out.decode("oem" if os.name == "nt" else "latin-1", "replace")
    rows = [r.rstrip() for r in text.replace("\r", "").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(rows)).strip("\n")[:MOST]


def answer(args: dict, stop=None) -> tuple:
    """-> (first line, everything that was printed)"""
    if "ask" in args:
        head, script = ASK[args["ask"]]
        return head, run(powershell(script), stop)
    if "folder" in args:
        return f"In {args['folder'].capitalize()}, newest first:", listing(folder(args["folder"]))
    argv = argv_for(args["cmd"])
    if argv[0] == "<list>":
        return f"In {argv[1]}:", listing(argv[1], argv[2] == "tree")
    return f"Result of {args['cmd']}:", run(argv, stop)
