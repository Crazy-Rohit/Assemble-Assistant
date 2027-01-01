"""Which language the agents talk in (HUD / voice mode): the dialogue is always English, the rest Hindi or English.

    talk_language in memory/config.json = the language every start begins with:  english (default) | hindi | auto
    It changes only when you ask ("Hindi me baat karo", "switch to Hindi"), until the app closes; the language of an
    ordinary command changes nothing. auto (only if you ask for "auto language") = follow the language of each command.

localize() turns a result into (Hindi for the voice, Hinglish for the screen). A message without a translation stays
English - a wrong or vague translation of what really happened would be worse.
"""
from __future__ import annotations

import re

from .text import norm

MODES = ("auto", "hindi", "english")
_DEV = re.compile(r"[ऀ-ॿ]")
_HI = frozenset("""karo kar kardo krdo kr karna karde kardena kholo khol kholna band chalu chalao badhao badha ghatao kam
hai hain hu hoon kya kitni kitna kitne kaise kaisa kaun kahan mujhe mujhko meri mera mere ye yeh wo woh vo isko usko ko ka
ki ke se aur nahi nahin haan batao bata dikhao dikha likho likh hatao hata mita mitao dalo daalo daal bana banao awaaz awaz
aawaz jao zara abhi sab wala wali wale tum aap dedo dena bhejo bhej dhundo dhoondo suno lagao rakho naya nayi purana purani
chahiye phir wapas mein""".split())
_EN = frozenset("""the is are what what's whats how my much to can could would you set show me of this that it a an make turn
and i want with from tell give put where which into""".split())


def is_hindi(text: str) -> bool:
    return bool(_DEV.search(text or ""))


def detect(text: str) -> str | None:
    """'hindi' (also Roman Hinglish) | 'english' | None = cannot tell."""
    if is_hindi(text):
        return "hindi"
    words = norm(text or "").split()
    h, e = sum(w in _HI for w in words), sum(w in _EN for w in words)
    return "hindi" if h and h >= e else "english" if e else None


_LEAD = r"(?:(?:ab|abhi|please|avengers|agents|sab|mujhse|mujh se|humse|hamesha|se|ok|okay) )*"
_LANG = r"(hindi|english|inglish|angrezi)"
_CMD = [re.compile(p) for p in (
    rf"{_LEAD}{_LANG} (?:me|mein|mai|main|men|may)(?: hi)? (?:baat|bat|jawab|answer|reply|bolo|bol|bolna|boliye|batao)"
    rf"(?: (?:karo|kar|karna|kariye|do|dena|dijiye|please|ab|se))*",
    rf"{_LEAD}(?:speak|talk|reply|answer)(?: to me)?(?: only)? in {_LANG}(?: only| now| please)*",
    rf"{_LEAD}(?:switch|change)(?: the)?(?: language)?(?: to| in| into)? {_LANG}(?: (?:please|now|karo|kar do|ho jao|language))*",
    rf"{_LEAD}(?:language )?{_LANG} (?:me|mein|mai|main|men|may|pe|par)(?: language)? (?:switch|change|badlo|badal|aa jao|shift)"
    rf"(?: (?:karo|kar|karna|do|ho|jao|jaao|please|ab))*",
    rf"{_LEAD}{_LANG} (?:bolo|boliye|bolna)(?: please)?",
    rf"{_LEAD}(?:language|bhasha) {_LANG}(?: (?:me|karo|kar|do|rakho))*",
    rf"{_LEAD}{_LANG} (?:language|bhasha)(?: (?:me|karo|kar|do|rakho))*")]
_AUTO = re.compile(rf"{_LEAD}(?:auto|automatic) (?:language|bhasha)(?: (?:karo|kar|do|rakho|on))*|(?:language|bhasha) "
                   rf"(?:auto|automatic)(?: (?:karo|kar|do|rakho|pe|par))*")
_DEV_CMD = re.compile(r"(हिंदी|हिन्दी|अंग्रेज़ी|अंग्रेजी|इंग्लिश) (?:में|मे) (?:बात|जवाब|बोल).*")


