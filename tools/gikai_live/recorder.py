"""議会の生中継の音声を録る（JFIT の「インターネット議会中継」）。

常駐して、中継の入口（`sources.json`）を 1 分ごとに見る。生中継が出た部屋ごとに 1 本の
スレッドで HLS の区切りを取り、`<置き場>/<団体>/<日>/room<部屋>-<時刻>/` に足していく。
終わったら ffmpeg で 1 本の `audio.m4a` にまとめる。

- 生中継は、映像とは別に音声だけの HLS（CMAF、2 秒ずつ、5 分ぶんの窓）がある。音声だけを取る。
  音声だけの道が無いときは、いちばん軽い映像の道を取り、まとめるときに音声だけにする。
- 窓が 5 分あるので、取れない間が 5 分より短ければ抜けなく取り戻せる。抜けたら meta.json の
  gaps に書く。このプロセスを止めて 5 分以内に起こし直せば、同じ録音の続きを抜けなく取る。
- 頁に出ている会議名と、いま話している人・項目（`playtext`）を 1 分ごとに見て、変わったら
  events.jsonl に時刻と一緒に書く（書き起こしで話者を付ける手がかり）。
- 同じ日・同じ部屋・同じ会議名の中継が 2 時間以内に再開したら（昼の休憩など）、同じ録音に続ける。
- 録音は管理者だけが聞く（`/gikai-live/recordings/`）。配らない。

置き場の中身:

    meta.json       会議の情報・状態（recording / finalizing / done / empty / failed）・長さ・途切れ
    events.jsonl    頁の文字の移り変わり・途切れ・再開
    segments.jsonl  取った区切り（どの part の何バイト目からか、番号、長さ、配信の時刻）
    part-001.mp4    init と区切りをつないだ物（音声だけの CMAF なら、そのまま聞ける）
    audio.m4a       終わったらまとめる物（faststart）
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[2]
SOURCES_PATH = Path(__file__).with_name("sources.json")
DEFAULT_DATA_ROOT = ROOT / "work" / "gikai-live"
USER_AGENT = "miyabe-tools/1.0 (+council live audio for transcription; contact via project)"

RESUME_WITHIN = timedelta(hours=2)
PAGE_CHECK_SECONDS = 60
SAVE_EVERY_SECONDS = 30
IDLE_END_SECONDS = 45      # 中継が頁から消えたあと、区切りが増えなくなってから閉じるまで
STALL_END_SECONDS = 600    # 頁では中継中なのに区切りが増えないまま、これだけたったら閉じる
SOURCE_FAIL_LIMIT = 5      # 続けてこれだけ失敗したら、もう 1 つの配信先（東・西）へ替える
MIN_FREE_BYTES = 2 * 1024**3
FINALIZE_TIMEOUT_SECONDS = 900
SESSION_DIR = re.compile(r"^room(\d{2})-(\d{6})$")


class HttpError(Exception):
    def __init__(self, url: str, status: int, message: str = "") -> None:
        super().__init__(f"{status} {url} {message}".strip())
        self.status = status


def now_jst() -> datetime:
    return datetime.now(JST)


def iso(value: datetime | None) -> str | None:
    return value.astimezone(JST).isoformat(timespec="milliseconds") if value else None


def parse_time(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(JST) if parsed.tzinfo else parsed.replace(tzinfo=JST)


def log(message: str) -> None:
    print(f"[{now_jst():%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def fetch(url: str, *, timeout: float = 20, tries: int = 3) -> bytes:
    last: Exception | None = None
    for attempt in range(tries):
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ja"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            last = HttpError(url, error.code)
            if error.code in (403, 404, 410):
                break
        except OSError as error:  # URLError・時間切れ・接続の切断
            last = HttpError(url, 0, str(error))
        if attempt + 1 < tries:
            time.sleep(min(2 ** attempt, 5))
    assert last is not None
    raise last


def fetch_text(url: str, **kwargs: object) -> str:
    return fetch(url, **kwargs).decode("utf-8", errors="replace")  # type: ignore[arg-type]


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def append_jsonl(path: Path, value: dict) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(value, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- 頁を読む

LIVE_LINK = re.compile(r'<a\b[^>]*\bhref="[^"]*\?tpl=play_live&(?:amp;)?room_id=(\d+)[^"]*"[^>]*>(.*?)</a>', re.S | re.I)
BM_DATA = re.compile(r'id="bm_data"[^>]*>\s*([A-Za-z0-9+/=\s]+?)\s*<', re.S)
SOURCE_TAG = re.compile(r'<source\b[^>]*\bsrc="([^"]+)"', re.I)
PLAYTEXT = re.compile(r'<div class="playtext">(.*?)</div>', re.S)


def html_text(fragment: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = (re.sub(r"[ \t　]+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def parse_live_rooms(page: str) -> list[tuple[int, str]]:
    """入口の頁から、生中継の部屋（番号と、ボタンの名前）を出す。"""
    rooms: dict[int, str] = {}
    for match in LIVE_LINK.finditer(page):
        inner = match.group(2)
        label = html_text(inner)
        if not label:
            alt = re.search(r'\balt="([^"]*)"', inner)
            label = html.unescape(alt.group(1)).strip() if alt else ""
        rooms.setdefault(int(match.group(1)), label)
    return sorted(rooms.items())


@dataclass
class LivePage:
    is_live: bool
    stream_title: str = ""
    sources: list[str] = field(default_factory=list)  # contentsource の URL か、m3u8 の URL
    playtext: str = ""

    @property
    def title(self) -> str:
        return self.playtext.splitlines()[0] if self.playtext else ""


def absolute(url: str, base: str) -> str:
    url = url.strip()
    if url.startswith("//"):
        return "https:" + url
    return urllib.parse.urljoin(base, url)


def parse_live_page(page: str, base: str) -> LivePage:
    """生中継の頁（`?tpl=play_live&room_id=N`）を読む。

    今の形は Bitmovin で、`#bm_data` に base64 の JSON（isLive と contentsource の URL）がある。
    2025 年までの形は Shaka で、`<source src="...m3u8...">` が直に書いてあった。
    """
    found = PLAYTEXT.search(page)
    playtext = html_text(found.group(1)) if found else ""
    found = BM_DATA.search(page)
    if found:
        try:
            data = json.loads(base64.b64decode(re.sub(r"\s+", "", found.group(1))))
        except ValueError:
            data = {}
        setting = data.get("playerSetting") if isinstance(data, dict) else None
        source = str((setting or {}).get("source") or "").strip()
        if isinstance(data, dict) and data.get("isLive") and source:
            return LivePage(True, str(data.get("title") or ""), [absolute(source, base)], playtext)
        return LivePage(False, playtext=playtext)
    tags = [absolute(html.unescape(src), base) for src in SOURCE_TAG.findall(page) if "m3u8" in src]
    if tags:
        return LivePage(True, "", tags, playtext)
    return LivePage(False, playtext=playtext)


def hls_urls_from_contentsource(text: str, base: str) -> list[str]:
    entries = json.loads(text)
    urls: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and str(entry.get("StreamingProtocol", "")).lower() == "hls" and entry.get("Source"):
            url = absolute(str(entry["Source"]), base)
            if url not in urls:
                urls.append(url)
    return urls


def hls_urls(source_url: str) -> list[str]:
    if "tpl=contentsource" not in source_url:
        return [source_url]
    return hls_urls_from_contentsource(fetch_text(source_url), source_url)


# ---------------------------------------------------------------- HLS を読む

ATTRIBUTE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


def attributes(line: str) -> dict[str, str]:
    body = line.split(":", 1)[1] if ":" in line else ""
    return {key: value.strip('"') for key, value in ATTRIBUTE.findall(body)}


def choose_media_playlist(text: str, url: str) -> tuple[str, bool]:
    """master から取る道を選ぶ。音声だけの道があればそれ（True）、無ければいちばん軽い道。"""
    if "#EXTINF" in text:
        return url, False
    lines = [line.strip() for line in text.splitlines()]
    audio = [attributes(line) for line in lines if line.startswith("#EXT-X-MEDIA:")]
    audio = [attrs for attrs in audio if attrs.get("TYPE") == "AUDIO" and attrs.get("URI")]
    if audio:
        audio.sort(key=lambda attrs: attrs.get("DEFAULT") != "YES")
        return urllib.parse.urljoin(url, audio[0]["URI"]), True
    variants: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF:"):
            uri = next((later for later in lines[index + 1:] if later and not later.startswith("#")), None)
            if uri:
                bandwidth = attributes(line).get("BANDWIDTH", "0")
                variants.append((int(bandwidth) if bandwidth.isdigit() else 0, urllib.parse.urljoin(url, uri)))
    if not variants:
        raise ValueError(f"HLS の道が見つからない: {url}")
    variants.sort()
    return variants[0][1], False


@dataclass
class Segment:
    seq: int
    url: str
    duration: float
    init: str | None
    discontinuity: bool
    pdt: datetime | None

    @property
    def end(self) -> datetime | None:
        return self.pdt + timedelta(seconds=self.duration) if self.pdt else None


@dataclass
class MediaPlaylist:
    target: float
    segments: list[Segment]
    ended: bool


def parse_media_playlist(text: str, url: str) -> MediaPlaylist:
    seq = 0
    target = 6.0
    init: str | None = None
    duration: float | None = None
    discontinuity = False
    pdt: datetime | None = None
    ended = False
    segments: list[Segment] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            seq = int(line.split(":", 1)[1])
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            target = float(line.split(":", 1)[1])
        elif line.startswith("#EXT-X-MAP:"):
            init = urllib.parse.urljoin(url, attributes(line)["URI"])
        elif line.startswith("#EXTINF:"):
            duration = float(line.split(":", 1)[1].split(",", 1)[0])
        elif line == "#EXT-X-DISCONTINUITY":
            discontinuity = True
        elif line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            pdt = parse_time(line.split(":", 1)[1])
        elif line.startswith("#EXT-X-ENDLIST"):
            ended = True
        elif line.startswith("#EXT-X-KEY:") and attributes(line).get("METHOD", "NONE") != "NONE":
            raise ValueError("暗号化された HLS は扱わない")
        elif not line.startswith("#"):
            segment = Segment(seq, urllib.parse.urljoin(url, line), duration if duration is not None else target,
                              init, discontinuity, pdt)
            segments.append(segment)
            seq += 1
            duration = None
            discontinuity = False
            pdt = segment.end
    return MediaPlaylist(target, segments, ended)


# ---------------------------------------------------------------- 録音の置き場

def session_dirs(data_root: Path) -> list[Path]:
    return sorted(path.parent for path in data_root.glob("*/*/room*-*/meta.json") if SESSION_DIR.match(path.parent.name))


def find_resumable(data_root: Path, source_id: str, room_id: int, title: str, now: datetime) -> Path | None:
    """同じ日・同じ部屋の最後の録音が、同じ会議名で 2 時間以内に終わっていれば、それに続ける。"""
    day = data_root / source_id / now.strftime("%Y-%m-%d")
    latest = sorted(day.glob(f"room{room_id:02d}-*/meta.json"))
    if not latest:
        return None
    meta = read_json(latest[-1])
    ended = parse_time(meta.get("ended_at"))
    if meta.get("status") in ("done", "empty") and ended and now - ended <= RESUME_WITHIN and str(meta.get("title") or "") == title:
        return latest[-1].parent
    return None


def finalize_audio(directory: Path, meta: dict) -> float | None:
    """part をつないで audio.m4a を作り、長さ（秒）を返す。part が無ければ None。"""
    parts = [part["name"] for part in meta.get("parts", []) if (directory / part["name"]).is_file() and (directory / part["name"]).stat().st_size > 0]
    if not parts:
        return None
    temporary = directory / "audio.tmp.m4a"
    base = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    tail = ["-movflags", "+faststart", "-f", "mp4", str(temporary)]
    # 入れ物と音声の形（符号・標本化・声の数）がそろっていれば、つないで写すだけ。配信先を替えたなどで
    # 違えば、音声を作り直してつなぐ（写すだけだと、つなぎ目で中身の並びが食い違って後ろが落ちる）。
    # part が 1 本ならそろえる相手が無いので調べない（6 時間の fMP4 は区切りが 1 万を超え、
    # HDD が混むと ffprobe だけで 2 分を超えた。2026-12-09 の本会議）。
    kinds = {(Path(name).suffix, *probe_audio(directory / name)) for name in parts} if len(parts) > 1 else {("",)}
    if len(kinds) == 1:
        listing = directory / "parts.txt"
        listing.write_text("".join(f"file '{name}'\n" for name in parts), encoding="utf-8")
        command = [*base, "-f", "concat", "-safe", "0", "-i", str(listing), "-map", "0:a:0", "-c:a", "copy", *tail]
    else:
        inputs = [argument for name in parts for argument in ("-i", str(directory / name))]
        joined = "".join(f"[{index}:a:0]" for index in range(len(parts))) + f"concat=n={len(parts)}:v=0:a=1[a]"
        command = [*base, *inputs, "-filter_complex", joined, "-map", "[a]",
                   "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "1", *tail]
    subprocess.run(command, check=True, capture_output=True, timeout=FINALIZE_TIMEOUT_SECONDS)
    os.replace(temporary, directory / "audio.m4a")
    return probe_duration(directory / "audio.m4a")


def probe_audio(path: Path) -> tuple[str, ...]:
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                             "stream=codec_name,sample_rate,channels", "-of", "csv=p=0", str(path)],
                            capture_output=True, text=True, timeout=FINALIZE_TIMEOUT_SECONDS)
    first = next((line for line in result.stdout.splitlines() if line.strip()), "")
    return tuple(first.strip().split(","))


def probe_duration(path: Path) -> float | None:
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                                check=True, capture_output=True, text=True, timeout=FINALIZE_TIMEOUT_SECONDS)
        return round(float(result.stdout.strip()), 3)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


# ---------------------------------------------------------------- 1 部屋を録る

class RoomRecorder(threading.Thread):
    def __init__(self, data_root: Path, source: dict, room_id: int, room_label: str, page: LivePage,
                 stop: threading.Event, *, live_url: str | None = None, max_seconds: float | None = None,
                 resume: bool = True) -> None:
        super().__init__(name=f"{source['id']}-room{room_id:02d}", daemon=True)
        self.data_root = data_root
        self.source = source
        self.room_id = room_id
        self.room_label = room_label
        self.page = page
        self.stop = stop
        self.live_url = live_url
        self.max_seconds = max_seconds
        self.resume = resume
        self.live = True
        self.directory: Path | None = None
        self.meta: dict = {}
        self.part_handle = None
        self.part: dict | None = None
        self.init_url: str | None = None
        self.need_new_part = True
        self.media_url: str | None = None
        self.last_seq: int | None = None
        self.last_end: datetime | None = None
        self.last_playtext = ""
        self.last_save = 0.0
        self.took_in_run = False

    # -- 置き場

    def open_session(self) -> None:
        now = now_jst()
        title = self.page.title
        resumed = find_resumable(self.data_root, self.source["id"], self.room_id, title, now) if self.resume else None
        if resumed:
            self.directory = resumed
            self.meta = read_json(resumed / "meta.json")
            offline = now - (parse_time(self.meta.get("ended_at")) or now)
            self.meta.update(status="recording", ended_at=None, error=None, resumed=int(self.meta.get("resumed") or 0) + 1)
            cursor = self.meta.get("cursor") or {}
            self.media_url = cursor.get("media_url")
            self.last_seq = cursor.get("last_seq")
            self.last_end = parse_time(cursor.get("last_end"))
            self.event("resume", offline_seconds=round(offline.total_seconds()))
            log(f"{self.name}: 続きを録る {resumed}")
        else:
            self.directory = self.data_root / self.source["id"] / now.strftime("%Y-%m-%d") / f"room{self.room_id:02d}-{now:%H%M%S}"
            self.directory.mkdir(parents=True, exist_ok=False)
            self.meta = {
                "source": self.source["id"],
                "council": self.source.get("name", ""),
                "room_id": self.room_id,
                "room_label": self.room_label,
                "title": title,
                "stream_title": self.page.stream_title,
                "live_url": self.live_url,
                "started_at": iso(now),
                "ended_at": None,
                "status": "recording",
                "duration": 0.0,
                "audio_duration": None,
                "bytes": 0,
                "segments": 0,
                "parts": [],
                "gaps": [],
                "sources": [],
                "audio_only": None,
                "cursor": {},
                "error": None,
            }
            log(f"{self.name}: 録り始める {self.directory}（{self.room_label} {title}）")
        self.last_playtext = ""
        self.note_playtext(self.page.playtext)
        self.save(force=True)

    def save(self, *, force: bool = False) -> None:
        if not force and time.monotonic() - self.last_save < SAVE_EVERY_SECONDS:
            return
        assert self.directory is not None
        self.meta["updated_at"] = iso(now_jst())
        self.meta["cursor"] = {"media_url": self.media_url, "last_seq": self.last_seq, "last_end": iso(self.last_end)}
        write_json(self.directory / "meta.json", self.meta)
        self.last_save = time.monotonic()

    def event(self, kind: str, **fields: object) -> None:
        assert self.directory is not None
        append_jsonl(self.directory / "events.jsonl", {"at": iso(now_jst()), "type": kind, **fields})

    def note_playtext(self, text: str) -> None:
        if text and text != self.last_playtext:
            self.event("playtext", text=text)
            self.last_playtext = text

    def gap(self, seconds: float, reason: str) -> None:
        if seconds <= 0:
            return
        entry = {"at": iso(now_jst()), "after": round(float(self.meta.get("duration") or 0), 3), "seconds": round(seconds, 3), "reason": reason}
        self.meta.setdefault("gaps", []).append(entry)
        self.event("gap", **entry)
        log(f"{self.name}: {seconds:.0f} 秒抜けた（{reason}）")

    # -- 取る

    def resolve(self, master_url: str) -> tuple[str, bool]:
        return choose_media_playlist(fetch_text(master_url), master_url)

    def start_part(self, segment: Segment, audio_only: bool) -> None:
        assert self.directory is not None
        self.close_part()
        number = len(self.meta["parts"]) + 1
        kind = "fmp4" if segment.init else "ts"
        name = f"part-{number:03d}.{'mp4' if kind == 'fmp4' else 'ts'}"
        handle = (self.directory / name).open("ab")
        size = 0
        if segment.init:
            data = fetch(segment.init, timeout=30)
            handle.write(data)
            size = len(data)
        self.part_handle = handle
        self.part = {"name": name, "kind": kind, "audio_only": audio_only, "started_at": iso(now_jst()),
                     "first_pdt": iso(segment.pdt), "duration": 0.0, "bytes": size, "segments": 0}
        self.meta["parts"].append(self.part)
        self.init_url = segment.init
        self.need_new_part = False

    def close_part(self) -> None:
        if self.part_handle is not None:
            self.part_handle.close()
            self.part_handle = None

    def take(self, playlist: MediaPlaylist, media_url: str, audio_only: bool) -> int:
        segments = playlist.segments
        if self.last_seq is not None and self.media_url == media_url:
            fresh = [segment for segment in segments if segment.seq > self.last_seq]
            # 続きを録り始めた最初は、休憩などで中継が止まっていた間なので抜けとは数えない（events の resume に残る）。
            if self.took_in_run and fresh and fresh[0].seq > self.last_seq + 1:
                self.gap((fresh[0].seq - self.last_seq - 1) * playlist.target, "窓から落ちた")
        else:
            # 初めて、または道を替えた。前に取った時刻より後の区切りだけを取る（重ねない）。
            fresh = [segment for segment in segments
                     if not (self.last_end and segment.end and segment.end <= self.last_end + timedelta(milliseconds=500))]
            if self.took_in_run and self.last_end and fresh and fresh[0].pdt:
                self.gap((fresh[0].pdt - self.last_end).total_seconds(), "配信先を替えた")
            self.media_url = media_url
            self.last_seq = None
            self.need_new_part = True
        added = 0
        for segment in fresh:
            if self.stop.is_set():
                break
            try:
                data = fetch(segment.url, timeout=30)
            except HttpError as error:
                log(f"{self.name}: 区切りが取れない {error}")
                self.gap(segment.duration, "区切りが取れない")
                self.last_seq = segment.seq
                continue
            if self.need_new_part or segment.discontinuity or segment.init != self.init_url:
                self.start_part(segment, audio_only)
            assert self.part_handle is not None and self.part is not None
            offset = self.part["bytes"]
            self.part_handle.write(data)
            self.part_handle.flush()
            self.part["bytes"] += len(data)
            self.part["duration"] = round(self.part["duration"] + segment.duration, 3)
            self.part["segments"] += 1
            self.meta["duration"] = round(float(self.meta.get("duration") or 0) + segment.duration, 3)
            self.meta["bytes"] = int(self.meta.get("bytes") or 0) + len(data)
            self.meta["segments"] = int(self.meta.get("segments") or 0) + 1
            assert self.directory is not None
            append_jsonl(self.directory / "segments.jsonl", {
                "part": self.part["name"], "offset": offset, "bytes": len(data), "seq": segment.seq,
                "duration": segment.duration, "pdt": iso(segment.pdt),
            })
            self.last_seq = segment.seq
            if segment.end:
                self.last_end = segment.end
            self.took_in_run = True
            added += 1
        return added

    def check_page(self) -> None:
        if not self.live_url:
            return
        try:
            page = parse_live_page(fetch_text(self.live_url), self.live_url)
        except (HttpError, ValueError) as error:
            log(f"{self.name}: 頁が読めない {error}")
            return
        self.live = page.is_live
        self.note_playtext(page.playtext)

    def record(self) -> None:
        urls: list[str] = []
        for source_url in self.page.sources:
            try:
                urls.extend(url for url in hls_urls(source_url) if url not in urls)
            except (HttpError, ValueError) as error:
                log(f"{self.name}: 配信先が読めない {error}")
        if not urls:
            raise RuntimeError("HLS の URL が取れない")
        self.meta["sources"] = urls
        index = 0
        while True:
            try:
                media_url, audio_only = self.resolve(urls[index])
                break
            except (HttpError, ValueError) as error:
                log(f"{self.name}: 配信先が開けない {error}")
                index += 1
                if index >= len(urls):
                    raise
        self.meta["audio_only"] = audio_only
        self.event("source", master=urls[index], media=media_url, audio_only=audio_only)
        failures = 0
        idle_since: float | None = None
        next_page = time.monotonic() + PAGE_CHECK_SECONDS
        started = time.monotonic()
        while not self.stop.is_set():
            try:
                playlist = parse_media_playlist(fetch_text(media_url, timeout=15), media_url)
                failures = 0
            except (HttpError, ValueError) as error:
                failures += 1
                log(f"{self.name}: 一覧が読めない（{failures} 回目） {error}")
                if failures >= SOURCE_FAIL_LIMIT:
                    failures = 0
                    self.check_page()
                    if not self.live:
                        break
                    index = (index + 1) % len(urls)
                    try:
                        media_url, audio_only = self.resolve(urls[index])
                        self.event("source", master=urls[index], media=media_url, audio_only=audio_only)
                    except (HttpError, ValueError) as resolve_error:
                        log(f"{self.name}: 配信先を替えられない {resolve_error}")
                self.stop.wait(5)
                continue
            added = self.take(playlist, media_url, audio_only)
            now = time.monotonic()
            idle_since = None if added else (idle_since or now)
            if playlist.ended:
                break
            if now >= next_page:
                next_page = now + PAGE_CHECK_SECONDS
                self.check_page()
            if self.max_seconds and now - started >= self.max_seconds:
                break
            if idle_since is not None:
                idle = now - idle_since
                if (not self.live and idle >= IDLE_END_SECONDS) or idle >= STALL_END_SECONDS:
                    break
            self.save()
            self.stop.wait(min(max(playlist.target * 2, 4.0), 10.0))

    def close(self) -> None:
        self.close_part()
        if self.directory is None:
            return
        self.meta["status"] = "finalizing"
        self.save(force=True)
        try:
            duration = finalize_audio(self.directory, self.meta)
            self.meta["audio_duration"] = duration
            self.meta["status"] = "done" if duration is not None else "empty"
        except (OSError, subprocess.SubprocessError) as error:
            self.meta["status"] = "failed"
            self.meta["error"] = f"まとめられない: {error}"
            log(f"{self.name}: まとめられない {error}")
        # 終わりは配信の時刻で書く（休憩のあとに続けるかを決める基準になる）。
        self.meta["ended_at"] = iso(self.last_end or now_jst())
        self.save(force=True)
        self.event("end", status=self.meta["status"])
        log(f"{self.name}: 終わり {self.meta['status']} {self.meta.get('duration')} 秒 {self.directory}")

    def run(self) -> None:
        try:
            self.open_session()
            self.record()
        except Exception as error:  # noqa: BLE001 — 落ちても録れた分はまとめる
            log(f"{self.name}: 止まった {type(error).__name__}: {error}")
            if self.directory is not None:
                self.meta["error"] = f"{type(error).__name__}: {error}"
        finally:
            self.close()


# ---------------------------------------------------------------- 常駐

def load_sources(path: Path) -> list[dict]:
    sources = json.loads(path.read_text(encoding="utf-8"))
    for source in sources:
        if not re.fullmatch(r"[0-9A-Za-z_-]+", str(source.get("id", ""))) or not str(source.get("base", "")).startswith("https://"):
            raise ValueError(f"sources.json の形が違う: {source}")
        source["base"] = source["base"].rstrip("/") + "/"
    return sources


def discover(source: dict, busy: set[int] | frozenset[int] = frozenset()) -> list[tuple[int, str, str, LivePage]]:
    """入口の頁から生中継の部屋を探す。録っている部屋と、録らない部屋（skip_rooms）は頁を開かない。"""
    base = source["base"]
    skip = {int(room) for room in source.get("skip_rooms", [])}
    found = []
    names = {int(room): str(name) for room, name in (source.get("room_names") or {}).items()}
    for room_id, label in parse_live_rooms(fetch_text(base)):
        if room_id in skip or room_id in busy:
            continue
        # ボタンが「生中継を見る」だけの所は、台帳の部屋の名前か「部屋 N」にする。
        if "中継" in label or not label:
            label = names.get(room_id, f"部屋 {room_id}")
        live_url = f"{base}?tpl=play_live&room_id={room_id}"
        page = parse_live_page(fetch_text(live_url), live_url)
        if page.is_live:
            found.append((room_id, label, live_url, page))
    return found


def settle_unfinished(data_root: Path) -> None:
    """前のプロセスが録っている途中で止まった録音を閉じる（続きは、また中継が見つかれば同じ置き場へ）。
    m4a にまとめられずに終わった録音も、ここでまとめ直す（part は残っている）。"""
    for directory in session_dirs(data_root):
        meta = read_json(directory / "meta.json")
        retry = meta.get("status") == "failed" and str(meta.get("error") or "").startswith("まとめられない")
        if meta.get("status") not in ("recording", "finalizing") and not retry:
            continue
        if retry:
            try:
                duration = finalize_audio(directory, meta)
                meta["audio_duration"] = duration
                meta["status"] = "done" if duration is not None else "empty"
                meta["error"] = None
            except (OSError, subprocess.SubprocessError) as error:
                meta["error"] = f"まとめられない: {error}"
            meta["updated_at"] = iso(now_jst())
            write_json(directory / "meta.json", meta)
            append_jsonl(directory / "events.jsonl", {"at": iso(now_jst()), "type": "refinalize", "status": meta["status"]})
            log(f"まとめ直した {directory} {meta['status']}")
            continue
        try:
            duration = finalize_audio(directory, meta)
            meta["audio_duration"] = duration
            meta["status"] = "done" if duration is not None else "empty"
        except (OSError, subprocess.SubprocessError) as error:
            meta["status"] = "failed"
            meta["error"] = f"まとめられない: {error}"
        cursor = meta.get("cursor") or {}
        meta["ended_at"] = cursor.get("last_end") or meta.get("updated_at") or iso(now_jst())
        meta["interrupted"] = True
        write_json(directory / "meta.json", meta)
        append_jsonl(directory / "events.jsonl", {"at": iso(now_jst()), "type": "end", "status": meta["status"], "interrupted": True})
        log(f"途中で止まっていた録音を閉じた {directory} {meta['status']}")


def poll_seconds(now: datetime) -> int:
    return 60 if 7 <= now.hour < 23 else 300


def code_stamp() -> float:
    return max(Path(__file__).stat().st_mtime, SOURCES_PATH.stat().st_mtime)


def serve(data_root: Path, sources_path: Path, *, once: bool = False) -> None:
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    data_root.mkdir(parents=True, exist_ok=True)
    settle_unfinished(data_root)
    stamp = code_stamp()
    recorders: dict[tuple[str, int], RoomRecorder] = {}
    log(f"見張りを始める（{data_root}）")
    while not stop.is_set():
        for source in load_sources(sources_path):
            busy = {room for (source_id, room), recorder in recorders.items() if source_id == source["id"] and recorder.is_alive()}
            try:
                rooms = discover(source, busy)
            except (HttpError, ValueError) as error:
                log(f"{source['id']}: 入口が読めない {error}")
                continue
            for room_id, label, live_url, page in rooms:
                key = (source["id"], room_id)
                if shutil.disk_usage(data_root).free < MIN_FREE_BYTES:
                    log(f"{source['id']} room{room_id}: 空きが少ないので録らない")
                    continue
                recorder = RoomRecorder(data_root, source, room_id, label, page, stop, live_url=live_url)
                recorders[key] = recorder
                recorder.start()
        recorders = {key: recorder for key, recorder in recorders.items() if recorder.is_alive()}
        if once:
            break
        if not recorders and code_stamp() != stamp:
            log("プログラムが替わったので起こし直す")
            os.execv(sys.executable, [sys.executable, *sys.argv])
        stop.wait(poll_seconds(now_jst()))
    for recorder in list(recorders.values()):
        recorder.join()
    log("見張りを終える")


def record_url(data_root: Path, url: str, seconds: float | None) -> Path | None:
    """試し: m3u8 を 1 本、`<置き場>/_test/` へ録る（録画の m3u8 なら終わりまで）。"""
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    source = {"id": "_test", "name": "試し", "base": url}
    recorder = RoomRecorder(data_root, source, 0, "試し", LivePage(True, "", [url], ""), stop, max_seconds=seconds, resume=False)
    recorder.start()
    recorder.join()
    return recorder.directory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--data-root", type=Path, default=Path(os.environ.get("GIKAI_LIVE_DATA_ROOT") or DEFAULT_DATA_ROOT))
    parser.add_argument("--sources", type=Path, default=SOURCES_PATH)
    parser.add_argument("--once", action="store_true", help="入口を 1 度だけ見て、見つけた中継が終わるまで録る")
    parser.add_argument("--url", help="試し: この m3u8（master でも可）を _test へ録る")
    parser.add_argument("--seconds", type=float, help="--url の録る長さ（秒）")
    args = parser.parse_args(argv)
    if args.url:
        directory = record_url(args.data_root, args.url, args.seconds)
        print(directory)
        return 0
    serve(args.data_root, args.sources, once=args.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
