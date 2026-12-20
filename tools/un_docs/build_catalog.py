#!/usr/bin/env python3
"""集めた国連文書を一覧にし、差別の主題ごとの言及の数を付ける。

  入力  work/un_docs/tb/<国>/manifest.json   条約機関（collect_treaty_bodies.py）
        work/un_docs/upr/<国>/manifest.json  UPR（collect_un_documents.py upr）
        work/un_docs/sp/<国>/manifest.json   特別手続（collect_un_documents.py sp）
        work/un_docs/uhri/export-full-en.json  UHRI の全データ（段落ごとの勧告・主題・対象の人々）
  出力  work/un_docs/catalog_<国>.csv        文書ごとの記号・種類・日付・主題ごとの言及の数
        work/un_docs/uhri_<国>.jsonl         UHRI の、その国の勧告・所見の段落（差別がらみの印付き）
        work/un_docs/topics_<国>.json        主題ごとの文書の数・段落の数

    python tools/un_docs/build_catalog.py --country JPN
"""

from __future__ import annotations

import argparse
import csv
import gzip
import html
import json
import re
from collections import Counter
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
COUNTRY_NAMES = {"JPN": "Japan"}

# 主題の名前（日本語）と、英語の本文で数える言い回し。
TOPICS: dict[str, tuple[str, str]] = {
    "racial": ("人種差別", r"racial discrimination|racism|racist|xenophob"),
    "hate_speech": ("ヘイトスピーチ・憎悪の扇動", r"hate speech|hate crimes?|hate propaganda|incitement to (?:racial )?(?:hatred|discrimination)|hateful"),
    "anti_discrimination_law": ("差別を禁じる法律・差別の定義", r"anti-discrimination (?:law|legislation)|comprehensive (?:law|legislation) (?:prohibiting|against|on) (?:racial )?discrimination|definition of (?:racial )?discrimination"),
    "buraku": ("部落（世系による差別）", r"buraku|\bdowa\b|descent-based|(?:basis|grounds) of descent"),
    "ainu": ("アイヌ", r"\bainu\b"),
    "ryukyu_okinawa": ("琉球・沖縄", r"ryukyu|okinawa|lew chew"),
    "korean": ("在日コリアン・朝鮮学校", r"zainichi|chongryon|chos[eo]n|koreans\b|ethnic koreans?|korean (?:residents?|schools?|nationals?|descent|origin|minorit\w*|communit\w*|children|women|people)"),
    "migrants": ("移住者・外国人労働者・技能実習", r"migrant|foreign workers?|technical intern|non-citizens?|foreign nationals?|foreigners"),
    "refugees": ("難民・庇護・入管収容", r"refugee|asylum|immigration detention|detention of (?:migrants|foreigners|asylum)"),
    "women": ("女性への差別", r"discrimination against women|gender equality|gender-based|gender stereotyp"),
    "comfort_women": ("「慰安婦」・軍の性奴隷制", r"comfort women|comfort stations|military sexual slavery|sexual slavery"),
    "lgbti": ("性的指向・性自認", r"sexual orientation|gender identity|lgbt|same-sex|transgender|intersex"),
    "disability": ("障害", r"persons with disabilities|disabilit"),
    "leprosy": ("ハンセン病", r"leprosy|hansen"),
    "out_of_wedlock": ("婚外子", r"out of wedlock|born out of wedlock|illegitimate|non-marital child"),
    "indigenous": ("先住民族", r"indigenous"),
    "minorities": ("少数者", r"minorit"),
    "religion": ("宗教", r"religious (?:discrimination|minorit|freedom)|freedom of religion"),
    "hiv": ("HIV", r"\bhiv\b"),
}
TOPIC_RES = {key: re.compile(pattern, re.I) for key, (_, pattern) in TOPICS.items()}
DISCRIMINATION_THEMES = re.compile(r"discrimination|equality", re.I)
DISCRIMINATION_PERSONS = re.compile(
    r"minorit|indigenous|migrant|non-citizen|refugee|lesbian|persons with disabilities|women|stateless|HIV", re.I)


def read_text(folder: Path, entry: dict) -> str:
    name = entry.get("text_file")
    if not name or not (folder / name).is_file():
        return ""
    return gzip.decompress((folder / name).read_bytes()).decode("utf-8", "replace")


def topic_counts(text: str) -> dict[str, int]:
    return {key: len(regex.findall(text)) for key, regex in TOPIC_RES.items()}


