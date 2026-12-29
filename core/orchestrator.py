"""Avengers orchestrator: route -> guard -> announce -> execute -> report. All failures flow back through Avengers.

Phase 3 additions (CLI behaviour unchanged):
  * structured events (start / result / draft) for the HUD and text-to-speech via ctx.events
  * MIC SAFETY: a power/delete command that arrived by VOICE is refused below the confidence floor, and even
    above it needs a second explicit confirmation (HUD click, typed, or a high-confidence spoken
    "confirm <action>"). 'Send' / 'Bhej do' by voice needs the same confidence floor.

Fallback model (optional): when the router returns 'core.unknown' - or matched a rule but is UNSURE (Decision.unsure,
see router.doubt) - the local LLM (core/fallback_llm.py) rewrites the request as one plain command, which is routed
AGAIN and then takes exactly the same path as a typed command (every gate below still applies). A guessed action
additionally needs a yes/no first, unless it only reads. When the model agrees with an unsure rule match, it runs
as a normal command; when the model is missing or fails, the rule match runs exactly as before.
"""
from __future__ import annotations

import re

from . import router, safety
from .logger import get_log
from .roster import ROSTER
from .sysctl import Unavailable
from .text import CONFIRM_WORDS
from .types import Context, Decision, Result

_CLAUSE_SPLIT = re.compile(r"\s+(?:and then|then|phir|uske baad|after that|,\s*after that)\s+", re.I)
VOICE_DANGER_MIN = 0.75  # default; overridable via config voice.danger_min_confidence
# A guessed command runs without the extra yes/no only when it just reads / shows something.
GUESS_NO_CONFIRM = frozenset({"sys.status", "core.help", "ui.inspect", "safety.check", "intel.search", "os.apps",
                              "core.assemble"})
_NOT_AN_ACTION = ("core.unknown", "core.noop", "core.refuse", "core.wake")


def classifier_decision(clf, clause: str, d: Decision, lang: str, gate=None):
    """The tiny intent classifier's view of a request the rules didn't know (core.unknown) or weren't sure of.
    -> (Decision, guess) when it is sure, (None, guess-or-None) when not (then the LLM / the rule decision stands).
    Pure: no I/O. Its command is routed again here, so every gate in _dispatch still applies; a different action
    than the rules' becomes a guess (yes/no first, unless it only reads)."""
    try:
        g = clf.decide(clause, lang)
    except Exception as e:                       # a broken model file must never break the command loop
        get_log().error("intent classifier: %s: %s", type(e).__name__, e)
        return None, None
    if g is None:
        return None, None
    why = f"classifier {g.intent} {g.confidence:.2f}"
    if g.kind == "reply":
        return Decision("avengers", "core.chat", why, {"reply": g.reply, "language": lang}), g
    cmd = g.command
    if gate is not None and (gate.is_send(cmd) or gate.is_discard(cmd)):        # it can never press Send
        return None, g
    r = router.route(cmd)
    wanted = clf.meta["intents"][g.intent].get("actions") or []
    if r.action in _NOT_AN_ACTION or r.action.endswith(".generic") or (wanted and r.action not in wanted):
        return None, g
    if (r.action, r.args) == (d.action, d.args):
        return Decision(d.agent, d.action, d.reason + " (classifier agrees)", d.args, d.note, d.explicit_agent), g
    note = f'understood as "{cmd}"' + (f"; {r.note}" if r.note else "")
    return Decision(r.agent, r.action, why, r.args, note, r.explicit_agent, cmd), g


def _danger_word(action: str) -> str | None:
    if action.startswith("power."):
        return action.split(".")[1]          # shutdown / restart / sleep
    if action.startswith("delete."):
        return "delete"
    return None


