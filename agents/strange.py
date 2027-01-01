"""Doctor Strange - your schedule and reminders (core/schedule.py keeps them in one Excel file on this PC)."""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta

from core import schedule as sc
from core.types import Context, Decision, Result

from .base import Agent

HELP = ("I keep your schedule and remind you. Try: 'remind me to call mom at 6 pm', 'kal 5 baje meeting yaad dilana', "
        "'roz 9 baje dawai yaad dilana', 'aaj ka schedule dikhao', 'meeting ho gayi', '6 baje wala cancel karo'.")
EXCEL = ("excel", "Open Excel", "report", "Doctor Strange, open my schedule file")


def clock(t) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def day_name(d: date, today: date) -> str:
    gap = (d - today).days
    return {0: "today", 1: "tomorrow", -1: "yesterday"}.get(gap) or \
        (f"on {sc.DAYS[d.weekday()]}" if 1 < gap < 7 else f"on {d.day} {d:%B}" + (f" {d.year}" if d.year != today.year else ""))


def gap(t: datetime, now: datetime) -> str:
    m = max(0, round((t - now).total_seconds() / 60))
    return "now" if m < 1 else f"in {m} min" if m < 60 else f"in {m // 60} h {m % 60} min" if m % 60 else f"in {m // 60} h"


def when_text(it: sc.Item, now: datetime) -> str:
    t = datetime.fromisoformat(f"{it.day}T{it.at}")
    first = f", from {day_name(t.date(), now.date()).removeprefix('on ')}" if it.repeat and t.date() > now.date() + timedelta(days=7) else ""
    return f"{it.repeat.lower().replace('weekdays', 'on weekdays')} at {clock(t)}{first}" if it.repeat else f"{day_name(t.date(), now.date())} at {clock(t)}"


def _title(d: date, today: date) -> str:
    word = {0: "Today, ", 1: "Tomorrow, "}.get((d - today).days, "")
    return f"{word}{sc.DAYS[d.weekday()]} {d.day} {d:%B}"


def day_card(book: sc.Book, d: date, now: datetime) -> dict:
    rows = book.of_day(d, now)
    live = [r for r in rows if r[2] != "cancelled"]
    done = sum(r[2] == "done" for r in live)
    nxt = next((r for r in live if r[2] == "open"), None)
    card = {"agent": "strange", "title": _title(d, now.date()), "kind": "agenda", "buttons": [EXCEL], "rows": []}
    for t, it, state in rows:
        mark = "next" if nxt and it is nxt[1] and d == now.date() else state
        value = gap(t, now) if mark == "next" else "missed" if state == "missed" else it.repeat.lower() if it.repeat else ""
        card["rows"].append({"time": clock(t), "name": it.what, "value": value, "state": mark})
    if not live:
        card["headline"] = "Nothing planned"
    elif nxt is None:
        card["headline"] = "All done" if done == len(live) else "Nothing more to come"
    elif d == now.date():
        card["headline"] = f"Next: {nxt[1].what} {gap(nxt[0], now)}"
    else:
        card["headline"] = f"{len(live)} thing{'s' * (len(live) != 1)} planned"
    if live and d <= now.date():
        card.update(meter=done / len(live), meter_text=f"{done} of {len(live)} done")
    return card


def coming_card(book: sc.Book, now: datetime) -> dict:
    rows = sorted(((t, i) for i in book.items if (t := i.next(now))), key=lambda r: r[0])
    return {"agent": "strange", "title": "Coming up", "kind": "agenda", "buttons": [EXCEL],
            "headline": f"{len(rows)} reminder{'s' * (len(rows) != 1)}" if rows else "Nothing planned",
            "rows": [{"time": clock(t), "name": i.what, "state": "next" if n == 0 else "open",
                      "value": i.repeat.lower() if i.repeat else day_name(t.date(), now.date()).removeprefix("on ")} for n, (t, i) in enumerate(rows[:60])]}


