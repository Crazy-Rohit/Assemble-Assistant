"""Turns a matched intent into structured arguments (English + Hinglish). Pure functions, no side effects."""
from __future__ import annotations

import re

from . import browsers
from .roster import ROSTER
from .text import norm

_NUM = re.compile(r"\b(\d{1,3})\s*(%|percent|pratishat)?")
_UP = re.compile(r"\b(up|increase|raise|louder|brighter|badhao|badha|zyada|jyada|tez|high|more|upar|crank|chamka\w*)\b")
_DOWN = re.compile(r"\b(down|decrease|lower|reduce|quieter|dimmer|dim|kam|kum|dheema|low|less|neeche|niche|"
                   r"dheere|dheeme)\b")
_LEVEL_QUERY = re.compile(r"\b(what|kitna|kitni|kya|batao|level|current|check|status|how much|hai)\b")


def _level(text: str, step: int = 10) -> dict:
    if re.search(r"\bunmute\b|\bmute (off|hatao)\b|\b(awaaz|aawaz|sound|volume) (on|wapas)\b|"
                 r"\b(sound|awaaz|aawaz) back\b|\bbring (the )?(sound|audio) back\b", text):
        return {"op": "unmute"}
    if re.search(r"\bmute\b|\bchup\b|\b(awaaz|aawaz|volume|sound) bandh?\b|\bsound off\b|\bsilence\b|"
                 r"\bkill (the )?(sound|audio)\b|\bno sound\b", text):
        return {"op": "mute"}
    m = _NUM.search(text)
    up, down = bool(_UP.search(text)), bool(_DOWN.search(text))
    if m and (re.search(r"\b(set|to|par|pe|kar)\b", text) or not (up or down) or m.group(2)):
        return {"op": "set", "level": int(m.group(1))}
    amt = int(m.group(1)) if m else step
    if up:
        return {"op": "up", "step": amt}
    if down:
        return {"op": "down", "step": amt}
    return {"op": "get"}


def parse_volume(text: str) -> dict:
    return _level(text)


def parse_brightness(text: str) -> dict:
    d = _level(text)
    return {"op": "get"} if d["op"] in ("mute", "unmute") else d


# ------------------------------------------------------------------ apps & windows
_APP_STOP = {"open", "launch", "start", "run", "kholo", "khol", "chalu", "chalao", "karo", "kar", "do", "de",
             "please", "the", "app", "application", "my", "window", "ko", "minimize", "minimise", "maximize",
             "maximise", "restore", "snap", "focus", "switch", "to", "bring", "up", "front", "close", "quit",
             "exit", "band", "khatam", "kardo", "left", "right", "side", "on", "par", "pe", "all", "windows", "chhota", "bada",
             "dikhao", "ki", "ka", "wala", "wali", "and", "a", "an", "kholna", "now", "abhi",
             # politeness / filler words people add when speaking ("would you launch spotify please yaar")
             "yaar", "na", "zara", "jara", "bhai", "jaldi", "would", "could", "can", "you", "for", "me", "hey",
             "ok", "okay", "pls", "plz", "kindly", "just", "ek", "baar", "fir", "phir", "dena", "do", "dijiye",
             "saari", "sari", "saare", "sare", "sab", "sabhi", "every", "jitne", "bhi",
             # spoken fillers ("uh usko band karo", "ok so bhai chrome kholo")
             "uh", "um", "umm", "so", "acha", "achha", "suno", "matlab", "arre", "are", "hmm"}
APP_LEFTOVER_MAX = 3     # more words than this after cleanup = the request said more than an app name


def app_name(text: str) -> str:
    return " ".join(w for w in text.split() if w not in _APP_STOP).strip()


_ALL = r"\b(all|saari|sari|saare|sare|sab|sabhi|every|everything|poori|puri)\b"


