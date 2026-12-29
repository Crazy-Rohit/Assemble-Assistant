"""Builds training/avengers_finetune.ipynb (the Colab notebook) - edit HERE, not in the .ipynb.

    python training/build_notebook.py                 writes training/avengers_finetune.ipynb
    python training/build_notebook.py other.ipynb

v2 (Phase C): dataset v2 in the one-line format ('> command' / '< reply'), our own ChatML prompt for every base model
(the same text core/fallback_llm.chatml() sends on the laptop), and a second base model (Qwen3-0.6B) trained in the
same Run All, so both can be compared on the laptop.
"""
import json
import sys
from pathlib import Path

cells = []
PIPELINE = {}          # step name -> code, re-run for the second model in step 14


def md(s):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": s.strip("\n").splitlines(True)})


def code(s, step=None):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                  "source": s.strip("\n").splitlines(True)})
    if step:
        assert "\n!" not in "\n" + s, f"step {step} is re-run with exec(): no ! shell lines"
        PIPELINE[step] = s.strip("\n")


md(r"""
# Avengers v2 - fine-tune the fallback model (Colab T4 GPU, works in VS Code and in the browser)

Teaches the model to turn English / Hinglish / Hindi requests into **one short line**: `> open chrome` (a command)
or `< Theek hai, nahi karta.` (words only), then packs it into one small **GGUF** file for the laptop.
One **Run All** trains **two** models, one after the other, so the laptop can keep the better one:
1. **Qwen2.5-0.5B-Instruct** (same base as v1, ~380 MB file)
2. **Qwen3-0.6B** (newer, a bit bigger, step 14; set `SECOND = ""` in step 4 to skip it)

Takes about **60-90 minutes** (boost ~15 min, each model ~25-35 min).

### In VS Code (Colab extension) - the only manual steps
1. **Kernel:** top right *Select Kernel > Colab > Auto Connect* (or *New Colab Server*) and pick a **T4 GPU**.
2. **Upload the data:** in the VS Code Explorer, right-click **`training/avengers_data.zip`** > **Upload to Colab**.
3. **Run All** (toolbar). Keep VS Code open (the server stops after a while without it).
4. **Download** (step 12 and step 14 list the files): from the **Colab** sidebar > *Contents* > `avengers_out`,
   right-click every **`.partNN`** file and **`manifest.json`** > **Download...**, all into ONE folder on the PC
   (for example `C:\Rohit Files\AvengersAgents\Colab_Files`). Then tell Claude - it joins, installs and compares them.

*(In the browser instead: Runtime > Change runtime type > T4 GPU; upload the zip with the Files panel on the left;
Run all; download the .gguf files from the Files panel.)*
""")

md("## 0. Setup check (run this first - nothing is installed or changed)")
code(r"""
import os, sys, shutil, socket, subprocess
ok = lambda b: "OK  " if b else "FAIL"
gpu = subprocess.run("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader", shell=True,
                     capture_output=True, text=True).stdout.strip()
ram_gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
disk_gb = shutil.disk_usage("/content").free / 2**30
def online(host):
    try:
        socket.create_connection((host, 443), timeout=5).close(); return True
    except OSError:
        return False
DATA = next((p for p in ("/content/avengers_data.zip", "avengers_data.zip", "/content/drive/MyDrive/avengers_data.zip")
             if os.path.isfile(p)), None)
checks = [
    (bool(gpu), f"GPU: {gpu or 'none - Select Kernel > Colab > a T4 GPU server'}"),
    ("T4" in gpu, "GPU is a T4 (other GPUs work too; settings are tuned for a T4)"),
    (ram_gb > 10, f"RAM {ram_gb:.1f} GB"),
    (disk_gb > 35, f"free disk {disk_gb:.0f} GB (needs ~35 GB: teacher model 15 GB + two models' outputs)"),
    (sys.version_info >= (3, 10), f"Python {sys.version.split()[0]}"),
    (online("huggingface.co"), "internet: huggingface.co (model downloads)"),
    (online("github.com"), "internet: github.com (GGUF converter)"),
    (DATA is not None, f"data zip: {DATA or 'NOT FOUND - Explorer: right-click training/avengers_data.zip > Upload to Colab'}"),
]
for good, what in checks:
    print(ok(good), what)
print("\nWorking folder:", os.getcwd())
print("ALL GOOD - use Run All" if all(g for g, _ in checks) else "Fix the FAIL lines above, then run this cell again")
""")

