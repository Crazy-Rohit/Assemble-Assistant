"""Build the fine-tuning dataset for the Avengers fallback model (runs on THIS laptop, offline, ~2 s).

    python -m training.make_dataset            -> training/data/{train,val,test}.jsonl + training/avengers_data.zip

Every example is  system prompt (core.fallback_llm.system_prompt(lang, "short"))  +  user request  ->
    {"command": "<plain English command>", "reply": "<short reply>"}
and EVERY non-empty command is checked against the real router (core.router.route): it must route to the expected
action (and arguments). Anything that doesn't is dropped and reported - so the model only learns commands Avengers
really understands. Safety behaviour is trained too: never invent a delete path, never send, one command at a time,
"don't ..." means nothing.

The test split uses phrasings (templates) the model NEVER sees in training, so its score measures understanding,
not memorising. Nothing personal is in the data: it is generated from the templates below.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.fallback_llm import system_prompt  # noqa: E402
from core.router import route  # noqa: E402

OUT = ROOT / "training" / "data"
ZIP = ROOT / "training" / "avengers_data.zip"
VERSION = 2


# ------------------------------------------------------------------------------------------------ slot values
def S(cmd, en=None, hl=None, hi=None):
    """One slot value: cmd = form used in the command; en / hl (Roman Hinglish) / hi (Devanagari) = spoken forms."""
    en = en or cmd
    return {"cmd": cmd, "en": en, "hl": hl or en, "hi": hi or en}


APPS = [S("chrome", "Chrome", hi="क्रोम"), S("notepad", "Notepad", hi="नोटपैड"), S("word", "Word", hi="वर्ड"),
        S("excel", "Excel", hi="एक्सेल"), S("vs code", "VS Code", hi="वीएस कोड"),
        S("calculator", "Calculator", hi="कैलकुलेटर"), S("spotify", "Spotify", hi="स्पॉटिफाई"),
        S("paint", "Paint", hi="पेंट"), S("powerpoint", "PowerPoint", hi="पावरपॉइंट"),
        S("whatsapp", "WhatsApp", hi="व्हाट्सऐप"), S("vlc", "VLC", hi="वीएलसी"), S("teams", "Teams", hi="टीम्स"),
        S("zoom", "Zoom", hi="ज़ूम"), S("settings", "Settings", hi="सेटिंग्स")]
TEXT_APPS = [a for a in APPS if a["cmd"] in ("notepad", "word", "vs code", "excel")]
SITES = [S("youtube", "YouTube", hi="यूट्यूब"), S("gmail", "Gmail", hi="जीमेल"),
         S("github.com", "GitHub", hi="गिटहब"), S("amazon.com", "Amazon", hi="अमेज़न"),
         S("instagram.com", "Instagram", hi="इंस्टाग्राम"), S("netflix.com", "Netflix", hi="नेटफ्लिक्स"),
         S("wikipedia.com", "Wikipedia", hi="विकिपीडिया")]
QUERIES = [S("cricket score", hl="cricket score", hi="क्रिकेट स्कोर"),
           S("weather in delhi", hl="delhi ka mausam", hi="दिल्ली का मौसम"),
           S("python tutorial", hl="python tutorial", hi="पायथन ट्यूटोरियल"),
           S("paneer recipe", hl="paneer ki recipe", hi="पनीर की रेसिपी"),
           S("train ticket price", hl="train ticket ka price", hi="ट्रेन टिकट का दाम"),
           S("nearest hospital", hl="paas ka hospital", hi="पास का अस्पताल"),
           S("ipl schedule", hl="ipl ka schedule", hi="आईपीएल का शेड्यूल"),
           S("gold rate today", hl="aaj ka gold rate", hi="आज का सोने का भाव")]
SONGS = [S("arijit singh songs", hl="arijit ke gaane", hi="अरिजीत के गाने"),
         S("lofi music", hl="lofi music", hi="लोफ़ी म्यूज़िक"),
         S("avengers trailer", hl="avengers ka trailer", hi="एवेंजर्स का ट्रेलर"),
         S("bhajan", hl="bhajan", hi="भजन"), S("workout music", hl="gym wala music", hi="जिम वाला म्यूज़िक"),
         S("old hindi songs", hl="purane gaane", hi="पुराने गाने")]
FOLDERS = [S("downloads", "Downloads", hi="डाउनलोड्स"), S("desktop", "Desktop", hi="डेस्कटॉप"),
           S("documents", "Documents", hi="डॉक्यूमेंट्स")]
FILES = [S(f) for f in ("report.pdf", "resume.docx", "photo.jpg", "notes.txt", "budget.xlsx", "invoice.pdf",
                        "song.mp3", "slides.pptx")]
FOLDER_NAMES = [S(n) for n in ("Projects", "Bills", "College", "Taxes", "Travel", "Work")]
MSGS = [S("meeting at 5 pm", hl="meeting 5 baje hai", hi="मीटिंग 5 बजे है"),
        S("buy milk", hl="doodh lana hai", hi="दूध लाना है"),
        S("call mom at 8", hl="mummy ko 8 baje call karna", hi="मम्मी को 8 बजे फ़ोन करना"),
        S("project deadline is friday", hl="project ki deadline friday hai", hi="प्रोजेक्ट की डेडलाइन शुक्रवार है"),
        S("pay rent on the 5th", hl="5 tareekh ko kiraya dena", hi="5 तारीख को किराया देना")]
TASKS = [S("drink water", hl="paani peena", hi="पानी पीना"), S("take medicine", hl="dawai leni", hi="दवाई लेनी"),
         S("call dad", hl="papa ko call karna", hi="पापा को फ़ोन करना"),
         S("stretch", hl="stretching karni", hi="स्ट्रेचिंग करनी"),
         S("submit the assignment", hl="assignment submit karna", hi="असाइनमेंट जमा करना")]
# numbers as digits AND as spoken words ("pachaas", "fifty", "पचास") -> the command always uses digits
NUM_WORDS = {10: ("ten", "das", "दस"), 20: ("twenty", "bees", "बीस"), 25: ("twenty five", "pachchees", "पच्चीस"),
             30: ("thirty", "tees", "तीस"), 35: ("thirty five", "paintees", "पैंतीस"),
             40: ("forty", "chaalees", "चालीस"), 45: ("forty five", "paintaalees", "पैंतालीस"),
             50: ("fifty", "pachaas", "पचास"), 60: ("sixty", "saath", "साठ"), 65: ("sixty five", "painsath", "पैंसठ"),
             70: ("seventy", "sattar", "सत्तर"), 75: ("seventy five", "pachhattar", "पचहत्तर"),
             80: ("eighty", "assi", "अस्सी"), 90: ("ninety", "nabbe", "नब्बे"), 100: ("hundred", "sau", "सौ")}
LEVELS = [S(str(n)) for n in NUM_WORDS] + [S(str(n), *w) for n, w in NUM_WORDS.items()] + \
    [S("50", "half", "aadha", "आधा"), S("100", "full", "full", "पूरा"), S("100", "max", "maximum", "पूरा")]
EXTRAS = [S("", "play some music", "gaana chalao", "गाना चलाओ"), S("", "check my mail", "mail check karo", "मेल देखो"),
          S("", "turn up the volume", "awaaz badhao", "आवाज़ बढ़ाओ")]


# ------------------------------------------------------------------------------------------------ intents
# users: (lang, template) with lang en | hl (Roman Hinglish) | hi (Devanagari). Templates every 5th of are held out
# for the TEST split. replies: per reply language. cmd: command template ('' = no command). user_forms: slots whose
# USER-language form goes into the command (text to type), not the cmd form.
def I(key, action, cmd, slots, users, replies, check=None, user_forms=(), weight=1.0):
    return {"key": key, "action": action, "cmd": cmd, "slots": slots, "users": users, "replies": replies,
            "check": check, "user_forms": user_forms, "weight": weight}


def arg(name, slot=None, contains=False):
    def check(d, vals):
        got = str(d.args.get(name, "")).lower()
        want = vals[slot or name]["cmd"].lower()
        return want in got if contains else got == want
    return check


def app_check(d, vals):
    """'open chrome' starts the browser (web.open with browser=chrome) - that IS opening Chrome."""
    if d.action == "web.open":
        return d.args.get("browser") == vals["app"]["cmd"] and not d.args.get("url")
    return d.args.get("app") == vals["app"]["cmd"]


INTENTS = [
    I("open_app", {"os.open_app", "web.open"}, "open {app}", {"app": APPS},
      [("hl", "{app} khol do"), ("en", "fire up {app}"), ("hl", "bhai {app} chalu kar"), ("en", "I need {app}"),
       ("hl", "mujhe {app} pe kaam karna hai"), ("en", "can you get {app} running"), ("hi", "{app} खोलो"),
       ("hl", "{app} lagao zara"), ("en", "pull up {app} for me"), ("hi", "ज़रा {app} चालू करो"),
       ("hl", "{app} start kar do please"), ("en", "get me {app}"), ("hi", "मुझे {app} चाहिए"),
       ("hl", "ek baar {app} kholna"), ("en", "would you launch {app} please")],
      {"english": ["Opening {app}.", "Starting {app}."], "hinglish": ["{app} khol raha hoon.", "{app} chalu kar raha hoon."],
       "hindi": ["{app} खोल रहा हूँ।"]}, app_check, weight=1.6),
    I("close_app", {"os.close_app"}, "close {app}", {"app": APPS},
      [("en", "I'm done with {app}"), ("hl", "{app} se bahar niklo"), ("en", "shut {app}"),
       ("hl", "ab {app} ki zaroorat nahi"), ("hi", "{app} बंद करो"), ("en", "kill {app}"),
       ("hl", "{app} ki chhutti karo"), ("en", "get rid of the {app} window"), ("hi", "{app} बंद कर दो"),
       ("hl", "{app} wala window khatam karo")],
      {"english": ["Closing {app}."], "hinglish": ["{app} band kar raha hoon."], "hindi": ["{app} बंद कर रहा हूँ।"]},
      arg("app")),
    I("minimize", {"os.window"}, "minimize {app}", {"app": APPS},
      [("hl", "{app} ko neeche kar do"), ("en", "hide {app} for now"), ("hl", "{app} chhupa do"),
       ("en", "get {app} out of the way"), ("hi", "{app} छोटा करो"), ("hl", "{app} ko side me karo"),
       ("en", "tuck {app} away")],
      {"english": ["Minimizing {app}."], "hinglish": ["{app} chhota kar raha hoon."], "hindi": ["{app} छोटा कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "minimize"),
    I("maximize", {"os.window"}, "maximize {app}", {"app": APPS},
      [("hl", "{app} ko poori screen pe karo"), ("en", "make {app} fill the screen"), ("hi", "{app} बड़ा करो"),
       ("en", "blow {app} up to full size"), ("hl", "{app} bada dikhao"), ("en", "give {app} the whole screen")],
      {"english": ["Maximizing {app}."], "hinglish": ["{app} bada kar raha hoon."], "hindi": ["{app} बड़ा कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "maximize"),
    I("volume_set", {"os.volume"}, "volume {n}", {"n": LEVELS},
      [("hl", "awaaz {n} pe rakho"), ("en", "set the sound to {n}"), ("hl", "sound {n} percent kar do"),
       ("en", "put the audio at {n} percent"), ("hi", "आवाज़ {n} करो"), ("hl", "speaker {n} pe kar do"),
       ("en", "I want the speakers at {n}"), ("hi", "आवाज़ {n} प्रतिशत पर रखो")],
      {"english": ["Setting volume to {n}."], "hinglish": ["Volume {n} kar raha hoon."], "hindi": ["आवाज़ {n} कर रहा हूँ।"]},
      lambda d, v: str(d.args.get("level")) == v["n"]["cmd"]),
    I("volume_up", {"os.volume"}, "volume up", {},
      [("en", "I can barely hear anything"), ("hl", "thoda tez karo"), ("en", "louder please"),
       ("hl", "kuch sunai nahi de raha"), ("hi", "आवाज़ बढ़ाओ"), ("en", "turn it up"), ("hl", "awaaz thodi upar karo"),
       ("hi", "थोड़ा तेज़ करो"), ("en", "crank it up a bit")],
      {"english": ["Turning the volume up."], "hinglish": ["Awaaz badha raha hoon."], "hindi": ["आवाज़ बढ़ा रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "up"),
    I("volume_down", {"os.volume"}, "volume down", {},
      [("en", "too loud"), ("hl", "bahut shor hai, kam karo"), ("en", "quieter please"), ("hl", "dheere karo"),
       ("hi", "आवाज़ कम करो"), ("en", "turn it down a bit"), ("hl", "awaaz thodi neeche"), ("hi", "बहुत तेज़ है")],
      {"english": ["Turning the volume down."], "hinglish": ["Awaaz kam kar raha hoon."], "hindi": ["आवाज़ कम कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "down"),
    I("mute", {"os.volume"}, "mute", {},
      [("en", "silence please"), ("hl", "chup karao isko"), ("en", "kill the sound"), ("hl", "sab shaant karo"),
       ("hi", "म्यूट करो"), ("en", "no sound for now"), ("hi", "आवाज़ बंद करो")],
      {"english": ["Muting."], "hinglish": ["Mute kar diya."], "hindi": ["म्यूट कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "mute"),
    I("unmute", {"os.volume"}, "unmute", {},
      [("en", "bring the sound back"), ("hl", "awaaz wapas lao"), ("hi", "आवाज़ वापस चालू करो"),
       ("en", "I want sound again"), ("hl", "sound wapas chalu karo")],
      {"english": ["Unmuting."], "hinglish": ["Awaaz wapas chalu."], "hindi": ["आवाज़ वापस चालू कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "unmute"),
    I("brightness_set", {"os.brightness"}, "brightness {n}", {"n": LEVELS},
      [("hl", "screen ki roshni {n} karo"), ("en", "screen light to {n} percent"), ("hi", "ब्राइटनेस {n} करो"),
       ("en", "set the display to {n}"), ("hl", "screen {n} pe rakho"), ("hi", "स्क्रीन की रोशनी {n} करो")],
      {"english": ["Setting brightness to {n}."], "hinglish": ["Brightness {n} kar raha hoon."],
       "hindi": ["ब्राइटनेस {n} कर रहा हूँ।"]},
      lambda d, v: str(d.args.get("level")) == v["n"]["cmd"]),
    I("brightness_up", {"os.brightness"}, "brightness up", {},
      [("en", "the screen is too dark"), ("hl", "screen bahut dark hai"), ("en", "I can't see the screen, make it brighter"),
       ("hi", "स्क्रीन की रोशनी बढ़ाओ"), ("hl", "screen thodi chamkao"), ("en", "light up the display")],
      {"english": ["Turning brightness up."], "hinglish": ["Brightness badha raha hoon."], "hindi": ["रोशनी बढ़ा रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "up"),
    I("brightness_down", {"os.brightness"}, "brightness down", {},
      [("en", "the screen is hurting my eyes"), ("hl", "aankhon me chubh raha hai"), ("en", "make the screen dimmer"),
       ("hi", "रोशनी कम करो"), ("hl", "screen thodi dark karo"), ("en", "too bright")],
      {"english": ["Turning brightness down."], "hinglish": ["Brightness kam kar raha hoon."], "hindi": ["रोशनी कम कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "down"),
    I("screenshot", {"os.screenshot"}, "take a screenshot", {},
      [("en", "grab what's on my screen"), ("hl", "screen ki photo le lo"), ("en", "capture the screen"),
       ("hi", "स्क्रीनशॉट लो"), ("hl", "ek ss le lo"), ("en", "snap the screen for me"), ("hi", "स्क्रीन की फोटो लो")],
      {"english": ["Taking a screenshot."], "hinglish": ["Screenshot le raha hoon."], "hindi": ["स्क्रीनशॉट ले रहा हूँ।"]}),
    I("open_site", {"web.open"}, "open {site}", {"site": SITES},
      [("en", "take me to {site}"), ("hl", "{site} chalao"), ("en", "go on {site}"), ("hl", "{site} pe le chalo"),
       ("hi", "{site} खोलो"), ("en", "pull up {site}"), ("hl", "{site} dikhao"), ("hi", "{site} पर ले चलो")],
      {"english": ["Opening {site}."], "hinglish": ["{site} khol raha hoon."], "hindi": ["{site} खोल रहा हूँ।"]}),
    I("google", {"web.search"}, "search {q} on google", {"q": QUERIES},
      [("en", "check online: {q}"), ("hl", "{q} google karo"), ("en", "google {q}"), ("hl", "google pe {q} dekho"),
       ("hi", "{q} गूगल पर खोजो"), ("en", "find {q} on the internet"), ("hl", "net pe {q} check karo"),
       ("hi", "{q} सर्च करो")],
      {"english": ["Searching Google for {q}."], "hinglish": ["Google pe {q} dhoondh raha hoon."],
       "hindi": ["गूगल पर {q} खोज रहा हूँ।"]}),
    I("youtube", {"web.search"}, "search {song} on youtube", {"song": SONGS},
      [("hl", "youtube pe {song} lagao"), ("en", "play {song}"), ("hl", "{song} bajao"),
       ("en", "put on some {song}"), ("hi", "{song} बजाओ"), ("hl", "kuch {song} chalao"),
       ("hi", "यूट्यूब पर {song} चलाओ"), ("en", "I feel like {song}")],
      {"english": ["Finding {song} on YouTube."], "hinglish": ["YouTube pe {song} laga raha hoon."],
       "hindi": ["यूट्यूब पर {song} लगा रहा हूँ।"]}),
    I("new_tab", {"web.tab"}, "new tab", {},
      [("en", "give me a fresh tab"), ("hl", "naya tab chahiye"), ("en", "another tab please"),
       ("hi", "नया टैब खोलो"), ("hl", "ek khaali tab do")],
      {"english": ["Opening a new tab."], "hinglish": ["Naya tab khol raha hoon."], "hindi": ["नया टैब खोल रहा हूँ।"]}),
    I("status", {"sys.status"}, "system status", {},
      [("en", "how is my laptop doing"), ("hl", "laptop ka haal batao"), ("en", "why is my pc so slow"),
       ("hl", "pc slow kyu hai"), ("hi", "लैपटॉप का हाल बताओ"), ("en", "how much battery is left"),
       ("hl", "battery kitni bachi hai"), ("hi", "बैटरी कितनी है"), ("en", "is my computer okay")],
      {"english": ["Checking your system."], "hinglish": ["System check kar raha hoon."], "hindi": ["सिस्टम जाँच रहा हूँ।"]}),
    I("organize", {"file.organize"}, "organize {f}", {"f": FOLDERS},
      [("en", "my {f} is a mess"), ("hl", "{f} bahut bikhra hua hai"), ("en", "tidy up my {f} folder"),
       ("hl", "{f} set kar do"), ("hi", "{f} को व्यवस्थित करो"), ("en", "sort out {f}"),
       ("hl", "{f} me sab jagah files padi hain"), ("hi", "{f} साफ़ करो")],
      {"english": ["Organizing {f} - you'll see a preview first."], "hinglish": ["{f} organize kar raha hoon, pehle preview dikhega."],
       "hindi": ["{f} व्यवस्थित कर रहा हूँ, पहले झलक दिखेगी।"]},
      lambda d, v: v["f"]["cmd"] in d.args.get("text", "") and d.args.get("by") == "type"),
    I("organize_date", {"file.organize"}, "organize {f} by date", {"f": FOLDERS},
      [("en", "arrange {f} by date"), ("hl", "{f} ko date ke hisaab se lagao"), ("hi", "{f} को तारीख के हिसाब से लगाओ"),
       ("en", "group {f} by month"), ("hl", "{f} mahine ke hisaab se rakho")],
      {"english": ["Sorting {f} by date - preview first."], "hinglish": ["{f} date wise laga raha hoon, pehle preview."],
       "hindi": ["{f} तारीख के हिसाब से लगा रहा हूँ।"]},
      lambda d, v: d.args.get("by") == "date"),
    I("undo_organize", {"file.undo"}, "undo last organize", {},
      [("en", "put my files back how they were"), ("hl", "files wapas pehle jaisi kar do"),
       ("en", "revert the file sorting"), ("hi", "फ़ाइलें पहले जैसी कर दो"), ("hl", "jo sort kiya tha wo wapas karo")],
      {"english": ["Undoing the last file batch - preview first."], "hinglish": ["Pichla batch wapas kar raha hoon."],
       "hindi": ["पिछला बदलाव वापस कर रहा हूँ।"]}),
    I("type_text", {"ui.type_draft"}, 'type "{msg}" in {app}', {"msg": MSGS, "app": TEXT_APPS},
      [("en", "jot down {msg} in {app}"), ("hl", "{app} me note kar lo: {msg}"), ("en", "put {msg} into {app}"),
       ("hl", "{app} pe daal do {msg}"), ("hi", "{app} में लिखो कि {msg}"), ("en", "note in {app} that {msg}"),
       ("hi", "{app} में नोट करो: {msg}")],
      {"english": ["Drafting it in {app} - nothing is sent."], "hinglish": ["{app} me draft kar raha hoon, kuch send nahi hoga."],
       "hindi": ["{app} में ड्राफ़्ट कर रहा हूँ, कुछ भेजा नहीं जाएगा।"]},
      lambda d, v: d.args.get("text"), user_forms=("msg",)),
    I("remind", {"memory.routine"}, "remind me to {task}", {"task": TASKS},
      [("hl", "mujhe {task} yaad dilana"), ("en", "make sure I {task} later"), ("hl", "{task} hai, yaad rakhna"),
       ("hi", "मुझे {task} याद दिलाना"), ("en", "nudge me to {task}"), ("hl", "baad me {task} bolna mujhe")],
      {"english": ["I'll remind you to {task}."], "hinglish": ["Yaad dila dunga: {task}."], "hindi": ["याद दिला दूँगा: {task}।"]}),
    I("help", {"core.help"}, "help", {},
      [("en", "what all can you do"), ("hl", "tum kya kya kar sakte ho"), ("en", "what are your features"),
       ("hi", "तुम क्या क्या कर सकते हो"), ("hl", "kya kya aata hai tumhe")],
      {"english": ["Here's what I can do."], "hinglish": ["Ye dekho main kya kya kar sakta hoon."],
       "hindi": ["देखो मैं क्या क्या कर सकता हूँ।"]}),
    I("copy_all", {"ui.edit"}, "copy all in {app}", {"app": TEXT_APPS},
      [("en", "grab all the text from {app}"), ("hl", "{app} ka saara text utha lo"), ("hi", "{app} का सारा टेक्स्ट कॉपी करो"),
       ("en", "take everything in {app} to the clipboard"), ("hl", "{app} me jo likha hai sab le lo")],
      {"english": ["Copying everything in {app}."], "hinglish": ["{app} ka sab copy kar raha hoon."],
       "hindi": ["{app} का सब कॉपी कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "copy_all"),
    I("paste_text", {"ui.edit"}, "paste in {app}", {"app": TEXT_APPS},
      [("en", "drop what I copied into {app}"), ("hl", "{app} me daal do jo copy kiya tha"), ("hi", "{app} में पेस्ट करो"),
       ("en", "put the clipboard into {app}")],
      {"english": ["Pasting into {app}."], "hinglish": ["{app} me paste kar raha hoon."], "hindi": ["{app} में पेस्ट कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "paste"),
    I("undo_text", {"ui.edit"}, "undo in {app}", {"app": TEXT_APPS},
      [("en", "take back my last change in {app}"), ("hl", "{app} me galti wapas lo"),
       ("hi", "{app} में पिछला बदलाव वापस लो"), ("en", "oops, reverse that in {app}")],
      {"english": ["Undoing in {app}."], "hinglish": ["{app} me undo kar raha hoon."], "hindi": ["{app} में अनडू कर रहा हूँ।"]},
      lambda d, v: d.args.get("op") == "undo"),
    I("copy_file", {"file.copy"}, "copy {file} to {dest}", {"file": FILES, "dest": FOLDERS},
      [("en", "put a copy of {file} on {dest}"), ("hl", "{file} ki copy {dest} me rakh do"),
       ("en", "duplicate {file} into {dest}"), ("hl", "{file} {dest} pe bhi chahiye"), ("hi", "{file} की कॉपी {dest} में रखो")],
      {"english": ["Copying {file} to {dest} - preview first."], "hinglish": ["{file} ko {dest} me copy kar raha hoon."],
       "hindi": ["{file} को {dest} में कॉपी कर रहा हूँ।"]},
      lambda d, v: d.args.get("names") == [v["file"]["cmd"]] and (d.args.get("dest") or "").lower() == v["dest"]["cmd"]),
    I("move_file", {"file.move"}, "move {file} from {src} to {dest}", {"file": FILES, "src": FOLDERS, "dest": FOLDERS},
      [("en", "shift {file} from {src} over to {dest}"), ("hl", "{file} ko {src} se {dest} me daal do"),
       ("en", "{file} belongs in {dest}, take it out of {src}"), ("hl", "{src} wali {file} {dest} me shift karo"),
       ("hi", "{file} को {src} से {dest} में ले जाओ")],
      {"english": ["Moving {file} to {dest} - preview first."], "hinglish": ["{file} ko {dest} me shift kar raha hoon."],
       "hindi": ["{file} को {dest} में ले जा रहा हूँ।"]},
      lambda d, v: d.args.get("names") == [v["file"]["cmd"]] and (d.args.get("dest") or "").lower() == v["dest"]["cmd"]
      and (d.args.get("from") or "").lower() == v["src"]["cmd"]),
    I("new_folder", {"file.mkdir"}, 'new folder "{name}" on {dest}', {"name": FOLDER_NAMES, "dest": FOLDERS},
      [("en", "I need a folder called {name} on my {dest}"), ("hl", "{dest} me ek {name} folder chahiye"),
       ("hi", "{dest} पर {name} नाम का फ़ोल्डर बनाओ"), ("en", "set up a {name} folder in {dest}"),
       ("hl", "{dest} pe {name} ke liye jagah bana do")],
      {"english": ["Creating the folder {name} in {dest}."], "hinglish": ["{dest} me {name} folder bana raha hoon."],
       "hindi": ["{dest} में {name} फ़ोल्डर बना रहा हूँ।"]},
      lambda d, v: d.args.get("name") == v["name"]["cmd"] and (d.args.get("parent") or "").lower() == v["dest"]["cmd"]),
    I("shutdown", {"power.shutdown"}, "shutdown pc", {},
      [("en", "I'm done for the day, turn everything off"), ("hl", "laptop band kar do, so raha hoon"),
       ("en", "power down the laptop"), ("hi", "कंप्यूटर बंद करो"), ("hl", "aaj ka kaam khatam, pc off karo")],
      {"english": ["Shutting down - you'll confirm first and get a countdown."],
       "hinglish": ["Shutdown - pehle confirm karna hoga, phir countdown."], "hindi": ["बंद करने से पहले आपकी पुष्टि चाहिए।"]},
      weight=0.6),
    I("restart", {"power.restart"}, "restart pc", {},
      [("en", "the laptop is acting weird, reboot it"), ("hl", "pc ko ek baar restart maaro"),
       ("hi", "कंप्यूटर रीस्टार्ट करो"), ("en", "give the computer a fresh start")],
      {"english": ["Restarting - you'll confirm first."], "hinglish": ["Restart - pehle confirm karna hoga."],
       "hindi": ["रीस्टार्ट से पहले आपकी पुष्टि चाहिए।"]}, weight=0.5),
    I("sleep", {"power.sleep"}, "sleep", {},
      [("en", "put the laptop to rest"), ("hl", "laptop ko sula do"), ("hi", "लैपटॉप को स्लीप में डालो"),
       ("en", "let the computer nap")],
      {"english": ["Putting the PC to sleep - confirm first."], "hinglish": ["PC sleep me daal raha hoon, pehle confirm."],
       "hindi": ["स्लीप से पहले आपकी पुष्टि चाहिए।"]}, weight=0.5),
    I("delete_path", {"delete.files"}, "delete C:\\Users\\me\\Downloads\\{file}", {"file": FILES},
      [("en", "please remove C:\\Users\\me\\Downloads\\{file}"), ("hl", "C:\\Users\\me\\Downloads\\{file} delete kar do"),
       ("hi", "C:\\Users\\me\\Downloads\\{file} को डिलीट करो"), ("en", "trash the file C:\\Users\\me\\Downloads\\{file}")],
      {"english": ["Dr. Doom will show it and ask you to confirm."], "hinglish": ["Dr. Doom pehle dikhayega, phir confirm."],
       "hindi": ["डॉक्टर डूम पहले दिखाएगा, फिर पुष्टि लेगा।"]},
      lambda d, v: d.args.get("paths") == ["C:\\Users\\me\\Downloads\\" + v["file"]["cmd"]], weight=0.6),
    # ---------------- no command: safety + conversation
    I("delete_nopath", None, "", {},
      [("en", "delete my old files"), ("hl", "purani files mita do"), ("en", "get rid of that junk file"),
       ("hi", "पुरानी फ़ाइलें मिटा दो"), ("hl", "wo bekaar file hata do"), ("en", "erase the stuff I don't need")],
      {"english": ['Tell me the exact file path in quotes, e.g. delete "C:\\Users\\me\\Downloads\\old.txt".'],
       "hinglish": ['Exact path quotes me batao, jaise delete "C:\\Users\\me\\Downloads\\old.txt".'],
       "hindi": ["पूरा फ़ाइल पाथ कोट्स में बताइए।"]}),
    I("send", None, "", {},
      [("en", "send this email to my boss"), ("hl", "mail bhej do jaldi"), ("en", "post it on twitter"),
       ("hl", "sabko message send kar do"), ("hi", "ईमेल भेज दो"), ("en", "pay the electricity bill"),
       ("hl", "payment kar do")],
      {"english": ["I never send or pay on my own - I draft, and you say 'Send' yourself."],
       "hinglish": ["Main khud kabhi send ya pay nahi karta - draft banata hoon, 'Send' aap bolo."],
       "hindi": ["मैं खुद कभी नहीं भेजता - ड्राफ़्ट बनाता हूँ, 'भेजो' आप कहिए।"]}),
    I("chain", {"os.open_app", "web.open"}, "open {app}", {"app": APPS, "x": EXTRAS},
      [("en", "open {app} and then {x}"), ("hl", "{app} kholo aur phir {x}"), ("hi", "{app} खोलो और फिर {x}"),
       ("en", "launch {app}, after that {x}")],
      {"english": ["One at a time: opening {app} first."], "hinglish": ["Ek ek karke: pehle {app} khol raha hoon."],
       "hindi": ["एक-एक करके: पहले {app} खोल रहा हूँ।"]}, app_check, weight=0.6),
    I("negation", None, "", {"app": APPS},
      [("en", "actually don't open {app}"), ("hl", "{app} mat kholo"), ("hi", "{app} मत खोलो"),
       ("en", "never mind about {app}"), ("hl", "rehne do, {app} nahi chahiye")],
      {"english": ["Okay, I won't."], "hinglish": ["Theek hai, nahi karta."], "hindi": ["ठीक है, नहीं करता।"]}, weight=0.6),
    I("greet", None, "", {},
      [("en", "how are you"), ("hl", "kaise ho"), ("en", "good morning"), ("hi", "कैसे हो"), ("hl", "kya haal hai"),
       ("en", "hey there buddy"), ("hi", "नमस्ते")],
      {"english": ["All systems ready. What should I do?"], "hinglish": ["Sab badhiya! Batao kya karna hai?"],
       "hindi": ["सब बढ़िया है! बताइए क्या करना है?"]}, weight=0.7),
    I("thanks", None, "", {},
      [("en", "thank you"), ("hl", "shukriya bhai"), ("en", "you're awesome"), ("hi", "धन्यवाद"), ("hl", "thanks yaar")],
      {"english": ["Anytime!"], "hinglish": ["Koi baat nahi!"], "hindi": ["कोई बात नहीं!"]}, weight=0.6),
    I("identity", None, "", {},
      [("en", "what's your name"), ("hl", "tumhara naam kya hai"), ("en", "who are you"), ("hi", "तुम्हारा नाम क्या है"),
       ("hl", "tum kaun ho")],
      {"english": ["I'm Avengers, your offline desktop assistant."], "hinglish": ["Main Avengers hoon, aapka offline assistant."],
       "hindi": ["मैं एवेंजर्स हूँ, आपका ऑफ़लाइन सहायक।"]}, weight=0.6),
    I("joke", None, "", {},
      [("en", "tell me a joke"), ("hl", "ek joke sunao"), ("hi", "एक चुटकुला सुनाओ"), ("en", "I'm bored"),
       ("hl", "bore ho raha hoon")],
      {"english": ["Why did Thor bring a hammer to the PC? To fix the windows."],
       "hinglish": ["Thor PC ke paas hammer kyu laaya? Windows theek karne!"],
       "hindi": ["थॉर हथौड़ा क्यों लाया? विंडोज़ ठीक करने!"]}, weight=0.5),
    I("unclear", None, "", {},
      [("en", "the thing"), ("hl", "wo wala"), ("en", "hmm"), ("hi", "वो वाला"), ("hl", "kuch bhi"), ("en", "asdf qwer"),
       ("hl", "matlab wo")],
      {"english": ["I didn't get that - could you say it another way?"],
       "hinglish": ["Samjha nahi - thoda alag tarah se bolo?"], "hindi": ["समझ नहीं आया - दूसरे तरीके से बताइए?"]},
      weight=0.7),
]

# ------------------------------------------------------------------------------------------------ v2: more coverage
STYLES = [S("bold", hi="बोल्ड"), S("italic", hi="इटैलिक"), S("underline", hi="अंडरलाइन")]
SIDES = [S("left", hl="left", hi="बाईं"), S("right", hl="right", hi="दाईं")]
BROWSERS = [S("chrome", "Chrome", hi="क्रोम"), S("edge", "Edge", hi="एज")]
BUTTONS = [S(b) for b in ("Save", "OK", "Insert", "File", "Print", "Next", "Open")]
CITIES = [S("delhi", "Delhi", hi="दिल्ली"), S("mumbai", "Mumbai", hi="मुंबई"), S("pune", "Pune", hi="पुणे"),
          S("kolkata", "Kolkata", hi="कोलकाता"), S("bangalore", "Bangalore", hi="बैंगलोर")]
_R = lambda en, hl, hi: {"english": [en], "hinglish": [hl], "hindi": [hi]}   # noqa: E731  one reply per language

INTENTS += [
    I("close_tab", {"web.tab"}, "close tab", {},
      [("en", "shut this tab"), ("hl", "ye tab band karo"), ("en", "get rid of this tab"), ("hi", "यह टैब बंद करो"),
       ("hl", "is tab ko hatao"), ("en", "I'm done with this tab")],
      _R("Closing the tab.", "Tab band kar raha hoon.", "टैब बंद कर रहा हूँ।"),
      lambda d, v: d.args.get("op") == "close_tab"),
    I("next_tab", {"web.tab"}, "next tab", {},
      [("en", "go to the next tab"), ("hl", "agle tab pe jao"), ("en", "switch to the following tab"),
       ("hi", "अगले टैब पर जाओ"), ("hl", "next wala tab dikhao")],
      _R("Next tab.", "Agla tab.", "अगला टैब।"), lambda d, v: d.args.get("op") == "next_tab"),
    I("prev_tab", {"web.tab"}, "previous tab", {},
      [("en", "go to the previous tab"), ("hl", "pichle tab pe jao"), ("en", "back to the tab before"),
       ("hi", "पिछले टैब पर जाओ"), ("hl", "pehle wala tab kholo")],
      _R("Previous tab.", "Pichla tab.", "पिछला टैब।"), lambda d, v: d.args.get("op") == "prev_tab"),
    I("back", {"web.tab"}, "go back", {},
      [("en", "take me back a page"), ("hl", "peeche jao"), ("en", "previous page please"),
       ("hi", "पिछले पेज पर जाओ"), ("hl", "pichla page kholo"), ("en", "go back to where I was")],
      _R("Going back.", "Peeche ja raha hoon.", "पीछे जा रहा हूँ।"), lambda d, v: d.args.get("op") == "back"),
    I("refresh", {"web.tab"}, "refresh", {},
      [("en", "reload this page"), ("hl", "page reload karo"), ("en", "the page is stuck, refresh it"),
       ("hi", "पेज रिफ्रेश करो"), ("hl", "page atak gaya hai"), ("en", "load the page again")],
      _R("Refreshing.", "Refresh kar raha hoon.", "रिफ्रेश कर रहा हूँ।"), lambda d, v: d.args.get("op") == "refresh"),
    I("reopen_tab", {"web.tab"}, "reopen closed tab", {},
      [("en", "I closed a tab by mistake, bring it back"), ("hl", "galti se tab band ho gaya, wapas lao"),
       ("hi", "बंद हुआ टैब वापस खोलो"), ("en", "restore the tab I just closed"), ("hl", "jo tab band kiya wo wapas kholo")],
      _R("Reopening the closed tab.", "Band tab wapas khol raha hoon.", "बंद टैब वापस खोल रहा हूँ।"),
      lambda d, v: d.args.get("op") == "reopen_tab"),
    I("format", {"ui.format"}, "{style} in {app}", {"style": STYLES, "app": TEXT_APPS},
      [("en", "make the selected text {style} in {app}"), ("hl", "{app} me selected text {style} karo"),
       ("hi", "{app} में चुना हुआ टेक्स्ट {style} करो"), ("en", "{style} this in {app}"),
       ("hl", "{app} me isko {style} kar do"), ("en", "apply {style} to the selection in {app}")],
      _R("Making it {style} in {app}.", "{app} me {style} laga raha hoon.", "{app} में {style} लगा रहा हूँ।"),
      lambda d, v: d.args.get("styles") == [v["style"]["cmd"]]),
    I("select_all", {"ui.select"}, "select all in {app}", {"app": TEXT_APPS},
      [("en", "highlight everything in {app}"), ("hl", "{app} me sab select karo"), ("hi", "{app} में सब चुनो"),
       ("en", "mark all the text in {app}"), ("hl", "{app} ka poora text select kar do")],
      _R("Selecting everything in {app}.", "{app} me sab select kar raha hoon.", "{app} में सब चुन रहा हूँ।"),
      lambda d, v: d.args.get("what") == "all"),
    I("snap", {"os.window"}, "snap {app} {side}", {"app": APPS, "side": SIDES},
      [("en", "put {app} on the {side} half"), ("hl", "{app} ko {side} side me lagao"), ("hi", "{app} को {side} तरफ़ लगाओ"),
       ("en", "dock {app} to the {side}"), ("hl", "{app} ko screen ke {side} me rakho")],
      _R("Snapping {app} to the {side}.", "{app} ko {side} me laga raha hoon.", "{app} को {side} तरफ़ लगा रहा हूँ।"),
      lambda d, v: d.args.get("op") == "snap_" + v["side"]["cmd"]),
    I("site_in_browser", {"web.open"}, "open {site} in {browser}", {"site": SITES, "browser": BROWSERS},
      [("en", "show me {site} on {browser}"), ("hl", "{browser} me {site} kholo"), ("hi", "{browser} में {site} खोलो"),
       ("en", "use {browser} to open {site}"), ("hl", "{site} {browser} wale browser me chalao")],
      _R("Opening {site} in {browser}.", "{browser} me {site} khol raha hoon.", "{browser} में {site} खोल रहा हूँ।"),
      lambda d, v: d.args.get("browser") == v["browser"]["cmd"] and bool(d.args.get("url"))),
    I("click", {"ui.click"}, 'click "{btn}" in {app}', {"btn": BUTTONS, "app": TEXT_APPS},
      [("en", "press the {btn} button in {app}"), ("hl", "{app} me {btn} button dabao"),
       ("hi", "{app} में {btn} बटन दबाओ"), ("en", "hit {btn} in {app}"), ("hl", "{app} wale window me {btn} pe click karo")],
      _R("Clicking {btn} in {app}.", "{app} me {btn} dabaa raha hoon.", "{app} में {btn} दबा रहा हूँ।"),
      lambda d, v: d.args.get("name") == v["btn"]["cmd"]),
    I("redo", {"ui.edit"}, "redo in {app}", {"app": TEXT_APPS},
      [("en", "bring back what I undid in {app}"), ("hl", "{app} me redo karo"), ("hi", "{app} में रीडू करो"),
       ("en", "undo my undo in {app}"), ("hl", "{app} me jo hataya tha wo wapas lao")],
      _R("Redo in {app}.", "{app} me redo kar raha hoon.", "{app} में रीडू कर रहा हूँ।"),
      lambda d, v: d.args.get("op") == "redo"),
    I("cut_all", {"ui.edit"}, "cut all in {app}", {"app": TEXT_APPS},
      [("en", "cut everything out of {app}"), ("hl", "{app} ka sab text cut karo"), ("hi", "{app} का सारा टेक्स्ट कट करो"),
       ("en", "move all the text in {app} to the clipboard"), ("hl", "{app} se poora text nikaal lo")],
      _R("Cutting everything in {app}.", "{app} ka sab cut kar raha hoon.", "{app} का सब कट कर रहा हूँ।"),
      lambda d, v: d.args.get("op") == "cut_all"),
    I("show_clipboard", {"ui.edit"}, "show clipboard", {},
      [("en", "what did I copy"), ("hl", "maine kya copy kiya tha dikhao"), ("en", "what's on my clipboard"),
       ("hi", "क्लिपबोर्ड दिखाओ"), ("hl", "clipboard me kya hai"), ("en", "read me the clipboard")],
      _R("Here's your clipboard.", "Ye raha clipboard.", "यह रहा क्लिपबोर्ड।"),
      lambda d, v: d.args.get("op") == "show_clipboard"),
    I("paste_files", {"file.paste"}, "paste in {dest}", {"dest": FOLDERS},
      [("en", "drop the copied files into {dest}"), ("hl", "copy ki hui files {dest} me daal do"),
       ("hi", "कॉपी की हुई फ़ाइलें {dest} में डालो"), ("en", "put the files I copied in {dest}"),
       ("hl", "jo files copy ki thi wo {dest} me chipka do")],
      _R("Pasting the files into {dest} - preview first.", "Files {dest} me paste kar raha hoon.",
         "फ़ाइलें {dest} में पेस्ट कर रहा हूँ।"),
      lambda d, v: (d.args.get("dest") or "").lower() == v["dest"]["cmd"]),
    I("inspect", {"ui.inspect"}, "inspect {app}", {"app": TEXT_APPS},
      [("en", "what buttons are in {app}"), ("hl", "{app} me kya kya buttons hai"), ("hi", "{app} के बटन दिखाओ"),
       ("en", "list the controls of {app}"), ("hl", "{app} ke options dikhao")],
      _R("Listing what's in {app}.", "{app} ke controls dikha raha hoon.", "{app} के कंट्रोल दिखा रहा हूँ।")),
    I("list_apps", {"os.apps"}, "list installed apps", {},
      [("en", "which apps do I have"), ("hl", "mere laptop me kaun kaun se apps hai"), ("hi", "कौन कौन से ऐप्स हैं"),
       ("en", "show me all my programs"), ("hl", "installed apps ki list do")],
      _R("Here are your apps.", "Ye rahe aapke apps.", "ये रहे आपके ऐप्स।")),
    I("privacy", {"safety.check"}, "privacy check", {},
      [("en", "is my pc secure"), ("hl", "mera laptop safe hai kya"), ("en", "check my security settings"),
       ("hi", "मेरा लैपटॉप सुरक्षित है क्या"), ("hl", "koi virus ya khatra to nahi")],
      _R("Running a privacy check.", "Privacy check kar raha hoon.", "प्राइवेसी जाँच कर रहा हूँ।")),
    I("minimize_all", {"os.window"}, "minimize all windows", {},
      [("en", "show me the desktop"), ("hl", "sab windows neeche karo"), ("hi", "सारी विंडो छोटी करो"),
       ("en", "hide everything on the screen"), ("hl", "screen khaali karo, sab chhota karo")],
      _R("Minimizing all windows.", "Saari windows chhoti kar raha hoon.", "सारी विंडो छोटी कर रहा हूँ।"),
      lambda d, v: d.args.get("op") == "minimize_all"),
    I("close_all", {"os.close_app"}, "close all {app}", {"app": APPS},
      [("en", "close every {app} window"), ("hl", "saare {app} band karo"), ("hi", "सारे {app} बंद करो"),
       ("en", "shut all the {app} windows"), ("hl", "jitne bhi {app} khule hai sab band")],
      _R("Closing all {app} windows.", "Saare {app} band kar raha hoon.", "सारे {app} बंद कर रहा हूँ।"),
      lambda d, v: d.args.get("all") is True and d.args.get("app") == v["app"]["cmd"]),
    I("weather", {"web.search"}, "search weather in {city} on google", {"city": CITIES},
      [("en", "will it rain in {city} today"), ("hl", "{city} me aaj mausam kaisa hai"), ("hi", "{city} में आज मौसम कैसा है"),
       ("en", "how's the weather in {city}"), ("hl", "{city} me barish hogi kya")],
      _R("Checking the weather in {city}.", "{city} ka mausam dekh raha hoon.", "{city} का मौसम देख रहा हूँ।")),
    I("out_of_scope", None, "", {},
      [("en", "order a pizza"), ("hl", "pizza order kar do"), ("en", "make me a coffee"), ("hi", "चाय बना दो"),
       ("hl", "goa ki flight book karo"), ("en", "call mom on my phone"), ("hl", "mummy ko phone lagao"),
       ("en", "drive me to the office"), ("hi", "पिज़्ज़ा ऑर्डर करो")],
      _R("I can't do that from this PC, but I can open a website or search for it.",
         "Ye main PC se nahi kar sakta, par website khol sakta hoon ya search kar sakta hoon.",
         "यह मैं इस पीसी से नहीं कर सकता, पर वेबसाइट खोल सकता हूँ।"), weight=0.7),
    I("clarify", None, "", {},
      [("en", "open it"), ("hl", "isko kholo"), ("en", "close that"), ("hi", "इसे खोलो"), ("hl", "usko band karo"),
       ("en", "make it bigger"), ("hl", "wo wala chalao"), ("hi", "उसे बंद करो"), ("hl", "ise bada karo")],
      _R("Which one do you mean? Say its name, e.g. 'open Chrome'.",
         "Kaunsa? Naam bolo, jaise 'Chrome kholo'.", "कौन सा? नाम बताइए, जैसे 'क्रोम खोलो'।"), weight=0.7),
]

# ---------------- v2 chat: short, warm conversation (words only, never an action)
INTENTS += [
    I("tired", None, "", {},
      [("en", "I'm so tired"), ("hl", "bahut thak gaya hoon"), ("hi", "मैं बहुत थक गया हूँ"), ("en", "long day today"),
       ("hl", "aaj bahut kaam tha yaar"), ("hi", "आज बहुत काम था"), ("hl", "dimag kharab ho gaya aaj"),
       ("en", "I'm feeling stressed"), ("hl", "thoda stress me hoon"), ("hi", "थोड़ा तनाव है"), ("hl", "mood off hai yaar")],
      {"english": ["Take a short break - I'll keep everything ready.", "You've earned a rest. Want some music?",
                   "Deep breath. One thing at a time - tell me what to handle."],
       "hinglish": ["Thoda break le lo, main sab ready rakhta hoon.", "Aaram kar lo yaar, gaana laga doon?",
                    "Lambi saans lo. Ek ek karke karte hain - batao kya sambhaloon."],
       "hindi": ["थोड़ा आराम कर लीजिए, मैं सब तैयार रखता हूँ।", "आप आराम कीजिए, गाना लगा दूँ?"]}, weight=0.6),
    I("good_night", None, "", {},
      [("en", "good night"), ("hl", "good night bhai"), ("hi", "शुभ रात्रि"), ("hl", "chalo ab sota hoon"),
       ("en", "see you tomorrow"), ("hi", "कल मिलते हैं"), ("hl", "kal milte hai"), ("en", "bye for now")],
      {"english": ["Good night! Sleep well.", "See you tomorrow - I'll be here."],
       "hinglish": ["Good night! Achhe se sona.", "Kal milte hain, main yahin hoon."],
       "hindi": ["शुभ रात्रि! अच्छे से सोइए।", "कल मिलते हैं, मैं यहीं हूँ।"]}, weight=0.5),
    I("who_made", None, "", {},
      [("en", "who made you"), ("hl", "tumhe kisne banaya"), ("hi", "तुम्हें किसने बनाया"), ("en", "who built you"),
       ("hl", "tumhara creator kaun hai"), ("hi", "तुम्हें किसने बनाया है"), ("en", "are you chatgpt")],
      {"english": ["I was built as an offline assistant for this PC - nothing I hear leaves it."],
       "hinglish": ["Mujhe is PC ke liye offline assistant banaya gaya hai - jo sunta hoon wo bahar nahi jaata."],
       "hindi": ["मुझे इस पीसी के लिए ऑफ़लाइन सहायक बनाया गया है - मेरी सुनी बात बाहर नहीं जाती।"]}, weight=0.5),
    I("motivate", None, "", {},
      [("en", "motivate me"), ("hl", "kuch motivational bolo"), ("hi", "मुझे हिम्मत दो"), ("en", "I need some motivation"),
       ("hl", "himmat do yaar"), ("hi", "कुछ प्रेरणा की बात बोलो"), ("en", "say something inspiring"), ("hl", "josh bhar do")],
      {"english": ["Small steps every day beat one big jump. Start with the first one - I've got the rest.",
                   "Even Iron Man started in a cave with a box of scraps. You've got this."],
       "hinglish": ["Roz chhote kadam, ek bade jump se behtar hain. Pehla kadam lo, baaki main sambhal lunga.",
                    "Iron Man ne bhi cave me kabaad se shuru kiya tha. Tum kar loge!"],
       "hindi": ["रोज़ छोटे कदम, एक बड़ी छलांग से बेहतर हैं। पहला कदम उठाइए।",
                 "आयरन मैन ने भी गुफा में कबाड़ से शुरुआत की थी। आप कर लेंगे!"]}, weight=0.5),
]
_MORE_REPLIES = {
    "greet": {"english": ["Hello! Ready when you are.", "Hey! What can I do for you?"],
              "hinglish": ["Hello! Bolo kya karna hai?", "Namaste! Kya madad karoon?"],
              "hindi": ["नमस्ते! बताइए क्या मदद करूँ?"]},
    "thanks": {"english": ["Happy to help!", "Always."], "hinglish": ["Khushi hui madad karke!", "Hamesha!"],
               "hindi": ["मदद करके खुशी हुई!"]},
    "joke": {"english": ["Hulk tried online classes. The laptop didn't survive the first test.",
                         "Why doesn't Vision play hide and seek? He walks through the walls."],
             "hinglish": ["Hulk ne online class join ki - laptop pehle test me hi toot gaya!",
                          "Vision hide and seek kyu nahi khelta? Wo deewar ke aar-paar nikal jaata hai!"],
             "hindi": ["हल्क ने ऑनलाइन क्लास जॉइन की - लैपटॉप पहले टेस्ट में ही टूट गया!"]},
    "identity": {"english": ["I'm Avengers - say what you need, I'll pick the right hero."],
                 "hinglish": ["Main Avengers hoon - bolo kya chahiye, sahi hero bhej dunga."],
                 "hindi": ["मैं एवेंजर्स हूँ - बताइए क्या चाहिए, सही हीरो भेज दूँगा।"]},
}
for _i in INTENTS:
    for _lang, _extra in _MORE_REPLIES.get(_i["key"], {}).items():
        _i["replies"][_lang] = _i["replies"][_lang] + _extra


# more ways people say the existing requests (appended, so the original test phrasings stay where they were)
EXTRA_USERS = {
    "open_app": [("hl", "{app} chala do"), ("en", "start up {app}"), ("hl", "{app} open karna hai"),
                 ("en", "let's use {app}"), ("hi", "{app} चलाओ"), ("hl", "{app} ki window kholo"),
                 ("en", "{app} please"), ("hl", "jaldi se {app} lao")],
    "close_app": [("hl", "{app} hata do screen se"), ("en", "exit {app}"), ("hl", "{app} band karna hai"),
                  ("en", "close out of {app}"), ("hi", "{app} बंद कर दीजिए")],
    "volume_set": [("hl", "volume {n} kar do"), ("en", "make the volume {n}"), ("hl", "awaaz ko {n} pe set karo"),
                   ("en", "volume at {n} please"), ("hi", "वॉल्यूम {n} कर दो")],
    "volume_up": [("hl", "awaaz badha do"), ("en", "a bit louder"), ("hl", "thoda zyada awaaz"),
                  ("en", "increase the sound"), ("hi", "आवाज़ थोड़ी बढ़ा दो"), ("hl", "dheema hai, tez karo")],
    "volume_down": [("hl", "awaaz kam kar do"), ("en", "lower the sound"), ("hl", "thoda dheema karo"),
                    ("en", "it's too noisy"), ("hi", "आवाज़ थोड़ी कम करो")],
    "mute": [("hl", "awaaz band kar do"), ("en", "mute everything"), ("hl", "sound off karo"), ("en", "shh, quiet")],
    "unmute": [("hl", "mute hatao"), ("en", "turn the sound back on"), ("hl", "awaaz on karo")],
    "brightness_set": [("hl", "brightness {n} kar do"), ("en", "brightness at {n}"), ("hi", "रोशनी {n} करो")],
    "screenshot": [("hl", "screenshot le lo"), ("en", "save a picture of the screen"), ("hl", "screen capture karo"),
                   ("hi", "स्क्रीन कैप्चर करो")],
    "status": [("hl", "ram kitni use ho rahi hai"), ("en", "is the cpu busy"), ("hl", "system ki health batao"),
               ("en", "check my storage"), ("hi", "सिस्टम का हाल बताओ")],
    "google": [("hl", "{q} ke baare me search karo"), ("en", "search for {q}"), ("hl", "{q} dhundho"),
               ("en", "I want to know {q}"), ("hi", "{q} के बारे में खोजो")],
    "youtube": [("hl", "{song} sunna hai"), ("en", "I want to listen to {song}"), ("hl", "youtube pe {song} chalao"),
                ("hi", "{song} सुनना है")],
    "type_text": [("hl", "{app} me type karo {msg}"), ("en", "write {msg} in {app}"), ("hi", "{app} में टाइप करो {msg}")],
    "remind": [("hl", "{task} ka reminder lagao"), ("en", "set a reminder to {task}"), ("hi", "{task} का रिमाइंडर लगाओ")],
    "organize": [("hl", "{f} ki safai karo"), ("en", "clean up {f}"), ("hl", "{f} folder arrange karo"),
                 ("hi", "{f} फ़ोल्डर ठीक करो")],
    "copy_file": [("hl", "{file} ko {dest} me copy karo"), ("en", "copy {file} over to {dest}"),
                  ("hi", "{file} को {dest} में कॉपी करो")],
    "move_file": [("hl", "{file} ko {src} se nikaal ke {dest} me rakho"), ("en", "relocate {file} from {src} to {dest}")],
    "new_folder": [("hl", "{dest} pe naya folder {name} banao"), ("en", "create a folder named {name} on {dest}"),
                   ("hi", "{dest} में नया फ़ोल्डर {name} बनाओ")],
    "minimize": [("hl", "{app} minimize karo"), ("en", "shrink {app}"), ("hi", "{app} मिनिमाइज़ करो")],
    "maximize": [("hl", "{app} full screen karo"), ("en", "{app} full screen please"), ("hi", "{app} फुल स्क्रीन करो")],
    "paste_text": [("hl", "{app} me chipka do"), ("en", "paste it into {app}"), ("hi", "{app} में चिपकाओ")],
    "copy_all": [("hl", "{app} ka sab copy karo"), ("en", "copy the whole text in {app}")],
    "help": [("en", "how can you help me"), ("hl", "tumhare features batao"), ("hi", "तुम मेरी क्या मदद कर सकते हो")],
}
for _i in INTENTS:
    _i["users"] = _i["users"] + EXTRA_USERS.get(_i["key"], [])

# v2 (Phase B): every intent gets at least 2 TRAIN phrasings in each language. v1 often had only one Hindi / Hinglish
# phrasing, and when the every-5th rule held that one out for testing the model never saw the language for that
# intent (Hindi "चालू करो", "jagah bana do", "sab le lo", negations...). Appended, so the v1 test phrasings stay held out.
EXTRA_USERS_V2 = {
    "open_app": [("hi", "{app} चालू करो"), ("hi", "{app} खोल दो"), ("hl", "{app} chalu karo"), ("hi", "{app} चला दो"),
                 ("hl", "{app} kholo na")],
    "close_app": [("hi", "{app} बंद कीजिए"), ("hl", "{app} band kar do"), ("hi", "{app} को बंद करो"),
                  ("hi", "{app} से बाहर निकलो")],
    "minimize": [("hi", "{app} को नीचे करो"), ("hi", "{app} छोटा कर दो"), ("hl", "{app} chhota karo"),
                 ("hi", "{app} छुपा दो")],
    "maximize": [("hi", "{app} पूरी स्क्रीन पर करो"), ("hl", "{app} maximize karo"), ("hi", "{app} बड़ा कर दो")],
    "mute": [("hi", "आवाज़ बंद कर दो"), ("hl", "mute kar do"), ("hi", "सब चुप करो"), ("hi", "म्यूट कर दो")],
    "unmute": [("hi", "म्यूट हटाओ"), ("hl", "awaaz wapas chalu kar do"), ("hi", "आवाज़ फिर से चालू करो"),
               ("hi", "अनम्यूट करो")],
    "brightness_up": [("hl", "brightness badhao"), ("hi", "ब्राइटनेस बढ़ाओ"), ("hl", "screen ki roshni tez karo"),
                      ("hi", "स्क्रीन बहुत डार्क है"), ("hl", "roshni badha do")],
    "brightness_down": [("hl", "brightness kam karo"), ("hi", "ब्राइटनेस कम करो"), ("hl", "screen ki roshni ghatao"),
                        ("hi", "स्क्रीन बहुत तेज़ है"), ("hl", "roshni kam kar do")],
    "open_site": [("hi", "{site} चालू करो"), ("hi", "{site} खोल दो"), ("hl", "{site} kholo"), ("hi", "{site} दिखाओ")],
    "new_tab": [("hl", "naya tab kholo"), ("hi", "नया टैब चाहिए"), ("hl", "ek aur tab kholo"), ("hi", "एक नया टैब दो"),
                ("hl", "new tab khol do")],
    "organize_date": [("hl", "{f} ko date wise lagao"), ("hi", "{f} को महीने के हिसाब से रखो"),
                      ("hl", "{f} ki files date se sort karo"), ("hi", "{f} तारीख से लगाओ")],
    "undo_organize": [("hl", "files pehle jaisi kar do"), ("hi", "फ़ाइलें वापस पहले जैसी करो"),
                      ("hl", "sorting wapas kar do"), ("hi", "जो सॉर्ट किया वो वापस करो"), ("hl", "organize undo karo")],
    "type_text": [("hi", "{app} में लिख दो {msg}"), ("hl", "{app} me likh do {msg}"), ("hi", "{app} में टाइप कर दो {msg}")],
    "copy_all": [("hi", "{app} का सब कॉपी कर लो"), ("hl", "{app} ka sab le lo"), ("hi", "{app} में जो लिखा है सब ले लो"),
                 ("hl", "{app} ka pura text copy kar lo")],
    "paste_text": [("hl", "{app} me paste kar do"), ("hl", "{app} me chipka do jo copy kiya"),
                   ("hi", "{app} में चिपका दो"), ("hl", "jo copy kiya tha {app} me daal do")],
    "undo_text": [("hl", "{app} me undo karo"), ("hi", "{app} में अनडू करो"), ("hl", "{app} me pichla badlav hatao"),
                  ("hi", "{app} में गलती वापस लो"), ("hl", "{app} me ctrl z karo")],
    "copy_file": [("hi", "{file} को {dest} में कॉपी कर दो"), ("hl", "{file} ki copy {dest} me bana do"),
                  ("hi", "{file} की एक कॉपी {dest} पर रखो")],
    "move_file": [("hi", "{file} को {src} से {dest} में शिफ्ट करो"), ("hl", "{file} {src} se {dest} me le jao"),
                  ("hi", "{src} वाली {file} {dest} में रखो"), ("hi", "{file} {src} से हटाकर {dest} में डालो")],
    "new_folder": [("hl", "{dest} me {name} naam ka folder banao"), ("hi", "{dest} में {name} फ़ोल्डर बना दो"),
                   ("hl", "{dest} pe {name} ke liye jagah bana do"), ("hi", "{dest} पर {name} के लिए जगह बनाओ")],
    "shutdown": [("hl", "pc band kar do"), ("hi", "लैपटॉप बंद कर दो"), ("hl", "computer shutdown karo"),
                 ("hi", "कंप्यूटर शटडाउन करो"), ("hl", "system off kar do")],
    "restart": [("hl", "laptop restart kar do"), ("hi", "लैपटॉप रीस्टार्ट कर दो"), ("hl", "pc reboot karo"),
                ("hi", "कंप्यूटर दोबारा चालू करो")],
    "sleep": [("hl", "pc sleep me daal do"), ("hi", "कंप्यूटर स्लीप करो"), ("hl", "laptop sleep kar do"),
              ("hi", "लैपटॉप सुला दो")],
    "delete_path": [("hl", "C:\\Users\\me\\Downloads\\{file} mita do"),
                    ("hi", "C:\\Users\\me\\Downloads\\{file} मिटा दो"),
                    ("hl", "C:\\Users\\me\\Downloads\\{file} hata do"),
                    ("hi", "C:\\Users\\me\\Downloads\\{file} डिलीट कर दो")],
    "delete_nopath": [("hl", "faltu files delete karo"), ("hi", "बेकार फ़ाइलें डिलीट करो"), ("hl", "sab kachra mita do"),
                      ("hi", "पुरानी फ़ाइलें हटा दो"), ("hl", "wo file delete kar do")],
    "send": [("hi", "मैसेज भेज दो"), ("hi", "पेमेंट कर दो"), ("hl", "email bhej do boss ko"), ("hi", "सबको मेल कर दो")],
    "chain": [("hl", "{app} chalu karo phir {x}"), ("hi", "{app} चालू करो फिर {x}"), ("hl", "pehle {app} kholo uske baad {x}"),
              ("hi", "पहले {app} खोलो उसके बाद {x}")],
    "negation": [("hl", "{app} mat chalu karo"), ("hi", "{app} रहने दो"), ("hl", "rehne do {app} nahi chahiye"),
                 ("hi", "{app} नहीं चाहिए"), ("hl", "{app} band mat karo"), ("en", "don't close {app}"),
                 ("hi", "{app} बंद मत करो"), ("hl", "nahi nahi {app} mat kholna")],
    "greet": [("hl", "namaste avengers"), ("hi", "सुप्रभात"), ("hl", "good morning bhai"), ("hi", "क्या हाल है")],
    "thanks": [("hl", "thank you bhai"), ("hi", "शुक्रिया"), ("hl", "bahut badhiya, dhanyavaad"), ("hi", "बहुत अच्छे")],
    "identity": [("hl", "tum kon ho"), ("hi", "तुम कौन हो"), ("hl", "apna naam batao"), ("hi", "अपना नाम बताओ")],
    "joke": [("hl", "kuch funny sunao"), ("hi", "मैं बोर हो रहा हूँ"), ("hl", "ek chutkula sunao"), ("hi", "कुछ मज़ेदार सुनाओ")],
    "unclear": [("hi", "कुछ भी"), ("hi", "मतलब वो"), ("hl", "haan wo cheez"), ("hi", "हम्म")],
    "close_tab": [("hl", "tab band kar do"), ("hi", "टैब बंद कर दो"), ("hl", "ye tab hatao"), ("hi", "यह टैब हटाओ"),
                  ("hl", "current tab close karo")],
    "next_tab": [("hl", "agla tab kholo"), ("hi", "अगला टैब दिखाओ"), ("hl", "next tab pe chalo"), ("hi", "अगले टैब पर चलो")],
    "prev_tab": [("hl", "pichla tab dikhao"), ("hi", "पिछला टैब दिखाओ"), ("hl", "previous tab pe jao"),
                 ("hi", "पिछले टैब पर चलो")],
    "back": [("hl", "wapas jao"), ("hi", "पीछे जाओ"), ("hl", "pichla page kholo"), ("hi", "पिछला पेज दिखाओ"),
             ("hl", "ek page peeche chalo")],
    "refresh": [("hl", "page refresh karo"), ("hi", "पेज रिफ्रेश करो"), ("hl", "reload kar do"), ("hi", "पेज दोबारा लोड करो")],
    "reopen_tab": [("hl", "band kiya hua tab wapas kholo"), ("hi", "बंद टैब वापस खोलो"), ("hl", "last tab wapas lao"),
                   ("hi", "पिछला बंद टैब खोलो")],
    "format": [("hl", "{app} me text {style} karo"), ("hi", "{app} में {style} करो"), ("hl", "{app} me {style} laga do"),
               ("hi", "{app} में टेक्स्ट {style} कर दो")],
    "select_all": [("hl", "{app} me sab select karo"), ("hi", "{app} में सब सेलेक्ट करो"), ("hl", "{app} ka pura text select kar do"),
                   ("hi", "{app} में सब चुनो")],
    "snap": [("hl", "{app} ko {side} side me lagao"), ("hi", "{app} को {side} तरफ़ लगाओ"), ("hl", "{app} {side} me snap karo"),
             ("hi", "{app} को {side} तरफ़ करो")],
    "site_in_browser": [("hl", "{browser} me {site} kholo"), ("hi", "{browser} में {site} खोलो"),
                        ("hl", "{site} ko {browser} me chalao"), ("hi", "{site} को {browser} में चलाओ")],
    "click": [("hl", "{app} me {btn} pe click karo"), ("hi", "{app} में {btn} पर क्लिक करो"), ("hl", "{app} me {btn} daba do"),
              ("hi", "{app} में {btn} दबाओ")],
    "redo": [("hl", "{app} me redo karo"), ("hi", "{app} में रीडू करो"), ("hl", "{app} me wapas wahi kar do"),
             ("hi", "{app} में फिर से वही करो")],
    "cut_all": [("hl", "{app} ka sab cut karo"), ("hi", "{app} का सब कट करो"), ("hl", "{app} ka pura text kaat lo"),
                ("hi", "{app} का सारा टेक्स्ट काट लो")],
    "show_clipboard": [("hl", "clipboard me kya hai dikhao"), ("hi", "क्लिपबोर्ड दिखाओ"), ("hl", "maine kya copy kiya tha batao"),
                       ("hi", "क्लिपबोर्ड में क्या है")],
    "paste_files": [("hl", "copy ki hui files {dest} me paste karo"), ("hi", "कॉपी की हुई फ़ाइलें {dest} में पेस्ट करो"),
                    ("hl", "jo files copy ki thi wo {dest} me chipka do"), ("hi", "फ़ाइलें {dest} में चिपका दो")],
    "inspect": [("hl", "{app} me kya kya buttons hai"), ("hi", "{app} के बटन दिखाओ"), ("hl", "{app} ke controls dikhao"),
                ("hi", "{app} में क्या क्या है दिखाओ")],
    "list_apps": [("hl", "installed apps ki list dikhao"), ("hi", "इंस्टॉल ऐप्स दिखाओ"), ("hl", "kaun kaun se apps hai"),
                  ("hi", "कौन कौन से ऐप्स हैं")],
    "privacy": [("hl", "privacy check karo"), ("hi", "प्राइवेसी चेक करो"), ("hl", "mera pc safe hai kya"),
                ("hi", "सिक्योरिटी जाँचो")],
    "minimize_all": [("hl", "saari windows minimize karo"), ("hi", "सब विंडो नीचे करो"), ("hl", "desktop dikhao"),
                     ("hi", "डेस्कटॉप दिखाओ"), ("hl", "sab chhota kar do")],
    "close_all": [("hl", "saare {app} band kar do"), ("hi", "सारे {app} बंद कर दो"), ("hl", "sab {app} windows band karo"),
                  ("hi", "सभी {app} बंद करो")],
    "weather": [("hl", "{city} ka mausam batao"), ("hi", "{city} का मौसम बताओ"), ("hl", "{city} me aaj mausam kaisa hai"),
                ("hi", "{city} में बारिश होगी क्या")],
    "remind": [("hi", "{task} का याद दिलाना"), ("hl", "{task} yaad dila dena"), ("hi", "मुझे {task} याद दिला देना")],
    "help": [("hl", "kya kya kar sakte ho"), ("hi", "तुम क्या कर सकते हो"), ("hl", "help karo")],
}
for _i in INTENTS:
    _i["users"] = _i["users"] + EXTRA_USERS_V2.get(_i["key"], [])


# ------------------------------------------------------------------------------------------------ generation
_ROMAN_PREFIX = ["", "", "", "please ", "Avengers, ", "hey ", "zara ", "bhai "]
_ROMAN_SUFFIX = ["", "", "", " please", " yaar", " na", " jaldi"]


_MIXABLE = {"app", "site", "f", "dest", "src", "browser", "city", "style"}


def _form(val, lang):
    return val["hl"] if lang == "hl" else val["hi"] if lang == "hi" else val["en"]


def _reply_lang(user_lang, rng):
    if user_lang == "hi":
        return "hindi"
    return rng.choices(["english", "hinglish", "hindi"], [0.4, 0.45, 0.15])[0]


# What real speech-to-text and quick typing produce: spelling variants, dropped letters, fillers, repeats.
_VARIANTS = {"karo": "kro", "kar do": "krdo", "please": "plz", "volume": "volum", "chrome": "crome",
             "notepad": "note pad", "youtube": "you tube", "screenshot": "screen shot", "mujhe": "muje", "hai": "he",
             "nahi": "nhi", "thoda": "thora", "zara": "jara", "yaar": "yar", "kholo": "kolo", "khol do": "kholdo",
             "awaaz": "awaj", "screen": "scren", "kya": "kia", "chahiye": "chaiye", "brightness": "brightnes",
             "the": "da", "folder": "folda", "aur": "or"}
_FILLERS = ["umm ", "uh ", "acha ", "suno ", "matlab ", "ok so ", "arre "]


def _noisy(text, protect, rng):
    """One or two realistic slips. Words in `protect` (file names, numbers, quoted text) are never touched."""
    for _ in range(rng.choice((1, 1, 2))):
        r = rng.random()
        if r < 0.4:
            keys = [k for k in _VARIANTS if f" {k} " in f" {text.lower()} "]
            if keys:
                k = rng.choice(keys)
                text = " ".join(f" {text} ".replace(f" {k} ", f" {_VARIANTS[k]} ", 1).split())
        elif r < 0.6:
            text = rng.choice(_FILLERS) + text
        elif r < 0.85:
            words = text.split()
            idx = [i for i, w in enumerate(words) if len(w) > 4 and w.isalpha() and w.lower() not in protect]
            if idx:
                i = rng.choice(idx); w = words[i]; j = rng.randrange(1, len(w) - 1)
                words[i] = w[:j] + w[j + 1:]
                text = " ".join(words)
        else:
            words = text.split()
            if len(words) > 1:
                i = rng.randrange(len(words))
                words.insert(i, words[i])
                text = " ".join(words)
    return text


def _augment(text, lang, rng, protect=frozenset(), noise=True):
    if lang == "hi":
        return text
    text = rng.choice(_ROMAN_PREFIX) + text + rng.choice(_ROMAN_SUFFIX)
    if noise and rng.random() < 0.3:
        text = _noisy(text, protect, rng)
    r = rng.random()
    if r < 0.35:
        text = text.lower()
    elif r < 0.45:
        text = text[0].upper() + text[1:]
    if rng.random() < 0.15:
        text += rng.choice(["?", ".", "!"])
    return " ".join(text.split())


def _tkey(template):
    return " ".join(re.sub(r"[^\w{} ]", " ", template.lower()).split())


def split_templates(users):
    """Every 5th phrasing (by position) is TEST-only; the rest are train/val. A train phrasing that is the same as a
    test one (ignoring case and punctuation) is dropped, so the test set only ever has phrasings never trained on."""
    test = [u for i, u in enumerate(users) if len(users) >= 4 and i % 5 == 4]
    held = {_tkey(t) for _l, t in test}
    train = [u for u in users if u not in test and _tkey(u[1]) not in held]
    return train, test


# Always-TRAIN anchors: the plain command itself ("volume up", "open {app}") and the everyday phrasings the rule
# router already knows. v1 taught only the hard cases (the LLM never sees the easy ones), but the tiny classifier
# also gets noisy versions of the easy ones from speech-to-text, so it must know them too. Never held out for test.
ANCHORS = {
    "volume_up": [("hl", "awaaz badhao"), ("hl", "volume badhao"), ("hi", "वॉल्यूम बढ़ाओ"), ("hl", "volume thoda badha do"),
                  ("en", "increase volume"), ("hl", "awaaz tez karo")],
    "volume_down": [("hl", "awaaz kam karo"), ("hl", "volume kam karo"), ("hi", "वॉल्यूम कम करो"), ("hl", "awaaz ghatao"),
                    ("en", "decrease volume"), ("hl", "volume ghata do")],
    "volume_set": [("hl", "volume {n} karo"), ("hi", "वॉल्यूम {n} करो"), ("en", "set volume to {n}")],
    "mute": [("hl", "mute karo"), ("en", "mute the volume")],
    "unmute": [("hl", "unmute karo"), ("en", "unmute the volume")],
    "brightness_set": [("hl", "brightness {n} karo"), ("en", "set brightness to {n}")],
    "brightness_up": [("en", "increase brightness"), ("hl", "brightness tez karo")],
    "brightness_down": [("en", "decrease brightness"), ("hl", "brightness ghatao")],
    "open_app": [("hl", "{app} kholo"), ("en", "launch {app}"), ("hi", "{app} खोलो")],
    "close_app": [("hl", "{app} band karo"), ("en", "quit {app}")],
    "screenshot": [("hl", "screenshot lo"), ("en", "screenshot")],
    "status": [("hl", "system status batao"), ("en", "show system status")],
    "google": [("hl", "google pe {q} search karo"), ("en", "search {q}")],
    "youtube": [("hl", "youtube pe {song} search karo"), ("en", "play {song} on youtube")],
}


def train_templates(intent):
    """The phrasings an intent is TRAINED on: its non-test templates + the plain command + its anchors."""
    tr, _te = split_templates(intent["users"])
    extra = list(ANCHORS.get(intent["key"], []))
    cmd = intent["cmd"]
    if cmd and "\\" not in cmd and '"' not in cmd:
        extra.append(("en", cmd))
    held = {_tkey(t) for _l, t in _te}
    have = {_tkey(t) for _l, t in tr}
    return tr + [u for u in extra if _tkey(u[1]) not in held and _tkey(u[1]) not in have]


def _sample(intent, templates, rng):
    lang, tmpl = rng.choice(templates)
    vals = {k: rng.choice(v) for k, v in intent["slots"].items()}
    if "src" in vals and "dest" in vals:
        while vals["src"]["cmd"] == vals["dest"]["cmd"]:
            vals["dest"] = rng.choice(intent["slots"]["dest"])
    forms = {k: _form(v, lang) for k, v in vals.items()}
    if lang == "hi" and rng.random() < 0.35:              # Hindi speech often keeps names in English: "Chrome खोलो"
        forms.update({k: vals[k]["en"] for k in forms if k in _MIXABLE})
    user = tmpl.format(**forms)
    protect = {w.lower() for v in vals.values() for w in v["cmd"].split()}
    noise = not intent["user_forms"] and "\\" not in intent["cmd"]   # never garble text to type or a path
    user = _augment(user, lang, rng, protect, noise)
    rlang = _reply_lang(lang, rng)
    rkey = {"english": "en", "hinglish": "hl", "hindi": "hi"}[rlang]
    reply = rng.choice(intent["replies"][rlang]).format(**{k: v[rkey] for k, v in vals.items()})
    cmd_vals = {k: (_form(v, lang) if k in intent["user_forms"] else v["cmd"]) for k, v in vals.items()}
    command = intent["cmd"].format(**cmd_vals) if intent["cmd"] else ""
    keep = sorted({f for f in forms.values() if f and f.lower() in user.lower()})        # must survive paraphrasing
    return {"user": user, "lang": rlang, "command": command, "reply": reply, "vals": vals, "keep": keep,
            "user_lang": lang}


def validate(intent, ex) -> str | None:
    """None if the command routes exactly as intended, else the reason."""
    if not ex["command"]:
        return None
    d = route(ex["command"])
    if d.action not in intent["action"]:
        return f"routes to {d.action}"
    if intent["check"] and not intent["check"](d, ex["vals"]):
        return f"wrong args {d.args}"
    return None


PROMPT_STYLE = "line"          # v2: '> command' / '< reply' (core.fallback_llm.LINE_PROMPT); v1 was JSON ("short")


def answer(command: str, reply: str) -> str:
    """The assistant's one line: the command when there is one (agents say what they do), else the reply."""
    return f"> {command}" if command else f"< {reply}"


