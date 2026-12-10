"""議会中継の録音を書き起こし、要約する（gikai-live の 2 つめの常駐）。

recorder.py が録っている途中の録音を、2 分ほどたまるごとに OpenAI の gpt-transcribe で書き起こす（速報）。
区間の切れ目は、音の小さい所（息継ぎ・間）を探して置く。録音が閉じたら、残りも書き起こす。
書き起こしが 10 分ぶん増えるごとと、録音が閉じたときに、全体を要約し直す（gpt-6-luna）。

台帳 sources.json で "transcribe": true の団体だけを扱う。キーは data/config.json の openai.apiKey
（表示も保存もしない）。

録音の置き場に足す物:

    transcript.jsonl  書き起こし。1 行 1 区間: start・end（録音の中の秒＝audio.m4a の位置）、at（配信の時刻）、text
    summary.json      要約: headline・overview・topics（start・at・title・speakers・summary）・decisions、
                      until（録音の何秒目までの要約か）・complete（録音が閉じてからの要約か）
    transcribe.json   書き起こしの状態（続けて失敗した回数・最後の失敗・次に試す時刻）

置き場のいちばん上に transcribe-usage.json（日ごとに書き起こした秒数。1 日の上限で止める）。
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from array import array
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openai_client as ai  # noqa: E402
from recorder import (DEFAULT_DATA_ROOT, ROOT, SOURCES_PATH, append_jsonl, iso, load_sources, log,  # noqa: E402
                      now_jst, parse_time, read_json, session_dirs, write_json)

TRANSCRIBE_MODEL = "gpt-transcribe"
SUMMARY_MODEL = "gpt-6-luna"
DEFAULT_CONFIG = ROOT / "data" / "config.json"

SAMPLE_RATE = 16000
CHUNK_MIN = 60.0        # 区間はこれより短くは切らない（録音が閉じた残りは別）
CHUNK_TARGET = 120.0    # この辺りで切りたい
CHUNK_MAX = 150.0       # これより長くはしない。録っている途中は、これだけたまってから切る
TAIL_SKIP = 1.0         # 閉じた録音の残りがこれより短ければ、書き起こさない
FRAME = 0.1             # 音の大きさを測る幅（秒）
QUIET_FRAMES = 5        # 切れ目を探す幅（0.5 秒）
VOICE_LEVEL = 300       # 声とみなす大きさ（16 ビットの RMS。約 -40 dBFS）
VOICE_MIN_SECONDS = 1.5  # 声がこれより短い区間は、送らずに「音なし」とする（休憩中など）
DECODE_FAIL_SKIP = 3    # 同じ区間が続けてこれだけ読めなければ、飛ばす
SUMMARY_FIRST = 300.0   # 最初の要約は、書き起こしがこれだけたまってから
SUMMARY_EVERY = 600.0   # そのあとは、これだけ増えるごとに作り直す
SUMMARY_MIN_CHARS = 50  # 閉じた録音の書き起こしがこれより少なければ、要約を問わない
SUMMARY_MAX_CHARS = 300_000
DAILY_LIMIT_SECONDS = 40 * 3600  # 1 日に書き起こす上限（録音の秒数。費用の歯止め）
POLL_SECONDS = 15
WORKERS = 5
CHUNKS_PER_TURN = 4     # 1 回にこれだけ書き起こしたら、ほかの録音に回す
PROMPT_PLAYTEXT_CHARS = 300
PROMPT_TAIL_CHARS = 200
MAX_KEYWORDS = 20
FAIL_DELAY_MAX = 1800

NAME_WITH_MARK = re.compile(r"[○◯〇]\s*([^\s○◯〇（(、，,・／/]{1,6}(?:[ 　][^\s○◯〇（(、，,・／/]{1,6})?)\s*"
                            r"(?:議員|委員長|副委員長|委員|議長|副議長)")
NAME_PLAIN = re.compile(r"(?:^|[\s　])([一-龥々ァ-ヶー]{2,7})\s?(?:議員|委員長|副委員長|議長|副議長)")


class DecodeError(RuntimeError):
    pass


# ---------------------------------------------------------------- 録音の中の時刻

@dataclass
class Piece:
    """segments.jsonl の 1 行（取った区切り 1 つ）と、録音の中の始まり（秒）。"""
    part: str
    offset: int
    size: int
    seq: int | None
    duration: float
    pdt: datetime | None
    start: float

    @property
    def end(self) -> float:
        return self.start + self.duration


def load_pieces(directory: Path) -> list[Piece]:
    try:
        lines = (directory / "segments.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    pieces: list[Piece] = []
    position = 0.0
    for line in lines:
        try:
            row = json.loads(line)
            piece = Piece(str(row["part"]), int(row["offset"]), int(row["bytes"]),
                          None if row.get("seq") is None else int(row["seq"]), float(row["duration"]),
                          parse_time(row.get("pdt")), position)
        except (ValueError, KeyError, TypeError):
            break  # 書いている途中の最後の行
        pieces.append(piece)
        position += piece.duration
    return pieces


def runs(pieces: list[Piece]) -> list[list[Piece]]:
    """続いている区切りのまとまり。part が替わる・番号が飛ぶ・バイトが続かない所で分ける（区間はまたがない）。"""
    groups: list[list[Piece]] = []
    for piece in pieces:
        last = groups[-1][-1] if groups else None
        if (last is None or piece.part != last.part or piece.offset != last.offset + last.size
                or (piece.seq is not None and last.seq is not None and piece.seq != last.seq + 1)):
            groups.append([piece])
        else:
            groups[-1].append(piece)
    return groups


def wall_at(pieces: list[Piece], position: float) -> datetime | None:
    """録音の中の位置（秒）を、配信の時刻にする（区切りに時刻が無ければ None）。"""
    if not pieces:
        return None
    index = max(0, bisect.bisect_right([piece.start for piece in pieces], position) - 1)
    piece = pieces[index]
    return piece.pdt + timedelta(seconds=position - piece.start) if piece.pdt else None


@dataclass
class Plan:
    pieces: list[Piece]  # 読み出す区切り（1 つのまとまりの中）
    header: int          # part の頭の init の長さ（CMAF。TS は 0）
    begin: float         # 区間の始まり（録音の中の秒）
    end: float | None    # 区間の終わり。None なら CHUNK_MIN〜CHUNK_MAX の間で音の小さい所を探して切る


def plan_next(pieces: list[Piece], done_until: float, closed: bool) -> Plan | None:
    """次に書き起こす区間。録っている途中で、まだ CHUNK_MAX たまっていなければ None。"""
    groups = runs(pieces)
    for index, group in enumerate(groups):
        group_end = group[-1].end
        if group_end <= done_until + 0.01:
            continue
        begin = max(done_until, group[0].start)
        header = min(piece.offset for piece in pieces if piece.part == group[0].part)
        complete = closed or index < len(groups) - 1
        if group_end - begin > CHUNK_MAX:
            limit = begin + CHUNK_MAX
            return Plan([piece for piece in group if piece.end > begin and piece.start < limit], header, begin, None)
        if not complete:
            return None
        return Plan([piece for piece in group if piece.end > begin], header, begin, group_end)
    return None


# ---------------------------------------------------------------- 音

def decode(directory: Path, plan: Plan) -> bytes:
    """区間を含む区切りを読み出し、16 kHz・1 声・16 ビットの PCM にする（頭は plan.pieces[0] の始まり）。"""
    first, last = plan.pieces[0], plan.pieces[-1]
    path = directory / first.part
    try:
        with path.open("rb") as handle:
            header = handle.read(plan.header) if plan.header else b""
            handle.seek(first.offset)
            body = handle.read(last.offset + last.size - first.offset)
    except OSError as error:
        raise DecodeError(f"{path.name} が読めない: {error}") from None
    with tempfile.TemporaryDirectory(prefix="gikai-live-") as temporary:
        source = Path(temporary) / f"window{path.suffix}"
        source.write_bytes(header + body)
        result = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(source),
                                 "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
                                capture_output=True, timeout=300)
    if result.returncode != 0 or not result.stdout:
        raise DecodeError(f"{path.name} の {first.offset} バイト目から音にできない: "
                          + result.stderr.decode("utf-8", "replace").strip()[-300:])
    return result.stdout


def frame_levels(pcm: bytes) -> list[float]:
    """FRAME 秒ごとの音の大きさ（RMS）。"""
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    size = int(SAMPLE_RATE * FRAME)
    levels = []
    for start in range(0, len(samples), size):
        frame = samples[start:start + size]
        levels.append(math.sqrt(sum(value * value for value in frame) / len(frame)))
    return levels


def find_cut(levels: list[float], minimum: float, maximum: float, target: float) -> float:
    """[minimum, maximum] 秒の間で、0.5 秒の音がいちばん小さい所の真ん中（秒）。同じくらいなら target に近い所。"""
    last = min(int(maximum / FRAME), len(levels)) - QUIET_FRAMES
    first = int(minimum / FRAME)
    if last < first:
        return min(maximum, len(levels) * FRAME)
    best: tuple[float, float] | None = None
    for index in range(first, last + 1):
        energy = sum(levels[index:index + QUIET_FRAMES]) / QUIET_FRAMES
        centre = (index + QUIET_FRAMES / 2) * FRAME
        # 静かな所どうし（RMS 20 前後）なら target に近い方。+10 は、ほぼ 0 どうしでも近さで決めるため。
        score = (energy + 10) * (1 + abs(centre - target) / (maximum - minimum))
        if best is None or score < best[0]:
            best = (score, centre)
    assert best is not None
    return round(best[1], 3)


def voiced_seconds(levels: list[float]) -> float:
    return sum(1 for level in levels if level >= VOICE_LEVEL) * FRAME


def to_flac(pcm: bytes) -> bytes:
    result = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "s16le",
                             "-ar", str(SAMPLE_RATE), "-ac", "1", "-i", "-", "-c:a", "flac", "-f", "flac", "-"],
                            input=pcm, capture_output=True, timeout=120)
    if result.returncode != 0 or not result.stdout:
        raise DecodeError("FLAC にできない: " + result.stderr.decode("utf-8", "replace").strip()[-300:])
    return result.stdout


# ---------------------------------------------------------------- 手がかり（頁の文字）

def read_jsonl(path: Path) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def playtext_at(events: list[dict], moment: datetime | None) -> str:
    """その時刻に中継の頁に出ていた文字（会議名・話している人）。時刻が分からなければ最後の物。"""
    latest = ""
    for event in events:
        if event.get("type") != "playtext":
            continue
        seen = parse_time(event.get("at"))
        if moment and seen and seen > moment + timedelta(seconds=30):
            break
        latest = str(event.get("text") or "")
    return latest


def names_in(text: str) -> list[str]:
    names: list[str] = []
    for pattern in (NAME_WITH_MARK, NAME_PLAIN):
        for match in pattern.finditer(text):
            name = re.sub(r"[ 　]", "", match.group(1))
            if len(name) >= 2 and name not in names:
                names.append(name)
    return names


def clean_keyword(word: str) -> str:
    return re.sub(r"[<>\r\n]", "", str(word)).strip()


def build_prompt(meta: dict, playtext: str, previous: str) -> str:
    lines = [f"{meta.get('council') or ''}　{meta.get('room_label') or ''}の中継の書き起こし。".strip()]
    shown = " / ".join(line.strip() for line in playtext.splitlines() if line.strip())
    if shown:
        lines.append("画面の表示: " + shown[:PROMPT_PLAYTEXT_CHARS])
    if previous:
        lines.append("直前の発言: " + previous[-PROMPT_TAIL_CHARS:])
    return "\n".join(lines)


def build_keywords(source: dict, playtext: str) -> list[str]:
    words: list[str] = []
    for word in [*names_in(playtext), *(source.get("keywords") or [])]:
        word = clean_keyword(word)
        if word and word not in words:
            words.append(word)
    return words[:MAX_KEYWORDS]


# ---------------------------------------------------------------- 要約

SUMMARY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["headline", "overview", "topics", "decisions"],
    "properties": {
        "headline": {"type": "string"},
        "overview": {"type": "string"},
        "topics": {"type": "array", "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["start", "title", "speakers", "summary"],
            "properties": {
                "start": {"type": "integer"},
                "title": {"type": "string"},
                "speakers": {"type": "array", "items": {"type": "string"}},
                "summary": {"type": "string"},
            },
        }},
        "decisions": {"type": "array", "items": {"type": "string"}},
    },
}

SUMMARY_SYSTEM = """あなたは地方議会の中継の速報をまとめる係です。渡すのは、中継の音声を機械で書き起こした文字（聞き違いを含む）と、中継の画面に出ていた文字です。