# how the speech model writes "Hindi me baat karo"
_HEARD = {"mi": "me", "mee": "me", "bait": "baat", "bate": "baat", "bath": "baat", "bad": "baat", "but": "baat",
          "baad": "baat", "caro": "karo", "indi": "hindi", "hindy": "hindi"}


def command(text: str) -> str | None:
    """'Hindi me baat karo' -> 'hindi'; 'speak in English' -> 'english'; 'auto language' -> 'auto'; else None."""
    m = _DEV_CMD.fullmatch((text or "").strip(" .,!?।"))
    if m:
        return "hindi" if m.group(1).startswith("हि") else "english"
    t = " ".join(_HEARD.get(w, w) for w in norm(text or "").replace("hindimi", "hindi me").split())
    if _AUTO.fullmatch(t):
        return "auto"
    m = next((m for m in (rx.fullmatch(t) for rx in _CMD) if m), None)
    return None if m is None else "hindi" if m.group(1) == "hindi" else "english"


# ------------------------------------------------------------------------------------- results
_NOUN = {"volume": ("आवाज़", "Volume"), "brightness": ("ब्राइटनेस", "Brightness")}
_POWER = {"shutdown": ("शटडाउन", "Shutdown"), "restart": ("रीस्टार्ट", "Restart"), "sleep": ("स्लीप", "Sleep")}
_AGENT = {"Avengers": "एवेंजर्स", "Iron Man": "आयरन मैन", "Thor": "थॉर", "Spider-Man": "स्पाइडर मैन", "Vision": "विज़न",
          "Doctor Strange": "डॉक्टर स्ट्रेंज", "Hulk": "हल्क", "J.A.R.V.I.S": "जार्विस",
          "Captain America": "कैप्टन अमेरिका", "Dr. Doom": "डॉक्टर डूम"}
_WINDOW = {"Focus": ("सामने ले आया", "saamne le aaya"), "Minimize": ("छोटी कर दी", "minimize kar di"),
           "Maximize": ("बड़ी कर दी", "maximize kar di"), "Restore": ("वापस ला दी", "restore kar di"),
           "Snap left": ("बाईं तरफ़ लगा दी", "left me laga di"), "Snap right": ("दाईं तरफ़ लगा दी", "right me laga di")}
_TAB = {"New tab": ("नया टैब खोल दिया", "Naya tab khol diya"), "Close tab": ("टैब बंद कर दिया", "Tab band kar diya"),
        "Next tab": ("अगला टैब खोल दिया", "Agla tab khol diya"), "Refresh": ("पेज रीफ़्रेश कर दिया", "Page refresh kar diya"),
        "Reopen tab": ("बंद टैब वापस खोल दिया", "Band tab wapas khol diya"),
        "Last tab": ("आख़िरी टैब खोल दिया", "Aakhri tab khol diya"),
        "Address bar": ("एड्रेस बार चुन लिया", "Address bar chun liya"),
        "New window": ("नई विंडो खोल दी", "Nayi window khol di"),
        "Prev tab": ("पिछला टैब खोल दिया", "Pichhla tab khol diya"), "Back": ("पीछे चला गया", "Peeche chala gaya"),
        "Forward": ("आगे चला गया", "Aage chala gaya"), "Goto tab": ("टैब बदल दिया", "Tab badal diya")}


def _short(s, n=40):
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0]


def _name(path):
    return _short(re.split(r"[\\/]", path.rstrip("\\/"))[-1] or path)


def _app(title):                                    # "Report - Word" -> "Word"
    return _short(title.split(" - ")[-1])


def _batch(g):
    n, skipped, bad = g["n"], int(g["s"]), "First problem" in g["tail"]
    more_hi = f" {skipped} छूट गए।" if skipped else ""
    more_en = f", {skipped} chhoot gaye" if skipped else ""
    note = "\n" + g["tail"].split("First problem:")[1].strip() if bad else ""
    return more_hi, more_en + note, n


def _files(g):
    hi, en, n = _batch(g)
    v = ("मूव", "move") if g["v"] == "moved" else ("कॉपी", "copy")
    return f"{n} आइटम {v[0]} कर दिए।{hi}", f"{n} item {v[1]} kar diye -> {g['d']}{en}"