def parse_window(text: str) -> dict:
    if re.search(r"\b(minimi[sz]e|chhota|chhoti|neeche)\b", text) and re.search(_ALL, text) and \
            (re.search(r"\bwindows?\b", text) or not app_name(text)):
        return {"op": "minimize_all", "app": ""}                     # "saari windows minimize karo"
    if re.search(r"\bshow (me )?(the )?desktop\b", text):
        return {"op": "minimize_all", "app": ""}
    if re.search(r"\b(minimi[sz]e|chhota)\b", text):
        op = "minimize"
    elif re.search(r"\b(maximi[sz]e|bada|full ?screen)\b", text):
        op = "maximize"
    elif re.search(r"\bsnap\b|\b(left|right) (side|half)\b", text):
        op = "snap_right" if re.search(r"\bright\b", text) else "snap_left"
    elif re.search(r"\brestore\b", text):
        op = "restore"
    else:
        op = "focus"
    return {"op": op, "app": app_name(text)}


def parse_app(text: str) -> dict:
    return {"app": app_name(text), "all": bool(re.search(_ALL, text))}


# ------------------------------------------------------------------ web
def parse_web(raw: str, text: str) -> tuple[str, dict]:
    """-> (action, args). action is web.tab (tab/navigation keys), web.search or web.open."""
    b = browsers.by_word([], text)
    args: dict = {"browser": b.key if b else None, "profile": _profile(raw, text)}
    tabm = re.search(r"\b(?:tab|tab number|tab no)\s*(\d)\b|\b(\d)(?:st|nd|rd|th)? tab\b", text)
    if re.search(r"\b(new|naya|nayi|ek aur) tab\b|\bopen (a )?(new )?tab\b", text):
        return "web.tab", {**args, "op": "new_tab"}
    if re.search(r"\b(reopen|restore|wapas khol\w*) (the )?(closed |last )?tab\b", text):
        return "web.tab", {**args, "op": "reopen_tab"}
    if re.search(r"\b(close|band|hata\w*|remove|delete)\b.*\btab\b|\btab\b.*\b(close|band|hata\w*|remove|delete)\b",
                 text):
        return "web.tab", {**args, "op": "close_tab"}
    if re.search(r"\b(next|agla|agli)\b.*\btab\b", text):
        return "web.tab", {**args, "op": "next_tab"}
    if re.search(r"\b(previous|prev|pichla|pichli)\b.*\btab\b", text):
        return "web.tab", {**args, "op": "prev_tab"}
    if re.search(r"\blast tab\b", text):
        return "web.tab", {**args, "op": "last_tab"}
    if tabm:
        return "web.tab", {**args, "op": "goto_tab", "n": int(tabm.group(1) or tabm.group(2))}
    if (re.search(r"\b(go )?back\b|\bpeeche\b|\bpichhe\b|\b(pichla|pichhla|previous|last) page\b|"
                  r"\bwapas (jao|chalo|jaao)\b", text) and not re.search(r"\bfeedback\b", text)):
        return "web.tab", {**args, "op": "back"}
    if re.search(r"\b(go )?forward\b|\baage\b|\b(agla|next) page\b", text):
        return "web.tab", {**args, "op": "forward"}
    if re.search(r"\b(refresh|reload)\b", text):
        return "web.tab", {**args, "op": "refresh"}
    if re.search(r"\b(search|dhundo|dhundh|khojo)\b", text):
        engine = next((e for e in browsers.ENGINES
                       if re.search(rf"\b(on|in|par|pe) {e}\b|\b{e} (pe|par|me|mein|on)\b", text)), None)
        return "web.search", {**args, "engine": engine, "query": _query(raw)}
    url = _url(raw, text)
    return "web.open", {**args, "url": url}


def _profile(raw: str, text: str) -> str | None:
    m = re.search(r"""profile\s+["“']([^"”']+)["”']""", raw, re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"\bprofile\s+(?:named\s+|called\s+)?([a-z0-9_.@-]+)", text)
    if m and m.group(1) not in ("me", "mein", "se", "ko", "in", "with", "and", "open", "kholo"):
        return m.group(1)
    m = re.search(r"\b([a-z0-9_.@-]+)\s+(?:wala\s+|wali\s+)?profile\b", text)
    bw = set(browsers.BROWSER_WORDS) | {"the", "my", "ka", "ki", "open", "chrome", "default", "browser", "a"}
    if m and m.group(1) not in bw:
        return m.group(1)
    return None


