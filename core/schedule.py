"""Doctor Strange's schedule: understands 'kal 5 baje meeting yaad dilana', keeps everything in one Excel file, knows what
is due. Nothing leaves this PC.

The Excel file is yours: type in it whenever you like. While it is open in Excel it cannot be written, so changes wait in
memory/schedule.json and go in once it is closed. That file also holds a copy of the rows, so the (big) Excel library is
only loaded when the Excel file has really changed."""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .paths import MEMORY_DIR, ROOT

BOOK = ROOT / "agents_output" / "My Schedule.xlsx"
STATE = MEMORY_DIR / "schedule.json"
OPEN, DONE, CANCELLED = "Open", "Done", "Cancelled"
LATE = timedelta(minutes=3)                       # noticed later than this = "missed" (app closed, laptop asleep)
RECENT = timedelta(minutes=15)                    # so long "ho gaya" / "10 min later" answers the last reminder
LOOK_BACK = timedelta(days=7)                     # older forgotten ones are not brought up again

# ------------------------------------------------------------------------------------------------ words -> time
_NUM = {w: n for n, ws in {1: "one ek", 2: "two do", 3: "three teen", 4: "four char chaar", 5: "five paanch panch", 6: "six chhe chhah che",
                           7: "seven saat", 8: "eight aath", 9: "nine nau", 10: "ten das", 11: "eleven gyarah gyara",
                           12: "twelve barah bara", 15: "fifteen pandrah", 20: "twenty bees", 30: "thirty tees", 45: "fortyfive"}.items()
        for w in ws.split()}
_N = r"(?:\d{1,3}|" + "|".join(sorted(_NUM, key=len, reverse=True)) + ")"
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAY = {"mon": 0, "monday": 0, "somvar": 0, "somwar": 0, "tue": 1, "tuesday": 1, "mangalvar": 1, "mangalwar": 1, "wed": 2, "wednesday": 2,
        "budhvar": 2, "budhwar": 2, "thursday": 3, "thu": 3, "guruvar": 3, "guruwar": 3, "friday": 4, "fri": 4, "shukravar": 4, "shukrawar": 4,
        "saturday": 5, "sat": 5, "shanivar": 5, "shaniwar": 5, "sunday": 6, "sun": 6, "ravivar": 6, "raviwar": 6, "itvar": 6, "itwar": 6}
_D = "(?:" + "|".join(sorted(_DAY, key=len, reverse=True)) + ")"
_MONTH = {m: i // 2 + 1 for i, m in enumerate("jan january feb february mar march apr april may may jun june jul july aug august "
                                              "sep september oct october nov november dec december".split())}
_M = "(?:" + "|".join(sorted(_MONTH, key=len, reverse=True)) + ")"
_PART = {"subah": "morning", "savere": "morning", "morning": "morning", "dopahar": "afternoon", "dopeher": "afternoon", "afternoon": "afternoon",
         "shaam": "evening", "sham": "evening", "evening": "evening", "raat": "night", "night": "night", "tonight": "night"}
_P = "(?:" + "|".join(_PART) + ")"
_DEFAULT = {"morning": 9, "afternoon": 14, "evening": 18, "night": 21}
_KO = r"(?:\s+(?:ko|me|mein|tak))?"


def _n(s: str) -> int:
    return int(s) if s.isdigit() else _NUM[s.lower()]


@dataclass
class When:
    day: date | None = None
    at: time | None = None
    repeat: str = ""                 # "" | Every day | Weekdays | Every Monday ...
    exact: datetime | None = None    # 'in 10 minutes'
    past: bool = False               # a time today that is already over