def _organised(g):
    hi, en, n = _batch(g)
    return f"काम हो गया, {n} बदलाव किए।{hi}", f"Kaam ho gaya: {n} badlav kiye{en}"


def _status(g):
    batt = "" if g["b"] == "n/a" else f"बैटरी {g['b'].rstrip('%')} प्रतिशत है। "
    return (f"{batt}रैम {g['r']} प्रतिशत भरी है, और डिस्क में {round(float(g['f']))} जीबी जगह ख़ाली है।",
            f"Battery {g['b']} | RAM {g['r']}% bhari | Disk {g['f']} GB khaali (kul {g['t']} GB)")


def _opened(g):
    what = g["what"]
    site = re.sub(r"^https?://(?:www\.)?", "", what).split("/")[0]
    return (f"{site} खोल दिया।", f"{site} khol diya - {g['label']}") if "://" in what else \
        (f"{what} खोल दिया।", f"{what} khol diya")


def _two(hi, en):
    return lambda g: (hi.format(**g), en.format(**g))


_STATUS = (r"CPU .* \| RAM (?P<r>\d+)% used of \S+ GB \| Disk (?P<f>[\d.]+) GB free of (?P<t>[\d.]+) GB "
           r"\| Battery (?P<b>n/a|\d+%)")


def brief(message: str) -> str:
    """What to say in English: the health line is a table for the eyes, so it gets a spoken sentence instead."""
    m = re.fullmatch(_STATUS, (message or "").strip(), re.S)
    if not m:
        return message
    batt = "" if m["b"] == "n/a" else f"Battery is at {m['b'].rstrip('%')} percent, "
    return f"{batt}memory is {m['r']} percent full, and {round(float(m['f']))} gigabytes are free on the disk."


