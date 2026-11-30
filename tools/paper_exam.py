"""Turn an exam lesson into a paper test: printable PDF booklets (+ one fixed audio track for listening).

  .venv/bin/python -I tools/paper_exam.py lessons/068-lasprov-swedex-2.json [...]   [--no-audio]

Output (private, gitignored): materials/paper/<lessonId>/
  reading:   textbok.pdf (texts/ads) + svarshafte.pdf (questions, answer boxes)
  listening: fragehafte.pdf + horprov.mp3 (instructions, reading pauses, every clip twice) + timeline.json
The app page #/papper/<id> plays horprov.mp3 by the clock (no pause) and opens the answer entry (#/svar/<id>).
Needs Google Chrome (PDF), ffmpeg, .venv-tts (Chatterbox, examiner = voice cloned from the official Swedex sample examiner (refs/swedex-examinator.wav)).
"""
import hashlib
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
EXAMINER_LESSON = "paper-examinator"
EXAMINER_CAST = "swedex-examinator"
NUM = ("noll ett två tre fyra fem sex sju åtta nio tio elva tolv tretton fjorton femton sexton sjutton arton nitton tjugo "
       "tjugoett tjugotvå tjugotre tjugofyra tjugofem tjugosex tjugosju tjugoåtta tjugonio trettio").split()
RATE = 24000
esc = html.escape


def is_listening(lesson):
    return any(p.get("audio") or any(i.get("audio") for i in p.get("items", []))
               for s in lesson["sections"] for p in s.get("parts", [s]))


def items_of(sec):
    for p in sec.get("parts", [sec]):
        for i in p.get("items", []):
            if i.get("type") != "info":
                yield p, i


def img_path(lesson_id, src):
    if not src:
        return None
    if src.startswith("/"):
        f = ROOT / src.lstrip("/")
    else:
        f = ROOT / "images" / lesson_id / src
    return f.as_uri() if f.exists() else None


CSS = """
@page { size: A4; margin: 16mm 16mm 18mm; }
body { font-family: "Georgia", "Times New Roman", serif; font-size: 11.5pt; line-height: 1.45; color: #111; }
h1 { font-size: 20pt; margin: 0 0 4mm; } h2 { font-size: 14pt; margin: 7mm 0 2mm; border-bottom: 1.5px solid #111; padding-bottom: 1mm; }
h3 { font-size: 12pt; margin: 4mm 0 1mm; }
h2, h3, .instr { break-after: avoid; } .heads { break-inside: avoid; }
.cover { text-align: center; padding-top: 50mm; page-break-after: always; }
.cover .cbox { border: 1.5px solid #111; display: inline-block; padding: 6mm 12mm; margin-top: 12mm; text-align: left; }
.instr { font-style: italic; margin: 1mm 0 3mm; }
.passage { white-space: pre-wrap; margin: 0 0 4mm; orphans: 4; widows: 4; }
.ads { display: grid; grid-template-columns: 1fr 1fr; gap: 4mm; }
.ad { border: 1.2px solid #111; padding: 3mm 4mm; break-inside: avoid; white-space: pre-wrap; font-family: Arial, sans-serif; font-size: 10.5pt; }
.ad b { display: block; font-size: 12pt; margin-bottom: 1mm; }
.q { break-inside: avoid; margin: 0 0 3.5mm; display: flex; gap: 3mm; }
.q .n { font-weight: bold; min-width: 8mm; }
.q .body { flex: 1; }
.opts { margin: 1mm 0 0; padding: 0; list-style: none; }
.opts li { margin: .6mm 0; }
.box { display: inline-block; width: 4mm; height: 4mm; border: 1.2px solid #111; vertical-align: -0.5mm; margin-right: 2mm; }
.inline-opts span { margin-right: 9mm; white-space: nowrap; }
.line { display: inline-block; border-bottom: 1px solid #111; min-width: 70mm; height: 5mm; }
.short .line { min-width: 30mm; }
.heads { border: 1.2px solid #111; padding: 2mm 4mm; margin: 0 0 4mm; list-style: none; }
.pics { display: flex; gap: 3mm; margin-top: 1mm; } .pics figure { margin: 0; text-align: center; font-size: 9pt; }
.pics img { width: 32mm; height: 24mm; object-fit: contain; border: 1px solid #999; }
img.deco { max-width: 45mm; max-height: 30mm; float: right; margin: 0 0 2mm 4mm; }
.page { page-break-before: always; }
.foot { break-before: avoid; margin-top: 4mm; font-size: 9pt; color: #555; }
"""