def reminder_card(now_due: list, missed: list, now: datetime) -> dict:
    """The card that comes by itself. missed = the app was closed or the laptop slept."""
    every = missed + now_due
    card = {"agent": "strange", "remind": True, "stay": 600, "data": [i.key for _t, i in every],
            "buttons": [("done", "Done", "done"), ("later", "10 min later", "later")]}
    if len(every) == 1:
        t, it = every[0]
        late = f"  ·  missed, it was {day_name(t.date(), now.date())}" if missed else ""
        return {**card, "title": "Reminder", "headline": it.what, "sub": clock(t) + (f"  ·  {it.repeat.lower()}" if it.repeat else "") + late,
                "say": f"You missed a reminder: {it.what}." if missed else f"Reminder: {it.what}."}
    return {**card, "title": "Reminders", "kind": "agenda", "headline": f"You missed {len(missed)}" if missed and not now_due else f"{len(every)} reminders",
            "rows": [{"time": clock(t), "name": i.what, "state": "missed" if (t, i) in missed else "next",
                      "value": "" if t.date() == now.date() else day_name(t.date(), now.date()).removeprefix("on ")} for t, i in every],
            "say": f"You have {len(every)} reminders: " + ", ".join(i.what for _t, i in every[:3]) + "."}


class Strange(Agent):
    key = "strange"

    def __init__(self, book: sc.Book | None = None, opener=None, now=datetime.now):
        self._book, self._open, self.now = book, opener or os.startfile, now
        self.asked: tuple = ((), None)             # keys and time of the last reminder shown: "done" / "10 min later"
        self.clock = None

    @property
    def book(self) -> sc.Book:
        if self._book is None:                     # not before it is needed
            self._book = sc.Book()
        return self._book

    def describe(self, d, ctx):
        return {"add": "Adding it to your schedule", "show": "Opening your schedule", "done": "Ticking it off",
                "cancel": "Cancelling it", "later": "Later, then", "open": "Opening your schedule file"}.get(d.args.get("op"), "Standing by")

    def execute(self, d: Decision, ctx: Context) -> Result:
        do = {"add": self._add, "show": self._show, "done": self._done, "cancel": self._cancel, "open": self._file, "later": self._later}.get(d.args.get("op"))
        if do is None:
            return Result(True, HELP)
        self.book.refresh()
        return do(d.args.get("raw", ""), ctx)

    @staticmethod
    def _card(ctx, card) -> bool:
        send = getattr(ctx, "events", None)
        return bool(send and send("card", card=card))

    @staticmethod
    def _ask(ctx, question) -> str:
        try:
            return (ctx.io.ask(question) or "").strip()
        except (EOFError, KeyboardInterrupt):
            return ""

    def _saved(self, ok) -> str:
        if not ok and self.book.bad:
            return " Your Excel file could not be read, so I keep it here until it can."
        return "" if ok else " Your Excel file is open, so it goes in there once you close it."

    # ------------------------------------------------------------------ add
    def _add(self, raw, ctx):
        now = self.now()
        w, rest = sc.parse_when(raw, now)
        what = sc.subject(rest)
        last = self.last(now)
        if not what and last and (w.exact or not (w.at or w.day)):           # '10 minute baad yaad dilana' right after a reminder
            return self.later(last, ctx, round((w.exact - now).total_seconds() / 60) if w.exact else 10)
        if not what:
            what = self._ask(ctx, "What should I remind you about?").strip(" .")
            if not what:
                return Result(True, "Nothing was added.")
        if w.past:
            return Result(True, f"{clock(w.at)} {day_name(w.day, now.date())} is already over, so nothing was added. Tell me another time.")
        if not (w.exact or w.at):
            said = self._answer(ctx, f"When should I remind you: {what}?")
            a = sc.parse_when(said, now)[0]
            if not a.exact and (w.repeat or w.day and w.day != now.date()):      # '9' for tomorrow is the morning, whatever the time is now
                a = sc.parse_when(said, datetime.combine(w.day or now.date(), datetime.min.time()))[0]
            if not (a.exact or a.at):
                return Result(True, "I did not get a time, so nothing was added.")
            if a.exact or not w.day and not w.repeat:
                a.repeat = a.repeat or w.repeat
                w = a
            else:
                w.at = a.at                                              # the day was already said
            if w.past or w.at and w.day and not w.repeat and datetime.combine(w.day, w.at) <= now:
                return Result(True, f"{clock(w.at)} {day_name(w.day, now.date())} is already over, so nothing was added. Tell me another time.")
        if w.exact:
            t = w.exact + timedelta(seconds=-w.exact.second % 60)        # whole minutes, never too early
            it = sc.Item(what[:1].upper() + what[1:], t.date().isoformat(), t.strftime("%H:%M"))
        else:
            first = w.day or now.date()
            if w.repeat and not w.day:
                it = sc.Item("", first.isoformat(), w.at.strftime("%H:%M"), w.repeat)
                first = (it.next(now) or now).date()                     # 'roz 9 baje' said at 10: starts tomorrow
            it = sc.Item(what[:1].upper() + what[1:], first.isoformat(), w.at.strftime("%H:%M"), w.repeat)
        said = when_text(it, now)
        if any(i.what.lower() == it.what.lower() and (i.at, i.repeat) == (it.at, it.repeat) and (i.repeat or i.day == it.day) for i in self.book.active(now)):
            return Result(True, f"{it.what} is already in your schedule, {said}.")
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would remind you {said}: {it.what}", simulated=True)
        ok = self.book.add(it)
        if self.clock:
            self.clock.wake.set()
        self._card(ctx, {"agent": "strange", "title": "Reminder set", "headline": it.what, "sub": said[:1].upper() + said[1:],
                         "say": f"I will remind you {said}.", "buttons": [EXCEL]})
        return Result(True, f"I will remind you {said}: {it.what}." + self._saved(ok))

    def _answer(self, ctx, question):
        a = self._ask(ctx, question)
        return f"at {a}" if a[:1].isdigit() and a.replace(":", "").isdigit() else a

    # ------------------------------------------------------------------ look
    def _show(self, raw, ctx):
        now = self.now()
        w, _rest = sc.parse_when(raw, now)
        low = raw.lower()
        if w.day is None and not any(x in low for x in ("today", "aaj", "next", "agla")) and \
                any(x in low for x in ("reminder", "all", "saare", "sab", "week", "hafte", "upcoming")):
            card = coming_card(self.book, now)
        else:
            card = day_card(self.book, w.day or now.date(), now)
        if self.book.bad:
            card["foot"] = f"Not clear in Excel: {self.book.bad[0][0]}" + (f" and {len(self.book.bad) - 1} more" if len(self.book.bad) > 1 else "")
        rows = card["rows"]
        say = card["headline"].rstrip(".") + "."
        self._card(ctx, {**card, "say": say})
        bad = "".join(f"\nIn Excel, {where}: {why}." for where, why in self.book.bad[:3])
        return Result(True, "\n".join([f"{card['title']}: {say}"] + [f"{r['time']}  {r['name']}" + (f"  ({r['value'] or r['state']})" if r["value"] or r["state"] != "open" else "")
                                                                      for r in rows[:12]]) + bad)

    def _file(self, _raw, ctx):
        p = self.book.path
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would open {p}", simulated=True)
        if not p.exists():
            self.book._write()
        self._open(str(p))
        return Result(True, "Opening your schedule file. Save and close it when you are done.")

    # ------------------------------------------------------------------ tick off / cancel
    def last(self, now):
        keys, t = self.asked
        return [i for i in self.book.items if i.key in keys] if t and now - t < timedelta(minutes=15) else []

    def _which(self, raw, ctx, verb):
        """The item that is meant -> (item, None) or (None, why not)"""
        now = self.now()
        w, rest = sc.parse_when(raw, now)
        subject = sc.subject(rest, verb)
        shown = [i for i in self.last(now) if i.status == sc.OPEN]
        if verb is sc._OVER and not subject.strip() and not w.at and len(shown) == 1:
            return shown[0], None
        hits = self.book.matching(verb.sub(" ", raw, count=1), now)
        if w.day:
            hits = [i for i in hits if i.on(w.day)] or hits
        if not subject.strip() and not w.at:
            hits = verb is sc._OVER and shown or self.book.active(now)
        if not hits:
            return None, "I found nothing like that in your schedule. Nothing was changed."
        if len(hits) == 1 and (subject.strip() or w.at):
            return hits[0], None
        hits = sorted(hits, key=lambda i: str(i.next(now) or "9"))[:8]
        from .jarvis import pick
        rows = [f"{n}. {i.what}, {when_text(i, now)}" for n, i in enumerate(hits, 1)]
        shown = self._card(ctx, {"agent": "strange", "title": "Which one?", "headline": f"{len(hits)} reminders", "sub": "Say the number, or click it", "ask": True,
                                 "rows": [{"name": i.what, "note": when_text(i, now)} for i in hits]})
        n = pick(self._ask(ctx, "\n".join(["Which one? Say the number.", *([] if shown else rows)])), [i.what for i in hits])
        return (hits[n], None) if n is not None else (None, "Nothing was changed.")

    def _done(self, raw, ctx):
        it, why = self._which(raw, ctx, sc._OVER)
        if it is None:
            return Result(True, why)
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would tick off {it.what}", simulated=True)
        ok = self.book.finish(it, self.now().date())
        self._card(ctx, {**day_card(self.book, self.now().date(), self.now()), "settles": [it.key], "say": f"Well done. {it.what} is ticked off."})
        return Result(True, f"Done: {it.what}." + self._saved(ok))

    def _cancel(self, raw, ctx):
        it, why = self._which(raw, ctx, sc._OFF)
        if it is None:
            return Result(True, why)
        said = when_text(it, self.now())
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would cancel {it.what}", simulated=True)
        ok = self.book.cancel(it)
        self._card(ctx, {"agent": "strange", "title": "Cancelled", "headline": it.what, "sub": f"It was {said}", "buttons": [EXCEL], "settles": [it.key],
                         "say": f"Cancelled: {it.what}."})
        return Result(True, f"Cancelled: {it.what}, {said}." + self._saved(ok))

    # ------------------------------------------------------------------ reminders
    def remind(self, now_due, missed) -> dict:
        now = self.now()
        card = reminder_card(now_due, missed, now)
        self.asked, self.book.recent = (tuple(card["data"]), now), now
        return card

    def _later(self, raw, ctx):
        now = self.now()
        items = self.last(now)
        w, _rest = sc.parse_when(raw, now)
        return self.later(items, ctx, max(1, round((w.exact - now).total_seconds() / 60)) if w.exact else 10) if items else \
            Result(True, "There is no reminder to move.")

    def later(self, items, ctx=None, minutes=10):
        if ctx and not ctx.live:
            return Result(True, f"[DRY-RUN] would remind you again in {minutes} minutes", simulated=True)
        for i in items:
            self.book.later(i, minutes, self.now())
        if self.clock:
            self.clock.wake.set()
        said = f"I will remind you again in {minutes} minutes."
        if ctx:
            self._card(ctx, {"agent": "strange", "title": "Later", "headline": ", ".join(i.what for i in items[:3]), "sub": f"Again in {minutes} minutes",
                             "settles": [i.key for i in items], "say": said})
        return Result(True, said)

    def action(self, key, data, live=True) -> str:
        """A button on a reminder card. -> what happened"""
        items = [i for i in self.book.items if i.key in (data or []) and i.status == sc.OPEN]
        if not items:
            return "It is no longer in your schedule."
        if not live:
            return "[DRY-RUN] nothing was changed."
        if key == "later":
            return self.later(items).message
        for i in items:
            self.book.finish(i, self.now().date())
        return f"Done: {', '.join(i.what for i in items[:3])}."

    def start(self, on_due):
        sc.CURRENT = self.book
        self.clock = sc.Clock(self.book, on_due)
        self.clock.start()

    def stop(self):
        if self.clock:
            self.clock.stop()