_T = [(re.compile(rx, re.S), fn if callable(fn) else _two(*fn)) for rx, fn in (
    # Iron Man
    (r"(?P<w>Volume|Brightness) now (?P<v>\d+)%\.", lambda g: (f"{_NOUN[g['w'].lower()][0]} {g['v']} प्रतिशत कर दी।",
                                                            f"{g['w']} {g['v']}% kar di")),
    (r"(?P<w>Volume|Brightness) is (?P<v>\d+)%\.", lambda g: (f"{_NOUN[g['w'].lower()][0]} अभी {g['v']} प्रतिशत है।",
                                                           f"{g['w']} abhi {g['v']}% hai")),
    (r"(?P<w>Volume|Brightness) adjusted\.", lambda g: (f"{_NOUN[g['w'].lower()][0]} बदल दी।", f"{g['w']} badal di")),
    (r"Couldn't read (?P<w>volume|brightness)\.", lambda g: (f"{_NOUN[g['w']][0]} का पता नहीं चला।",
                                                          f"{_NOUN[g['w']][1]} ka pata nahi chala")),
    (r"Speakers muted for all apps - agents can still talk\.",
     ("सब ऐप्स की आवाज़ बंद कर दी। हम अब भी बोल सकते हैं।", "Sab apps mute - agents ab bhi bol sakte hain")),
    (r"Sound is back\.|Unmuted\.", ("आवाज़ वापस चालू कर दी।", "Awaaz wapas chalu kar di")),
    (r"Muted\.", ("आवाज़ बंद कर दी।", "Awaaz band kar di")),
    (r"Saved (?P<p>.+\.png)", ("स्क्रीनशॉट सेव कर दिया।", "Screenshot save kar diya: {p}")),
    (r"Indexed (?P<n>\d+) apps .*", ("{n} ऐप्स की सूची बना ली।", "{n} apps ki list bana li")),
    (r"Launched '(?P<a>.+)'\.", ("{a} खोल दिया।", "{a} khol diya")),
    (r"Focused '(?P<a>.+)'\.", lambda g: (f"{_app(g['a'])} पहले से खुला था, सामने ले आया।",
                                         f"{_app(g['a'])} pehle se khula tha, saamne le aaya")),
    (r"'(?P<a>.+)' is open but Windows refused to bring it forward\.",
     lambda g: (f"{_app(g['a'])} खुला है, पर सामने नहीं ला पाया।", f"{_app(g['a'])} khula hai, par saamne nahi la paya")),
    (r"Asked (?P<n>\d+) window\(s\) to close \((?P<a>.*)\)\. Unsaved.*",
     ("{n} विंडो को बंद होने को कहा है। काम सेव नहीं होगा तो ऐप ख़ुद पूछेगा।",
      "{n} window ko band hone ko kaha: {a}. Unsaved kaam ho to app poochega")),
    (r"(?P<op>Focus|Minimize|Maximize|Restore|Snap left|Snap right): '(?P<a>.+)'\.",
     lambda g: (f"{_app(g['a'])} की विंडो {_WINDOW[g['op']][0]}।", f"{_app(g['a'])} ki window {_WINDOW[g['op']][1]}")),
    # Spider-Man
    (r"Opened (?P<what>\S+|[^\[(]+?) in (?P<label>[^\n]+)\.", _opened),
    (r"Focused (?P<a>[^'\[(\n]+?)(?: \[.*\])? \([^)\n]*\)\.", ("{a} सामने ले आया।", "{a} saamne le aaya")),
    (r"(?P<op>[A-Z][a-z]+(?: tab| bar| window)?) in (?P<a>[^\n]+)\.", lambda g: (f"{_TAB[g['op']][0]}।", f"{_TAB[g['op']][1]} - {g['a']}")),
    (r"No search text - nothing opened\.", ("क्या खोजना है, यह नहीं बताया, इसलिए कुछ नहीं खोला।", "Search text nahi mila - kuch nahi khola")),
    # Vision
    (_STATUS, _status),
    (r"Vision here: battery is at (?P<b>\d+)%\..*",
     ("बैटरी {b} प्रतिशत रह गई है। कृपया चार्जर लगा दीजिए।", "Battery {b}% reh gayi hai - charger laga dijiye")),
    (r"Vision here: memory has stayed above \d+% \(now (?P<r>\d+)%\)\..*",
     ("रैम {r} प्रतिशत भर गई है। कुछ ऐप्स या टैब बंद कर दीजिए।", "RAM {r}% bhar gayi hai - kuch apps ya tabs band kar dijiye")),
    # Hulk
    (r"Hulk (?P<v>moved|copied) (?P<n>\d+) item\(s\) into (?P<d>.+?), (?P<s>\d+) skipped\.(?P<tail>.*)", _files),
    (r"Hulk smash complete: (?P<n>\d+) done, (?P<s>\d+) skipped\.(?P<tail>.*)", _organised),
    (r"Cut (?P<n>\d+) item\(s\): (?P<l>.+?)\. Paste with .*",
     ("{n} आइटम कट कर लिए। अब बताइए, कहाँ पेस्ट करूँ।", "{n} item cut kiye: {l}. Ab Ctrl+V, ya 'paste in <folder>' bolein")),
    (r"Copied (?P<n>\d+) item\(s\): (?P<l>.+?)\. Paste with .*",
     ("{n} आइटम कॉपी कर लिए। अब बताइए, कहाँ पेस्ट करूँ।", "{n} item copy kiye: {l}. Ab Ctrl+V, ya 'paste in <folder>' bolein")),
    (r"Created the folder (?P<p>.+)\.", lambda g: (f"{_name(g['p'])} नाम का फ़ोल्डर बना दिया।", f"Folder bana diya: {g['p']}")),
    (r"'(?P<a>.+)' already exists in (?P<p>.+) - nothing changed\.",
     ("{a} नाम का फ़ोल्डर पहले से है। कुछ नहीं बदला।", "'{a}' pehle se hai - kuch nahi badla")),
    (r"Nothing to do\.|Nothing to change\.", ("बदलने के लिए कुछ नहीं मिला।", "Badalne ke liye kuch nahi mila")),
    (r"No Hulk batch to undo\.", ("वापस करने के लिए कुछ नहीं है।", "Wapas karne ke liye kuch nahi hai")),
    # Doom
    (r"Done: (?P<n>\d+) item\(s\) moved to the Recycle Bin\.",
     lambda g: ("फ़ाइल रीसायकल बिन में डाल दी।" if g["n"] == "1" else f"{g['n']} आइटम रीसायकल बिन में डाल दिए।",
                f"{g['n']} item Recycle Bin me daal diye")),
    (r"Done: (?P<n>\d+) item\(s\) permanently deleted\.", ("{n} आइटम हमेशा के लिए मिटा दिए।", "{n} item hamesha ke liye delete kar diye")),
    (r"(?:Permanent deletion|Deletion) cancelled - nothing was changed\.",
     ("डिलीट रद्द कर दिया। कुछ नहीं बदला।", "Delete cancel - kuch nahi badla")),
    (r"No path given - nothing was deleted\.", ("फ़ाइल का पता नहीं मिला, इसलिए कुछ नहीं मिटाया।", "Path nahi mila - kuch delete nahi hua")),
    (r"Nothing matched those paths - nothing was deleted\.",
     ("ऐसी कोई फ़ाइल नहीं मिली। कुछ नहीं मिटाया।", "Aisi koi file nahi mili - kuch delete nahi hua")),
    (r"'(?P<p>.+)' is not a full path\. Nothing was deleted\.",
     ("फ़ाइल का पूरा पता चाहिए। कुछ नहीं मिटाया।", "'{p}' poora path nahi hai - kuch delete nahi hua")),
    (r"REFUSED (?P<why>.+) Nothing was deleted\.",
     ("यह जगह सुरक्षित रखी गई है, इसलिए मैंने कुछ नहीं मिटाया।", "Mana kiya: {why} Kuch delete nahi hua")),
    (r"(?P<n>\d+) items is over the safety limit of (?P<m>\d+)\..*",
     ("{n} आइटम एक बार में ज़्यादा हैं। सीमा {m} की है।", "{n} item ek baar me zyada hain (limit {m})")),
    # Thor
    (r"Draft typed in (?P<w>.+)\. NOT sent\. .*",
     ("लिख दिया है, पर भेजा नहीं है। भेजने के लिए Send बोलिए।", "Likh diya: {w}. BHEJA NAHI hai - 'Send' ya 'Bhej do' bolein, ya 'discard'")),
    (r"Sent in (?P<w>.+)\.", ("भेज दिया।", "Bhej diya: {w}")),
    (r"Draft discarded \(nothing was sent\)\.", ("ड्राफ़्ट हटा दिया। कुछ नहीं भेजा।", "Draft hata diya - kuch nahi bheja")),
    (r"No draft to discard\.|Nothing is drafted .*", ("अभी कोई ड्राफ़्ट नहीं है। कुछ नहीं भेजा।", "Koi draft nahi hai - kuch nahi bheja")),
    (r"Nothing to type - the draft text was empty\.", ("क्या लिखना है, यह नहीं बताया।", "Likhne ke liye text nahi mila")),
    (r"The clipboard is empty\.", ("क्लिपबोर्ड ख़ाली है।", "Clipboard khaali hai")),
    (r"Clipboard has (?P<n>\d+) file\(s\) \(\w+\): (?P<l>.+?)\. Say .*",
     ("क्लिपबोर्ड में {n} फ़ाइलें हैं।", "Clipboard me {n} file: {l}")),
    # Doctor Strange
    (r"I will remind you (?P<w>.+?): (?P<t>.+?)\.(?: Your Excel file is open.*)?", ("ठीक है, याद दिला दूँगा: {t}।", "Yaad dila dunga: {t} ({w})")),
    (r"I will remind you again in (?P<n>\d+) minutes\.", ("{n} मिनट बाद फिर याद दिलाऊँगा।", "{n} minute baad phir yaad dilaunga")),
    (r"Reminder: (?P<t>.+)\.", ("याद दिलाना था: {t}।", "Yaad dilana tha: {t}")),
    (r"You missed a reminder: (?P<t>.+)\.", ("यह रह गया था: {t}।", "Ye reh gaya tha: {t}")),
    (r"You have (?P<n>\d+) reminders: (?P<t>.+)\.", ("{n} काम याद दिलाने थे: {t}।", "{n} reminder: {t}")),
    (r"Done: (?P<t>(?!\d+ item).+?)\.(?: Your Excel file is open.*)?", ("हो गया: {t}।", "Ho gaya: {t}")),
    (r"Cancelled: (?P<t>.+?), (?P<w>.+?)\.(?: Your Excel file is open.*)?", ("रद्द कर दिया: {t}।", "Cancel kiya: {t} ({w})")),
    (r"I found nothing like that in your schedule\. Nothing was changed\.", ("शेड्यूल में ऐसा कुछ नहीं मिला।", "Schedule me aisa kuch nahi mila")),
    # Avengers: power and general
    (r"(?P<k>Shutdown|Restart|Sleep) cancelled - nothing was changed\.",
     lambda g: (f"{_POWER[g['k'].lower()][0]} रद्द कर दिया। कुछ नहीं बदला।", f"{g['k']} cancel - kuch nahi badla")),
    (r"(?P<k>Shutdown|Restart|Sleep) ABORTED during countdown - nothing was changed\.",
     lambda g: (f"{_POWER[g['k'].lower()][0]} रोक दिया। कुछ नहीं बदला।", f"{g['k']} rok diya - kuch nahi badla")),
    (r"(?P<k>Shutdown|Restart|Sleep) command issued\.",
     lambda g: (f"{_POWER[g['k'].lower()][0]} शुरू हो रहा है।", f"{g['k']} shuru ho raha hai")),
    (r"(?P<k>Shutdown|Restart|Sleep) in (?P<n>\d+) seconds\..*",
     lambda g: (f"{g['n']} सेकंड में {_POWER[g['k'].lower()][0]} होगा। रोकने के लिए stop बोलिए।", f"{g['k']} {g['n']} second me")),
    (r"Cancelled - (?:nothing was changed|no file was touched)\.|Cancelled \(offline mode\) - nothing opened\.",
     ("रद्द कर दिया। कुछ नहीं बदला।", "Cancel - kuch nahi badla")),
    (r"Avengers assembled\. All agents standing by\.", ("सब एजेंट तैयार हैं।", "Sab agents taiyaar hain")),
    (r"Avengers online\. All agents standing by\.", ("हम तैयार हैं। बताइए, क्या करना है?", "Hum taiyaar hain - bataiye, kya karna hai?")),
    (r"I couldn't tell what you want\..*",
     ("मैं समझ नहीं पाया। एक बार फिर से बताइए।", "Samajh nahi aaya. Jaise: 'volume badhao', 'downloads clean karo', ya 'help'")),
    (r"Agents muted - still working, just silent\.", ("", "Agents chup hain - kaam chalta rahega")),
    (r"Agents can speak again\.", ("हम फिर से बोल सकते हैं।", "Agents phir se bol sakte hain")),
    (r"Unsaved work may be open - save or close it, then ask me again\.",
     ("शायद कोई काम सेव नहीं हुआ है। पहले उसे सेव कीजिए, फिर कहिए।", "Shayad unsaved kaam khula hai - pehle save karein, phir bolein")),
    (r"I only guessed that - please say it clearly, e\.g\. 'shutdown'\.",
     ("मुझे पक्का समझ नहीं आया। साफ़ बोलिए, जैसे shutdown।", "Pakka samajh nahi aaya - saaf bolein, jaise 'shutdown'")),
    (r"Items to delete \((?P<n>\d+)\):", ("", "Delete hone wale item ({n}):")),
    # problems (the text after "X reported a problem:")
    (r"no app named - cancelled", ("ऐप का नाम नहीं मिला।", "App ka naam nahi mila")),
    (r"'(?P<a>.+)' has no open window", ("{a} की कोई विंडो खुली नहीं है।", "'{a}' ki koi window khuli nahi hai")),
    (r"no open window matches '(?P<a>.+?)' - .*", ("{a} खुला नहीं है। पहले उसे खोलिए।", "'{a}' khula nahi hai - pehle use kholein")),
    (r"(?P<a>[\w ]+) isn't installed\. Found: (?P<l>.*)", ("{a} इस लैपटॉप में नहीं है।", "{a} installed nahi hai. Mila: {l}")),
    (r"no window chosen - cancelled|no app window is open to work in", ("कोई विंडो नहीं मिली।", "Koi window nahi mili")),
)]
_PROBLEM = re.compile(r"(?P<who>[\w.\- ]+?) reported a problem: (?P<why>.+?)\.? No further action was taken\.", re.S)
_ERR = re.compile(r"^(?:LookupError|ValueError|RuntimeError|Unavailable|OSError|FileNotFoundError): ")


