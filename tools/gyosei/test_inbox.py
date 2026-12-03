"""tools/gyosei/inbox.py（行政文書の受付の取り込み）の試験。PyMuPDF が無い所（CI）では飛ばす。"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("fitz")
pytest.importorskip("numpy")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_public as bp  # noqa: E402
import inbox  # noqa: E402

SID = "20261130-161233-f82b9e"


def make_pdf(path: Path, lines: list[str]) -> None:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    for index, line in enumerate(lines):
        page.insert_text((72, 72 + 24 * index), line, fontsize=12)
    doc.save(path)


def make_png(path: Path) -> None:
    from PIL import Image

    Image.new("RGB", (40, 30), "white").save(path)


@pytest.fixture()
def world(tmp_path: Path) -> dict:
    mirror = tmp_path / "mirror"
    folder = mirror / SID
    folder.mkdir(parents=True)
    make_pdf(folder / "01.pdf", ["Kaiji bunsho", "Yamada sama 090-1234-5678"])
    make_png(folder / "02.png")
    make_png(folder / "03.png")
    files = []
    for name, kind in (("01.pdf", "pdf"), ("02.png", "png"), ("03.png", "png")):
        data = (folder / name).read_bytes()
        files.append({"file": name, "original_name": f"元_{name}", "type": kind, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    submission = {
        "id": SID, "received_at": "2026-11-30T16:12:33+09:00", "agency": "川崎市", "title": "試しの開示文書",
        "route": "公開請求", "obtained_on": "令和8年10月", "description": "説明", "name": "Yamada", "contact": "y@example.jp",
        "files": files, "total_bytes": sum(item["bytes"] for item in files), "ip_hash": "0" * 16,
    }
    (folder / "submission.json").write_text(json.dumps(submission, ensure_ascii=False), encoding="utf-8")
    manifest = tmp_path / "publish.json"
    manifest.write_text(json.dumps({"_comment": "x", "cases": [{"id": "old", "case_dir": "自治体/14130_川崎市/2020-01-01_前の件"}]}, ensure_ascii=False), encoding="utf-8")
    return {"mirror": mirror, "submission": submission, "source": tmp_path / "source", "sensitive": tmp_path / "sensitive", "manifest": manifest}


def test_normalize_date() -> None:
    assert inbox.normalize_date("2026年10月") == "2026-10-00"
    assert inbox.normalize_date("2026-10-05") == "2026-10-05"
    assert inbox.normalize_date("令和8年10月5日") == "2026-10-05"
    assert inbox.normalize_date("平成元年") == "1989-00-00"
    assert inbox.normalize_date("２０２５年３月") == "2025-03-00"
    assert inbox.normalize_date("去年") is None


def test_check_case_dir() -> None:
    assert inbox.check_case_dir("自治体\\14130_川崎市\\2026-11-30_件名") == "自治体/14130_川崎市/2026-11-30_件名"
    for bad in ("自治体/川崎市/2026-11-30_件名", "自治体/14130_川崎市/件名", "その他/../2026-11-30_x", "x/y/2026-11-30_z", "国/法務省/本省/2026-11-30_a:b"):
        with pytest.raises(SystemExit):
            inbox.check_case_dir(bad)


def test_suggest_case_dir() -> None:
    master = [{"jis_code": "14130", "name": "川崎市", "full_name": "神奈川県 川崎市"}]
    found = inbox.suggest_case_dir({"agency": "川崎市", "title": "補助金/報告", "obtained_on": "2026年10月", "received_at": "2026-11-30T00:00:00+09:00"}, master)
    assert found == ["自治体/14130_川崎市/2026-10-00_補助金報告"]
    found = inbox.suggest_case_dir({"agency": "法務省", "title": "通知", "received_at": "2026-11-30T00:00:00+09:00"}, master)
    assert found[0].startswith("国/法務省/本省/2026-11-30_")


def test_suggest_and_approve_bare_submission(world: dict) -> None:
    """ファイルだけの受付（機関・件名・経路が空）。"""
    bare = {**world["submission"], "agency": "", "title": "", "route": "", "obtained_on": "", "name": "", "contact": ""}
    found = inbox.suggest_case_dir(bare, [{"jis_code": "14130", "name": "川崎市", "full_name": "神奈川県 川崎市"}])
    assert found[0].startswith("自治体/{団体コード}_{団体名}/2026-11-30_")
    with pytest.raises(SystemExit):
        inbox.check_case_dir(found[0])
    inbox.approve(bare, "自治体/14130_川崎市/2026-11-30_補助金の実績報告書", mirror=world["mirror"], source_root=world["source"],
                  sensitive_root=world["sensitive"], manifest_path=world["manifest"], files=["01"])
    meta = json.loads((world["source"] / "自治体/14130_川崎市/2026-11-30_補助金の実績報告書/case.json").read_text(encoding="utf-8"))
    assert meta["agency"] == "川崎市" and meta["title"] == "補助金の実績報告書" and meta["requested_on"] == "2026-11-30"
    assert meta["request_kind"].endswith("（書いていない）")
    assert sorted(p.name for p in (world["source"] / "自治体/14130_川崎市/2026-11-30_補助金の実績報告書").iterdir()) == ["2026-11-30_資料.pdf", "case.json"]
    assert inbox.agency_from_case_dir("国/法務省/本省/2026-01-01_x") == "法務省"
    assert inbox.agency_from_case_dir("国/法務省/横浜地方法務局/2026-01-01_x") == "横浜地方法務局"
    assert inbox.agency_from_case_dir("その他/全国人権同和行政促進協議会/2026-01-01_x") == "全国人権同和行政促進協議会"


def test_text_warnings_find_submitter_and_phone() -> None:
    warnings = inbox.text_warnings(["本文", "宛先 Yamada 090-1234-5678"], {"name": "Yamada", "contact": ""})
    assert any("2頁" in item and "Yamada" in item for item in warnings)
    assert any("携帯" in item for item in warnings)
    # 電話番号の頭を郵便番号と取り違えない。郵便番号は拾う。
    assert not any("住所" in item for item in warnings)
    assert any("住所" in item for item in inbox.text_warnings(["〒210-0001 川崎区"], {}))
    assert any("住所" in item for item in inbox.text_warnings(["送付先 210-0001"], {}))


def test_approve_makes_case_and_keeps_submitter_private(world: dict) -> None:
    entry = inbox.approve(
        world["submission"], "自治体/14130_川崎市/2026-10-00_試しの開示文書",
        mirror=world["mirror"], source_root=world["source"], sensitive_root=world["sensitive"], manifest_path=world["manifest"],
    )
    case = world["source"] / "自治体/14130_川崎市/2026-10-00_試しの開示文書"
    names = sorted(path.name for path in case.iterdir())
    assert names == ["2026-10-00_開示文書.pdf", "2026-10-00_開示文書_写真01.png", "2026-10-00_開示文書_写真02.png", "case.json"]
    meta = json.loads((case / "case.json").read_text(encoding="utf-8"))
    assert meta["agency_code"] == "14130" and meta["route"] == "情報提供" and meta["requested_on"] == "2026-10-00"
    assert meta["submission"] == SID
    text = json.dumps(meta, ensure_ascii=False)
    assert "Yamada" not in text and "y@example.jp" not in text and "元_" not in text and "説明" not in text.replace("説明は", "")
    memo = json.loads((world["sensitive"] / "案件メモ/自治体/14130_川崎市/2026-10-00_試しの開示文書" / f"受付_{SID}.json").read_text(encoding="utf-8"))
    assert memo["name"] == "Yamada" and memo["contact"] == "y@example.jp" and memo["files"][0]["original_name"] == "元_01.pdf"
    manifest = json.loads(world["manifest"].read_text(encoding="utf-8"))
    assert manifest["cases"][-1] == entry and entry["id"].startswith("14130-2026-10-00-")
    assert not world["manifest"].read_bytes().count(b"\r\n")
    # 作り直しの台本は、送った人の名前を取り分けの目印にする。写真はまとめて 1 つの文書になる。
    assert bp.submitter_names("自治体/14130_川崎市/2026-10-00_試しの開示文書", world["sensitive"]) == ["Yamada"]
    items, unsupported = bp.collect_items(case)
    assert [item["name"] for item in items] == ["2026-10-00_開示文書", "2026-10-00_開示文書_写真"] and unsupported == []
    # 同じ所へもう一度は入れない。
    with pytest.raises(SystemExit):
        inbox.approve(world["submission"], "自治体/14130_川崎市/2026-10-00_試しの開示文書",
                      mirror=world["mirror"], source_root=world["source"], sensitive_root=world["sensitive"], manifest_path=world["manifest"])


def test_approve_options_and_tampered_copy(world: dict) -> None:
    entry = inbox.approve(
        world["submission"], "その他/団体/2026-11-30_x", mirror=world["mirror"], source_root=world["source"],
        sensitive_root=world["sensitive"], manifest_path=world["manifest"], files=["01"], names={"01": "令和6年度 報告_書"}, kind="資料", date="2026-11-01",
    )
    case = world["source"] / "その他/団体/2026-11-30_x"
    assert sorted(path.name for path in case.iterdir()) == ["2026-11-01_資料_令和6年度報告書.pdf", "case.json"]
    assert entry["id"].startswith("sonota-")
    (world["mirror"] / SID / "02.png").write_bytes(b"changed")
    with pytest.raises(SystemExit):
        inbox.approve(world["submission"], "その他/団体/2026-11-30_y", mirror=world["mirror"], source_root=world["source"],
                      sensitive_root=world["sensitive"], manifest_path=world["manifest"], files=["02"])
    assert not (world["source"] / "その他/団体/2026-11-30_y").exists()


def test_sheet_and_local_pull(world: dict, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    assert inbox.pull_local(world["mirror"], copy) == 1
    page = inbox.write_sheet(copy, state={}, show_all=False)
    text = page.read_text(encoding="utf-8")
    assert SID in text and "送った人の名前・連絡先「Yamada」" in text and "inbox.py approve" in text
    assert (copy / "_thumbs" / SID / "01_1.jpg").is_file()
    decided = inbox.write_sheet(copy, state={SID: {"status": "rejected"}}, show_all=False).read_text(encoding="utf-8")
    assert SID not in decided


def test_purge_local_only(world: dict) -> None:
    state = {SID: {"status": "rejected", "reason": "x"}, "20261130-000000-aaaaaa": {"status": "approved"}}
    assert inbox.purge(state, yes=False, config_file="", local_only=True, mirror=world["mirror"]) == []
    assert (world["mirror"] / SID).is_dir()
    purged = inbox.purge(state, yes=True, config_file="", local_only=True, mirror=world["mirror"])
    assert SID in purged and not (world["mirror"] / SID).exists() and state[SID]["purged"]