def parse_when(text: str, now: datetime) -> tuple[When, str]:
    """-> (when, the words that are left)"""
    weekday = False
    w, s = When(), " " + " ".join(text.split()) + " "

    def take(rx):
        nonlocal s
        m = re.search(r"(?<![\w:.])(?:" + rx + r")(?![\w:])", s, re.I)
        if m:
            s = s[:m.start()] + " " + s[m.end():]
        return m
    half = r"(?P<half>half an?|aadh[ae]|adh[ae])"
    unit = r"(?P<u>minutes?|mins?|minat|ghant[ae]|hours?|hrs?)"
    amount = rf"(?:(?P<n>{_N})|{half}|(?P<odd>dedh|dhai)|(?P<a>an?))\s+{unit}"
    m = take(rf"(?:in|after)\s+{amount}") or take(rf"{amount}\s+(?:baad|bad|later|ke baad|me|mein|from now)")
    if m:
        size = .5 if m["half"] else {"dedh": 1.5, "dhai": 2.5}[m["odd"].lower()] if m["odd"] else 1 if m["a"] else _n(m["n"])
        minutes = size * (60 if m["u"][0].lower() in "gh" else 1)
        w.exact = (now + timedelta(minutes=minutes)).replace(microsecond=0)
        return w, " ".join(s.split())

    # ---- how often
    if take(r"(?:every|each) ?day|everyday|daily|roz(?:ana|aana)?|har (?:din|roz)"):
        w.repeat = "Every day"
    elif take(r"(?:every|on|har)? ?weekdays"):
        w.repeat = "Weekdays"
    else:
        m = take(rf"(?:every|each|har)\s+(?P<d>{_D}){_KO}")
        if m:
            w.repeat = "Every " + DAYS[_DAY[m["d"].lower()]]
    m = take(rf"(?:every|har)\s+(?P<p>{_P}){_KO}")
    part = _PART[m["p"].lower()] if m else None
    if m:
        w.repeat = w.repeat or "Every day"

    # ---- which day
    if not w.repeat:
        if take(r"day after tomorrow|parso[n]?" + _KO):
            w.day = now.date() + timedelta(days=2)
        elif take(r"tomorrow|kal" + _KO):
            w.day = now.date() + timedelta(days=1)
        elif m := (take(rf"(?:on\s+)?(?P<n>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m>{_M})(?:\s+(?P<y>20\d\d))?{_KO}") or
                   take(rf"(?:on\s+)?(?P<m>{_M})\s+(?P<n>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+(?P<y>20\d\d))?{_KO}") or
                   take(rf"(?:on\s+)?(?P<n>\d{{1,2}})[/-](?P<m>\d{{1,2}})(?:[/-](?P<y>20\d\d))?{_KO}") or
                   take(rf"(?P<n>\d{{1,2}}) (?:tareekh|tarikh){_KO}")):
            g = m.groupdict()
            month = now.month if not g.get("m") else int(g["m"]) if g["m"].isdigit() else _MONTH[g["m"].lower()]
            try:
                w.day = date(int(g.get("y") or now.year), month, int(g["n"]))
                if w.day < now.date() and not g.get("y"):
                    w.day = date(now.year + 1, month, w.day.day) if g.get("m") else \
                        (w.day.replace(day=1) + timedelta(days=32)).replace(day=w.day.day)
            except ValueError:
                w.day = None                                   # 31 February
        elif m := take(rf"(?:(?:on|this|next|is|agle)\s+)?(?P<d>{_D}){_KO}"):
            w.day = now.date() + timedelta(days=(_DAY[m["d"].lower()] - now.weekday()) % 7)
            if not (w.day - now.date()).days and re.match(r"\s*(?:next|agle)", m.group(0), re.I):
                w.day += timedelta(days=7)
            weekday = True                                     # said on that very day: today if the time is still to come
        elif take(r"today|aaj" + _KO):
            w.day = now.date()

    # ---- what time
    if not part:
        m = take(rf"(?:(?:in the|at|this|is)\s+)?(?P<p>{_P}){_KO}")
        part = _PART[m["p"].lower()] if m else None
        if m and m["p"].lower() == "tonight" and not w.repeat:
            w.day = w.day or now.date()
    hour = minute = None
    if m := take(r"(?:at\s+)?(?P<w>noon|midnight)"):
        hour, minute, part = (12, 0, "afternoon") if m["w"].lower() == "noon" else (12, 0, "night")
    elif m := take(rf"(?P<k>sadhe|saadhe|sava|sawa|savaa|paune|pone)\s+(?P<h>{_N})\s+baje{_KO}"):
        k, hour = m["k"].lower(), _n(m["h"])
        minute = 30 if k.startswith("sa") and "dh" in k else 15 if k[0] == "s" else 45
        hour -= k[0] == "p"
        hour = hour or 12
    elif m := (take(rf"(?:at\s+|by\s+)?(?P<h>\d{{1,2}})(?:[:.](?P<m>\d\d))?\s*(?P<ap>[ap])\.?\s?m\.?{_KO}") or
               take(rf"(?:at\s+|by\s+)?(?P<h>\d{{1,2}})(?P<m>\d\d)\s*(?P<ap>[ap])\.?\s?m\.?{_KO}") or
               take(rf"(?:at\s+)?(?P<h>{_N})(?:[:.](?P<m>\d\d))?\s*(?:baje|bajey|o'?clock)(?:\s+(?P<ap>[ap])\.?m\.?)?{_KO}") or
               take(rf"(?:at\s+|by\s+)?(?P<h>\d{{1,2}}):(?P<m>\d\d){_KO}") or
               take(r"(?:at|by)\s+(?P<h>\d{1,2})(?P<m>[0-5]\d)") or take(rf"(?:at|by)\s+(?P<h>{_N})")):
        g = m.groupdict()
        hour, minute = _n(g["h"]), int(g.get("m") or 0)
        if g.get("ap"):
            part = "am" if g["ap"].lower() == "a" else "pm"
    if hour is not None and (hour > 24 or minute > 59 or (part in ("am", "pm") and not 1 <= hour <= 12)):
        hour = None
    if hour is None and part in _DEFAULT:
        hour, minute, part = _DEFAULT[part], 0, "set"
    if hour is not None:
        late = 0                                               # 'raat 12 baje' belongs to the next day
        if hour == 24 or hour == 0:
            hour, late = 0, int(hour == 24)
        elif part == "am" or part == "morning":
            hour = 0 if hour == 12 and part == "am" else hour
        elif part in ("pm", "afternoon", "evening") and hour < 12:
            hour += 12
        elif part == "night":
            if hour == 12 or hour <= 4:
                hour, late = hour % 12, 1
            elif hour < 12:
                hour += 12
        elif part is None and 1 <= hour <= 12:                 # '5 baje': the next one that makes sense
            both = [time(hour % 12, minute), time(hour % 12 + 12, minute)]
            if (w.day is None or w.day == now.date()) and not w.repeat:
                left = [t for t in both if datetime.combine(now.date(), t) > now]
                hour = (next((t for t in left if t.hour >= 7), None) or next((t for t in both if 7 <= t.hour), both[1])).hour
            else:
                hour = next(t for t in both if 7 <= t.hour <= 18).hour
        w.at = time(hour, minute)
        if not w.repeat:
            named, w.day = w.day, w.day or now.date()
            if late:
                w.day += timedelta(days=1)
            if datetime.combine(w.day, w.at) <= now:
                if named is None or weekday:
                    w.day += timedelta(days=7 if weekday else 1)
                else:
                    w.past = True
    return w, " ".join(s.split())


