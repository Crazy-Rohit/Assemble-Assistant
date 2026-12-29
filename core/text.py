"""Tiny text helpers shared by router, confirmations and draft gate."""
import re

_PUNCT = re.compile(r"[^\w\s']")
_WS = re.compile(r"\s+")

CONFIRM_WORDS = frozenset({"yes", "y", "confirm", "confirmed", "haan", "han", "ha"})
NO_WORDS = frozenset({"no", "n", "nahi", "nahin", "nhi", "na", "mat karo", "rehne do", "cancel"})
STOP_WORDS = frozenset({"stop", "cancel", "abort", "ruko", "ruk", "rukjao", "ruk jao", "stop it", "cancel it"})


def norm(s: str) -> str:
    """Lowercase, strip punctuation (keeps apostrophes), collapse whitespace."""
    s = s.replace("’", "'").lower()
    return _WS.sub(" ", _PUNCT.sub(" ", s)).strip()


# ---- phrases that must work at once, even while a command is running (session.py checks them before the queue)
_FILL = r"(?:please|pls|zara|jara|bas|ab|abhi|ok|okay|hey|yaar|bhai)"
_WHO = r"(?:avengers?|agents?|(?:aap |tum |ap )?sab(?: log)?|everyone|guys)"
_DO = r"(?: (?:karo|kar|kardo|kar do|krdo|do|ho jao|hojao|ho ja|jao|raho|rehna|now|it|yaar|please|bhai|sab|everything))*"
_STOP = re.compile(rf"(?:{_WHO} )?(?:stop|halt|ruko|rukko|ruk|rukjao|ruk jao|rukja|ruk ja|ruk jaao|thehro|bas karo){_DO}")
_QUIET = re.compile(rf"{_WHO} (?:ko )?(?:mute|chup|quiet|silent|be quiet|khamosh|shant){_DO}"
                    rf"|(?:chup|be quiet|khamosh|shut up){_DO}|mute (?:the |all )?(?:avengers|agents)|(?:avengers|agents) ko mute{_DO}")
_TALK = re.compile(rf"{_WHO} (?:ko )?(?:unmute|bolo|speak|wapas bolo|awaaz on|mute hatao|talk){_DO}"
                   rf"|unmute (?:the |all )?(?:avengers|agents)")
_HINDI = ((re.compile(r"(?:रुको|रुक जाओ|रुक जा|स्टॉप|ठहरो)"), "stop"), (re.compile(r"चुप(?: हो जाओ| रहो| हो जा)?"), "quiet"))


def control_of(text: str) -> str | None:
    """'stop' | 'quiet' (agents stop talking) | 'talk' (agents speak again) | None = a normal command.
    The WHOLE sentence must be the phrase, so 'mute karo' or 'stop chrome' stay normal commands."""
    raw = (text or "").strip(" .,!?।")
    for rx, what in _HINDI:
        if rx.fullmatch(re.sub(r"^(?:एवेंजर्स|avengers)[\s,]+", "", raw, flags=re.I)):
            return what
    found = set()
    for part in re.split(r" (?:aur|and) ", norm(raw)):
        part = re.sub(rf"^(?:{_FILL} )+", "", part)
        found.add(next((w for rx, w in ((_STOP, "stop"), (_TALK, "talk"), (_QUIET, "quiet")) if rx.fullmatch(part)),
                       None))
    return found.pop() if len(found) == 1 else None