_SITES_RX = "|".join(list(browsers.ENGINES) + browsers.BROWSER_WORDS)
_QFILL = re.compile(r"\b(karo|kar do|kardo|kar|kro|krdo|please|pls|plz|zara|jara|bhai|yaar|na|jaldi|hey|avengers|"
                    r"ke baare me|ke bare me|ke baare mein|about)\b", re.I)


def _query(raw: str) -> str:
    q = re.findall(r'["“](.+?)["”]', raw)
    if q:
        return q[0].strip()
    m = re.search(r"\b(?:search|dhundo|dhundh|khojo)\b\s*(?:for\s+)?(.+)", raw, re.I)
    s = m.group(1) if m else raw
    s = re.sub(r"\s+(?:on|in|par|pe)\s+(?:" + _SITES_RX + r")\b.*$", "", s, flags=re.I)
    s = _QFILL.sub(" ", s)
    if m and not s.strip(" .?!,"):
        # Hinglish puts the verb last: "youtube pe arijit ke gaane search karo" -> the words BEFORE the verb
        s = raw[:m.start()]
        s = re.sub(r"^\W*(?:" + _SITES_RX + r")\s+(?:pe|par|me|mein|on)\s+", "", s, flags=re.I)
        s = re.sub(r"\s+(?:on|in|par|pe)\s+(?:" + _SITES_RX + r")\W*$", "", s, flags=re.I)
        s = _QFILL.sub(" ", s)
    return " ".join(s.split()).strip(" .?!,")


def search_query(raw: str) -> str:
    """The thing to look up in a request without a search verb: 'weather in delhi', 'who is virat kohli'."""
    s = re.sub(r"\b(look ?up|find|khoj|batao|bata do|tell me)\b", " ", _query(raw), flags=re.I)
    return " ".join(s.split()).strip(" .?!,")


def _url(raw: str, text: str) -> str | None:
    for tok in re.findall(r"\S+", raw):
        u = browsers.normalize_url(tok.strip(".,;!?()[]\"'"))
        if u:
            return u
    for site, url in browsers.SITES.items():
        if re.search(rf"\b{site}\b", text) and not re.search(rf"\b(on|in) {site}\b", text):
            return url
    return None


# ------------------------------------------------------------------ Thor
def parse_click(raw: str, text: str, quoted: list[str]) -> dict:
    """'click "Save" in notepad' / 'click on Insert tab' / 'click at 500,300' -> name/xy + target window."""
    rest = norm(re.sub(r'["“].+?["”]', " ", raw))
    m = re.search(r"\bat\s+\(?\s*(\d{1,5})\s*[, ]\s*(\d{1,5})\s*\)?", raw)
    if m:
        return {"xy": (int(m.group(1)), int(m.group(2))), "target": window_target(rest.split(" at ")[-1])}
    if quoted:
        return {"name": quoted[0], "target": window_target(rest)}
    m = re.search(r"\b(?:click|tap|press|dabao|daba)\b\s+(?:on\s+)?(?:the\s+)?(.+?)(?:\s+(?:button|menu|link|"
                  r"item|option|icon|tab))?(?:\s+(?:in|on|par|pe)\s+(.+))?$", text)
    if not m:
        return {}
    target = " ".join(w for w in (m.group(2) or "").split() if w not in _GENERIC_TARGET) or None
    return {"name": m.group(1).strip(), "target": target}


def parse_format(text: str) -> dict:
    return {"styles": [s for s in ("bold", "italic", "underline") if re.search(rf"\b{s}\b", text)]}


def parse_select(text: str) -> dict:
    for what in ("all", "line", "word", "paragraph", "column", "row"):
        if re.search(rf"\b{what}\b", text):
            return {"what": what}
    return {"what": "all" if re.search(r"\b(everything|sab|poora)\b", text) else None}


_GENERIC_TARGET = {"chat", "box", "field", "window", "app", "input", "textbox", "prompt", "page", "the", "my",
                   "ke", "ki", "me", "mein", "andar", "message", "email", "mail"}


# ---- 'write meeting at 5 pm in notepad' - spoken commands have no quotes and no ':'
_TEXT_APP = (r"(?:note ?pad(?:\+\+| plus plus)?|ms word|microsoft word|word ?pad|word|excel|power ?point|one ?note|outlook|"
             r"gmail|whats ?app|telegram|teams|slack|discord|vs ?code|visual studio code|cursor|chrome|edge|firefox|brave|"
             r"sticky notes|notion|obsidian|chat ?gpt|claude|gemini)")