- 書き起こしに無いことを足さない。推し量って補わない。評価・意見・感想を書かない。
- 発言した人は、書き起こしの中の指名・名乗り（「○○議員」「○○局長」など）か画面の文字で分かるときだけ書く。分からなければ空の配列。
- 数字・固有名詞は書き起こしのとおりに書く。聞き違いとみられる語は使わない。
- headline: 何の会議で、主に何が話されたかを 1 文（40 字ほど）。
- overview: あらまし。3〜5 文。
- topics: 話題ごと（質問とその答弁のひとまとまり、議案の説明と採決など）に時間の順で。start は、その話題が始まる行の [ ] の中の数。title は 20 字ほど。summary は 2〜4 文で、だれが何を問い、だれがどう答えたか。
- decisions: 採決・可決・否決・同意など、決まったこと。無ければ空の配列。
- 中継の途中なら、そこまでの分だけをまとめる。"""


def clock(value: object) -> str:
    moment = parse_time(value)
    return moment.strftime("%H:%M:%S") if moment else ""


def summary_input(meta: dict, lines: list[dict], events: list[dict], closed: bool) -> str:
    """要約に渡す文。10 分ごとに作り直すので、前回の文がそのまま頭に残る（足すのは末尾だけ）ように組む。
    OpenAI は同じ頭の入力を安く数える（キャッシュ）ので、作り直しの費用がおよそ 1 割になる。"""
    head = [
        f"会議: {meta.get('council') or ''} {meta.get('room_label') or ''}",
        f"中継の会議名: {meta.get('title') or ''}",
        "",
        "書き起こし（[録音の秒] 配信の時刻: 文字）と、中継の画面に出ていた文字（〔画面〕配信の時刻: 文字）を時刻の順に:",
    ]
    spoken = [line for line in lines if line.get("text")]
    last = parse_time(spoken[-1].get("at")) if spoken else None
    items: list[tuple[datetime, int, str]] = []
    seen: set[str] = set()
    for event in events:
        text = str(event.get("text") or "")
        moment = parse_time(event.get("at"))
        # 書き起こしの最後より後の画面の文字は、次の回に回す（後から前に割り込ませない）
        if event.get("type") != "playtext" or text in seen or moment is None or last is None or moment > last:
            continue
        seen.add(text)
        flat = " / ".join(part.strip() for part in text.splitlines() if part.strip())[:500]
        items.append((moment, 0, f"〔画面〕{clock(event.get('at'))}: {flat}"))
    for line in spoken:
        moment = parse_time(line.get("at")) or datetime.min.replace(tzinfo=last.tzinfo if last else None)
        items.append((moment, 1, f"[{int(line['start'])}] {clock(line.get('at'))}: {line['text']}"))
    items.sort(key=lambda item: (item[0], item[1]))
    text = "\n".join(head + [item[2] for item in items])
    if len(text) > SUMMARY_MAX_CHARS:
        text = text[:SUMMARY_MAX_CHARS] + "\n（長すぎるので、ここで切った）"
    return text + f"\n\n状態: {'終わった' if closed else '中継中（ここまでの分）'}"


def summary_due(summary: dict, lines: list[dict], closed: bool, pending: bool) -> bool:
    transcribed = float(lines[-1]["end"]) if lines else 0.0
    until = float(summary.get("until") or 0) if summary else 0.0
    if summary and not closed and not any(line.get("text") and float(line.get("end") or 0) > until + 0.5 for line in lines):
        return False  # 前の要約から声が増えていない（休憩中など）。作り直しても同じなので問わない
    if closed:
        return not pending and bool(lines) and (not summary or transcribed > until + 0.5)
    return transcribed - until >= (SUMMARY_EVERY if summary else SUMMARY_FIRST)


def topic_start(lines: list[dict], start: object) -> tuple[float, str | None]:
    """要約の topic の start（秒）を、その位置を含む書き起こしの区間に合わせ、配信の時刻も付ける。"""
    try:
        position = float(start)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        position = 0.0
    chosen = lines[0]
    for line in lines:
        if float(line["start"]) <= position + 0.5:
            chosen = line
    position = max(float(chosen["start"]), min(position, float(chosen["end"])))
    at = parse_time(chosen.get("at"))
    return round(position, 3), iso(at + timedelta(seconds=position - float(chosen["start"]))) if at else None


# ---------------------------------------------------------------- 常駐

class Transcriber:
    def __init__(self, data_root: Path, sources_path: Path, config_path: Path, *, summarize: bool = True,
                 stop: threading.Event | None = None) -> None:
        self.data_root = data_root
        self.sources_path = sources_path
        self.config_path = config_path
        self.summarize_enabled = summarize
        self.stop = stop or threading.Event()
        self.key: str | None = None
        self.usage_lock = threading.Lock()
        self.retry_at: dict[Path, float] = {}
        self.finished: dict[Path, tuple[int, int]] = {}
        self.decode_failures: dict[tuple[Path, float], int] = {}
        self.limit_logged = ""

    # -- OpenAI（試験では差し替える）

    def api_key(self) -> str:
        if self.key is None:
            self.key = ai.load_key(self.config_path)
        return self.key

    def speech_to_text(self, audio: bytes, prompt: str, keywords: list[str]) -> tuple[str, dict]:
        key = self.api_key()
        try:
            answer = ai.transcribe(key, audio, "chunk.flac", "audio/flac", model=TRANSCRIBE_MODEL, prompt=prompt,
                                   keywords=keywords, languages=["ja"])
        except ai.ApiError as error:
            if error.status != 400:
                raise
            # 手がかりの文字が長すぎる・使えない字があるなどで断られたら、手がかりなしでもう 1 度。
            log(f"手がかりなしで書き起こし直す（{error}）")
            answer = ai.transcribe(key, audio, "chunk.flac", "audio/flac", model=TRANSCRIBE_MODEL, languages=["ja"])
        return str(answer.get("text") or "").strip(), dict(answer.get("usage") or {})

    def ask_summary(self, user: str) -> tuple[dict, dict]:
        return ai.chat_json(self.api_key(), model=SUMMARY_MODEL, system=SUMMARY_SYSTEM, user=user,
                            schema=SUMMARY_SCHEMA, name="council_live_summary")

    # -- 1 日の上限

    def usage_path(self) -> Path:
        return self.data_root / "transcribe-usage.json"

    def within_limit(self) -> bool:
        with self.usage_lock:
            today = now_jst().strftime("%Y-%m-%d")
            used = float(read_json(self.usage_path()).get(today) or 0)
        if used < DAILY_LIMIT_SECONDS:
            return True
        if self.limit_logged != today:
            log(f"今日の書き起こしの上限（{DAILY_LIMIT_SECONDS / 3600:.0f} 時間）に達したので止める")
            self.limit_logged = today
        return False

    def add_usage(self, seconds: float) -> None:
        with self.usage_lock:
            usage = read_json(self.usage_path())
            today = now_jst().strftime("%Y-%m-%d")
            usage[today] = round(float(usage.get(today) or 0) + seconds, 3)
            write_json(self.usage_path(), dict(sorted(usage.items())[-60:]))

    # -- 1 区間

    def make_line(self, directory: Path, meta: dict, source: dict, pieces: list[Piece], plan: Plan,
                  events: list[dict], previous: str) -> dict:
        started = now_jst()
        line: dict = {"start": round(plan.begin, 3), "end": None, "at": iso(wall_at(pieces, plan.begin)), "text": ""}
        if plan.end is not None and plan.end - plan.begin < TAIL_SKIP:
            line.update(end=round(plan.end, 3), silent=True, created_at=iso(started))
            return line
        key = (directory, round(plan.begin, 3))
        try:
            pcm = decode(directory, plan)
        except DecodeError as error:
            count = self.decode_failures.get(key, 0) + 1
            self.decode_failures[key] = count
            if count < DECODE_FAIL_SKIP or plan.end is None:
                raise
            log(f"{directory}: {plan.begin:.0f} 秒目からが読めないので飛ばす（{error}）")
            line.update(end=round(plan.end, 3), error="音声が読めない", created_at=iso(started))
            return line
        self.decode_failures.pop(key, None)
        skip = int(round((plan.begin - plan.pieces[0].start) * SAMPLE_RATE)) * 2
        pcm = pcm[skip:]
        levels = frame_levels(pcm)
        if plan.end is None:
            cut = find_cut(levels, CHUNK_MIN, CHUNK_MAX, CHUNK_TARGET)
            end = plan.begin + cut
            pcm = pcm[: int(round(cut * SAMPLE_RATE)) * 2]
            levels = levels[: int(cut / FRAME)]
        else:
            end = plan.end
        line["end"] = round(end, 3)
        if voiced_seconds(levels) < VOICE_MIN_SECONDS:
            line.update(silent=True, created_at=iso(started))
            return line
        playtext = playtext_at(events, wall_at(pieces, end))
        text, usage = self.speech_to_text(to_flac(pcm), build_prompt(meta, playtext, previous), build_keywords(source, playtext))
        self.add_usage(end - plan.begin)
        line.update(text=text, model=TRANSCRIBE_MODEL, usage=usage, created_at=iso(started),
                    took=round((now_jst() - started).total_seconds(), 1))
        return line

    # -- 1 つの録音

    def step(self, directory: Path, source: dict, *, limit: int | None = CHUNKS_PER_TURN) -> bool:
        """書き起こせる区間を書き起こし、要るなら要約を作り直す。まだ書き起こせる区間が残っていれば True。"""
        meta = read_json(directory / "meta.json")  # 先に meta（閉じていれば、区切りはもう増えない）
        closed = meta.get("status") != "recording"
        pieces = load_pieces(directory)
        lines = [line for line in read_jsonl(directory / "transcript.jsonl") if line.get("end") is not None]
        done_until = float(lines[-1]["end"]) if lines else 0.0
        events = read_jsonl(directory / "events.jsonl")
        count = 0
        while not self.stop.is_set():
            plan = plan_next(pieces, done_until, closed)
            if plan is None or (limit is not None and count >= limit):
                break
            if not self.within_limit():
                return False
            previous = next((line["text"] for line in reversed(lines) if line.get("text")), "")
            line = self.make_line(directory, meta, source, pieces, plan, events, previous)
            append_jsonl(directory / "transcript.jsonl", line)
            lines.append(line)
            done_until = float(line["end"])
            count += 1
        pending = plan_next(pieces, done_until, closed) is not None
        if self.summarize_enabled and not self.stop.is_set():
            summary = read_json(directory / "summary.json")
            if summary_due(summary, lines, closed, pending):
                self.write_summary(directory, meta, lines, events, closed)
        if count:
            write_json(directory / "transcribe.json", {
                "updated_at": iso(now_jst()), "failures": 0, "last_error": None, "retry_at": None,
                "transcribed_until": round(done_until, 3), "chunks": len(lines),
            })
        if closed and not pending:
            self.finished[directory] = self.signature(directory)
        return pending

    def write_summary(self, directory: Path, meta: dict, lines: list[dict], events: list[dict], closed: bool) -> None:
        until = float(lines[-1]["end"]) if lines else 0.0
        texts = sum(len(line.get("text") or "") for line in lines)
        summary: dict = {"created_at": iso(now_jst()), "until": round(until, 3), "complete": closed,
                         "headline": "", "overview": "", "topics": [], "decisions": []}
        if texts < SUMMARY_MIN_CHARS:
            if not closed:
                return
            summary["note"] = "書き起こすほどの発言が無い"
        else:
            answer, usage = self.ask_summary(summary_input(meta, lines, events, closed))
            spoken = [line for line in lines if line.get("text")]
            topics = []
            for topic in answer.get("topics") or []:
                start, at = topic_start(spoken, topic.get("start"))
                topics.append({"start": start, "at": at, "title": str(topic.get("title") or ""),
                               "speakers": [str(name) for name in topic.get("speakers") or []],
                               "summary": str(topic.get("summary") or "")})
            summary.update(model=SUMMARY_MODEL, headline=str(answer.get("headline") or ""),
                           overview=str(answer.get("overview") or ""), topics=topics,
                           decisions=[str(item) for item in answer.get("decisions") or []], usage=usage)
        write_json(directory / "summary.json", summary)
        log(f"{directory}: 要約を作った（{until / 60:.0f} 分まで、{'閉じた' if closed else '途中'}）")

    def turn(self, directory: Path, source: dict) -> None:
        try:
            self.step(directory, source)
            self.retry_at.pop(directory, None)
        except Exception as error:  # noqa: BLE001 — 1 つの録音の失敗で常駐を止めない
            state = read_json(directory / "transcribe.json")
            failures = int(state.get("failures") or 0) + 1
            delay = min(60 * 2 ** (failures - 1), FAIL_DELAY_MAX)
            self.retry_at[directory] = time.monotonic() + delay
            state.update(updated_at=iso(now_jst()), failures=failures, last_error=f"{type(error).__name__}: {error}"[:600],
                         retry_at=iso(now_jst() + timedelta(seconds=delay)))
            write_json(directory / "transcribe.json", state)
            log(f"{directory}: 書き起こせない（{failures} 回目、{delay} 秒あとに）{type(error).__name__}: {error}")

    # -- 見張り

    @staticmethod
    def signature(directory: Path) -> tuple[int, int]:
        def mtime(name: str) -> int:
            try:
                return (directory / name).stat().st_mtime_ns
            except OSError:
                return 0
        return mtime("meta.json"), mtime("segments.jsonl")

    def candidates(self) -> list[tuple[Path, dict]]:
        sources = {source["id"]: source for source in load_sources(self.sources_path) if source.get("transcribe")}
        found = []
        for directory in session_dirs(self.data_root):
            source = sources.get(directory.parent.parent.name)
            if source is None or self.finished.get(directory) == self.signature(directory):
                continue
            recording = read_json(directory / "meta.json").get("status") == "recording"
            found.append((not recording, directory, source))
        # 録っている途中の物（速報）を先に。その中では新しい順。
        found.sort(key=lambda item: str(item[1]), reverse=True)
        found.sort(key=lambda item: item[0])
        return [(directory, source) for _, directory, source in found]

    def serve(self, *, once: bool = False) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        signal.signal(signal.SIGINT, lambda *_: self.stop.set())
        try:
            self.api_key()
        except (OSError, ValueError) as error:
            log(f"OpenAI のキーが読めない（{error}）。書き起こさずに待つ")
        stamp = code_stamp()
        running: dict[Path, Future] = {}
        log(f"書き起こしを始める（{self.data_root}）")
        with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="transcribe") as pool:
            while not self.stop.is_set():
                running = {directory: future for directory, future in running.items() if not future.done()}
                if self.key is not None:
                    for directory, source in self.candidates():
                        if directory in running or self.retry_at.get(directory, 0) > time.monotonic():
                            continue
                        running[directory] = pool.submit(self.turn, directory, source)
                elif not once:
                    try:
                        self.api_key()
                    except (OSError, ValueError):
                        pass
                if once and not running:
                    break
                if not running and code_stamp() != stamp:
                    log("プログラムが替わったので起こし直す")
                    os.execv(sys.executable, [sys.executable, *sys.argv])
                self.stop.wait(1 if once else POLL_SECONDS)
        log("書き起こしを終える")


def code_stamp() -> float:
    here = Path(__file__).resolve().parent
    return max((here / name).stat().st_mtime for name in ("transcriber.py", "openai_client.py", "recorder.py", "sources.json"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--data-root", type=Path, default=Path(os.environ.get("GIKAI_LIVE_DATA_ROOT") or DEFAULT_DATA_ROOT))
    parser.add_argument("--sources", type=Path, default=SOURCES_PATH)
    parser.add_argument("--config", type=Path, default=Path(os.environ.get("GIKAI_LIVE_CONFIG") or DEFAULT_CONFIG))
    parser.add_argument("--once", action="store_true", help="いま書き起こせる分を書き起こして終える")
    parser.add_argument("--session", type=Path, help="試し: この録音の置き場 1 つを、終わりまで書き起こす（台帳の transcribe を見ない）")
    parser.add_argument("--no-summary", action="store_true", help="要約を作らない")
    args = parser.parse_args(argv)
    worker = Transcriber(args.data_root, args.sources, args.config, summarize=not args.no_summary)
    if args.session:
        meta = read_json(args.session / "meta.json")
        source = next((source for source in load_sources(args.sources) if source["id"] == meta.get("source")), {})
        while worker.step(args.session, source, limit=None):
            pass
        print(args.session / "transcript.jsonl")
        return 0
    worker.serve(once=args.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
