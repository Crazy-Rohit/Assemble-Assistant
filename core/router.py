"""Auto-Intent Router: English + Hinglish, name optional. Pure function: text -> Decision (never executes)."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from . import intent_args as ia
from . import schedule, storage, terminal
from .browsers import BROWSER_WORDS
from .roster import ROSTER, agent_for_action
from .safety import owner_of
from .text import norm
from .types import Decision

FILLERS = {"hey", "ok", "okay", "yo", "hi", "hello"}
_NEG = re.compile(r"\b(don'?t|dont|do not|never|mat|nahi|nhi|cancel|abort|stop|ruko|rukk?o)\b")
# "rehne do" / "nahi chahiye" / "never mind" are always a cancel, never "kuch sunai nahi de raha". The Devanagari
# forms are written as norm() leaves them (vowel signs dropped): "रहने दो" -> "रहन द", "नहीं चाहिए" -> "नह च ह ए".
_CANCEL = re.compile(r"\b(reh?ne d[oe]|nah?i?n? chahiye|never ?mind)\b|रहन द\b|नह च ह ए")
_PERMANENT = re.compile(r"\b(permanent(ly)?|shift delete|forever|hamesha)\b")
# "Avengers assemble" (the whole command, nothing else) = cinematic greeting only: core.assemble never acts.
# Checked BEFORE the wake word is stripped, because the default wake word is the same phrase.
_ASSEMBLE = re.compile(r"^(?:(?:hey|ok|okay|yo)\s+)?(?:avengers\s+)?assemble(?:\s+avengers)?(?:\s+(?:karo|ho jao|now))?$")

# Longest alias first so "doctor strange" wins over "strange".
_ALIASES = sorted(((norm(a), s.key) for s in ROSTER.values() for a in s.aliases), key=lambda t: -len(t[0]))


@dataclass(frozen=True)
class Rule:
    action: str
    all: tuple      # every regex must match
    bonus: tuple = ()  # each extra match adds score


def _r(action, all_, bonus=()):
    return Rule(action, tuple(re.compile(p) for p in all_), tuple(re.compile(p) for p in bonus))


_OPEN = r"\b(open|launch|start|run|kholo|khol|chalu|chalao)\b"
_PCWORDS = r"\b(pc|computer|laptop|system|machine)\b"
_NOT_DEVICE = r"^(?!.*\b(volume|wifi|bluetooth|screen|brightness|app|tab|window|chrome)\b)"
_FILEWORDS = r"\b(downloads?|folder|files?|desktop|documents?|directory|drive)\b"

# Order = tie-break priority (dangerous first).
RULES = [
    _r("power.shutdown", [r"\bshut ?down\b(?!\s+(chrome|app|word|vs ?code|tab))"
                          r"|\bpower off\b"
                          r"|\b(turn|switch) off (the |my )?(pc|computer|laptop|system|machine)\b"
                          r"|" + _NOT_DEVICE + r".*" + _PCWORDS + r".*\b(band|off)\b"]),
    _r("power.restart", [r"\b(restart|reboot|re start)\b|" + _PCWORDS + r".*\bdobara\s+chalu\b"]),
    _r("power.sleep", [r"\bsleep\b"]),
    # 'is tab ko hatao' = close the tab (web), never a delete
    _r("delete.files", [r"^(?!.*\btabs?\b).*\b(delete|remove|erase|trash|wipe|hata|hatao|mita|mitao)\b"],
       [_FILEWORDS]),
    # cut / copy / paste / move / undo / redo: text in a window (Thor) or files (Hulk) - decided by parse_edit
    _r("ui.edit", [r"\b(copy|cut|paste|chipka\w*|undo|redo|clipboard|move)\b"]),
    _r("file.mkdir", [r"\b(new|naya|nayi|create|banao|bana|make)\b", r"\bfolders?\b"]),
    _r("ui.type_draft", [r"\b(type|write|likho|likh|draft|compose)\b"],
       [r"\b(chat|claude|document|doc|form|message|prompt|email|mail|box|field)\b"]),
    _r("ui.format", [r"\b(bold|italic|underline)\b"], [r"\b(format|formatting|make|karo)\b"]),
    _r("ui.select", [r"\bselect\b"], [r"\b(all|line|word|paragraph|column|row|text)\b"]),
    _r("ui.click", [r"\b(click|tap|dabao|daba)\b|\bpress\b(?! (the )?(volume|power))"]),
    _r("ui.inspect", [r"\b(inspect|ui elements|controls|elements|what'?s on (the )?screen|list (the )?buttons)\b"]),
    _r("os.volume", [r"\b(volume|mute|unmute|awaaz|aawaz|sound)\b"]),
    _r("os.brightness", [r"\b(brightness|roshni|chamka\w*|chamak)\b|\bdim (the )?screen\b"]),
    _r("os.screenshot", [r"\b(screenshot|screen shot|screen capture|screengrab)\b|\bss (?:lo|le ?lo|le|khee?ncho|khicho|nikalo|chahiye)\b"]),
    _r("os.apps", [r"\b(rescan|re ?index|reindex|refresh|rebuild|update)\b.*\b(apps?|applications?|app index)\b"
                   r"|\b(list|show)\b.*\b(installed|apps|applications)\b"]),
    _r("os.window", [r"^(?!.*\btabs?\b).*\b(minimi[sz]e|maximi[sz]e|restore|snap|focus|switch to|bring up|bring|"
                     r"chhota|bada|full ?screen)\b|\bshow (me )?(the )?desktop\b"]),
    # 'chrome band karo' = close Chrome. ('pc band karo' still wins as power.shutdown: dangerous intents rank first
    # and keep their own confirmation; 'volume band karo' stays os.volume, which is earlier in this list.)
    _r("os.close_app", [r"^(?!.*\btabs?\b).*(?:\b(close|quit|exit|bandh?)\b|\b(?:window|app)s? khatam (?:karo|kar do|kardo)\b)"]),
    _r("web.browse", [r"\b(website|site|browser|tabs?|url|www|com|youtube|google|gmail|incognito|"
                      r"go back|refresh|reload|(?:pichla|pichhla|previous|last|agla|next) page|"
                      r"(?:wapas|peeche|pichhe) (?:jao|chalo|jaao)|" + "|".join(re.escape(w) for w in BROWSER_WORDS) + r")\b"],
       [_OPEN, r"\b(go to|visit|search|profile)\b"]),
    _r("os.open_app", [_OPEN]),
    _r("sys.status", [r"\b(cpu|ram|disk|battery|storage|performance|system status|temperature|health)\b"]),
    # 'search for ipl schedule' is a search, not a routine
    _r("memory.routine", [r"^(?!.*\b(search|google|dhundo|dhundh|khojo)\b).*\b(remember|remind|reminder|routine|"
                          r"schedule|yaad|forget|recall|habit|every morning|every day)\b"]),
    _r("file.undo", [r"\bundo\b.*\b(organi[sz]\w*|sort\w*|renam\w*|clean\w*|cleanup|moves?|hulk)\b"]),
    _r("file.rename", [r"\b(rename|bulk rename|naam badlo|naam badal\w*)\b"]),
    _r("file.organize", [r"\b(clean|clear|organi[sz]e|sort|saaf|safai|arrange|tidy)\b"], [_FILEWORDS]),
    _r("intel.search", [r"\b(search|look up|lookup|who is|what is|news|weather|dhundo|dhundh|khojo|khoj|find)\b"]),
    _r("safety.check", [r"\b(privacy|permission|permissions|firewall|antivirus|threat|cookies|password|secure|safety)\b"]),
    _r("core.help", [r"^(help|what can you do|who are you|roster|agents)$"]),
    _r("core.wake", [r"^(assemble|wake up|hello|hi)$"]),
]


def strip_wake_word(n: str, wake: str | None) -> str:
    w = norm(wake or "")
    if w and (n == w or n.startswith(w + " ")):
        return n[len(w):].strip()
    return n


def split_vocative(n: str) -> tuple[str | None, str]:
    words = n.split()
    while words and words[0] in FILLERS:
        words.pop(0)
    n = " ".join(words)
    for alias, key in _ALIASES:
        if n == alias or n.startswith(alias + " "):
            return key, n[len(alias):].strip()
    return None, n


# ---- argument extraction (uses ORIGINAL text so paths/drafts keep their case)
_DQ = re.compile(r'["â€œ](.+?)["â€]')
_SQ = re.compile(r"(?<!\w)'(.+?)'(?!\w)")
_WINPATH = re.compile(r'[A-Za-z]:[\\/][^\s"\'<>|]*')


def extract_quoted(raw: str) -> list[str]:
    return [m.group(1) for m in _DQ.finditer(raw)] or [m.group(1) for m in _SQ.finditer(raw)]


def extract_paths(raw: str) -> list[str]:
    paths = [q for q in extract_quoted(raw) if re.match(r"^[A-Za-z]:[\\/]", q.strip())]
    rest = _DQ.sub(" ", raw)
    paths += _WINPATH.findall(rest)
    return [p.strip() for p in paths]


def _is_dictation(raw: str, wake_word: str | None) -> bool:
    got = ia.dictation(raw)
    if not got:
        return False
    kind, rest = got                           # quotes / ':' -> the command around the text must itself be a typing one
    return kind == "spoken" or _route(rest, wake_word).action == "ui.type_draft"


def split_clauses(raw: str, splitter: re.Pattern, wake_word: str | None = None) -> list[str]:
    """'open notepad then ...' -> its commands. A 'then' inside text to be typed into a named app does not split."""
    parts = [p for p in splitter.split(raw) if p.strip()]
    if len(parts) > 1:
        whole, first, second = (_route(p, wake_word) for p in (raw, parts[0], parts[1]))
        if first.args.get("op") == "add" and not schedule.has_time(parts[0]) and schedule.has_time(raw):
            return [raw]                       # 'remind me to save my work then shut down at 9'
        if whole.reason == "dictation" and whole.args.get("target") and second.action != "ui.type_draft" and \
                not (first.args.get("text") and first.args.get("target")):
            return [raw]
    return parts


def _route(raw: str, wake_word: str | None = None) -> Decision:
    if _ASSEMBLE.match(norm(raw)):
        return Decision("avengers", "core.assemble", "assemble phrase")
    n = strip_wake_word(norm(raw), wake_word)
    hint, text = split_vocative(n)
    if not text:
        return Decision(hint or "avengers", "core.wake", "name only", explicit_agent=hint)

    if _is_dictation(raw, wake_word):          # first of all rules: words to be typed are never obeyed as a command
        other = hint and hint != "thor"
        return Decision("thor", "ui.type_draft", "dictation", ia.parse_draft(raw),
                        f"{ROSTER[hint].name} doesn't handle that; routing to {ROSTER['thor'].name}." if other else "", hint)

    wish = schedule.parse(raw, named=hint == "strange") if hint in (None, "strange") else None
    if wish:                                   # 'remind me to shut down the pc at 9' is a reminder, not a shutdown
        return Decision("strange", "memory.routine", "schedule", wish, explicit_agent=hint)

    if hint in (None, "jarvis"):                                       # "terminal me ipconfig chalao", "mera ip address"
        bare = re.sub(r"^\W*(?:(?:hey|ok|okay)\W+)?(?:avengers?\W+)?(?:jarvish?\b|friday\b|j\.a\.r\.v\.i\.s\.?)?[\s,:]*", "", raw,
                      count=1, flags=re.I)
        look = terminal.parse(bare, text)
        if look and ("cmd" in look or not (_NEG.search(text) or _CANCEL.search(text))):
            return Decision("jarvis", "intel.run", "terminal, only looking", look, explicit_agent=hint)
    ask = None if hint not in (None, "jarvis") or extract_quoted(raw) or extract_paths(raw) else \
        storage.parse(text, named=hint == "jarvis")
    if ask and not (_NEG.search(text) or _CANCEL.search(text)):        # files / storage on this PC: J.A.R.V.I.S. looks
        return Decision("jarvis", ask[0], "files and storage", ask[1], explicit_agent=hint)

    matched = []
    for i, rule in enumerate(RULES):
        if all(p.search(text) for p in rule.all):
            score = len(rule.all) + sum(1 for b in rule.bonus if b.search(text))
            matched.append((score, -i, rule))

    if any(r.action == "file.undo" for _, _, r in matched):       # 'undo last organize' is Hulk's undo, not Ctrl+Z
        matched = [m for m in matched if m[2].action != "ui.edit"]
    danger = {r.action.split(".")[0] for _, _, r in matched if r.action.startswith(("power.", "delete."))}
    if len(danger) > 1:
        return Decision("avengers", "core.refuse", "multiple dangerous intents",
                        note="I won't combine power and delete in one command. Say them one at a time.")
    if _NEG.search(text) or _CANCEL.search(text):
        what = "Understood - standing down. Nothing was done." if matched else \
               "Nothing is running that I can cancel."
        return Decision("avengers", "core.noop", "negation/cancel", note=what)

    if not matched:
        if hint:
            return Decision(hint, ROSTER[hint].prefixes[0] + "generic", "named agent, no specific intent",
                            {"text": text}, explicit_agent=hint)
        return Decision("avengers", "core.unknown", "no rule matched")

    dangerous = [m for m in matched if m[2].action.startswith(("power.", "delete."))]
    _, _, best = max(dangerous or matched, key=lambda m: (m[0], m[1]))
    owner = owner_of(best.action) or agent_for_action(best.action)

    agent, note = owner, ""
    if hint and hint != owner:
        if best.action.startswith(ROSTER[hint].prefixes) and not owner_of(best.action):
            agent = hint
        elif owner_of(best.action):
            note = f"{ROSTER[hint].name} can't do that - '{best.action.split('.')[0]}' actions are " \
                   f"{ROSTER[owner].name}-only. Routing there."
        else:
            note = f"{ROSTER[hint].name} doesn't handle that; routing to {ROSTER[owner].name}."

    action, args = best.action, {}
    if action == "ui.edit":
        parsed = ia.parse_edit(raw, text, extract_paths(raw))
        if parsed is None:
            return Decision("avengers", "core.unknown", "edit verb without a target")
        action, args = parsed
        if action == "ui.edit" and args["op"] == "paste" and extract_quoted(raw):
            action, args = "ui.type_draft", ia.parse_draft(raw)          # 'paste "hello" in notepad' = typing
        owner = agent_for_action(action)
        agent = hint if hint and action.startswith(ROSTER[hint].prefixes) else owner
        note = f"{ROSTER[hint].name} doesn't handle that; routing to {ROSTER[agent].name}." \
            if hint and hint != agent else ""
        return Decision(agent, action, f"score={max(m[0] for m in matched)}", args, note, hint)
    if action == "file.mkdir":
        return Decision("hulk", action, "new folder", ia.parse_mkdir(raw, text, extract_paths(raw)), note, hint)
    if action == "delete.files":
        args = {"paths": extract_paths(raw), "permanent": bool(_PERMANENT.search(text))}
    elif action == "ui.type_draft":
        args = ia.parse_draft(raw)
    elif action == "ui.click":
        args = ia.parse_click(raw, text, extract_quoted(raw))
    elif action == "ui.format":
        args = {**ia.parse_format(text), "target": ia.window_target(text)}
    elif action == "ui.select":
        args = {**ia.parse_select(text), "target": ia.window_target(text)}
    elif action == "ui.inspect":
        rest = re.sub(r"\b(inspect|ui elements|controls|elements|list|buttons|show|of|what'?s on (the )?screen)\b",
                      " ", text)
        args = {"target": ia.window_target(text) or ia.app_name(rest) or None}
    elif action.startswith("file."):
        args = {"paths": extract_paths(raw), "text": text,
                "by": "date" if re.search(r"\bby (date|month|mahina)\b", text) else "type"}
        if action == "file.rename":
            args["spec"], args["ext"] = ia.parse_rename(raw)
    elif action == "os.volume":
        args = ia.parse_volume(text)
    elif action == "os.brightness":
        args = ia.parse_brightness(text)
    elif action == "os.window":
        args = ia.parse_window(text)
    elif action in ("os.open_app", "os.close_app"):
        args = ia.parse_app(text)
    elif action == "web.browse":
        action, args = ia.parse_web(raw, text)
    elif action == "intel.search" and hint != "jarvis":
        # J.A.R.V.I.S. searches this PC (core/storage.py), the web is Spider-Man's:
        # "search for X" / "weather in delhi" / "who is X" open a web search. Named "Jarvis, ..." stays with him: he hands it to Spider-Man.
        action, args = ia.parse_web(raw, text)
        if action != "web.search":
            action, args = "web.search", {"browser": args.get("browser"), "profile": args.get("profile"),
                                          "engine": None, "query": ia.search_query(raw)}
        agent = agent_for_action(action)
    elif action == "intel.search":
        args = {"query": ia.search_query(re.sub(r"^\W*(?:(?:hey|ok|okay)\W+)?(?:jarvish?|friday|j\.a\.r\.v\.i\.s\.?)\W*", "",
                                                raw, flags=re.I))}
    return Decision(agent, action, f"score={max(m[0] for m in matched)}", args, note, hint)


# ---------------------------------------------------------------------------------- "is the router sure?"
# The rules are fast and exact, but a rule can match a request that means something else ("sound wapas chalu karo"
# matched volume but no level; "youtube pe arijit ke gaane lagao" matched the YouTube home page). Such decisions
# are marked unsure, so the orchestrator lets the local model take a second look. Without a model they run as before.
_VAGUE_NEG = re.compile(r"\b(nahi|nhi|nahin)\b")
_HARD_NEG = re.compile(r"\b(don'?t|dont|do not|never|mat|cancel|abort|stop|ruko|rukk?o)\b")
_HOME = re.compile(r"^https?://(www\.)?(youtube|google|gmail)\.com/?$")
_SITE_WORDS = {"youtube", "google", "gmail", "pe", "par", "on", "me", "mein", "in", "go", "to", "website", "site",
               "com", "www", "open", "kholo", "khol", "chalao", "chalu", "browser", "tab"}
_SHOW = re.compile(r"\b(show|dikhao|what|kya|read|check|dekho|batao|whats)\b")
_NOT_APP = {"kuch", "gaana", "gaane", "song", "songs", "music", "bhajan", "computer", "pc", "laptop", "system",
            "video", "videos", "movie", "fresh", "thoda", "thodi", "sab", "screen", "wapas", "dobara", "phirse"}
_PRONOUN = {"it", "this", "that", "usko", "isko", "ise", "use", "usse", "wo", "woh", "vo", "ye", "yeh", "uss", "iss",
            "unko", "inko", "un", "in", "one", "wala", "wali", "kro", "kr", "karo"}
_PUT = re.compile(r"\b(daal|dal|dalo|daalo|put|drop|lagao|chipka\w*)\b")
_BACK = re.compile(r"\b(wapas|back|revert|undo|pehle jaisa|pehle jaisi|pehle jaise)\b")


def doubt(d: Decision, text: str) -> str:
    """Why this rule match may not be what the user meant ('' = confident)."""
    a, args = d.action, d.args
    if a.endswith(".generic"):
        return "an agent was named but no rule matched"
    if a == "core.noop" and _VAGUE_NEG.search(text) and not (_HARD_NEG.search(text) or _CANCEL.search(text)):
        return "'nahi' may not be a cancel ('kuch sunai nahi de raha')"
    if a in ("os.volume", "os.brightness") and args.get("op") == "get" and not ia._LEVEL_QUERY.search(text):
        return "no level or direction found"
    if a in ("os.open_app", "os.close_app"):
        app = args.get("app") or ""
        if not app:
            return "no app name found"
        if len(app.split()) > ia.APP_LEFTOVER_MAX:
            return "more words than an app name"
        if set(app.split()) & _NOT_APP:
            return "the 'app' looks like something else (music, the PC...)"
    if a == "os.window" and str(args.get("op", "")).startswith("snap") and re.search(r"\bscreen\b", text):
        return "'snap the screen' may mean a screenshot"
    if a == "web.open":
        if not args.get("url") and not args.get("browser"):
            return "nothing to open"
        if args.get("browser") and not args.get("url"):
            rest = [w for w in text.split() if w not in _SITE_WORDS and w not in ia._APP_STOP
                    and w not in BROWSER_WORDS and w not in ("google",)]
            if rest:
                return "a browser was named with other words (minimize it? a site?)"
        if _HOME.match(args.get("url") or ""):
            rest = [w for w in text.split() if w not in _SITE_WORDS and w not in ia._APP_STOP]
            if len(rest) >= 2:
                return "may be a search or a song, not the home page"
    if a == "ui.edit" and args.get("op") == "show_clipboard" and not _SHOW.search(text):
        return "clipboard mentioned, but not 'show'"
    if a == "ui.edit" and args.get("op") in ("copy", "cut") and _PUT.search(text):
        return "'copy' mentioned, but the request says put / daal (paste?)"
    if a == "file.organize" and _BACK.search(text):
        return "sounds like undoing the last sort"
    return ""


_WHICH = "Which one? Say its name, e.g. 'close Chrome'."


def route(raw: str, wake_word: str | None = None) -> Decision:
    d = _route(raw, wake_word)
    if d.action == "core.unknown":
        return d
    app = str(d.args.get("app") or "")
    if d.action in ("os.open_app", "os.close_app", "os.window") and app and set(app.split()) <= _PRONOUN:
        # "usko band karo" / "close it": no app named -> ask, never guess (a guess once became 'shutdown')
        return Decision("avengers", "core.chat", "which app?", {"reply": _WHICH}, explicit_agent=d.explicit_agent)
    _hint, text = split_vocative(strip_wake_word(norm(raw), wake_word))
    why = doubt(d, text)
    return replace(d, unsure=why) if why else d