# ------------------------------------------------------------------------------------------------ words -> wish
_CALL = re.compile(r"^\W*(?:(?:hey|ok|okay|avengers?|doctor strange|dr\.? strange|strange|please|zara|can you|could you)\b[\s,.]*)+", re.I)
_ADD = re.compile(r"\bremind (?:me|us)\b|\byaad rakh(?:na|iye|iyega|o)\b(?: rakhna)?|\bremember to\b|\byaad (?:dila\w*|dilwa\w*|kara\w*)(?: (?:do|dena|de|dijiye|dijiyega|na))?\b"
                  r"|\b(?:set|add|create|make|put)\b(?: (?:a|an|my|the|new|ek))* reminder\b(?: (?:for|to|about))?"
                  r"|\b(?:ka |ki |ke liye )?(?:ek )?reminder (?:laga\w*|set|add|bana\w*|daal\w*|dal\w*|rakh\w*)(?: (?:karo|kar do|kardo|do|dena|de))?\b"
                  r"|\b(?:mere |my )?schedule (?:me|mein) (?=.)|\b(?:to|in|on) my schedule\b", re.I)
_PUT = re.compile(r"\b(?:add|put|daal\w*|dal\w*|likh\w*|jod\w*|write)(?: (?:karo|kar do|do|dena|de))?\b", re.I)
_DONT = re.compile(r"\b(?:don'?t|dont|do not|never|mat|nahi) (?:remind|yaad)|\byaad (?:mat|nahi|na) |\breminder (?:mat|nahi)\b", re.I)
_OFF = re.compile(r"\b(?:cancel|hata\w*|remove|delete|nikaal\w*|nikal\w*)\b", re.I)
_OVER = re.compile(r"\b(?:ho ?ga?y[aie]e?|ho gya|ho chuk[aie]|kar li(?:ya|yi)?|kar diya|le li(?:ya|yi)?|khatam|is done|mark as done|done|finished|completed?)\b", re.I)
_SHOW = re.compile(r"\b(?:schedule|agenda|reminders?|time ?table)\b|\b(?:aaj|kal|today|tomorrow) (?:mujhe |mera |mere )?(?:kya|kaun\w*)(?: kya)? (?:kaam|karna|hai)\b"
                   r"|\bwhat(?:'?s| is| do i have) (?:next|on today|today|tomorrow|for today|planned)\b|\b(?:agla|next) (?:kaam|reminder|task)\b", re.I)
