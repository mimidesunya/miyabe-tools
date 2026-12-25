#!/usr/bin/env python3
"""文字情報のない PDF を OCR して本文にする。

会議録の PDF には、紙をスキャンしただけで文字情報を持たないものがある。
`extract_pdf_text` は空文字を返し、その会議は `empty_pdf_text` として
除外される。2026-09-06 の点検では 144 自治体・3,860 件がこの形だった。
OCR が無い限り、何周回しても同じように除外される。

使うのは国立国会図書館の NDLOCR-Lite（CC BY 4.0）。GPU を必要とせず、
モデル（ONNX 4 本・157MB）を同梱していて、実行時のダウンロードも
API キーも要らない。実測 0.7 秒/ページ。

GPU（CUDA）があれば `MIYABE_NDLOCR_DEVICE=cuda` で使う。risu の RTX 2070 SUPER では
CPU を好きなだけ使える条件で 1.3〜1.5 倍の速さ・CPU の使用は 1/3、CPU 1 つに絞った
索引 worker の条件では 5.5 倍（10 頁 118 秒→21 秒）。読んだ文字は CPU と同じ
（2026-12-19 実測）。1 本で GPU のメモリを 3.3GB 使い、8GB に 3 本並べると落ちたので、
容器をまたいで同時に GPU を使うのは `MIYABE_NDLOCR_GPU_SLOTS` 本（既定 2）までにする。
空きが無いときと GPU で落ちたときは CPU で読む。

**通常の巡回では動かさない。** 1 件あたり数十秒かかるので、取得の周期に
混ぜると一巡が数日延びる。環境変数で明示的に有効にしたときだけ働く。
専用の掃き取り（`tools/tasks/ocr_backfill.py`）から使う。

再試行の止め方: 同じ PDF を毎回 OCR し直さないよう、試した回数と元 PDF の
指紋を自治体ごとに残す。指紋が変われば（取得元が差し替えたら）また試す。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]

# NDLOCR-Lite の置き場所。コンテナでは /opt/ndlocr-lite に置く。
DEFAULT_TOOL_DIRS = (
    "/opt/ndlocr-lite",
    str(Path.home() / "ndlocr-lite"),
)
# 1 件に許す時間。100 ページで 70 秒ほど。長い会議録と壊れた PDF の両方を見込む。
DEFAULT_TIMEOUT_SECONDS = 1800
# 新しい頁の出力がこれだけ出なければ、固まったと見て止める。ふつうは 1 頁 1 秒ほど（CPU でも 10 秒ほど）。
# 本番の GPU では 1,100 本に 6 本ほどが、読める頁の途中で固まった（同じ頁を読み直すと 9 秒で読める）。
# 気づかずに時間切れまで待つと、1 本で 30 分以上 GPU の枠をふさぐ。
STALL_SECONDS = 180
POLL_SECONDS = 1.0
# ページ数の上限。これを超える PDF は OCR せず、別の理由として残す。
DEFAULT_MAX_PAGES = 1000
# 同じ PDF を試す回数。取れないものは何度やっても取れない。
MAX_ATTEMPTS = 2
# 読み方の版。読めるものが増える直しを入れたら上げる。前の版で読めなかった PDF は、
# 試した回数を数え直してもう一度読む（読めたものは読み直さない）。記録に無ければ 1。
# 2: 固まった頁を早く止めて頁ごとに読み直す（2026-12-24）。それまでの失敗 47 件は
#    すべて「時間切れ（1800秒）」で、2 回で打ち切られたまま残っていた。
READER_GENERATION = 2
# 同時に GPU で読む本数。1 本 3.3GB で、8GB の RTX 2070 SUPER に 3 本並べると 1 本が落ちた。
DEFAULT_GPU_SLOTS = 2
JST = timezone(timedelta(hours=9))


def now_text() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")


def is_enabled() -> bool:
    """OCR を使うかどうか。通常の巡回では無効。"""
    return str(os.environ.get("MIYABE_MINUTES_OCR", "")).strip().lower() in {"1", "true", "yes", "on"}


def tool_directory() -> Path | None:
    """NDLOCR-Lite の場所。見つからなければ None。"""
    candidates = []
    configured = str(os.environ.get("MIYABE_NDLOCR_DIR", "")).strip()
    if configured:
        candidates.append(configured)
    candidates.extend(DEFAULT_TOOL_DIRS)
    for candidate in candidates:
        path = Path(candidate)
        if (path / "src" / "ocr.py").is_file():
            return path
    return None


def python_executable() -> str:
    """OCR を動かす python。専用の環境を指せるようにしておく。"""
    configured = str(os.environ.get("MIYABE_NDLOCR_PYTHON", "")).strip()
    return configured or sys.executable


def ocr_device() -> str:
    """読むのに使う装置。`MIYABE_NDLOCR_DEVICE=cuda` のときだけ GPU、ほかは CPU。"""
    value = str(os.environ.get("MIYABE_NDLOCR_DEVICE", "")).strip().lower()
    return "cuda" if value in {"cuda", "gpu"} else "cpu"


def gpu_slots() -> int:
    try:
        return max(0, int(str(os.environ.get("MIYABE_NDLOCR_GPU_SLOTS", "")).strip() or DEFAULT_GPU_SLOTS))
    except ValueError:
        return DEFAULT_GPU_SLOTS


def gpu_lock_directory() -> Path:
    """GPU の空きを数える印の置き場所。GPU を使う容器のどれからも同じ場所に見えるところ。

    スクレイパの容器はどれもリポジトリを /workspace へ mount していて、work/ の下の
    この場所は mount し分けていないので、どの容器からもサーバーの同じ所になる。
    """
    configured = str(os.environ.get("MIYABE_NDLOCR_LOCK_DIR", "")).strip()
    return Path(configured) if configured else WORKSPACE_ROOT / "work" / "ocr-gpu"


@contextmanager
def gpu_slot() -> Iterator[int | None]:
    """GPU の空きを 1 つ取る。取れたらその番号、取れなければ None（CPU で読む）。

    空きは `slot-<番号>.lock` の flock で数える。持ち主の処理が終わるか落ちれば、
    OS が鍵を外すので、空きが減ったままにはならない。待たずに、空きが無ければ CPU へ回す。
    """
    try:
        import fcntl
    except ImportError:  # Windows には flock が無い。手元では GPU を使わない。
        yield None
        return
    descriptor = None
    slot = None
    try:
        directory = gpu_lock_directory()
        directory.mkdir(parents=True, exist_ok=True)
        for index in range(gpu_slots()):
            try:
                candidate = os.open(directory / f"slot-{index}.lock", os.O_RDWR | os.O_CREAT, 0o666)
            except OSError:
                continue
            try:
                fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(candidate)
                continue
            descriptor, slot = candidate, index
            break
    except OSError:
        slot = None
    try:
        yield slot
    finally:
        if descriptor is not None:
            os.close(descriptor)


def run_ndlocr(
    tool: Path, staged: Path, output: Path, *, device: str, timeout_seconds: int, pages: int = 0
) -> tuple[str, str]:
    """NDLOCR-Lite を 1 回動かす。返すのは (結果, 失敗理由)。結果は ok・timeout・stalled・failed。"""
    command = [
        python_executable(),
        str(tool / "src" / "ocr.py"),
        "--sourcepdf", str(staged),
        "--output", str(output),
        "--device", device,
    ]
    # 出力は管でなくファイルに受ける（読まずに待つと、管が詰まって止まる）。
    with tempfile.TemporaryFile() as log:
        try:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, cwd=str(tool / "src")
            )
        except Exception as error:
            return "failed", f"起動に失敗: {error}"
        try:
            stopped = wait_with_watch(process, output, max(60, int(timeout_seconds)), pages=pages)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
        if stopped == "timeout":
            return "timeout", f"時間切れ（{timeout_seconds}秒）"
        if stopped == "stalled":
            return "stalled", f"途中で固まった（{STALL_SECONDS}秒のあいだ頁が進まない）"
        if process.returncode != 0:
            log.seek(0)
            tail = log.read().decode("utf-8", errors="replace").strip().splitlines()
            return "failed", f"OCR が失敗（終了コード {process.returncode}）: {tail[-1] if tail else ''}"
    return "ok", ""


def wait_with_watch(process: subprocess.Popen, output: Path, timeout_seconds: float, *, pages: int = 0) -> str:
    """終わるまで待つ。終われば空文字。時間切れなら timeout、頁の出力が進まなければ stalled を返す（止めるのは呼び出し側）。

    全部の頁が出たあとは文字つき PDF を書く仕上げで、頁が多いと長くかかるのに出力は増えない。そこは時間切れだけで見る。
    """
    started = moved = time.monotonic()
    produced = -1
    while True:
        try:
            process.wait(timeout=POLL_SECONDS)
            return ""
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        names = [entry.name for entry in output.iterdir()] if output.is_dir() else []
        count = len(names)
        all_read = pages > 0 and sum(name.endswith(".txt") for name in names) >= pages
        if count != produced:
            produced, moved = count, now
        if now - started > timeout_seconds:
            return "timeout"
        if not all_read and now - moved > STALL_SECONDS:
            return "stalled"


def clear_directory(path: Path) -> None:
    """途中の出力を捨てて、空の置き場にする。"""
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)


def pdf_page_count(pdf_path: Path) -> int:
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(pdf_path)).pages)
    except Exception:
        return 0


def join_ocr_pages(names: list[str], texts: list[str], page_count: int) -> str:
    """頁ごとの出力（input_00001 …）を、改頁文字でつなぐ。出力の抜けた頁は空の頁にして、番号を詰めない。"""
    numbers = [re.search(r"_(\d+)$", name) for name in names]
    if any(match is None for match in numbers):
        return "\f".join(text.replace("\f", "\n") for text in texts)
    found = {int(match.group(1)): text.replace("\f", "\n") for match, text in zip(numbers, texts) if match}
    return "\f".join(found.get(number, "") for number in range(1, max(page_count, *found) + 1))


def ocr_pdf_text(
    pdf_path: Path,
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    max_pages: int = DEFAULT_MAX_PAGES,
    keep_pages: bool = False,
) -> tuple[str, str]:
    """PDF を OCR して本文を返す。返すのは (本文, 失敗理由)。

    成功したら理由は空文字。取れなかったときだけ理由が入る。
    `keep_pages` なら頁を改頁文字でつなぎ、文字の無い頁も空のまま残す（検索で「何頁か」を出すため）。
    """
    tool = tool_directory()
    if tool is None:
        return "", "NDLOCR-Lite が見つからない"
    source = Path(pdf_path)
    if not source.is_file():
        return "", "PDF が保存されていない"

    pages = pdf_page_count(source)
    if max_pages > 0 and pages > max_pages:
        return "", f"ページ数が多すぎる（{pages}ページ）"

    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "out"
        output.mkdir(parents=True, exist_ok=True)
        # 日本語のファイル名で落ちることがあるので、英数字の名前へ写してから渡す。
        staged = Path(directory) / "input.pdf"
        try:
            shutil.copyfile(source, staged)
        except Exception as error:
            return "", f"PDF を写せない: {error}"

        status = ""
        reason = ""
        if ocr_device() == "cuda":
            with gpu_slot() as slot:
                # 固まるのは頁のせいではないので、もう 1 回だけ GPU で読む。
                for _ in range(2 if slot is not None else 0):
                    clear_directory(output)
                    status, reason = run_ndlocr(
                        tool, staged, output, device="cuda", timeout_seconds=timeout_seconds, pages=pages
                    )
                    if status != "stalled":
                        break
            if status in ("failed", "stalled"):
                # GPU で落ちた（メモリ不足など）か、2 回固まった。途中の出力を捨てて CPU で読み直す。
                clear_directory(output)
                status = ""
        if not status:
            status, reason = run_ndlocr(tool, staged, output, device="cpu", timeout_seconds=timeout_seconds, pages=pages)
        if status != "ok":
            return "", reason

        # 1.3.0 からは PDF の頁ごとに input_00001.txt, input_00002.txt … と分けて出す
        # （それより前は input.txt の 1 つ）。名前の順が頁の順なので、順につなぐ。
        texts = sorted(output.glob("*.txt"))
        if not texts:
            return "", "OCR がテキストを出さなかった"
        try:
            read = [text.read_text(encoding="utf-8", errors="replace").strip("\n") for text in texts]
            body = join_ocr_pages([text.stem for text in texts], read, pages) if keep_pages else "\n".join(read)
        except Exception as error:
            return "", f"OCR の出力を読めない: {error}"

    if not body.strip():
        return "", "OCR の結果が空だった"
    # 改頁文字も空白なので、頁を残すときは端を削らない（頭の空の頁が落ちて番号がずれる）。
    return (body if keep_pages else body.strip()), ""


# --- 再試行の記録 ----------------------------------------------------------


def attempts_path(work_dir: Path) -> Path:
    return Path(work_dir) / "ocr_attempts.json"


def load_attempts(work_dir: Path) -> dict[str, dict]:
    try:
        payload = json.loads(attempts_path(work_dir).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def save_attempts(work_dir: Path, payload: dict[str, dict]) -> None:
    path = attempts_path(work_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    try:
        os.chmod(temporary, 0o644)
    except OSError:
        pass
    temporary.replace(path)


def file_digest(path: Path) -> str:
    try:
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()[:32]
    except Exception:
        return ""


def is_settled(entry: dict) -> bool:
    """もう試さなくてよい記録か。読めたものと、今の読み方で試し尽くしたもの。"""
    if str(entry.get("status") or "") == "ok":
        return True
    try:
        return int(entry.get("reader") or 1) >= READER_GENERATION and int(entry.get("attempts") or 0) >= MAX_ATTEMPTS
    except (TypeError, ValueError):
        return False


def should_try(work_dir: Path, key: str, digest: str) -> bool:
    """まだ試す価値があるか。

    取れなかった PDF を毎周回 OCR し直すと、CPU をそれだけで使い切る。
    同じ中身に対しては上限回数で打ち切り、取得元が差し替えたら再開する。
    """
    entry = load_attempts(work_dir).get(str(key))
    if not entry:
        return True
    if digest and str(entry.get("digest") or "") != digest:
        # 元の PDF が変わった。前回の結果は（読めていても）当てにならないので読み直す。
        return True
    return not is_settled(entry)


def record_attempt(work_dir: Path, key: str, digest: str, *, status: str, reason: str = "") -> None:
    payload = load_attempts(work_dir)
    entry = payload.get(str(key)) or {}
    attempts = int(entry.get("attempts") or 0)
    if (digest and str(entry.get("digest") or "") != digest) or int(entry.get("reader") or 1) < READER_GENERATION:
        attempts = 0
    payload[str(key)] = {
        "attempts": attempts + 1,
        "digest": digest,
        "status": status,
        "reason": reason,
        "reader": READER_GENERATION,
        "last_at": now_text(),
    }
    save_attempts(work_dir, payload)
