#!/usr/bin/env python3
"""行政文書の受付（/gyosei/submit/）に届いた物を、手元で取り込み・確かめ・案件にする。

本番の置き場（{shared_data_dir}/work/gyosei-inbox/）は公開していない。ここで写しを取り、確かめの頁で中身を見て、
出してよい物を I:\\行政文書 の案件にする。そのあとは今までどおり build_public.py → sync_gyosei.py で公開する。

    python tools/gyosei/inbox.py pull                      本番の置き場を手元（work/gyosei/inbox/）へ写す
    python tools/gyosei/inbox.py pull --from work/gyosei-inbox   手元のプレビューの置き場から写す
    python tools/gyosei/inbox.py list                      受付の一覧と判断
    python tools/gyosei/inbox.py sheet                     確かめの頁（work/gyosei/inbox/index.html）
    python tools/gyosei/inbox.py approve <受付番号> --case-dir "自治体/14130_川崎市/2026-11-30_件名"
        [--title 件名] [--agency 機関] [--date YYYY-MM-DD] [--kind 開示文書|資料] [--files 01,02] [--names 01=補足,02=補足]
    python tools/gyosei/inbox.py reject <受付番号> --reason "わけ"
    python tools/gyosei/inbox.py purge [--yes]             判断の済んだ物を本番と手元の写しから消す（--yes が無ければ一覧だけ）

承認すると:
- 文書は I:\\行政文書\\<case-dir>\\ に `{日付}_{種類}_{補足}.pdf`（写真は `_写真01.jpg` …）として入れ、case.json を書く。
  route は「情報提供」。送った人の名前・連絡先・説明・元のファイル名は case.json に書かない。
- 送った人のことは I:\\行政文書_取扱注意\\案件メモ\\<case-dir>\\受付_<受付番号>.json に置く。build_public.py は
  そこにある名前を「他人の請求者の名前」と同じに扱い、文書の中にあれば取り分ける（送った人が分からないように）。
- publish.json に案件を足す。作り直しは `python tools/gyosei/build_public.py --only <id>`。
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import io
import json
import re
import shutil
import sys
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_public as bp  # noqa: E402

MIRROR = WORKSPACE_ROOT / "work" / "gyosei" / "inbox"
STATE_FILE = WORKSPACE_ROOT / "work" / "gyosei" / "inbox_state.json"
SENSITIVE_ROOT = bp.SENSITIVE_ROOT
REMOTE_RELATIVE = "work/gyosei-inbox"
ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
ROUTE_LABELS = {
    "公開請求": "情報公開請求で開示された",
    "ウェブ": "ウェブで公開されていた",
    "窓口": "窓口などで受け取った",
    "その他": "その他",
    "": "（書いていない）",
}
IMAGE_TYPES = {"jpg", "png"}
FORBIDDEN_CHARS = re.compile(r'[\\/:*?"<>|_\s]+')
HONORIFIC_RE = re.compile(r"[^\s]{1,12}(?:様|殿|御中)")
# 郵便番号（電話番号の「090-1234-5678」の頭は拾わない）。
POSTAL_RE = re.compile(r"〒\s*\d{3}|(?<![\d\-－ー‐−])\d{3}[-－ー‐−]\d{4}(?![\d\-－ー‐−])")
THUMB_WIDTH = 520
THUMB_PAGES = 3


# --- 読み書き ------------------------------------------------------------------


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def write_json(path: Path, value, indent: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(value, ensure_ascii=False, indent=indent) + "\n").encode("utf-8"))


def submissions(mirror: Path = MIRROR) -> list[dict]:
    """手元の写しの受付（受付番号の順）。"""
    found = []
    for path in sorted(mirror.glob("*/submission.json")) if mirror.is_dir() else []:
        if ID_RE.match(path.parent.name):
            found.append(json.loads(path.read_text(encoding="utf-8")))
    return found


def find_submission(submission_id: str, mirror: Path = MIRROR) -> dict:
    if not ID_RE.match(submission_id):
        raise SystemExit(f"[ERROR] 受付番号の形が違う: {submission_id}")
    path = mirror / submission_id / "submission.json"
    if not path.is_file():
        raise SystemExit(f"[ERROR] 手元の写しに無い: {submission_id}（先に pull）")
    return json.loads(path.read_text(encoding="utf-8"))


# --- 名前・日付 ---------------------------------------------------------------


def normalize_date(text: str) -> str | None:
    """「2026年10月」「2026-10-05」「令和8年」などを YYYY-MM-DD（分からない所は 00）にする。分からなければ None。"""
    text = (text or "").translate(str.maketrans("０１２３４５６７８９／．", "0123456789/."))
    era = re.search(r"(令和|平成|昭和)(元|\d{1,2})年", text)
    if era:
        base = {"令和": 2018, "平成": 1988, "昭和": 1925}[era.group(1)]
        year = base + (1 if era.group(2) == "元" else int(era.group(2)))
        rest = text[era.end():]
    else:
        match = re.search(r"((?:19|20)\d{2})", text)
        if not match:
            return None
        year = int(match.group(1))
        rest = text[match.end():]
    numbers = [int(value) for value in re.findall(r"\d{1,2}", rest)[:2]]
    month = numbers[0] if numbers and 1 <= numbers[0] <= 12 else 0
    day = numbers[1] if month and len(numbers) > 1 and 1 <= numbers[1] <= 31 else 0
    return f"{year:04d}-{month:02d}-{day:02d}"


def clean_detail(text: str, limit: int = 20) -> str:
    """ファイル名の補足に使える形（Windows で使えない字・下線・空白を落とす）。"""
    return FORBIDDEN_CHARS.sub("", text or "")[:limit]


def agency_code(case_dir: str) -> str:
    parts = case_dir.split("/")
    if len(parts) >= 2 and parts[0] == "自治体":
        match = re.match(r"^(\d{5})_", parts[1])
        if match:
            return match.group(1)
    return ""


def check_case_dir(case_dir: str) -> str:
    case_dir = case_dir.replace("\\", "/").strip("/")
    parts = case_dir.split("/")
    if parts[0] not in ("国", "自治体", "その他") or len(parts) < 3 or any(part in ("", ".", "..") for part in parts):
        raise SystemExit(f"[ERROR] --case-dir は 国/… 自治体/{{コード}}_{{名前}}/… その他/… の形で: {case_dir}")
    if parts[0] == "自治体" and not agency_code(case_dir):
        raise SystemExit(f"[ERROR] 自治体のフォルダは {{団体コード5桁}}_{{団体名}}: {parts[1]}")
    if not re.match(r"^\d{4}-\d{2}-\d{2}_.+", parts[-1]) or re.search(r'[\\:*?"<>|]', parts[-1]):
        raise SystemExit(f"[ERROR] 案件のフォルダは {{日付}}_{{件名}}（使えない字なし）: {parts[-1]}")
    return case_dir


def load_master() -> list[dict]:
    if not bp.MASTER.is_file():
        return []
    lines = bp.MASTER.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]


def suggest_case_dir(submission: dict, master: list[dict]) -> list[str]:
    """機関の名前から案件のフォルダの候補を出す（確かめの頁で示すだけ。決めるのは人）。"""
    agency = re.sub(r"\s", "", submission.get("agency", ""))
    received = str(submission.get("received_at", ""))[:10]
    date = normalize_date(submission.get("obtained_on", "")) or received
    title = clean_detail(submission.get("title", ""), 30) or "件名"
    tail = f"{date}_{title}"
    found = []
    for row in master:
        name, full = row.get("name", ""), re.sub(r"\s", "", row.get("full_name", ""))
        if name and (agency == name or agency == full or agency.startswith(name) or agency.startswith(full)):
            found.append(f"自治体/{row['jis_code']}_{name}/{tail}")
    if not found and not agency:
        # 機関が書いてなければ、中身を見て決める（{団体コード} のままでは approve が断る）。
        found.append(f"自治体/{{団体コード}}_{{団体名}}/{tail}")
        found.append(f"国/{{府省}}/本省/{tail}")
    elif not found:
        found.append(f"国/{clean_detail(agency, 30)}/本省/{tail}")
        found.append(f"その他/{clean_detail(agency, 30)}/{tail}")
    return list(dict.fromkeys(found))[:5]


def agency_from_case_dir(case_dir: str) -> str:
    """案件のフォルダから機関の名前（自治体はコードの後ろ、国は部局か府省、その他は団体）。"""
    parts = case_dir.split("/")
    if parts[0] == "自治体":
        return re.sub(r"^\d{5}_", "", parts[1])
    if parts[0] == "国" and len(parts) >= 4:
        return parts[1] if parts[2] == "本省" else parts[2]
    return parts[1]


def title_from_case_dir(case_dir: str) -> str:
    """案件のフォルダの名前（{日付}_{件名}）から件名。"""
    return re.sub(r"^\d{4}-\d{2}-\d{2}_", "", case_dir.split("/")[-1])


# --- 写す ---------------------------------------------------------------------


def pull_local(source: Path, mirror: Path = MIRROR) -> int:
    count = 0
    for path in sorted(source.glob("*/submission.json")):
        if not ID_RE.match(path.parent.name):
            continue
        shutil.copytree(path.parent, mirror / path.parent.name, dirs_exist_ok=True)
        count += 1
    return count


def pull_remote(config_file: str, mirror: Path = MIRROR) -> None:
    sys.path.insert(0, str(WORKSPACE_ROOT / "deploy"))
    import deploy as deploy_module  # noqa: E402
    from sync_ocr_tool import rsync_path_text, rsync_ssh_base  # noqa: E402

    config = deploy_module.load_config(config_file)
    deploy_module.prepare_ssh_key_from_config(config)
    remote = f"{deploy_module.resolve_remote_shared_data_dir(config)}/{REMOTE_RELATIVE}"
    mirror.mkdir(parents=True, exist_ok=True)
    try:
        command = (
            "rsync -rtvz --exclude='.secret' --exclude='.lock' --exclude='_outbox/' --exclude='*.part/' "
            f"-e \"{rsync_ssh_base(config)}\" "
            f"{config['user']}@{config['host']}:{remote}/ {rsync_path_text(mirror)}/"
        )
        deploy_module.run_command(command, capture_output=False)
    finally:
        deploy_module.cleanup_temp_keys()


# --- 確かめの頁 -------------------------------------------------------------------


def file_pages(path: Path, kind: str) -> tuple[int, list[str]]:
    """頁数と、PDF の文字の層（無ければ空の文字の並び）。"""
    if kind in IMAGE_TYPES:
        return 1, [""]
    import fitz

    with fitz.open(path) as doc:
        return doc.page_count, [page.get_text() for page in doc]


def text_warnings(texts: list[str], submission: dict) -> list[str]:
    """送った人が分かりそうな所（文字の層がある PDF だけ。画像の頁は作り直しの OCR のあとで取り分けが見る）。"""
    found = []
    needles = [value for value in (submission.get("name", ""), submission.get("contact", "")) if len(value) >= 2]
    for number, raw in enumerate(texts, start=1):
        text = re.sub(r"[ \t　]", "", raw)
        for needle in needles:
            if re.sub(r"\s", "", needle) in text:
                found.append(f"{number}頁: 送った人の名前・連絡先「{needle}」")
        for match in bp.MOBILE_RE.finditer(text):
            found.append(f"{number}頁: 携帯の番号らしい {match.group(0)}")
        for match in HONORIFIC_RE.finditer(text):
            found.append(f"{number}頁: 宛名らしい {match.group(0)}")
        if POSTAL_RE.search(text) or bp.ADDRESS_RE.search(text):
            found.append(f"{number}頁: 住所らしい行")
    return found[:30]


def thumbnails(path: Path, kind: str, target_dir: Path) -> list[str]:
    """先頭の数頁の縮小画像を作り、頁からの相対の名前を返す。"""
    from PIL import Image

    target_dir.mkdir(parents=True, exist_ok=True)
    names = []
    if kind in IMAGE_TYPES:
        target = target_dir / f"{path.stem}_1.jpg"
        with Image.open(path) as image:
            scale = min(1.0, THUMB_WIDTH / max(1, image.width))
            image.convert("RGB").resize((max(1, round(image.width * scale)), max(1, round(image.height * scale)))).save(target, "JPEG", quality=70)
        return [target.name]
    import fitz

    with fitz.open(path) as doc:
        for index in range(min(THUMB_PAGES, doc.page_count)):
            page = doc[index]
            zoom = THUMB_WIDTH / max(1.0, page.rect.width)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            target = target_dir / f"{path.stem}_{index + 1}.jpg"
            Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB").save(target, "JPEG", quality=70)
            names.append(target.name)
    return names


def write_sheet(mirror: Path = MIRROR, state: dict | None = None, show_all: bool = False) -> Path:
    state = state if state is not None else load_json(STATE_FILE, {})
    master = load_master()
    parts = []
    shown = 0
    for submission in submissions(mirror):
        sid = submission["id"]
        decision = state.get(sid, {})
        if decision and not show_all:
            continue
        shown += 1
        e = html.escape
        about = "　".join(value for value in (submission.get("agency", ""), submission.get("title", "")) if value) or "（書き添えなし）"
        parts.append(f"<section><h2>{e(sid)}　{e(about)}</h2>")
        if decision:
            parts.append(f"<p class=decided>判断: {e(decision.get('status', ''))} {e(decision.get('case_dir', '') or decision.get('reason', ''))}</p>")
        rows = [
            ("受け付けた日時", submission.get("received_at", "")),
            ("手に入れた経路", ROUTE_LABELS.get(submission.get("route", ""), submission.get("route", ""))),
            ("手に入れた日", submission.get("obtained_on", "")),
            ("名前（公開しない）", submission.get("name", "")),
            ("連絡先（公開しない）", submission.get("contact", "")),
            ("書き添え", f"{len(submission.get('notes', []))} 回（欄に足してある）" if submission.get("notes") else ""),
        ]
        parts.append("<dl>" + "".join(f"<dt>{e(k)}</dt><dd>{e(v) or '—'}</dd>" for k, v in rows) + "</dl>")
        parts.append(f"<p class=desc>{e(submission.get('description', '')) or '（説明なし）'}</p>")
        for item in submission.get("files", []):
            path = mirror / sid / item["file"]
            if not path.is_file():
                parts.append(f"<p class=warn>{e(item['file'])} が写しに無い</p>")
                continue
            try:
                pages, texts = file_pages(path, item["type"])
                images = thumbnails(path, item["type"], mirror / "_thumbs" / sid)
                warnings = text_warnings(texts, submission)
                has_text = any(text.strip() for text in texts)
            except Exception as exc:  # noqa: BLE001
                parts.append(f"<p class=warn>{e(item['file'])} を開けない: {e(str(exc))}</p>")
                continue
            parts.append(
                f"<article><h3><a href=\"{e(sid)}/{e(item['file'])}\">{e(item['file'])}</a>"
                f"（{pages}頁・{item['bytes'] // 1000}KB・元の名前 {e(item.get('original_name', ''))}）</h3>"
            )
            if item["type"] not in IMAGE_TYPES and not has_text:
                parts.append("<p class=muted>文字の層が無い（スキャン）。名前・住所は画像で確かめる。作り直しの OCR のあとで取り分けも見る。</p>")
            for warning in warnings:
                parts.append(f"<p class=warn>{e(warning)}</p>")
            parts.append("<div class=thumbs>" + "".join(f"<img src=\"_thumbs/{e(sid)}/{e(name)}\" alt=\"\" loading=lazy>" for name in images) + "</div></article>")
        candidates = suggest_case_dir(submission, master)
        commands = [f'python tools/gyosei/inbox.py approve {sid} --case-dir "{case_dir}"' for case_dir in candidates]
        commands.append(f'python tools/gyosei/inbox.py reject {sid} --reason "わけ"')
        parts.append("<p>承認するなら（フォルダは確かめて直す）:</p><pre>" + e("\n".join(commands)) + "</pre></section>")
    page = (
        "<!doctype html><meta charset=utf-8><title>行政文書の受付の確かめ</title>"
        "<style>body{font-family:sans-serif;max-width:960px;margin:0 auto;padding:16px;line-height:1.6}"
        "section{border-top:2px solid #333;margin-top:28px}article{border-top:1px solid #ccc;padding:8px 0}"
        "dl{display:grid;grid-template-columns:12em 1fr;gap:2px 12px}dt{color:#555}dd{margin:0}"
        ".desc{white-space:pre-wrap;background:#f4f4f4;padding:8px}.warn{color:#a00;margin:2px 0}.muted{color:#666}"
        ".decided{color:#060}.thumbs{display:flex;flex-wrap:wrap;gap:8px}.thumbs img{width:240px;border:1px solid #999}"
        "pre{background:#eee;padding:8px;white-space:pre-wrap}</style>"
        f"<h1>行政文書の受付の確かめ（{shown} 件）</h1>"
        "<p>名前・住所・電話番号、黒塗りの漏れ、送った人が分かる書き込みが無いかを見る。手元だけの頁（公開しない）。</p>"
        + "".join(parts)
    )
    mirror.mkdir(parents=True, exist_ok=True)
    target = mirror / "index.html"
    target.write_bytes(page.encode("utf-8"))
    return target


# --- 承認・却下 -----------------------------------------------------------------


def approve(
    submission: dict,
    case_dir: str,
    *,
    mirror: Path = MIRROR,
    source_root: Path = bp.DEFAULT_SOURCE,
    sensitive_root: Path = SENSITIVE_ROOT,
    manifest_path: Path = bp.MANIFEST,
    title: str | None = None,
    agency: str | None = None,
    date: str | None = None,
    kind: str | None = None,
    files: list[str] | None = None,
    names: dict[str, str] | None = None,
) -> dict:
    """受付を I:\\行政文書 の案件にする。返すのは publish.json に足した項目。"""
    sid = submission["id"]
    case_dir = check_case_dir(case_dir)
    target = source_root / case_dir
    if target.exists():
        raise SystemExit(f"[ERROR] もうある: {target}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if any(entry["case_dir"] == case_dir for entry in manifest["cases"]):
        raise SystemExit(f"[ERROR] publish.json にもうある: {case_dir}")

    received = str(submission.get("received_at", ""))[:10]
    obtained = normalize_date(submission.get("obtained_on", ""))
    date = date or obtained or received
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        raise SystemExit(f"[ERROR] --date は YYYY-MM-DD: {date}")
    kind = kind or ("開示文書" if submission.get("route") == "公開請求" else "資料")
    if kind not in bp.PUBLISH_KINDS:
        raise SystemExit(f"[ERROR] --kind は {'・'.join(bp.PUBLISH_KINDS)}")
    chosen = [item for item in submission["files"] if not files or Path(item["file"]).stem in files]
    if not chosen:
        raise SystemExit("[ERROR] 取り込むファイルが無い")
    names = names or {}

    # 名前を決めてから、まとめて写す（途中で止まって半端な案件ができないように）。
    plan = []
    used = set()
    documents = [item for item in chosen if item["type"] not in IMAGE_TYPES]
    photo_number = 0
    for item in chosen:
        stem = Path(item["file"]).stem
        if item["type"] in IMAGE_TYPES:
            photo_number += 1
            detail = clean_detail(names.get(stem, "")) or "写真"
            name = f"{date}_{kind}_{detail}{photo_number:02d}.{item['type']}"
        else:
            detail = clean_detail(names.get(stem, "")) or ("" if len(documents) == 1 else stem)
            name = f"{date}_{kind}" + (f"_{detail}" if detail else "") + ".pdf"
        if name in used:
            raise SystemExit(f"[ERROR] 名前が重なる: {name}（--names で補足を変える）")
        used.add(name)
        source = mirror / sid / item["file"]
        if bp.sha256_file(source) != item["sha256"]:
            raise SystemExit(f"[ERROR] 写しが受付のときと違う: {source}")
        plan.append((source, name, item))

    # 機関と件名は、書き添えが無ければ案件のフォルダの名前から取る（受付はファイルだけでも送れる）。
    agency = agency or submission.get("agency", "") or agency_from_case_dir(case_dir)
    title = title or submission.get("title", "") or title_from_case_dir(case_dir)
    meta = {
        "case_dir": case_dir,
        "agency": agency,
        "agency_code": agency_code(case_dir),
        "body": "",
        "route": "情報提供",
        "request_kind": "行政文書の受付（/gyosei/submit/）で提供を受けた。提供者の入手経路: "
        + ROUTE_LABELS.get(submission.get("route", ""), submission.get("route", "")),
        "legal_basis": "",
        "requested_on": date,
        "requested_on_basis": "提供者が書いた入手の日" if obtained and date == obtained else "受け付けた日（受付番号の日）",
        "title": title,
        "request_text": "",
        "decisions": [],
        "appeals": [],
        "status": "取得済み",
        "public": "可",
        "submission": sid,
        "files": [{"file": name, "sha256": item["sha256"]} for _, name, item in plan],
        "notes": f"{dt.date.today().isoformat()} に受付 {sid} から取り込んだ。提供者のことと説明は 取扱注意の 案件メモ\\{case_dir.replace('/', chr(92))}\\受付_{sid}.json。",
    }
    target.mkdir(parents=True)
    for source, name, _ in plan:
        shutil.copy2(source, target / name)
    write_json(target / "case.json", meta)
    memo = {key: submission.get(key) for key in ("id", "received_at", "agency", "title", "route", "obtained_on", "description", "name", "contact")}
    memo["files"] = [{"file": name, "original_name": item.get("original_name", ""), "submitted_as": item["file"]} for _, name, item in plan]
    write_json(sensitive_root / "案件メモ" / case_dir / f"受付_{sid}.json", memo)

    entry = {"id": bp.new_case_id(case_dir, meta), "case_dir": case_dir}
    if any(existing["id"] == entry["id"] for existing in manifest["cases"]):
        raise SystemExit(f"[ERROR] id が重なる: {entry['id']}")
    manifest["cases"].append(entry)
    manifest_path.write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return entry


def decide(state: dict, sid: str, value: dict) -> dict:
    state[sid] = {**value, "decided_at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    return state


# --- 消す ---------------------------------------------------------------------


def purge(state: dict, yes: bool, config_file: str, local_only: bool, mirror: Path = MIRROR) -> list[str]:
    decided = sorted(sid for sid, value in state.items() if value.get("status") in ("approved", "rejected") and not value.get("purged") and ID_RE.match(sid))
    if not decided:
        print("消す物は無い")
        return []
    for sid in decided:
        print(f"{sid}\t{state[sid]['status']}\t{state[sid].get('case_dir') or state[sid].get('reason', '')}")
    if not yes:
        print("（--yes を付けると、本番の置き場と手元の写しから消す）")
        return []
    if not local_only:
        sys.path.insert(0, str(WORKSPACE_ROOT / "deploy"))
        import deploy as deploy_module  # noqa: E402

        config = deploy_module.load_config(config_file)
        deploy_module.prepare_ssh_key_from_config(config)
        remote = f"{deploy_module.resolve_remote_shared_data_dir(config)}/{REMOTE_RELATIVE}"
        try:
            targets = " ".join(decided)
            sent = " ".join(f"_outbox/sent/{sid}.eml _outbox/sent/{sid}-note*.eml" for sid in decided)
            deploy_module.ssh_exec(config, f"cd {remote} && rm -rf -- {targets} && rm -f -- {sent}")
        finally:
            deploy_module.cleanup_temp_keys()
    for sid in decided:
        shutil.rmtree(mirror / sid, ignore_errors=True)
        shutil.rmtree(mirror / "_thumbs" / sid, ignore_errors=True)
        state[sid]["purged"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    return decided


# --- 入口 ---------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description="行政文書の受付に届いた物を取り込む。")
    sub = parser.add_subparsers(dest="command", required=True)
    pull_parser = sub.add_parser("pull", help="本番（か手元）の置き場を手元へ写す")
    pull_parser.add_argument("--config", default=str(WORKSPACE_ROOT / "deploy.json"))
    pull_parser.add_argument("--from", dest="source", help="本番でなく、この置き場から写す（手元のプレビューの work/gyosei-inbox など）")
    sub.add_parser("list", help="受付の一覧")
    sheet_parser = sub.add_parser("sheet", help="確かめの頁を作る")
    sheet_parser.add_argument("--all", action="store_true", help="判断の済んだ物も出す")
    approve_parser = sub.add_parser("approve", help="案件にする")
    approve_parser.add_argument("id")
    approve_parser.add_argument("--case-dir", required=True, help="I:\\行政文書 の下の案件のフォルダ（/ 区切り）")
    approve_parser.add_argument("--title")
    approve_parser.add_argument("--agency")
    approve_parser.add_argument("--date", help="文書の日付 YYYY-MM-DD（分からない所は 00）")
    approve_parser.add_argument("--kind", help="開示文書・資料・答申")
    approve_parser.add_argument("--files", help="取り込むファイル（01,02 …。無ければ全部）")
    approve_parser.add_argument("--names", help="ファイルごとの補足（01=令和6年度実績報告,02=…）")
    approve_parser.add_argument("--source", default=str(bp.DEFAULT_SOURCE))
    reject_parser = sub.add_parser("reject", help="出さないと決める")
    reject_parser.add_argument("id")
    reject_parser.add_argument("--reason", required=True)
    purge_parser = sub.add_parser("purge", help="判断の済んだ物を消す")
    purge_parser.add_argument("--yes", action="store_true")
    purge_parser.add_argument("--local-only", action="store_true", help="本番は触らず、手元の写しだけ消す")
    purge_parser.add_argument("--config", default=str(WORKSPACE_ROOT / "deploy.json"))
    args = parser.parse_args()

    state = load_json(STATE_FILE, {})
    if args.command == "pull":
        if args.source:
            count = pull_local(Path(args.source))
            print(f"{count} 件を写した → {MIRROR}")
        else:
            pull_remote(args.config)
        new = [item["id"] for item in submissions() if item["id"] not in state]
        print(f"判断の済んでいない受付: {len(new)} 件" + (f"（{'、'.join(new)}）" if new else ""))
    elif args.command == "list":
        for item in submissions():
            decision = state.get(item["id"], {})
            print(f"{item['id']}\t{decision.get('status', '未判断')}\t{item.get('agency', '')}\t{item.get('title', '')}\t{len(item.get('files', []))} 個・{item.get('total_bytes', 0) // 1000}KB")
    elif args.command == "sheet":
        print(write_sheet(state=state, show_all=args.all))
    elif args.command == "approve":
        if state.get(args.id, {}).get("status") == "approved":
            raise SystemExit(f"[ERROR] もう承認した: {args.id} → {state[args.id].get('case_dir')}")
        submission = find_submission(args.id)
        names = dict(part.split("=", 1) for part in (args.names or "").split(",") if "=" in part)
        files = [part.strip() for part in (args.files or "").split(",") if part.strip()] or None
        entry = approve(
            submission, args.case_dir, source_root=Path(args.source), title=args.title, agency=args.agency,
            date=args.date, kind=args.kind, files=files, names=names,
        )
        write_json(STATE_FILE, decide(state, args.id, {"status": "approved", "case_dir": entry["case_dir"], "case_id": entry["id"]}))
        print(f"案件にした: {Path(args.source) / entry['case_dir']}（{entry['id']}）")
        print("次に:")
        print(f"  （case.json の件名・機関を確かめて直す）")
        print(f"  python tools/gyosei/build_public.py --only {entry['id']}")
        print("  （取り分けがあれば work/gyosei/review.json と review_sheet.py で見る）")
        print("  python deploy/sync_gyosei.py deploy.json")
        print("  python tools/gyosei/inbox.py purge   （本番の置き場から消す）")
    elif args.command == "reject":
        find_submission(args.id)
        write_json(STATE_FILE, decide(state, args.id, {"status": "rejected", "reason": args.reason}))
        print(f"出さないことにした: {args.id}")
    elif args.command == "purge":
        purged = purge(state, args.yes, args.config, args.local_only)
        if purged:
            write_json(STATE_FILE, state)
            print(f"消した: {len(purged)} 件")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