_APP_TAIL = r"(?:\s+(?:chat|window|app|document|file|page|box))?"
_ME = r"(?:me|mein|main|pe|par)"
_WRITE_END = r"(?:likho|likh (?:do|de|dena|dijiye)|likhna|likhdo|(?:type|write) (?:karo|kar do|kardo|kar de|karna|kar dena))"
_WRITE = rf"(?:{_WRITE_END}|type|write(?: down)?)"
_NAMES = "|".join(re.escape(a) for k, v in ROSTER.items() for a in {k.replace("_", " "), norm(v.name), *v.aliases})
_LEAD = re.compile(rf"^(?:(?:hey|ok|okay|please|avengers?|{_NAMES}|can you|could you|zara|jara)\b[\s,]*)+", re.I)
_VERB_LAST = re.compile(rf"^(?P<body>.+?)[\s,]+{_WRITE_END}$", re.I)
_VERB_FIRST = re.compile(rf"^(?P<pre>.*?)\b{_WRITE}\b[\s,]+(?P<body>.+)$", re.I)
_PRE_APP = re.compile(rf"^(?:(?:open|in|on)\s+(?:the\s+|my\s+)?(?P<a>{_TEXT_APP}){_APP_TAIL}"
                      rf"|(?P<b>{_TEXT_APP}){_APP_TAIL}\s+(?:{_ME}|kholo|khol kar|khol ke))(?:\s+(?:and|aur))?[\s,]*$", re.I)
_APP_FIRST = re.compile(rf"^(?:(?:in|into|on)\s+(?:the\s+|my\s+|a new\s+)?(?P<a>{_TEXT_APP}){_APP_TAIL}"
                        rf"|(?P<b>{_TEXT_APP}){_APP_TAIL}\s+{_ME})[\s,]+(?P<body>.+)$", re.I)
_APP_LAST = re.compile(rf"^(?P<body>.+?)[\s,]+(?:(?:in|into|on)\s+(?:the\s+|my\s+|a new\s+)?(?P<a>{_TEXT_APP}){_APP_TAIL}"
                       rf"|(?P<b>{_TEXT_APP}){_APP_TAIL}\s+{_ME})$", re.I)
# '... in notepad yaar?' - small talk after the app or the verb is not part of the text
_SMALL_TALK = re.compile(rf"(\b(?:in|into|on)\s+{_TEXT_APP}|\b{_WRITE_END})[\s,]+(?:yaar|na|jaldi|bhai)[?!]*$", re.I)
_SOME_FIELD = re.compile(r"\b(?:in|into|inside|on)\s+(?:the\s+|my\s+)?(?:\w+\s+){0,3}(?:box|field|bar|cell|textbox)$", re.I)
_SOME_PLACE = re.compile(rf"\b(?:in|into|inside|on)\s+(?:\w+\s+){{0,2}}(\w+)$|^\w+\s+(?:me|mein)\b", re.I)
_WHEN = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "morning", "afternoon", "evening",
         "night", "week", "weekend", "month", "minutes", "hours", "days", "time"}
# a description of the text, not the text itself: 'write an email to my boss', 'type something in word', 'write in notepad'
_NOT_THE_TEXT = re.compile(rf"^(?:(?:a|an|the|my|ek|some|new)\s+)*(?:e-?mails?|mails?|messages?|letters?|notes?|replies|reply|"
                           rf"essays?|poems?|stor(?:y|ies)|code|text|something|anything|kuch|this|that|it|ye|yeh|isko|usko)\b"
                           rf"|^(?:(?:in|into|on)\s+)?{_TEXT_APP}(?:\s+{_ME})?$", re.I)


_COLON = re.compile(r"(?<!\d):(?![\\/])|:(?![\d\\/])")          # not the ':' of 5:30, C:\ or https://