def load_documents(country: str) -> list[dict]:
    root = WORKSPACE_ROOT / "work" / "un_docs"
    rows = []
    folders = [("tb", root / "tb" / country), ("upr", root / "upr" / country), ("sp", root / "sp" / country)]
    folders += [("general", folder) for folder in sorted((root / "tb").glob("GENERAL-*"))]  # 一般的勧告・一般的意見
    for source, folder in folders:
        path = folder / "manifest.json"
        if not path.is_file():
            continue
        for key, entry in json.loads(path.read_text(encoding="utf-8"))["documents"].items():
            text = read_text(folder, entry)
            counts = topic_counts(text)
            rows.append({
                "source": source,
                "key": key,
                "symbol": entry.get("symbol", ""),
                "body": entry.get("body") or ("UPR" if source == "upr" else "SP" if source == "sp" else ""),
                "type": entry.get("type") or entry.get("kind", ""),
                "date": entry.get("date") or str(entry.get("year") or entry.get("session") or entry.get("cycle") or ""),
                "title": entry.get("title") or entry.get("submitter") or "",
                "mandate": entry.get("mandate", ""),
                "file": f"{folder.relative_to(root).as_posix()}/{entry['file']}" if entry.get("file") else "",
                "file_type": entry.get("file_type", ""),
                "text_chars": entry.get("text_chars", 0),
                "page_url": entry.get("page_url", ""),
                "error": entry.get("error", ""),
                **{f"t_{k}": v for k, v in counts.items()},
                "discrimination_mentions": sum(counts.values()),
            })
    return rows


def iter_json_array(path: Path):
    """大きな JSON の配列を 1 件ずつ読む。途中で切れたファイルは読めたところまで（警告を出す）。"""
    text = path.read_text(encoding="utf-8")
    decoder = json.JSONDecoder()
    index = text.index("[") + 1
    while True:
        while index < len(text) and text[index] in " \r\n\t,":
            index += 1
        if index >= len(text) or text[index] == "]":
            return
        try:
            item, index = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            print(f"[WARN] {path.name} は途中で切れている（{index:,} 字目まで読んだ）", flush=True)
            return
        yield item


def load_uhri(country: str) -> list[dict]:
    path = WORKSPACE_ROOT / "work" / "un_docs" / "uhri" / "export-full-en.json"
    if not path.is_file():
        return []
    name = COUNTRY_NAMES[country]
    rows = []
    for item in iter_json_array(path):
        if name not in (item.get("Countries") or []):
            continue
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", item.get("Text") or ""))).strip()
        themes = [t.strip() for t in item.get("Themes") or []]
        persons = [p.strip() for p in item.get("AffectedPersons") or []]
        counts = {k: v for k, v in topic_counts(text).items() if v}
        rows.append({
            "symbol": item.get("Symbol", ""),
            "body": (item.get("Body") or "").strip("- ").strip(),
            "type": (item.get("AnnotationType") or "").strip("- ").strip(),
            "date": (item.get("PublicationDate") or "")[:10],
            "upr_cycle": item.get("UprCycle"),
            "upr_recommending": item.get("UprRecommendingCountry") or [],
            "upr_positions": item.get("UprPositions") or [],
            "themes": themes,
            "persons": persons,
            "topics": counts,
            "discrimination": bool(any(DISCRIMINATION_THEMES.search(t) for t in themes)
                                   or any(DISCRIMINATION_PERSONS.search(p) for p in persons) or counts),
            "text": text,
            "annotation_id": item.get("AnnotationId", ""),
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="集めた国連文書の一覧と、差別の主題ごとの言及の数を作る。")
    parser.add_argument("--country", default="JPN")
    args = parser.parse_args()
    root = WORKSPACE_ROOT / "work" / "un_docs"

    docs = load_documents(args.country)
    fields = list(docs[0].keys()) if docs else []
    with (root / f"catalog_{args.country}.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(sorted(docs, key=lambda r: (r["source"], r["body"], r["date"], r["key"])))

    uhri = load_uhri(args.country)
    with (root / f"uhri_{args.country}.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for row in uhri:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = {
        "documents": len(docs),
        "documents_with_text": sum(1 for d in docs if d["text_chars"]),
        "documents_failed": sum(1 for d in docs if d["error"] and not d["file"]),
        "by_source": dict(Counter(d["source"] for d in docs)),
        "uhri_paragraphs": len(uhri),
        "uhri_discrimination": sum(1 for r in uhri if r["discrimination"]),
        "topics": {
            key: {"name": name,
                  "documents": sum(1 for d in docs if d[f"t_{key}"]),
                  "mentions": sum(d[f"t_{key}"] for d in docs),
                  "uhri_paragraphs": sum(1 for r in uhri if key in r["topics"])}
            for key, (name, _) in TOPICS.items()
        },
        "uhri_themes": Counter(t for r in uhri for t in r["themes"]).most_common(30),
        "uhri_persons": Counter(p for r in uhri for p in r["persons"]).most_common(30),
    }
    (root / f"topics_{args.country}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("uhri_themes", "uhri_persons")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