_SHOW_WORDS = set("show dikhao dikha do de batao bata what whats is s my mera meri mere mujhe me the all sab saare list kya hai he kaun sa kaunsa which have i "
                  "schedule agenda reminder reminders time table timetable aaj kal parso today tomorrow for on ka ki ke ko next agla kaam task of karna "
                  "planned day after open kholo week hafte is this please zara check karo dekho upcoming do".split()) | set(_DAY)
_FILLER = (r"(?:yaar|yar|na|jaldi|bhai|hey|zara|jara|to|that|about|of|for|at|on|by|ki|ko|ka|ke|ke liye|hai|he|mujhe|please|and|aur|me|mein|wala|wali|wale|the|my|mera|meri|it|ye|yeh|usko|isko|karo|kar do|do|na|"
           r"reminder|reminders|schedule|se|from)")

CURRENT = None                                     # the Book of Doctor Strange: lets 'gym ho gaya' be recognised


def parse(raw: str, named: bool = False) -> dict | None:
    """What is wanted from the schedule, or None. named = Doctor Strange was called by name."""
    s = _CALL.sub("", raw.strip()).strip(" .!?")
    if not s or _DONT.search(s) or re.search(r"[A-Za-z]:\\|\.(?:xlsx?|txt|pdf|docx?)\b|\bfiles?\b.*\b(?:delete|remove|hata)", s) and not _ADD.search(s):
        return None
    if re.search(r"\b(?:schedule|reminders?)\b.*\b(?:excel|sheet|file)\b.*\b(?:open|khol\w*)\b|\bopen (?:my |the )?schedule (?:excel|sheet|file)\b", s, re.I):
        return {"op": "open"}
    put = re.search(r"\bschedule\b", s, re.I) and _PUT.search(s)
    if CURRENT is not None and CURRENT.recent and datetime.now() - CURRENT.recent < RECENT:      # an answer to the reminder just shown
        if _OVER.search(s) and not re.search(r"\w", re.sub(r"(?i)\b(?:it|ye|yeh|vo|wo|is|i|am|haan|yes)\b", "", _OVER.sub(" ", s))):
            return {"op": "done", "raw": s}
        if re.fullmatch(rf"(?:remind me )?(?:{_N} (?:minutes?|mins?|minat) (?:later|baad|bad)|later|snooze|baad (?:me|mein)|(?:in|after) {_N} (?:minutes?|mins?))", s, re.I):
            return {"op": "later", "raw": s}
    if _ADD.search(s) and ("reminder" in s.lower() or "schedule" not in s.lower() or put):
        return {"op": "add", "raw": s}
    of_us = named or re.search(r"\b(?:schedule|reminders?|baje wal\w+|[ap]\.?m\.? wal\w+)\b", s, re.I)
    if _OFF.search(s) and (of_us or knows(s, _OFF)):
        return {"op": "cancel", "raw": s}
    if _OVER.search(s) and (of_us or knows(s, _OVER)):
        return {"op": "done", "raw": s}
    if _SHOW.search(s) and (named or set(re.findall(r"[a-z]+", s.lower())) <= _SHOW_WORDS) and \
            not re.search(r"\b(?:search|google|dhundo|dhundh|khojo)\b", s, re.I):
        return {"op": "show", "raw": s}
    return None


def has_time(s: str) -> bool:
    w = parse_when(s, datetime.now())[0]
    return bool(w.exact or w.at)


def knows(s: str, verb) -> bool:
    return CURRENT is not None and bool(CURRENT.matching(subject(s, verb), strict=True))