def _spoken_draft(raw: str) -> tuple[str, str | None] | None:
    """(text, app or None) of a typing command without quotes. None = not clear enough, so Thor asks as before."""
    s = _LEAD.sub("", " ".join(raw.split()).rstrip(" .,"))
    s = re.sub(r"[\s,]+please[?!]*$", "", s, flags=re.I)
    s = _SMALL_TALK.sub(r"\1", s)
    app, m = None, _VERB_LAST.match(s)
    if not m:
        m = _VERB_FIRST.match(s)
        if not m:
            return None
        if m["pre"].strip(" ,"):
            p = _PRE_APP.match(m["pre"].strip())
            if not p:
                return None
            app = p["a"] or p["b"]
    body = m["body"]
    if not app:
        m = _APP_FIRST.match(body) or _APP_LAST.match(body)
        if m:
            app, body = m["a"] or m["b"], m["body"]
    if not app:
        place = _SOME_PLACE.search(body)                    # 'in <something we do not know>': an app, or the text?
        if place and (place[1] or "").lower() not in _WHEN:
            return None
    if re.search(r"^(?:mat|nahi|nahin|nhi|na)\b|\b(?:mat|nahi|nahin|nhi|na|aur|and)$", body, re.I):
        return None                                         # 'notepad me kuch mat likho', '<do this> aur notepad me likho'
    said = re.sub(r"^(?:(?:a |the )?(?:note|message|text) (?:saying|that says)|saying|ki|that)\s+", "", body, flags=re.I)
    if said == body and _NOT_THE_TEXT.match(body) or _SOME_FIELD.search(body):
        return None
    return said.strip(" ,"), app.lower() if app else None


def dictation(raw: str) -> tuple[str, str] | None:
    """('spoken', text) / ('marked', the command without its quoted or ':' text) when the words are clearly something to
    TYPE, so 'write shutdown the pc in notepad' is never taken as a shutdown. None = not clearly dictation."""
    colon = _COLON.search(raw)
    if re.search(r'["“].+?["”]', raw):
        return "marked", re.sub(r'["“].+?["”]', " ", raw)
    if colon:
        return "marked", raw[:colon.start()]
    got = _spoken_draft(raw)
    if not got or (got[1] is None and re.search(r"\b(?:and|aur)\b", got[0], re.I)):
        return None                                         # 'write hello in notepad and shutdown the pc' = two wishes
    return "spoken", got[0]


def parse_draft(raw: str) -> dict:
    """text = first quoted string (or after ':', or the plain spoken words), field = second quoted string,
    target = app words after in/into."""
    quoted = [q for q in re.findall(r'["“](.+?)["”]', raw)] or \
             re.findall(r"(?<!\w)'(.+?)'(?!\w)", raw)
    text = quoted[0] if quoted else None
    field = quoted[1] if len(quoted) > 1 else None
    rest = re.sub(r'["“].+?["”]', " ", raw)
    colon = _COLON.search(raw)
    if text is None and colon:
        rest, text = raw[:colon.start()], raw[colon.end():].strip()
    send_keys = ("ctrl", "enter") if re.search(r"\b(email|mail|outlook)\b", norm(raw)) else ("enter",)
    if text is None and (spoken := _spoken_draft(raw)):
        return {"text": spoken[0], "target": spoken[1], "field": None, "send_keys": send_keys}
    n = norm(rest)
    target = None
    # the LAST "in/into ..." names the app: 'type "x" in the "Search" box in notepad' -> notepad
    m = re.search(r".*\b(?:in|into|inside|on)\s+(.+)$", n) or re.search(r"^(?:\w+\s+)?(.+?)\s+(?:me|mein)\b", n)
    if m:
        words = [w for w in m.group(1).split() if w not in _GENERIC_TARGET and
                 w not in ("type", "write", "likho", "likh", "draft", "compose", "paste", "in", "into")]
        target = " ".join(words) or None
    return {"text": text, "target": target, "field": field, "send_keys": send_keys}


def window_target(text: str) -> str | None:
    """'... in notepad' / '... word me' -> 'notepad' / 'word' (None = active window)."""
    m = re.search(r"\b(?:in|on|par|pe)\s+(.+)$", text) or re.search(r"(.+?)\s+(?:me|mein)\b", text)
    if not m:
        return None
    words = [w for w in m.group(1).split() if w not in _GENERIC_TARGET]
    return " ".join(words) or None