def _find(msg):
    for rx, fn in _T:
        m = rx.fullmatch(msg)
        if m:
            try:
                return fn(m.groupdict())
            except (KeyError, ValueError, IndexError):
                return None
    return None


def localize(message: str) -> tuple[str, str] | None:
    """English result -> (Hindi to speak, Hinglish to show); None = no translation, keep the English text."""
    msg = (message or "").strip()
    if not msg or is_hindi(msg):
        return None
    if msg.startswith("[DRY-RUN]"):
        return "यह सिर्फ़ टेस्ट मोड है। असल में कुछ नहीं बदला।", f"Test mode - asal me kuch nahi badla.\n{msg}"
    m = _PROBLEM.fullmatch(msg)
    if m:
        who, why = m["who"], m["why"]
        if " BLOCKED - " in why:
            return ("कैप्टन अमेरिका ने सुरक्षा के लिए यह काम रोक दिया। वजह स्क्रीन पर है।",
                    f"Safety ke liye roka: {why.split(' BLOCKED - ', 1)[1]}")
        why = _ERR.sub("", why)
        hit = _find(why) or _find(why + ".")
        if hit:
            return hit[0], f"{who}: {hit[1]}"
        return f"{_AGENT.get(who, 'एजेंट')} को दिक़्क़त आई, इसलिए काम नहीं हुआ। वजह स्क्रीन पर है।", f"{who} ko dikkat aayi: {why}"
    head, _, rest = msg.partition("\n   ")                             # Spider-Man adds a login warning line
    hit = _find(msg) or _find(head)
    if hit is None and "\n" in msg:                                     # a list (help, safety check, controls)
        return "पूरी जानकारी स्क्रीन पर है।", msg
    return hit and (hit[0], hit[1] + (f"\n{rest}" if rest and rest not in hit[1] else ""))