def subject(s: str, verb=None) -> str:
    """The task itself: without the command words, the time and little words at both ends."""
    for rx in (verb,) if verb else (_ADD, _PUT if re.search(r"\bschedule\b", s, re.I) else None):
        if rx:
            s = rx.sub(" ", s, count=1)
    s = re.sub(r"\s+", " ", s).strip(" ,.;:-!?")
    while True:
        cut = re.sub(rf"^{_FILLER}\b[\s,]*|[\s,]*(?<![\w']){_FILLER}$", "", s, flags=re.I).strip(" ,.;:-")
        if cut == s:
            return s
        s = cut


# ------------------------------------------------------------------------------------------------ the rows
@dataclass
class Item:
    what: str
    day: str = ""                                  # first day, ISO
    at: str = ""                                   # HH:MM
    repeat: str = ""
    status: str = OPEN
    done_on: str = ""                              # repeating: the last day that was ticked off
    note: str = ""

    @property
    def key(self):
        return f"{self.what.strip().lower()}|{self.day}|{self.at}|{self.repeat}"

    def on(self, d: date) -> datetime | None:
        """When it happens on day d, or None."""
        if not self.at or not self.day or d < date.fromisoformat(self.day):
            return None
        r = self.repeat
        hit = d.isoformat() == self.day if not r else r == "Every day" or (r == "Weekdays" and d.weekday() < 5) or r == "Every " + DAYS[d.weekday()]
        return datetime.combine(d, time.fromisoformat(self.at)) if hit else None

    def state(self, d: date, now: datetime) -> str:
        """done | cancelled | missed | open, on day d"""
        if self.status == CANCELLED:
            return "cancelled"
        if (self.status == DONE and not self.repeat) or (self.repeat and self.done_on and d.isoformat() <= self.done_on):
            return "done"
        t = self.on(d)
        return "missed" if t and t < now - LATE else "open"

    def next(self, now: datetime) -> datetime | None:
        if self.status != OPEN:
            return None
        if not self.repeat:
            t = self.on(date.fromisoformat(self.day)) if self.day else None
            return t if t and t > now else None
        for i in range(8):
            d = now.date() + timedelta(days=i)
            t = self.on(d)
            if t and t > now and self.state(d, now) != "done":
                return t
        first = date.fromisoformat(self.day)                   # starts later than this week
        return next((t for i in range(8) if (t := self.on(first + timedelta(days=i))) and t > now), None)


HEAD = ("What", "Date", "Time", "Repeat", "Status", "Last done", "Notes")