# ------------------------------------------------------------------ cut / copy / paste (text AND files)
KNOWN_FOLDERS = {"downloads": "Downloads", "download": "Downloads", "desktop": "Desktop", "documents": "Documents",
                 "pictures": "Pictures", "photos": "Pictures", "videos": "Videos", "music": "Music"}
_EDIT_VERB = re.compile(r"\b(copy|cut|paste|chipka\w*|undo|redo|clipboard|move)\b")
_FILE_HINT = re.compile(r"\b(files?|folders?|" + "|".join(KNOWN_FOLDERS) + r")\b")
_FILE_NAME = re.compile(r"(?<![\\/:\w.])([\w\-()]+(?:\.[\w\-()]+)*\.[A-Za-z0-9]{1,5})(?![\w\\/])")
_DRIVE = re.compile(r"\b([d-z])\s*(?:drive|:)", re.I)
_EDIT_STOP = {"copy", "cut", "paste", "karo", "kar", "do", "de", "please", "text", "sab", "all", "pura", "poora",
              "everything", "selected", "selection", "this", "it", "ye", "yeh", "isko", "chipkao", "chipka"}


def _mentions(raw: str, paths: list[str]) -> list[tuple[int, str, str]]:
    """Ordered (position, kind, value) of every place named: absolute paths, known folders, other drives."""
    low, out = raw.lower(), []
    for p in paths:
        i = raw.find(p)
        out.append((i if i >= 0 else 0, "path", p))
    masked = low
    for p in paths:
        masked = masked.replace(p.lower(), " " * len(p))
    for m in re.finditer(r"\b(" + "|".join(KNOWN_FOLDERS) + r")\b", masked):
        out.append((m.start(), "folder", KNOWN_FOLDERS[m.group(1)]))
    for m in _DRIVE.finditer(masked):
        out.append((m.start(), "drive", m.group(1).upper() + ":\\"))
    return sorted(out)


_PASTE_TOO = re.compile(r"\b(paste|chipka\w*|daal\w*|dal\w*|rakh\w*|put)\b")
_COPIED = re.compile(r"\b(copy|cut) (ki|kiya|kiye|kari|kia|kri|kiyi)\b|\bjo\b.*\b(copy|cut)\b|\b(copied|what i cut)\b")


def parse_edit(raw: str, text: str, paths: list[str]) -> tuple[str, dict] | None:
    """copy / cut / paste / move / undo / redo -> ('ui.edit', {...}) for text in a window, or
    ('file.copy' | 'file.move' | 'file.paste', {...}) for files and folders. None = not an edit command."""
    m = _EDIT_VERB.search(text)
    if not m:
        return None
    verb = m.group(1)
    if verb in ("copy", "cut") and _PASTE_TOO.search(text) and _COPIED.search(text):
        verb = "paste"                  # "jo files copy ki thi wo desktop me chipka do": the copy is in the past
    verb = "paste" if verb.startswith("chipka") else verb
    masked = raw
    for p in paths:
        masked = masked.replace(p, " ")
    names = [n for n in _FILE_NAME.findall(masked) if not re.fullmatch(r"\d+(\.\d+)+", n)]
    places = _mentions(raw, paths)
    filey = bool(paths or names or places or _FILE_HINT.search(text))
    if verb in ("undo", "redo"):
        return "ui.edit", {"op": verb, "target": _edit_target(text)}
    if verb == "clipboard" and not filey:
        return "ui.edit", {"op": "show_clipboard", "target": None}
    if not filey:
        if verb == "move":
            return None
        whole = bool(re.search(r"\b(all|sab|sabhi|pura|poora|everything|entire)\b", text))
        op = f"{verb}_all" if whole and verb in ("copy", "cut") else verb
        return "ui.edit", {"op": op, "target": _edit_target(text)}
    # ---- files: sources first, destination last ("copy X to Y", "X se Y me", "paste in Y")
    dest, from_folder, whole = None, None, []
    file_paths = [p for p in paths]
    if verb == "paste":
        dest = places[-1][2] if places else None
        return "file.paste", {"dest": dest}
    if len(places) >= 2:
        dest = places[-1][2]
        file_paths = [v for _i, k, v in places[:-1] if k == "path"]
        folders = [v for _i, k, v in places[:-1] if k == "folder"]
        if names:
            from_folder = folders[0] if folders else None   # "report.pdf from downloads to desktop"
        else:
            whole = folders                                 # "copy photos folder to d drive" = the folder itself
    elif len(places) == 1:
        _i, kind, val = places[0]
        w = re.escape(val.lower().rstrip(":\\"))
        is_from = kind != "path" and bool(re.search(rf"\b(from|se)\s+{w}\w*|\b{w}\w*(\s+drive)?\s+(se|from)\b", text))
        if kind == "path" and not names:
            file_paths = [val]                          # "copy C:\a\b.pdf" -> to the clipboard
        elif names and not is_from:
            dest = val                                  # "copy report.pdf to desktop"
        elif kind != "path":
            from_folder = val                           # "downloads se report.pdf copy karo" -> clipboard
    mode = "move" if verb in ("cut", "move") else "copy"
    return f"file.{mode}", {"sources": file_paths, "names": names, "folders": whole, "from": from_folder,
                            "dest": dest, "verb": verb}


