#!/usr/bin/env python3
"""
Playlist Export: turn a YouTube playlist into clean transcript files you can
upload to Claude (free plan) or NotebookLM. No API key needed.
Supports several languages at once, e.g. Arabic and English.

Setup (once):
    pip install yt-dlp

Use:
    python playlist_export.py "PLAYLIST_URL" --lang en,ar

Output (in ./playlist_export):
    lessons/    one file per video per language, e.g. "03 - Loops [ar].txt"
    merged/     the same lessons merged into bigger files, one set per language
"""
import argparse
import json
import re
from pathlib import Path

OUT = Path("playlist_export")
RAW = OUT / "raw"
LESSONS = OUT / "lessons"
MERGED = OUT / "merged"
MARK_EVERY = 60          # seconds between [mm:ss] markers
MERGE_WORDS = 40_000     # max words per merged file


def ts(seconds: float) -> str:
    s = int(seconds)
    h, m, s = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_time(t: str) -> float:
    parts = [float(p) for p in t.replace(",", ".").split(":")]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def parse_vtt(text: str):
    """(start_seconds, line) pairs with rolling auto-caption repeats removed."""
    out, prev = [], set()
    for block in re.split(r"\n\s*\n", text):
        lines = [l.strip() for l in block.strip().splitlines()]
        timing = next((l for l in lines if "-->" in l), None)
        if not timing:
            continue
        start = parse_time(timing.split("-->")[0].strip().split(" ")[0])
        cur = []
        for l in lines[lines.index(timing) + 1:]:
            l = re.sub(r"<[^>]+>", "", l).strip()
            if l:
                cur.append(l)
        for l in cur:
            if l not in prev:
                out.append((start, l))
        prev = set(cur)
    return out


def to_text(lines) -> str:
    """Join lines into paragraphs with a [mm:ss] marker about once a minute."""
    paras, cur, last_mark = [], [], None
    for t, line in lines:
        if last_mark is None or t - last_mark >= MARK_EVERY:
            if cur:
                paras.append(" ".join(cur))
            cur = [f"[{ts(t)}]"]
            last_mark = t
        cur.append(line)
    if cur:
        paras.append(" ".join(cur))
    return "\n\n".join(paras)


def safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "", name).strip()[:80]


def find_vtt(stem: str, lang: str):
    """Best subtitle file for a language: exact code, then '-orig', then any variant."""
    found = {}
    for p in RAW.iterdir():
        if p.name.startswith(stem + ".") and p.name.endswith(".vtt"):
            found[p.name[len(stem) + 1:-4]] = p
    for code in (lang, f"{lang}-orig"):
        if code in found:
            return found[code]
    for code in sorted(found):
        if code.startswith(lang):
            return found[code]
    return None


def merge(lang: str, items):
    """Merge (lesson_no, doc) pairs into files of at most MERGE_WORDS words."""
    groups, buf, words = [], [], 0
    for n, doc in items:
        w = len(doc.split())
        if buf and words + w > MERGE_WORDS:
            groups.append(buf)
            buf, words = [], 0
        buf.append((n, doc))
        words += w
    if buf:
        groups.append(buf)
    for g in groups:
        name = f"{lang}_lessons_{g[0][0]:02d}-{g[-1][0]:02d}.txt"
        (MERGED / name).write_text("\n\n".join(d for _, d in g), encoding="utf-8")
    return len(groups)


def main():
    ap = argparse.ArgumentParser(description="Export a YouTube playlist as clean transcripts")
    ap.add_argument("url")
    ap.add_argument("--lang", default="en,ar",
                    help="comma-separated subtitle languages, e.g. en,ar (default: en,ar)")
    args = ap.parse_args()
    langs = [l.strip() for l in args.lang.split(",") if l.strip()]

    import yt_dlp

    for d in (RAW, LESSONS, MERGED):
        d.mkdir(parents=True, exist_ok=True)

    opts = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": [c for l in langs for c in (l, f"{l}-orig")],
        "subtitlesformat": "vtt",
        "writeinfojson": True,
        "outtmpl": str(RAW / "%(playlist_index)03d - %(id)s.%(ext)s"),
        "sleep_interval_subtitles": 1,   # be gentle, avoids HTTP 429 on translated subs
        "ignoreerrors": True,
        "quiet": True,
        "no_warnings": True,
    }
    print(f"Downloading transcripts for: {', '.join(langs)} (can take a while)...")
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([args.url])

    per_lang = {l: [] for l in langs}
    missing = {l: [] for l in langs}
    for info_file in sorted(RAW.glob("*.info.json")):
        stem = info_file.name[: -len(".info.json")]
        n = int(stem.split(" - ")[0])
        info = json.loads(info_file.read_text(encoding="utf-8"))
        title = info.get("title", stem)
        for lang in langs:
            vtt = find_vtt(stem, lang)
            if not vtt:
                missing[lang].append(f"{n}: {title}")
                continue
            body = to_text(parse_vtt(vtt.read_text(encoding="utf-8")))
            doc = f"=== LESSON {n}: {title} [{lang}] ===\n\n{body}\n"
            (LESSONS / f"{n:02d} - {safe(title)} [{lang}].txt").write_text(doc, encoding="utf-8")
            per_lang[lang].append((n, doc))

    print()
    for lang in langs:
        files = merge(lang, per_lang[lang])
        words = sum(len(d.split()) for _, d in per_lang[lang])
        print(f"[{lang}] {len(per_lang[lang])} lessons, about {words:,} words, {files} merged file(s)")
    print(f"\nPer-lesson files: {LESSONS}")
    print(f"Merged files:     {MERGED}")

    for lang in langs:
        if missing[lang]:
            print(f"\nNo '{lang}' subtitles for:")
            for m in missing[lang]:
                print("  -", m)
            print("(If you saw HTTP 429 errors, wait a few minutes and run the same command "
                  "again; finished files are kept.)")


if __name__ == "__main__":
    main()