md("## 1. Check the GPU")
code(r"""
import os
os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"   # public models: no token, no Colab-secret lookup (it times out in VS Code)
os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"   # less GPU memory fragmentation (set before CUDA starts)
!nvidia-smi --query-gpu=name,memory.total --format=csv
import torch
assert torch.cuda.is_available(), "No GPU: Select Kernel > Colab > a T4 GPU server (browser: Runtime > Change runtime type)"
print("torch", torch.__version__, "| GPU:", torch.cuda.get_device_name(0))
os.makedirs("/content/avengers_out", exist_ok=True)
os.chdir("/content")                          # everything below lives in /content (visible in the Colab sidebar)
""")

md("## 2. Install the training libraries (~1 min)\nbitsandbytes is installed HERE, before `transformers` is imported - "
   "transformers only notices libraries that exist when it is first imported. A red 'pip's dependency resolver' "
   "message about gradio / diffusers is harmless (we don't use them).")
code(r"""
!pip install -q -U "transformers>=4.51,<5" "peft>=0.13" "accelerate>=1.0" bitsandbytes
import transformers, peft, bitsandbytes
print("transformers", transformers.__version__, "| peft", peft.__version__, "| bitsandbytes", bitsandbytes.__version__)
""")

md("## 3. Unpack `avengers_data.zip` (uploaded with Explorer > right-click > Upload to Colab)")
code(r"""
import os, zipfile, json
ZIP = next((p for p in ("/content/avengers_data.zip", "avengers_data.zip", "/content/drive/MyDrive/avengers_data.zip")
            if os.path.isfile(p)), None)
if ZIP is None:
    raise FileNotFoundError(
        "avengers_data.zip is not on the Colab server yet.\n"
        "  VS Code: Explorer > right-click training/avengers_data.zip > 'Upload to Colab', then run this cell again.\n"
        "  Browser: Files panel (left) > Upload > training/avengers_data.zip.")
zipfile.ZipFile(ZIP).extractall("/content")          # -> /content/data/*.jsonl (re-upload = fresh data)
meta = json.load(open("data/meta.json", encoding="utf-8"))
print("data from", ZIP, "|", meta["counts"], "| prompt style:", meta["prompt_style"], "| version", meta["version"])
assert meta.get("prompt_style") == "line", (
    "This zip is the OLD (v1, JSON) data. On the laptop run  python -m training.make_dataset  and upload the new "
    "training/avengers_data.zip (Explorer > right-click > Upload to Colab), then run this cell again.")
""")

md("## 4. Settings (the defaults are tuned for a T4)")
code(r"""
MODELS = {"Qwen/Qwen2.5-0.5B-Instruct": "avengers-qwen0.5b-v2", "Qwen/Qwen3-0.6B": "avengers-qwen3-0.6b-v2"}
BASE = "Qwen/Qwen2.5-0.5B-Instruct"     # first model (steps 5-12)
SECOND = "Qwen/Qwen3-0.6B"               # step 14 trains this one the same way ("" = skip it)
NAME = MODELS[BASE]
EPOCHS = 3          # 2-4; more = memorises phrasing, fewer = under-trained
LR = 2e-4
LORA_R = 32
BATCH = 8           # examples per step on the GPU (x GRAD_ACCUM = 16 per update). Out of memory? -> 4 and GRAD_ACCUM 4
GRAD_ACCUM = 2
MAX_LEN = 192       # tokens per example (one-line answers: ours are ~50-90)
SEED = 7
BOOST = True        # step 4b: a bigger "teacher" model writes new natural phrasings (~15 min, much better understanding)
BOOST_SEEDS = 1500  # training requests to rephrase (x3 each); lower = faster
SAVE_TO_DRIVE = False   # step 13: also copy the results to Google Drive (asks you to sign in)
""")