def _edit_target(text: str) -> str | None:
    t = window_target(text)
    if not t:
        return None
    words = [w for w in t.split() if w not in _EDIT_STOP and not _EDIT_VERB.fullmatch(w)]
    return " ".join(words) or None


# ------------------------------------------------------------------ new folder
_MKDIR_STOP = {"new", "naya", "nayi", "ek", "a", "an", "the", "create", "make", "banao", "bana", "do", "de", "karo",
               "kar", "folder", "folders", "named", "called", "naam", "name", "ka", "ki", "ke", "se", "in", "on",
               "inside", "me", "mein", "par", "pe", "andar", "please", "hulk", "my", "mera", "mere"}
def parse_mkdir(raw: str, text: str, paths: list[str]) -> dict:
    quoted = [q for q in re.findall(r'["“](.+?)["”]', raw) if not re.match(r"^[A-Za-z]:[\\/]", q)]
    name = quoted[0] if quoted else None
    if not name:                                   # first word that isn't a command / place word, original case
        rest = raw
        for p in paths:
            rest = rest.replace(p, " ")
        for w in re.findall(r"[\w\-]+", rest):
            if w.lower() not in _MKDIR_STOP and w.lower() not in KNOWN_FOLDERS:
                name = w
                break
    parent = paths[-1] if paths else None
    if not parent:
        for w in text.split():
            if w in KNOWN_FOLDERS:
                parent = KNOWN_FOLDERS[w]; break
    return {"name": name, "parent": parent}


# ------------------------------------------------------------------ Hulk
def parse_rename(raw: str) -> tuple[dict | None, str | None]:
    quoted = [q for q in re.findall(r'["“](.+?)["”]', raw)
              if not re.match(r"^[A-Za-z]:[\\/]", q) and not re.match(r"^\*\.\w+$", q)]  # skip paths & globs
    t = norm(raw)
    ext = None
    m = re.search(r"\*\.(\w{1,6})\b", raw) or re.search(r"\bonly\s+\.?(\w{1,6})\s+files\b", t)
    if m:
        ext = m.group(1)
    spec = None
    if re.search(r"\breplace\b", t) and quoted:
        new = quoted[1] if len(quoted) > 1 else ("" if re.search(r"\bwith (nothing|blank|empty)\b", t) else None)
        spec = {"op": "replace", "old": quoted[0], "new": new} if new is not None else None
    elif re.search(r"\bprefix\b", t) and quoted:
        spec = {"op": "prefix", "text": quoted[0]}
    elif re.search(r"\bsuffix\b", t) and quoted:
        spec = {"op": "suffix", "text": quoted[0]}
    elif re.search(r"\b(lower ?case|small letters)\b", t):
        spec = {"op": "lower"}
    elif re.search(r"\b(upper ?case|capital letters)\b", t):
        spec = {"op": "upper"}
    elif re.search(r"\b(number|numbers|sequence|serial|numbered)\b", t):
        s = re.search(r"\bfrom (\d{1,6})\b", t)
        spec = {"op": "sequence", "base": quoted[0] if quoted else "file", "start": int(s.group(1)) if s else 1,
                "width": 3}
    return spec, ext