def doc(title, body, label=""):
    foot = (f"@page {{ @bottom-left {{ content: {json.dumps(label, ensure_ascii=False)}; font: 8pt Georgia, serif; color: #555; }} "
            f"@bottom-right {{ content: \"Sida \" counter(page) \" av \" counter(pages); font: 8pt Georgia, serif; color: #555; }} }}")
    return f"<!doctype html><html lang=sv><meta charset=utf-8><title>{esc(title)}</title><style>{CSS}{foot}</style><body>{body}</body></html>"


def cover(lesson, booklet, extra=""):
    lim = lesson.get("timeLimit") or lesson.get("minutes")
    sc = lesson.get("scoring") or {}
    return f"""<div class=cover><div>Övningsprov i Swedex A2B1-format</div><h1>{esc(lesson['title'])}</h1>
      <div style="font-size:15pt">{esc(booklet)}</div>
      <div class=cbox>Namn: <span class=line></span><br><br>Datum: <span class=line></span><br><br>
      Tid: {lim} minuter{f" · {sc.get('max')} poäng · A2 {sc.get('A2')} · B1 {sc.get('B1')}" if sc else ""}{extra}</div></div>"""


def shared_options(sec):
    parts = sec.get("parts", [sec])
    opts = [p.get("options") for p in parts if p.get("options")]
    if opts and all(o == opts[0] for o in opts):
        return opts[0]
    return None


def render_item(lesson, p, it, num, shared):
    q = esc(it.get("q") or "")
    t = it["type"]
    opts = it.get("options") or (None if shared else p.get("options"))
    body = f"<div>{q}</div>"
    if t == "mcq" and it.get("optionImages"):
        pics = []
        for k, im in enumerate(it["optionImages"]):
            src = img_path(lesson["id"], im if isinstance(im, str) else (im.get("src") or im.get("img")))
            label = opts[k] if opts and k < len(opts) else ""
            pics.append(f"<figure>{f'<img src={src!r}>' if src else ''}<figcaption><span class=box></span>{chr(65 + k)} {esc(label or '')}</figcaption></figure>")
        body += f"<div class=pics>{''.join(pics)}</div>"
    elif t == "mcq" and opts and len(opts) <= 2:
        body += "<div class='inline-opts'>" + "".join(f"<span><span class=box></span>{esc(o)}</span>" for o in opts) + "</div>"
    elif t == "mcq" and opts:
        letters = "ABCDEFGH" if lesson.get("paced") or is_listening(lesson) else "abcdefgh"
        body += "<ul class=opts>" + "".join(
            f"<li><span class=box></span>{letters[k]}) {esc(o)}</li>" for k, o in enumerate(opts)) + "</ul>"
    elif t == "select" and it.get("input") == "number":
        body += f"<div>{esc(it.get('inputLabel') or 'Mening')}: <span class=line style='min-width:18mm'></span></div>"
    elif t == "select":
        label = "Annons" if shared and all(len(o) <= 3 for o in shared) else "Svar"
        body += f"<div>{label}: <span class=line style='min-width:18mm'></span></div>"
    else:
        body += "<div class=short><span class=line style='min-width:90mm'></span></div>"
    return f"<div class=q><div class=n>{num}.</div><div class=body>{body}</div></div>"


def questions_html(lesson, with_heads=True):
    out, n = [], 0
    for s in lesson["sections"]:
        out.append(f"<h2>{esc(s['title'])}</h2>")
        if s.get("instructions"):
            out.append(f"<div class=instr>{esc(s['instructions'])}</div>")
        shared = shared_options(s)
        if shared and not all(len(o) <= 3 for o in shared):
            out.append("<ul class=heads>" + "".join(f"<li>{esc(o)}</li>" for o in shared) + "</ul>")
        last_head = None
        for p, it in items_of(s):
            n += 1
            head = p.get("heading")
            if with_heads and head and head != last_head and not p.get("passage"):
                out.append(f"<h3>{esc(head)}</h3>")
            last_head = head
            out.append(render_item(lesson, p, it, n, shared))
    return "".join(out)


def text_booklet(lesson):
    out = [cover(lesson, "Textbok")]
    for s in lesson["sections"]:
        parts = [p for p in s.get("parts", [s]) if p.get("passage")]
        if not parts:
            continue
        out.append(f"<div class=page><h2>{esc(s['title'])}</h2>")
        if s.get("instructions"):
            out.append(f"<div class=instr>{esc(s['instructions'])}</div>")
        ads = [p for p in parts if re.match(r"(Annons|Ad)\b", p.get("heading") or "")]
        if len(ads) >= 4:
            out.append("<div class=ads>" + "".join(
                f"<div class=ad><b>{esc(p['heading'])}</b>{esc(p['passage'])}</div>" for p in ads) + "</div>")
            parts = [p for p in parts if p not in ads]
        for p in parts:
            img = img_path(lesson["id"], (p.get("image") or {}).get("src"))
            title = p.get("passageTitle") or p.get("heading") or ""
            out.append(f"{f'<img class=deco src={img!r}>' if img else ''}<h3>{esc(title)}</h3><div class=passage>{esc(p['passage'])}</div>")
        out.append("</div>")
    return doc(lesson["title"] + " – textbok", "".join(out), f"{lesson['id'][:3]} · {lesson['title']} · Textbok")