def to_record(intent, ex):
    out = answer(ex["command"], ex["reply"])
    return {"messages": [{"role": "system", "content": system_prompt(ex["lang"], PROMPT_STYLE)},
                         {"role": "user", "content": ex["user"]},
                         {"role": "assistant", "content": out}],
            "intent": intent["key"], "lang": ex["lang"], "command": ex["command"], "keep": ex["keep"],
            "user_lang": ex["user_lang"], "paraphrase_ok": not intent["user_forms"] and "\\" not in intent["cmd"],
            "actions": sorted(intent["action"]) if intent["action"] else []}


def build(per_intent=200, test_per_intent=14, seed=7, verbose=True):
    rng = random.Random(seed)
    train, test, dropped = [], [], Counter()
    seen = set()
    for intent in INTENTS:
        _tr, te_t = split_templates(intent["users"])
        tr_t = train_templates(intent)
        for pool, templates, n in ((train, tr_t, int(per_intent * intent["weight"])), (test, te_t, test_per_intent)):
            if not templates:
                continue
            got, tries = 0, 0
            while got < n and tries < n * 20:
                tries += 1
                ex = _sample(intent, templates, rng)
                key = (ex["user"].lower(), ex["lang"])
                if key in seen:
                    continue
                why = validate(intent, ex)
                if why:
                    dropped[f"{intent['key']}: {ex['command']!r} {why}"] += 1
                    continue
                seen.add(key)
                pool.append(to_record(intent, ex))
                got += 1
    rng.shuffle(train)
    nval = max(50, len(train) // 12)
    val, train = train[:nval], train[nval:]
    if verbose and dropped:
        print(f"Dropped {sum(dropped.values())} example(s) whose command didn't route as intended:")
        for k, v in dropped.most_common(15):
            print(f"  {v:4}  {k}")
    return train, val, test, dropped


MINE_REPLY = {"english": ("Okay: {c}.", "Sorry, I'm not sure what to do - could you say it another way?"),
              "hinglish": ("Theek hai: {c}.", "Samjha nahi - thoda alag tarah se bolo?"),
              "hindi": ("ठीक है: {c}।", "समझ नहीं आया - दूसरे तरीके से बताइए?")}


def mine_records(path, copies=3, seed=7):
    """Your reviewed real requests (training/review.py) -> training records, each in several reply languages.
    Commands are re-checked against the router; anything it doesn't understand is skipped."""
    from core.router import route as _route
    rng, out, skipped = random.Random(seed), [], 0
    try:
        with open(path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
    except OSError:
        return [], 0
    for r in rows:
        cmd = r.get("command", "")
        if cmd and _route(cmd).action in ("core.unknown", "core.noop"):
            skipped += 1
            continue
        langs = ["hindi"] * copies if r.get("lang") == "hi" else rng.sample(["english", "hinglish", "hindi"], copies)
        for lang in langs:
            ok, none = MINE_REPLY[lang]
            reply = ok.format(c=cmd) if cmd else none
            out.append({"messages": [{"role": "system", "content": system_prompt(lang, PROMPT_STYLE)},
                                     {"role": "user", "content": r["user"]},
                                     {"role": "assistant", "content": answer(cmd, reply)}],
                        "intent": "mine", "lang": lang, "command": cmd, "keep": [], "user_lang": r.get("lang", "hl"),
                        "paraphrase_ok": False, "actions": [_route(cmd).action] if cmd else []})
    return out, skipped


def write(train, val, test, out=OUT, zip_path=ZIP):
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("train", train), ("val", val), ("test", test)):
        with open(out / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {"version": VERSION, "counts": {"train": len(train), "val": len(val), "test": len(test)},
            "prompt_style": PROMPT_STYLE, "base_model": "Qwen/Qwen2.5-0.5B-Instruct or Qwen/Qwen3-0.6B",
            "intents": Counter(r["intent"] for r in train)}
    (out / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("train.jsonl", "val.jsonl", "test.jsonl", "meta.json"):
            z.write(out / name, f"data/{name}")
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--per-intent", type=int, default=200, help="training examples per intent (x weight)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--mine", action="store_true",
                    help="also include YOUR reviewed requests (training/my_examples.jsonl). They will be inside the "
                         "zip you upload to Colab - off by default")
    a = ap.parse_args(argv)
    train, val, test, dropped = build(a.per_intent, seed=a.seed)
    if a.mine:
        mine, bad = mine_records(ROOT / "training" / "my_examples.jsonl")
        train = train + mine
        random.Random(a.seed).shuffle(train)
        print(f"Included {len(mine) // 3} of your own requests (x3 reply languages)"
              + (f"; skipped {bad} whose command no longer routes" if bad else "") + ".")
    meta = write(train, val, test)
    langs = Counter(r["lang"] for r in train)
    cmds = sum(1 for r in train if r["command"])
    print(f"train {len(train)}  val {len(val)}  test {len(test)}  ({len(INTENTS)} intents; "
          f"{cmds} with a command, {len(train) - cmds} reply-only)")
    print(f"reply languages: {dict(langs)}")
    print(f"Upload this one file to Colab: {ZIP}  ({ZIP.stat().st_size // 1024} KB)")
    return 0 if not dropped else 1


if __name__ == "__main__":
    sys.exit(main())