md(r"""
## 4b. Boost: new phrasings from a teacher model (recommended)
Qwen2.5-7B-Instruct (compressed to 4-bit so it fits the T4) rewrites training requests the way different people
would say them. A rewrite is kept only if every key word survives (app names, numbers, file names, folders) and it
is in the right script, so the correct command stays valid. The **test set is never touched**, so the final score
stays honest. If anything fails here, training simply continues with the original data.
""")
code(r"""
import random, re, gc, json, os, torch
BOOST_FILE = f"/content/data/boost_v{meta['version']}_{meta['counts']['train']}.jsonl"   # tied to this dataset
boost_rows = list(globals().get("boost_rows") or [])            # already made in this session? reuse them
if not boost_rows and os.path.isfile(BOOST_FILE):
    boost_rows = [json.loads(l) for l in open(BOOST_FILE, encoding="utf-8")]
if boost_rows:
    print(f"Reusing {len(boost_rows)} boost phrasings (no need to run the teacher again).")
elif BOOST:
    try:
        import bitsandbytes                                   # installed in step 2 (before transformers was imported)
        from transformers import AutoTokenizer, AutoModelForCausalLM, BitsAndBytesConfig
        TEACHER = "Qwen/Qwen2.5-7B-Instruct"
        ttok = AutoTokenizer.from_pretrained(TEACHER); ttok.padding_side = "left"
        teacher = AutoModelForCausalLM.from_pretrained(TEACHER, device_map="cuda", quantization_config=BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_compute_dtype=torch.float16, bnb_4bit_quant_type="nf4"))
        rows = [json.loads(l) for l in open("data/train.jsonl", encoding="utf-8")]
        pool = [r for r in rows if r.get("paraphrase_ok")]
        random.Random(SEED).shuffle(pool)
        seeds = pool[:BOOST_SEEDS]
        STYLE = {"hl": "Hinglish (Hindi words written in Roman/English letters, mixed with English)",
                 "hi": "Hindi in Devanagari script (English app names may stay in English)",
                 "en": "simple Indian English"}
        def ask_teacher(r):
            keep = ", ".join(f'"{k}"' for k in r["keep"]) or "(none)"
            msg = (f'A person said this to their Windows laptop assistant: "{r["messages"][1]["content"]}"\n'
                   f"Write 3 other natural ways a person in India might say the SAME request, in {STYLE[r['user_lang']]}. "
                   f"Casual spoken style, short. Keep these words exactly: {keep}. "
                   "Do not add new details. One per line, no numbering, no quotes.")
            return ttok.apply_chat_template([{"role": "user", "content": msg}], tokenize=False, add_generation_prompt=True)
        deva = re.compile(r"[\u0900-\u097F]")
        seen = {r["messages"][1]["content"].lower() for r in rows}
        for i in range(0, len(seeds), 16):
            batch = seeds[i:i + 16]
            enc = ttok([ask_teacher(r) for r in batch], return_tensors="pt", padding=True).to("cuda")
            with torch.no_grad():
                out = teacher.generate(**enc, max_new_tokens=90, do_sample=True, temperature=0.9, top_p=0.95,
                                       pad_token_id=ttok.eos_token_id)
            for r, text in zip(batch, ttok.batch_decode(out[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)):
                for line in text.splitlines():
                    s = re.sub(r'^\s*(\d+[.)]|[-*•])\s*', "", line).strip().strip('"“”')
                    if not (3 <= len(s) <= 120) or s.lower() in seen:
                        continue
                    if not all(k.lower() in s.lower() for k in r["keep"]):
                        continue                                    # a key word changed -> the label may be wrong
                    if (r["user_lang"] == "hi") != bool(deva.search(s)):
                        continue                                    # wrong script
                    seen.add(s.lower())
                    new = json.loads(json.dumps(r)); new["messages"][1]["content"] = s; new["aug"] = True
                    boost_rows.append(new)
            if i % 320 == 0:
                print(f"  {i + len(batch)}/{len(seeds)} seeds -> {len(boost_rows)} new phrasings", flush=True)
        print(f"Boost added {len(boost_rows)} new training phrasings. Examples:")
        for r in random.sample(boost_rows, min(8, len(boost_rows))):
            print("  ", r["messages"][1]["content"], "->", r["messages"][2]["content"])
    except Exception as e:
        print("Boost skipped (training continues with the original data):", type(e).__name__, e)
    finally:
        for _n in ("teacher", "ttok", "out", "enc"):
            globals().pop(_n, None)
        gc.collect(); torch.cuda.empty_cache()
if boost_rows:
    with open(BOOST_FILE, "w", encoding="utf-8") as f:
        for r in boost_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Saved {len(boost_rows)} boost phrasings to {BOOST_FILE} (a re-run reuses them in seconds).")
""")