def answer_booklet(lesson, name):
    body = cover(lesson, name) + questions_html(lesson, with_heads=False)
    body += "<div class=foot>Skriv sedan in svaren i appen (Pappersprov → Skriv in svaren).</div>"
    return doc(f"{lesson['title']} – {name.lower()}", body, f"{lesson['id'][:3]} · {lesson['title']} · {name}")


def listening_booklet(lesson):
    body = cover(lesson, "Frågehäfte", "<br><br>Du hör allt från inspelningen. Ingen paus.") + questions_html(lesson)
    body += "<div class=foot>Skriv sedan in svaren i appen (Pappersprov → Skriv in svaren).</div>"
    return doc(lesson["title"] + " – frågehäfte", body, f"{lesson['id'][:3]} · {lesson['title']} · Frågehäfte")


def to_pdf(html_text, out_pdf, tmp):
    src = Path(tmp) / (out_pdf.stem + ".html")
    src.write_text(html_text, encoding="utf-8")
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--mute-audio", "--no-pdf-header-footer",
                    "--allow-file-access-from-files", f"--print-to-pdf={out_pdf}", src.as_uri()],
                   check=True, capture_output=True, timeout=120)
    print("  wrote", out_pdf.relative_to(ROOT))


# ---------- listening track ----------

def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def duration(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def clip_file(lesson_id, a):
    if a.get("clip"):
        cands = [ROOT / "materials" / "clips" / lesson_id / f"{a['id']}.m4a"]
    elif a.get("source"):
        cands = [ROOT / a["source"]]
    else:
        cands = [ROOT / "materials" / "tts" / lesson_id / f"{a['id']}.m4a", ROOT / "audio" / lesson_id / f"{a['id']}.m4a"]
    for c in cands:
        if c.exists():
            return c
    raise SystemExit(f"missing audio for {lesson_id}/{a['id']}: {cands}")


def clean(text):
    return re.sub(r"\s+", " ", re.sub(r"(\d)\s*–\s*(\d)", r"\1 till \2", text).replace("–", ",").replace(":", ",")).strip()


def examiner_file(text):
    return ROOT / "materials" / "tts" / EXAMINER_LESSON / (hashlib.sha1(text.encode()).hexdigest()[:12] + ".m4a")


def synth_examiner(lines):
    """All examiner lines with local Chatterbox (one NOK actor voice), via build_audio.py; cached by text hash."""
    todo = sorted({clean(x) for x in lines if not examiner_file(clean(x)).exists()})
    if not todo:
        return
    print(f"  chatterbox: {len(todo)} examiner lines")
    spec = {"id": EXAMINER_LESSON, "sections": [{"id": "s", "parts": [{"audio": {
        "id": examiner_file(x).stem, "speakers": {"Examinator": {"voice": "f", "cast": EXAMINER_CAST}},
        "script": [{"speaker": "Examinator", "text": x}]}, "items": []} for x in todo]}]}
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / f"{EXAMINER_LESSON}.json"
        f.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        subprocess.run([str(ROOT / ".venv-tts" / "bin" / "python"), str(ROOT / "tools" / "build_audio.py"), "--chatterbox", str(f)],
                       check=True)
    missing = [x for x in todo if not examiner_file(x).exists()]
    if missing:
        raise SystemExit(f"chatterbox did not make: {missing}")


class Track:
    def __init__(self, tmp, dry=False):
        self.tmp, self.segs, self.t, self.timeline, self.n, self.dry, self.lines = Path(tmp), [], 0.0, [], 0, dry, []

    def _norm(self, src):
        self.n += 1
        out = self.tmp / f"s{self.n:04d}.wav"
        ff("-i", str(src), "-af", "loudnorm=I=-18:TP=-2,aresample=24000", "-ac", "1", "-ar", str(RATE), str(out))
        return out

    def mark(self, label, **kw):
        self.timeline.append({"t": round(self.t, 2), "label": label, **kw})

    def add(self, src):
        if self.dry:
            return
        f = self._norm(src)
        self.segs.append(f)
        self.t += duration(f)

    def silence(self, sec):
        if self.dry:
            return
        self.n += 1
        out = self.tmp / f"z{self.n:04d}.wav"
        ff("-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=mono", "-t", f"{sec}", str(out))
        self.segs.append(out)
        self.t += sec

    def say(self, text):
        if self.dry:
            self.lines.append(text)
            return
        self.add(examiner_file(clean(text)))

    def write(self, out_mp3):
        lst = self.tmp / "list.txt"
        lst.write_text("".join(f"file '{s}'\n" for s in self.segs))
        ff("-f", "concat", "-safe", "0", "-i", str(lst), "-c:a", "libmp3lame", "-b:a", "96k", str(out_mp3))


def build_track(lesson, out_dir, tmp):
    dry = Track(tmp, dry=True)
    script(lesson, dry)
    synth_examiner(dry.lines)
    tr = Track(tmp)
    script(lesson, tr)
    tr.write(out_dir / "horprov.mp3")
    (out_dir / "timeline.json").write_text(json.dumps({"lessonId": lesson["id"], "duration": round(tr.t, 2), "marks": tr.timeline},
                                                      ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  wrote {(out_dir / 'horprov.mp3').relative_to(ROOT)} ({tr.t / 60:.1f} min)")


def script(lesson, tr):
    lid = lesson["id"]
    reps = lambda a: 1 if a.get("includesRepeat") else a.get("maxPlays", 2)
    tr.mark("Start")
    tr.silence(2)
    tr.say(f"{lesson['title'].split(':')[0]}. Du hör allt på den här inspelningen. Du kan inte pausa. "
           "Skriv dina svar i frågehäftet medan du lyssnar.")
    tr.silence(2)
    qn = 0
    for si, s in enumerate(lesson["sections"], 1):
        clips = []
        for p in s.get("parts", [s]):
            ids = [i for i in p.get("items", []) if i.get("type") != "info"]
            nums = list(range(qn + 1, qn + 1 + len(ids)))
            qn += len(ids)
            if p.get("audio"):
                clips.append((p["audio"], nums, ids, p.get("heading") or ""))
        if not clips:
            continue
        read = s.get("readSeconds", 20)
        tr.mark(f"{s['title']} – läs frågorna", section=s["id"])
        tr.say(f"Del {si}. {s.get('instructions', '')} Du har {read} sekunder att läsa frågorna.")
        tr.silence(read)
        after_all = s.get("repeat") == "afterAll"

        def cue(a, nums, ids, head, first):
            if len(nums) == 1 and (ids[0].get("type") in ("mcq", "short", "gap")) and not after_all:
                return f"Nummer {NUM[nums[0]] if nums[0] < len(NUM) else nums[0]}. {ids[0].get('q', '')}" if first else None
            return head if (after_all or first) else None

        if after_all:
            rounds = max(reps(c[0]) for c in clips)
            for r in range(rounds):
                if r:
                    tr.say("Nu hör du alla inspelningarna en gång till.")
                    tr.silence(3)
                for k, (a, nums, ids, head) in enumerate(clips):
                    if reps(a) <= r:
                        continue
                    if k:
                        tr.silence(9)
                    tr.mark(f"{s['title']} – {head} ({r + 1}/{rounds})", section=s["id"], q=nums)
                    if (c := cue(a, nums, ids, head, True)):
                        tr.say(c)
                        tr.silence(1)
                    tr.add(None if tr.dry else clip_file(lid, a))
            tr.silence(8)
        else:
            for k, (a, nums, ids, head) in enumerate(clips):
                n = reps(a)
                for r in range(n):
                    label = f"Nummer {nums[0]}" if len(nums) == 1 else f"Nummer {nums[0]}–{nums[-1]}"
                    tr.mark(f"{s['title']} – {label} ({r + 1}/{n})", section=s["id"], q=nums)
                    if (c := cue(a, nums, ids, head, r == 0)):
                        tr.say(c)
                        tr.silence(1)
                    tr.add(None if tr.dry else clip_file(lid, a))
                    tr.silence(2.5 if r < n - 1 else (5 if len(nums) == 1 else 12))
        tr.silence(3)
    tr.mark("Slut")
    tr.say("Provet är slut. Lägg ner pennan. Skriv sedan in dina svar i appen.")
    tr.silence(2)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    for path in args:
        lesson = json.loads(Path(path).read_text(encoding="utf-8"))
        out = ROOT / "materials" / "paper" / lesson["id"]
        out.mkdir(parents=True, exist_ok=True)
        print(lesson["id"])
        with tempfile.TemporaryDirectory() as tmp:
            if is_listening(lesson):
                to_pdf(listening_booklet(lesson), out / "fragehafte.pdf", tmp)
                if "--no-audio" not in sys.argv:
                    build_track(lesson, out, tmp)
            else:
                to_pdf(text_booklet(lesson), out / "textbok.pdf", tmp)
                to_pdf(answer_booklet(lesson, "Svarshäfte"), out / "svarshafte.pdf", tmp)


if __name__ == "__main__":
    main()