# ------------------------------------------------------------------------------------- questions
_ASK = {"Which app?": ("कौन सा ऐप?", "Kaunsa app?"), "Search for what?": ("क्या खोजना है?", "Kya search karna hai?"),
        "What should I type?": ("क्या लिखना है?", "Kya likhna hai?"), "Number": ("कौन सा नंबर?", "Kaunsa number?"),
        "Which exact path(s)?": ("कौन सी फ़ाइल? पूरा पता टाइप कीजिए।", "Kaunsi file? Poora path likhein (jaise C:\\Temp\\old.txt)")}


def ask(prompt: str) -> tuple[str, str] | None:
    """An open question -> (Hindi to speak, Hinglish to show)."""
    meant = re.fullmatch(r"Did you mean (.+)\?", prompt.strip())
    if meant:
        names = meant[1].replace(" or ", " ya ")
        return f"क्या आपका मतलब {names} था?", f"Kya aapka matlab {names} tha?"
    return _ASK.get(re.sub(r"\s*\([^)]{4,}\)", "", prompt).strip().rstrip(":").strip())


def delete_question(prompt: str, names: list[str], more: int) -> tuple[str, str] | None:
    """Doom's YES / NO question -> (Hindi to speak, Hinglish to show). File names and the phrase to say follow in the
    English voice (session.py): the Hindi voice blurs exactly those English words."""
    n = len(names) + more
    if "PERMANENT & unrecoverable" in prompt:
        return ("यह हमेशा के लिए मिट जाएगा, वापस नहीं आएगा। क्या मैं मिटा दूँ?", "PERMANENT delete - wapas nahi aayega. Delete kar doon?")
    if "Recycle Bin" not in prompt and "PERMANENTLY DELETE" not in prompt:
        return None
    what = ("यह फ़ाइल", "Ye item") if n == 1 else (f"ये {n} आइटम", f"Ye {n} item")
    if "Recycle Bin" in prompt:
        return f"क्या मैं {what[0]} रीसायकल बिन में डाल दूँ?", f"{what[1]} Recycle Bin me daal doon?"
    return f"क्या मैं {what[0]} हमेशा के लिए मिटा दूँ?", f"{what[1]} HAMESHA ke liye delete kar doon?"