md("## 5. Load the base model and the data\nEvery base model gets the SAME plain ChatML text the laptop sends "
   "(`core/fallback_llm.chatml`), so Qwen3 never starts a `<think>` block and training never drifts from use.")
code(step="load", s=r"""
import torch, random, gc
from transformers import AutoTokenizer, AutoModelForCausalLM
torch.manual_seed(SEED); random.seed(SEED)
gc.collect(); torch.cuda.empty_cache()
free, total = torch.cuda.mem_get_info()
if free < 10 * 2**30:
    # A kernel restart in VS Code can leave the OLD kernel running, still holding the GPU. Stop old kernels only.
    import os, time
    for p in filter(str.isdigit, os.listdir("/proc")):
        try:
            cmd = open(f"/proc/{p}/cmdline").read().replace("\0", " ")
        except OSError:
            continue
        if int(p) != os.getpid() and int(p) != os.getppid() and "kernel_launcher" in cmd and "-f" in cmd:
            print(f"Stopping old notebook kernel {p}: {cmd[:90]}")
            os.kill(int(p), 9)
    time.sleep(5); free, total = torch.cuda.mem_get_info()
print(f"GPU memory free before training: {free / 2**30:.1f} of {total / 2**30:.1f} GB")
if free < 10 * 2**30:
    print("WARNING: something still uses the GPU (the boost teacher?). Kernel > Restart, then Run All "
          "(the boost phrasings are saved, so it is quick).")
print("Base model:", BASE, "->", NAME)
tok = AutoTokenizer.from_pretrained(BASE)
if tok.pad_token is None:
    tok.pad_token = tok.eos_token
tok.padding_side = "right"
model = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.float32).cuda()
IM_END_ID = tok.convert_tokens_to_ids("<|im_end|>")

def load(name):
    return [json.loads(l) for l in open(f"data/{name}.jsonl", encoding="utf-8")]
train_rows, val_rows, test_rows = load("train"), load("val"), load("test")
train_rows += boost_rows                                       # step 4b (empty if skipped)

def chatml(msgs):
    # identical to core/fallback_llm.chatml on the laptop
    return "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in msgs) + "<|im_start|>assistant\n"

def encode(row):
    msgs = row["messages"]
    prompt = tok(chatml(msgs[:-1]), add_special_tokens=False)["input_ids"]
    answer = tok(msgs[-1]["content"] + "<|im_end|>", add_special_tokens=False)["input_ids"]
    full = (prompt + answer)[:MAX_LEN]
    labels = ([-100] * len(prompt) + answer)[:len(full)]               # learn ONLY the answer (+ where it ends)
    return {"input_ids": full, "labels": labels}

assert tok("<|im_start|>", add_special_tokens=False)["input_ids"] == [tok.convert_tokens_to_ids("<|im_start|>")]

class Rows(torch.utils.data.Dataset):
    def __init__(self, rows): self.items = [encode(r) for r in rows]
    def __len__(self): return len(self.items)
    def __getitem__(self, i): return self.items[i]

train_ds, val_ds = Rows(train_rows), Rows(val_rows)
lens = [len(x["input_ids"]) for x in train_ds.items]
print(f"train {len(train_ds)}  val {len(val_ds)}  test {len(test_rows)}  | tokens per example: "
      f"avg {sum(lens)/len(lens):.0f}, max {max(lens)}")

def collate(batch):
    m, pad = max(len(b["input_ids"]) for b in batch), tok.pad_token_id
    return {"input_ids": torch.tensor([b["input_ids"] + [pad] * (m - len(b["input_ids"])) for b in batch]),
            "labels": torch.tensor([b["labels"] + [-100] * (m - len(b["labels"])) for b in batch]),
            "attention_mask": torch.tensor([[1] * len(b["input_ids"]) + [0] * (m - len(b["input_ids"]))
                                            for b in batch])}
""")