class Book:
    """All rows. Every method is thread-safe (the reminder clock and your commands use it at the same time)."""

    def __init__(self, path: Path = BOOK, state: Path = STATE):
        self.path, self.state_path, self.lock = Path(path), Path(state), threading.RLock()
        self.items: list[Item] = []
        self.pending: list = []                    # changes the open Excel file could not take yet
        self.fired: dict = {}                      # key -> ISO time of the last reminder shown
        self.snooze: dict = {}                     # key -> ISO time it comes back
        self.stamp, self.bad = None, []            # bad = Excel rows that could not be read
        self.recent: datetime | None = None        # when the last reminder was shown
        try:
            s = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.items = [Item(**i) for i in s["items"]]
            self.pending, self.fired, self.snooze = s.get("pending", []), s.get("fired", {}), s.get("snooze", {})
            self.stamp = tuple(s["stamp"]) if s.get("stamp") else None
        except (OSError, ValueError, KeyError, TypeError):
            pass

    # ---- files
    def _mark(self):
        try:
            st = self.path.stat()
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def remember(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"items": [asdict(i) for i in self.items], "pending": self.pending, "fired": self.fired,
                                   "snooze": self.snooze, "stamp": self.stamp}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def refresh(self) -> bool:
        """Takes over what you changed in Excel, and writes what could not be written before. -> True if rows changed"""
        with self.lock:
            mark = self._mark()
            changed = False
            if mark and mark != self.stamp:
                try:
                    items, bad = self._read()
                except PermissionError:
                    return False                               # being saved right now: next time
                except Exception:
                    self.bad = [("the file", "it could not be read")]
                    return False
                known, saved = {i.key for i in self.items}, datetime.fromtimestamp(mark[0] / 1e9).replace(microsecond=0)
                for i in items:                                # typed in after its time: not "missed"
                    if i.key not in known:
                        self.fired.setdefault(i.key, saved.isoformat())
                self.items, self.bad, self.stamp, changed = items, bad, mark, True
                for op in self.pending:
                    self._apply(self.items, op)
                self.remember()
            if self.pending:
                self._write()
            return changed

    def _read(self):
        from openpyxl import load_workbook
        wb = load_workbook(self.path, data_only=True)
        try:
            ws = wb["Schedule"] if "Schedule" in wb.sheetnames else wb.worksheets[0]
            col, top = self._columns(ws)
            items, bad = [], []
            for r in range(top + 1, ws.max_row + 1):
                v = {h: ws.cell(r, c).value for h, c in col.items()}
                if v.get("What") in (None, ""):
                    continue
                it, why = self._item(v)
                items.append(it) if it else bad.append((f"row {r}", why))
            return items, bad
        finally:
            wb.close()

    @staticmethod
    def _columns(ws):
        for r in range(1, min(ws.max_row, 12) + 1):
            row = {str(c.value).strip(): c.column for c in ws[r] if c.value is not None}
            if {"What", "Time"} <= set(row):
                return {h: row[h] for h in HEAD if h in row}, r
        raise ValueError("no heading row")

    @staticmethod
    def _item(v) -> tuple:
        """Excel cells -> Item; you may have typed '6 pm' or 'kal' as plain text."""
        now = datetime.now()
        d, t, rep = v.get("Date"), v.get("Time"), " ".join(str(v.get("Repeat") or "").split())
        if isinstance(t, datetime):
            t = t.time()
        elif isinstance(t, timedelta):
            t = (datetime.min + t).time()
        elif isinstance(t, (int, float)) and 0 <= t < 1:
            t = (datetime.min + timedelta(days=float(t))).time()
        elif isinstance(t, (int, float, str)):
            t = parse_when(f"at {t}", now)[0].at
        if not isinstance(t, time):
            return None, "the time is missing or unclear"
        if rep:
            w = parse_when(rep if re.match(r"(?i)every|har|roz|daily|weekdays", rep) else "every " + rep, now)[0]
            if not w.repeat:
                return None, f"I do not know the repeat '{rep}'"
            rep = w.repeat
        if isinstance(d, datetime):
            d = d.date()
        elif isinstance(d, str):
            d = parse_when(d.replace(".", "-"), now)[0].day
        if not isinstance(d, date):
            if not rep:
                return None, "the date is missing or unclear"
            d = date(2000, 1, 1)
        st = str(v.get("Status") or "").strip().lower()
        last = v.get("Last done")
        return Item(str(v["What"]).strip(), d.isoformat(), t.strftime("%H:%M"), rep,
                    DONE if st.startswith(("done", "ho g", "complete")) else CANCELLED if st.startswith("cancel") else OPEN,
                    last.date().isoformat() if isinstance(last, datetime) else "", str(v.get("Notes") or "")), ""

    @staticmethod
    def _apply(items, op):
        if op["op"] == "add":
            it = Item(**op["item"])
            if all(i.key != it.key or i.status != OPEN for i in items):
                items.append(it)
        else:
            for i in items:
                if i.key == op["key"] and i.status == OPEN:
                    for k, val in op["set"].items():
                        setattr(i, k, val)
                    break

    def _write(self) -> bool:
        """Puts the waiting changes into the Excel file; your own colours, columns and notes stay."""
        from openpyxl import load_workbook
        new = not self.path.exists()                           # first time, or you deleted it: all rows go in
        if not (self.pending or new):
            return True
        ops = [{"op": "add", "item": asdict(i)} for i in self.items] if new else self.pending
        try:
            wb = new_book() if new else load_workbook(self.path)
            ws = wb["Schedule"] if "Schedule" in wb.sheetnames else wb.worksheets[0]
            col, top = self._columns(ws)
            for op in ops:
                if op["op"] == "add":
                    r = top + 1
                    while ws.cell(r, col["What"]).value not in (None, ""):
                        r += 1
                    self._row(ws, col, r, op["item"])
                else:
                    for r in range(top + 1, ws.max_row + 1):
                        v = {h: ws.cell(r, c).value for h, c in col.items()}
                        it = self._item(v)[0] if v.get("What") not in (None, "") else None
                        if it and it.key == op["key"] and it.status == OPEN:
                            self._row(ws, col, r, op["set"])
                            break
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name("~schedule.tmp.xlsx")
            try:
                wb.save(tmp)
                os.replace(tmp, self.path)
            finally:
                wb.close()
                tmp.unlink(missing_ok=True)
        except OSError:                                        # open in Excel: kept in schedule.json, tried again later
            return False
        except Exception as e:                                 # a damaged file is left alone
            from .logger import get_log
            get_log().error("schedule file: %s: %s", type(e).__name__, e)
            self.bad = [("the file", "it could not be read")]
            return False
        self.pending, self.stamp = [], self._mark()
        self.remember()
        return True

    @staticmethod
    def _row(ws, col, r, vals):
        for name, h in (("what", "What"), ("day", "Date"), ("at", "Time"), ("repeat", "Repeat"), ("status", "Status"),
                        ("done_on", "Last done"), ("note", "Notes")):
            if name not in vals or h not in col:
                continue
            c, v = ws.cell(r, col[h]), vals[name]
            if name in ("day", "done_on"):
                c.value, c.number_format = date.fromisoformat(v) if v else None, "dd mmm yyyy"
            elif name == "at":
                c.value, c.number_format = time.fromisoformat(v), "hh:mm"
            else:
                c.value = v or None
                if isinstance(v, str) and v[:1] in "=+-@":
                    c.data_type = "s"                          # words, never a formula

    # ---- changes
    def change(self, op) -> bool:
        """-> False when Excel has the file open (the change is safe and follows later)."""
        with self.lock:
            self.refresh()
            self._apply(self.items, op)
            self.pending.append(op)
            self.remember()
            return self._write()

    def add(self, it: Item) -> bool:
        return self.change({"op": "add", "item": asdict(it)})

    def finish(self, it: Item, day: date | None = None) -> bool:
        with self.lock:
            self.snooze.pop(it.key, None)
            new = {"done_on": (day or date.today()).isoformat()} if it.repeat else {"status": DONE, "done_on": date.today().isoformat()}
            return self.change({"op": "set", "key": it.key, "set": new})

    def cancel(self, it: Item) -> bool:
        with self.lock:
            self.snooze.pop(it.key, None)
            return self.change({"op": "set", "key": it.key, "set": {"status": CANCELLED}})

    def later(self, it: Item, minutes=10, now=None):
        with self.lock:
            self.snooze[it.key] = ((now or datetime.now()) + timedelta(minutes=minutes)).replace(microsecond=0).isoformat()
            self.remember()

    # ---- questions
    def active(self, now=None) -> list[Item]:
        """Open items that still matter: coming, or not done in the last days."""
        now = now or datetime.now()
        return [i for i in self.items if i.status == OPEN and (i.repeat or i.next(now) or
                                                               (i.day and date.fromisoformat(i.day) >= (now - LOOK_BACK).date()))]

    def matching(self, words: str, now=None, strict=False) -> list[Item]:
        """Open items meant by 'meeting', '6 baje wala', 'call mom'. strict: every important word must be in the title."""
        now = now or datetime.now()
        w, rest = parse_when(words, now)
        said = {x for x in re.findall(r"\w+", subject(rest, _OFF).lower()) if len(x) > 1 and x not in ("wala", "wali", "wale", "baje", "the", "ki", "ka", "ko")}
        out = []
        for i in self.active(now):
            title = set(re.findall(r"\w+", i.what.lower()))
            hit = said & title
            if (said and (not hit or (strict and not said <= title))) or (strict and not said):
                continue
            if w.at and i.at and (time.fromisoformat(i.at).hour % 12, time.fromisoformat(i.at).minute) != (w.at.hour % 12, w.at.minute):
                continue
            if said or w.at:
                out.append(i)
        whole = [i for i in out if said and set(re.findall(r"\w+", i.what.lower())) <= said]
        return whole or out

    def of_day(self, d: date, now=None) -> list:
        """[(datetime, item, state)] in order of time"""
        now = now or datetime.now()
        rows = [(t, i, i.state(d, now)) for i in self.items if (t := i.on(d)) and not (i.status == CANCELLED and i.repeat)]
        return sorted(rows, key=lambda r: (r[0], r[1].what))

    def due(self, now=None) -> tuple[list, list]:
        """-> (due now, missed while the app was closed), as [(datetime, item)]. Each one is returned only once."""
        now, hit, missed = now or datetime.now(), [], []
        with self.lock:
            for i in self.items:
                if i.status != OPEN:
                    continue
                back = self.snooze.get(i.key)
                if back:
                    t = datetime.fromisoformat(back)
                    if t <= now:
                        del self.snooze[i.key]
                        (missed if now - t > LATE else hit).append((t, i))
                    continue
                days = range(1 if i.repeat else LOOK_BACK.days + 1)
                t = next((t for n in days if (t := i.on(now.date() - timedelta(days=n))) and t <= now), None)
                if not t or i.state(t.date(), now) == "done" or self.fired.get(i.key, "") >= t.isoformat():
                    continue
                self.fired[i.key] = t.isoformat()
                (missed if now - t > LATE else hit).append((t, i))
            if hit or missed:
                keys = {i.key for i in self.items if i.status == OPEN}
                self.fired = {k: v for k, v in self.fired.items() if k in keys}
                self.remember()
        return sorted(hit, key=lambda r: r[0]), sorted(missed, key=lambda r: r[0])

    def wait(self, now=None) -> float:
        """Seconds until something can be due (never more than a minute: you may edit the Excel file)."""
        now = now or datetime.now()
        nxt = [t for i in self.items if (t := i.next(now))] + [datetime.fromisoformat(v) for v in self.snooze.values()]
        return max(0.2, min([60.0] + [(t - now).total_seconds() for t in nxt]))