class Orchestrator:
    def __init__(self, ctx: Context, agents: dict, fallback=None):
        self.ctx, self.agents, self.log = ctx, agents, get_log()
        self.fallback = fallback          # core.fallback_llm.FallbackLLM or None (lazy: costs nothing until used)
        self.classifier = None            # core.intent_clf.IntentClassifier or None (main.py; ~5 MB, loads on first use)
        self.learn = False                # main.py turns this on (config "learn", default true); tests stay off
        self.learn_file = None            # None = logs/learn.jsonl
        self._clause = None

    # ------------------------------------------------------------------ helpers
    def emit(self, kind: str, **data) -> None:
        if self.ctx.events:
            try:
                self.ctx.events(kind, **data)
            except Exception as e:  # a HUD/TTS problem must never break a command
                self.log.error("event %s failed: %s", kind, e)

    def _min_conf(self) -> float:
        return float(self.ctx.cfg.get("voice", {}).get("danger_min_confidence", VOICE_DANGER_MIN))

    def _fail(self, source_agent: str, problem: str, safety_block: bool = False) -> Result:
        io = self.ctx.io
        if safety_block:
            problem = f"{ROSTER['captain'].name} BLOCKED - {problem}"
        io.say(f"{ROSTER['avengers'].catchphrase} -> Handling failure from {ROSTER[source_agent].name}")
        r = self.agents["avengers"].report(source_agent, problem)
        io.say(f"-> {r.message}")
        self.emit("result", agent="avengers", ok=False, message=r.message, source_agent=source_agent)
        return r

    # ------------------------------------------------------------------ public
    def handle(self, text: str) -> list[Result]:
        text = (text or "").strip()
        if not text:
            return []
        gate, io = self.ctx.gate, self.ctx.io

        # Draft gate comes first: 'Send' / 'Bhej do' only ever means "send the pending draft".
        if gate.is_send(text):
            if self.ctx.source == "voice" and self.ctx.confidence < self._min_conf():
                return [self._fail("thor", f"heard 'send' only {self.ctx.confidence:.0%} clearly - not sending. "
                                           f"Say it again, click Send on the HUD, or type it", safety_block=True)]
            self.emit("start", agent="thor", catchphrase=ROSTER["thor"].catchphrase, plan="Confirming send")
            try:
                r = gate.confirm(text)
            except Exception as e:  # window changed / login screen / etc. -> handled by Avengers, NOT sent
                self.log.error("draft send failed: %s: %s", type(e).__name__, e)
                return [self._fail("thor", f"{e} (the draft was NOT sent)", isinstance(e, safety.SafetyViolation))]
            self.log.info("draft send -> %s", r.message)
            io.say(f"{ROSTER['thor'].catchphrase} -> Confirming send -> {r.message}")
            self.emit("result", agent="thor", ok=r.ok, message=r.message)
            self.emit("draft", pending=gate.has_pending)
            return [r]
        if gate.is_discard(text):
            msg = "Draft discarded (nothing was sent)." if gate.invalidate() else "No draft to discard."
            io.say(f"{ROSTER['thor'].catchphrase} -> {msg}")
            self.emit("result", agent="thor", ok=True, message=msg)
            self.emit("draft", pending=False)
            return [Result(True, msg)]

        results = []
        for clause in router.split_clauses(text, _CLAUSE_SPLIT, self.ctx.cfg.get("wake_word")):
            if clause.strip():
                self._clause = clause.strip()
                d = router.route(clause, self.ctx.cfg.get("wake_word"))
                if self.classifier is not None and (d.action == "core.unknown" or d.unsure):
                    d = self._classify(clause, d)
                if self.fallback is not None:
                    if d.action == "core.unknown":
                        d = self._fallback(clause, d)
                    elif d.unsure:
                        d = self._second_look(clause, d)
                if d.action == "core.unknown":
                    self._learn("unknown", note=d.note)
                if gate.has_pending and d.action != "ui.type_draft":
                    gate.invalidate()
                    io.say("(pending draft dropped - it stays UNSENT in the window; re-draft if you still want it)")
                r = self._dispatch(d)
                results.append(r)
                if not r.ok or (self.ctx.abort_event is not None and self.ctx.abort_event.is_set()):
                    break  # a failure or Stop ends the rest of a chained command
        self.emit("draft", pending=gate.has_pending)
        return results

    # ------------------------------------------------------------------ internals
    def _fallback(self, text: str, d: Decision) -> Decision:
        """Router found nothing -> ask the local model. Never executes anything itself: it only returns a Decision."""
        from .fallback_llm import reply_language
        lang = reply_language(text, self.ctx.cfg)
        self.ctx.io.say("(not a known command - thinking with the local model...)")
        try:
            it = self.fallback.interpret(text, lang, self.ctx.abort_event)
        except InterruptedError:
            return Decision("avengers", "core.noop", "fallback stopped", note="Stopped - nothing was done.")
        except Unavailable as e:
            return Decision(d.agent, d.action, d.reason, d.args, note=f"local model unavailable: {e}")
        except Exception as e:                      # a model problem must never break the command loop
            self.log.error("fallback llm: %s: %s", type(e).__name__, e)
            return Decision(d.agent, d.action, d.reason, d.args, note="local model failed - see logs/avengers.log")
        self.log.info("fallback llm lang=%s command=%r", lang, it.command)
        self._learn("fallback", command=it.command, reply=it.reply, lang=lang)
        cmd, gate = it.command, self.ctx.gate
        if cmd and not (gate.is_send(cmd) or gate.is_discard(cmd)):      # the model can never press Send
            cmd = _CLAUSE_SPLIT.split(cmd)[0].strip()                    # one action per guess, never a chain
            g = router.route(cmd)
            if g.action not in _NOT_AN_ACTION and not g.action.endswith(".generic"):
                said = f"{it.reply} - " if it.reply else ""
                note = f'{said}understood as "{cmd}"' + (f"; {g.note}" if g.note else "")
                return Decision(g.agent, g.action, f"fallback-llm {g.reason}", g.args, note, g.explicit_agent, cmd)
        if it.reply:
            return Decision("avengers", "core.chat", "fallback-llm reply", {"reply": it.reply, "language": lang})
        return d

    def _classify(self, text: str, d: Decision) -> Decision:
        """Rules unknown / unsure -> the tiny classifier. Sure -> its decision (no longer unknown or unsure, so the
        LLM is skipped). Not sure -> d unchanged (the LLM, if there is one, takes it from here)."""
        from .fallback_llm import reply_language
        lang = reply_language(text, self.ctx.cfg)
        got, g = classifier_decision(self.classifier, text, d, lang, self.ctx.gate)
        if g is not None:
            self.log.info("classifier %s %.2f cmd=%r -> %s", g.intent, g.confidence, g.command,
                          got.action if got else f"not used ({g.why_not or 'unsure'})")
        if got is None:
            return d
        self._learn("classifier", intent=g.intent, confidence=round(g.confidence, 3), command=g.command,
                    router=d.action, lang=lang)
        return got

    def _learn(self, kind: str, **data) -> None:
        """Local-only learning notes (core/learn.py); off with "learn": false in config."""
        if self.learn and self._clause:
            from . import learn
            learn.record(self.learn_file, kind=kind, text=self._clause, **data)

    def _second_look(self, text: str, d: Decision) -> Decision:
        """The router matched, but unsure (d.unsure says why). Ask the model; never act on its word alone:
        same decision -> run it; a different one -> it becomes a guess (yes/no first); any problem -> the
        router's decision, exactly as before."""
        from .fallback_llm import reply_language
        lang = reply_language(text, self.ctx.cfg)
        self.log.info("router unsure (%s): %s -> asking the local model", d.unsure, d.action)
        try:
            it = self.fallback.interpret(text, lang, self.ctx.abort_event)
        except InterruptedError:
            return Decision("avengers", "core.noop", "fallback stopped", note="Stopped - nothing was done.")
        except Exception as e:                      # Unavailable / any model error -> the rule decision stands
            self.log.info("second look skipped: %s", e)
            return d
        cmd, gate = it.command, self.ctx.gate
        self._learn("second_look", router=d.action, unsure=d.unsure, command=cmd, lang=lang)
        if cmd and not (gate.is_send(cmd) or gate.is_discard(cmd)):
            cmd = _CLAUSE_SPLIT.split(cmd)[0].strip()
            g = router.route(cmd)
            if _danger_word(g.action) and not _danger_word(d.action):
                # the rules heard an ordinary request; the model must never turn it into power / delete
                self.log.warning("second look wanted %s for a %s request - ignored", g.action, d.action)
                return d
            if g.action not in _NOT_AN_ACTION and not g.action.endswith(".generic"):
                if (g.action, g.args) == (d.action, d.args):
                    return Decision(d.agent, d.action, d.reason + " (model agrees)", d.args, d.note,
                                    d.explicit_agent)
                said = f"{it.reply} - " if it.reply else ""
                note = f'{said}understood as "{cmd}"' + (f"; {g.note}" if g.note else "")
                return Decision(g.agent, g.action, f"second-look {g.reason}", g.args, note, g.explicit_agent, cmd)
        if d.action.endswith(".generic") and it.reply:
            return Decision("avengers", "core.chat", "fallback-llm reply", {"reply": it.reply, "language": lang})
        return d

    def _dispatch(self, d: Decision) -> Result:
        io, cfg, ctx = self.ctx.io, self.ctx.cfg, self.ctx
        spec, agent = ROSTER[d.agent], self.agents[d.agent]
        self.log.info("route agent=%s action=%s src=%s %s", d.agent, d.action, ctx.source, d.reason)
        danger = _danger_word(d.action)
        try:
            safety.authorize(d.agent, d.action, agent.prefixes)
            if danger and ctx.source == "voice" and ctx.confidence < self._min_conf():
                raise safety.SafetyViolation(
                    f"'{danger}' was heard by voice with only {ctx.confidence:.0%} confidence. Dangerous actions "
                    f"from the mic need a clear command - repeat it, or type it")
            if d.note and d.action not in ("core.noop", "core.refuse"):
                io.say(f"({d.note})")
            plan = agent.describe(d, ctx)
            io.say(f"{spec.catchphrase} -> {plan}")
            self.emit("start", agent=d.agent, catchphrase=spec.catchphrase, plan=plan, action=d.action,
                      guessed=bool(d.guessed))
            level = cfg.get("permission_level", "strict")
            # power/delete have their own (stronger) confirmations; anything else guessed by the model asks first
            guess_ok = not d.guessed or d.action in GUESS_NO_CONFIRM or d.action.startswith(("power.", "delete."))
            accepted = guess_ok or io.confirm(f'  I understood "{d.guessed}". Do it? (yes/no): ', CONFIRM_WORDS)
            if d.guessed and not guess_ok:                                # a real yes/no = a reliable label
                self._learn("answer", command=d.guessed, action=d.action, accepted=bool(accepted))
            if not accepted:
                result = Result(True, "Cancelled - nothing was changed.")
            elif safety.needs_generic_confirm(d.action, level) and not io.confirm(
                    f"  [{level} mode] Proceed? (yes/no): ", CONFIRM_WORDS):
                result = Result(True, "Cancelled - nothing was changed.")
            else:
                ctx.danger = danger if ctx.source == "voice" else None
                try:
                    result = agent.execute(d, ctx)
                finally:
                    ctx.danger = None
        except Exception as e:  # SafetyViolation and every agent crash end up here
            self.log.error("agent=%s action=%s error=%s: %s", d.agent, d.action, type(e).__name__, e)
            is_block = isinstance(e, safety.SafetyViolation)
            return self._fail(d.agent, str(e) if is_block else f"{type(e).__name__}: {e}", is_block)
        if not result.ok and d.agent != "avengers":
            self.log.warning("agent=%s action=%s failed: %s", d.agent, d.action, result.message)
            return self._fail(d.agent, result.message)
        io.say(f"-> {result.message}")
        self.emit("result", agent=d.agent, ok=result.ok, message=result.message, action=d.action)
        return result