md("## 6. Scoring helpers (right format + exact command)")
code(r"""
import re

def ask(m, rows, bs=48, max_new=64):
    tok.padding_side = "left"
    outs = []
    m.eval()
    for i in range(0, len(rows), bs):
        chunk = rows[i:i + bs]
        enc = tok([chatml(r["messages"][:-1]) for r in chunk], return_tensors="pt", padding=True,
                  add_special_tokens=False).to("cuda")
        with torch.no_grad():
            gen = m.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id,
                             eos_token_id=[IM_END_ID, tok.eos_token_id])
        outs += tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
    tok.padding_side = "right"
    return outs

def parse(o):
    first = (o.strip().splitlines() or [""])[0].strip().strip("'\"`")
    return first[:1] in (">", "<"), (first[1:].strip() if first.startswith(">") else "")

def score(rows, outs, label):
    ok_fmt = right = 0
    wrong, per = [], {}
    norm = lambda s: " ".join(str(s or "").lower().split())
    for r, o in zip(rows, outs):
        lang = r.get("user_lang", "?")
        per.setdefault(lang, [0, 0]); per[lang][1] += 1
        fmt, got = parse(o)
        ok_fmt += fmt
        if fmt and norm(got) == norm(r["command"]):
            right += 1; per[lang][0] += 1
        else:
            wrong.append((r["messages"][1]["content"], r["command"], o.strip()[:80]))
    n = len(rows)
    names = {"en": "English", "hl": "Hinglish", "hi": "Hindi"}
    print(f"{label}: right format {ok_fmt/n:.1%} | command correct {right/n:.1%}  (n={n}, unseen phrasings)")
    print("   by language: " + ", ".join(f"{names.get(k, k)} {a/b:.0%} (n={b})" for k, (a, b) in sorted(per.items())))
    return wrong, {"format": round(ok_fmt / n, 4), "correct": round(right / n, 4),
                   "by_language": {names.get(k, k): round(a / b, 4) for k, (a, b) in per.items()}}
""")

md("## 7. Before training (baseline, 100 test examples)\nThe stock model has never seen the one-line format, so a low score here is expected.")
code(r"""
base_wrong, _ = score(test_rows[:100], ask(model, test_rows[:100]), "BEFORE")
""")

md("## 8. Train (LoRA, ~10-15 min)")
code(step="train", s=r"""
from peft import LoraConfig, get_peft_model
from transformers import Trainer, TrainingArguments

model = get_peft_model(model, LoraConfig(
    r=LORA_R, lora_alpha=2 * LORA_R, lora_dropout=0.05, task_type="CAUSAL_LM",
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
model.print_trainable_parameters()

args = TrainingArguments(
    output_dir="out", per_device_train_batch_size=BATCH, gradient_accumulation_steps=GRAD_ACCUM,
    per_device_eval_batch_size=16,
    num_train_epochs=EPOCHS, learning_rate=LR, lr_scheduler_type="cosine", warmup_ratio=0.05,
    fp16=True, logging_steps=25, eval_strategy="epoch", save_strategy="no", report_to="none",
    remove_unused_columns=False, seed=SEED, group_by_length=True)
trainer = Trainer(model=model, args=args, train_dataset=train_ds, eval_dataset=val_ds, data_collator=collate)
trainer.train()
print(trainer.evaluate())
""")