def new_book():
    """An empty schedule file with headings, choices for Repeat and Status, and a short explanation."""
    from openpyxl import Workbook
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    ws, tip = wb.active, wb.create_sheet("How to use")
    ws.title = "Schedule"
    ws["A1"], ws["A2"] = "My Schedule", "Write a new task in the next empty row. Save and close the file: Doctor Strange sees it within a minute."
    ws["A1"].font, ws["A2"].font = Font(name="Segoe UI", size=16, bold=True), Font(name="Segoe UI", size=10, color="5A5A66")
    for c, (h, w) in enumerate(zip(HEAD, (44, 15, 10, 18, 13, 15, 40)), 1):
        x = ws.cell(4, c, h)
        x.font, x.fill = Font(name="Segoe UI", bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0B5D45")
        x.alignment = Alignment(vertical="center")
        ws.column_dimensions["ABCDEFG"[c - 1]].width = w
    ws.row_dimensions[4].height = 22
    ws.freeze_panes, ws.sheet_view.showGridLines = "A5", False
    for col, choices in (("D", ["Every day", "Weekdays"] + [f"Every {d}" for d in DAYS]), ("E", [OPEN, DONE, CANCELLED])):
        v = DataValidation(type="list", formula1='"' + ",".join(choices) + '"', allow_blank=True)
        ws.add_data_validation(v)
        v.add(f"{col}5:{col}1000")
    for state, colour in ((DONE, "1E8E5A"), (CANCELLED, "9AA0A6")):
        ws.conditional_formatting.add("A5:G1000", FormulaRule(formula=[f'$E5="{state}"'], font=Font(color=colour, strike=state == CANCELLED)))
    for r, row in enumerate((("Column", "What to write", "Example"), ("What", "The task", "Call mom"), ("Date", "The day, or the first day if it repeats", "15-01-2027"),
                             ("Time", "When to remind you", "18:00"), ("Repeat", "Empty = once. Or choose from the list", "Every day"),
                             ("Status", "Open, Done or Cancelled", "Open"), ("Last done", "Filled in by Doctor Strange", ""), ("Notes", "Anything you like", "")), 1):
        for c, v in enumerate(row, 1):
            tip.cell(r, c, v).font = Font(name="Segoe UI", bold=r == 1)
    for c, w in zip("ABC", (14, 46, 18)):
        tip.column_dimensions[c].width = w
    return wb


class Clock:
    """Waits for the next reminder on its own small thread; asleep nearly all the time."""

    def __init__(self, book: Book, on_due, live=True):
        self.book, self.on_due, self._stop, self.wake = book, on_due, False, threading.Event()
        self.thread = threading.Thread(target=self._run, name="schedule-clock", daemon=True)

    def start(self):
        self.thread.start()

    def _run(self):
        from .logger import get_log
        while not self._stop:
            self.wake.clear()
            try:
                self.book.refresh()
                now, missed = self.book.due()
                if now or missed:
                    self.on_due(now, missed)
            except Exception as e:                             # one bad row must never end the reminders
                get_log().error("schedule clock: %s: %s", type(e).__name__, e)
            self.wake.wait(self.book.wait())

    def stop(self):
        self._stop = True
        self.wake.set()