md("## 9. After training - score on phrasings it never saw")
code(step="score", s=r"""
outs = ask(model, test_rows)
wrong, SCORE = score(test_rows, outs, f"AFTER ({NAME})")
print("\nSome misses (request | expected | got):")
for w in wrong[:15]:
    print(" ", w)
json.dump({"name": NAME, "base": BASE, **SCORE}, open(f"/content/avengers_out/{NAME}.score.json", "w"), indent=1)
""")

md("## 10. Merge and save (the LoRA adapter is kept too, for retraining later)")
code(step="merge", s=r"""
import shutil, subprocess
shutil.rmtree("merged", ignore_errors=True)               # never mix files from the previous model
model.save_pretrained(f"adapter-{NAME}")
merged = model.merge_and_unload().to(torch.float16)
merged.save_pretrained("merged", safe_serialization=True)
tok.save_pretrained("merged")
del merged, model, trainer
import gc; gc.collect(); torch.cuda.empty_cache()
print(subprocess.run(f"du -sh merged adapter-{NAME}", shell=True, capture_output=True, text=True).stdout)
""")

md("## 11. Convert to GGUF and compress (Q4_K_M ~400 MB, Q8_0 ~530 MB) - ~4 min")
code(step="gguf", s=r"""
import subprocess

def run(cmd, show=1500):
    print("$", cmd)
    r = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    tail = (r.stdout + r.stderr)[-show:]
    if r.returncode:
        print(tail)
    return r.returncode

if not os.path.isdir("llama.cpp"):
    assert run("git clone --depth 1 https://github.com/ggml-org/llama.cpp") == 0
run("pip install -q ./llama.cpp/gguf-py sentencepiece protobuf")
conv = "python llama.cpp/convert_hf_to_gguf.py merged --outfile avengers-f16.gguf --outtype f16"
if run(conv):
    print("Installing the converter's full requirements and retrying...")
    run("pip install -q -r llama.cpp/requirements/requirements-convert_hf_to_gguf.txt")
    assert run(conv, 4000) == 0, "conversion failed - see the message above"
if not os.path.isfile("llama.cpp/build/bin/llama-quantize"):          # built once, reused for the second model
    assert run("cmake -S llama.cpp -B llama.cpp/build -DGGML_CUDA=OFF -DLLAMA_CURL=OFF "
               "-DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_SERVER=OFF") == 0
    assert run("cmake --build llama.cpp/build --target llama-quantize -j 4", 3000) == 0
Q4, Q8 = f"/content/avengers_out/{NAME}-q4_k_m.gguf", f"/content/avengers_out/{NAME}-q8_0.gguf"
assert run(f"./llama.cpp/build/bin/llama-quantize avengers-f16.gguf {Q4} Q4_K_M") == 0
assert run(f"./llama.cpp/build/bin/llama-quantize avengers-f16.gguf {Q8} Q8_0") == 0

from gguf import GGUFReader
import hashlib
for p in (Q4, Q8):
    n = len(GGUFReader(p).tensors)                       # opens = a valid GGUF file
    h = hashlib.sha256(open(p, "rb").read()).hexdigest()
    print(f"{os.path.basename(p)}: {os.path.getsize(p) / 2**20:.0f} MB, {n} tensors, sha256 {h}")
os.remove("avengers-f16.gguf")                           # 1 GB intermediate, not needed any more
""")

md(r"""
## 12. Download the model  (manual step)
**VS Code:** left bar **Colab** icon > *Contents* > (Refresh) > `avengers_out` > right-click every **`.partNN`**
file listed below and **`manifest.json`** > **Download...**, all into the same PC folder. The VS Code extension can't
download one 400 MB file, so the Q4 model is cut into 120 MB parts; the laptop joins them and checks the fingerprint.
If step 14 trains the second model, download after it finishes (it adds more parts; `manifest.json` covers both).

**Browser:** Files panel (left) > `avengers_out` > three dots > Download (the whole `.gguf` works there).
""")
code(step="download", s=r"""
import hashlib, json, os, subprocess
MAN = "/content/avengers_out/manifest.json"
man = json.load(open(MAN)) if os.path.isfile(MAN) else {"files": {}, "prompt": {}, "scores": {}}
for p in (Q4, Q8):
    man["files"][os.path.basename(p)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    man["prompt"][os.path.basename(p)] = "line"            # the laptop installs it with the one-line prompt
    print(f"{p}  {os.path.getsize(p) / 2**20:.0f} MB")
man["scores"][NAME] = SCORE
man["data"] = meta["counts"]
json.dump(man, open(MAN, "w"), indent=1)
q4 = os.path.basename(Q4)
subprocess.run(f"cd /content/avengers_out && rm -f {q4}.part* && split -b 120M -d {q4} {q4}.part",
               shell=True, check=True)
print("\nDownload these (Colab sidebar > Contents > avengers_out > right-click > Download...), into ONE PC folder:")
for p in sorted(os.listdir("/content/avengers_out")):
    if ".part" in p or p == "manifest.json":
        print(f"  {p}  {os.path.getsize('/content/avengers_out/' + p) / 2**20:.1f} MB")
""")

md(r"""
## 13. (Optional) Keep a copy in Google Drive
Off by default, so *Run All* never stops to wait for a Google sign-in. To use it: set `SAVE_TO_DRIVE = True` in
step 4 (or here) and run this cell - in VS Code you can also use *Ctrl+Shift+P > Colab: Mount Google Drive to
Server...*. Saves the GGUF files and the small LoRA adapter, so you can retrain later without starting over.
""")
code(r"""
if SAVE_TO_DRIVE:
    from google.colab import drive
    drive.mount("/content/drive")
    !mkdir -p /content/drive/MyDrive/avengers-model
    !cp -r adapter-* /content/avengers_out/* data/meta.json /content/drive/MyDrive/avengers-model/
    !ls -la /content/drive/MyDrive/avengers-model
else:
    print("Skipped (SAVE_TO_DRIVE = False). The files are in /content/avengers_out until the server is removed.")
""")

md(r"""
## 14. The second model: Qwen3-0.6B (same data, same steps 5, 8-12)
Runs automatically in *Run All* (about 25-35 min). Set `SECOND = ""` in step 4 to skip it. When it finishes,
download the NEW `.partNN` files and `manifest.json` again (it now lists both models).
""")
code("PIPELINE = " + json.dumps(PIPELINE, ensure_ascii=False, indent=0) + r"""
if SECOND and SECOND != BASE:
    BASE, NAME = SECOND, MODELS[SECOND]
    for _step in ("load", "train", "score", "merge", "gguf", "download"):
        print(f"\n=== {NAME}: step {_step} ===", flush=True)
        exec(compile(PIPELINE[_step], f"step-{_step}", "exec"), globals())
    print("\nBoth models are ready. Download the new .partNN files and manifest.json (list above).")
else:
    print("Second model skipped (SECOND is empty).")
""")

nb = {"cells": cells, "metadata": {"accelerator": "GPU", "colab": {"gpuType": "T4", "provenance": []},
                                    "kernelspec": {"display_name": "Python 3", "name": "python3"},
                                    "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 0}
out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "avengers_finetune.ipynb"
with open(out, "w", encoding="utf-8") as f:
    json.dump(nb, f, indent=1, ensure_ascii=False)
print("cells:", len(cells), "->", out)
