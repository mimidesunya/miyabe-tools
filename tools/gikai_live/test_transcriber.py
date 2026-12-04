"""tools/gikai_live/transcriber.py の試験。区間の決め方・切れ目・手がかり・要約の時期、書き起こしの流れ（OpenAI は偽物）。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openai_client as ai  # noqa: E402
import transcriber as t  # noqa: E402
from recorder import JST  # noqa: E402

T0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=JST)


def pieces_of(spec: list[tuple[str, int, float]]) -> list[t.Piece]:
    """（part, 番号, 長さ）の並びから、続いたバイトの区切りを作る。"""
    pieces: list[t.Piece] = []
    offsets: dict[str, int] = {}
    position = 0.0
    for part, seq, duration in spec:
        offset = offsets.get(part, 100)
        pieces.append(t.Piece(part, offset, 1000, seq, duration, T0 + timedelta(seconds=position), position))
        offsets[part] = offset + 1000
        position += duration
    return pieces


def test_runs_split_at_part_and_seq_jump() -> None:
    pieces = pieces_of([("part-001.mp4", 1, 2), ("part-001.mp4", 2, 2), ("part-001.mp4", 5, 2),
                        ("part-002.mp4", 6, 2), ("part-002.mp4", 7, 2)])
    assert [[piece.seq for piece in group] for group in t.runs(pieces)] == [[1, 2], [5], [6, 7]]


def test_plan_waits_while_recording_and_flushes_when_closed() -> None:
    pieces = pieces_of([("part-001.mp4", seq, 2.0) for seq in range(70)])  # 140 秒
    assert t.plan_next(pieces, 0.0, closed=False) is None  # まだ CHUNK_MAX たまっていない
    plan = t.plan_next(pieces, 0.0, closed=True)
    assert plan is not None and plan.begin == 0.0 and plan.end == 140.0 and plan.header == 100
    pieces = pieces_of([("part-001.mp4", seq, 2.0) for seq in range(100)])  # 200 秒
    plan = t.plan_next(pieces, 30.5, closed=False)
    assert plan is not None and plan.end is None and plan.begin == 30.5
    assert plan.pieces[0].start == 30.0 and plan.pieces[-1].end >= 30.5 + t.CHUNK_MAX
    assert t.plan_next(pieces, 200.0, closed=True) is None


def test_plan_does_not_cross_parts() -> None:
    pieces = pieces_of([("part-001.mp4", seq, 2.0) for seq in range(30)] + [("part-002.ts", seq, 2.0) for seq in range(100, 200)])
    plan = t.plan_next(pieces, 10.0, closed=False)
    assert plan is not None and plan.end == 60.0 and {piece.part for piece in plan.pieces} == {"part-001.mp4"}
    plan = t.plan_next(pieces, 60.0, closed=False)
    assert plan is not None and plan.end is None and plan.header == 100 and plan.pieces[0].part == "part-002.ts"


def test_find_cut_prefers_quiet_spot_near_target() -> None:
    levels = [3000.0] * 1500
    for second in (70, 125):
        for index in range(second * 10, second * 10 + 8):
            levels[index] = 15.0
    assert 125.0 <= t.find_cut(levels, t.CHUNK_MIN, t.CHUNK_MAX, t.CHUNK_TARGET) <= 126.0
    assert t.find_cut([3000.0] * 1500, t.CHUNK_MIN, t.CHUNK_MAX, t.CHUNK_TARGET) == pytest.approx(120.0, abs=0.1)  # 静かな所が無ければ target
    assert t.find_cut([3000.0] * 300, t.CHUNK_MIN, t.CHUNK_MAX, t.CHUNK_TARGET) == 30.0  # 短ければ終わりまで


def test_wall_at_uses_segment_time() -> None:
    pieces = pieces_of([("part-001.mp4", seq, 2.0) for seq in range(5)])
    assert t.wall_at(pieces, 5.5) == T0 + timedelta(seconds=5.5)
    pieces[2].pdt = None
    assert t.wall_at(pieces, 5.0) is None


def test_names_prompt_and_keywords() -> None:
    playtext = ("令和8年第4回定例会 12月4日\n○藤山英美 議員（４５番）\n１ 街路樹の適正な維持管理について\n"
                "○村上 麿 議員（３番）\n自由民主党 山田太郎議員")
    assert t.names_in(playtext) == ["藤山英美", "村上麿", "山田太郎"]
    source = {"keywords": ["川崎市", "<危ない>\n語", "藤山英美"]}
    assert t.build_keywords(source, playtext) == ["藤山英美", "村上麿", "山田太郎", "川崎市", "危ない語"]
    prompt = t.build_prompt({"council": "川崎市議会", "room_label": "本会議"}, playtext, "あ" * 500)
    lines = prompt.split("\n")
    assert lines[0] == "川崎市議会　本会議の中継の書き起こし。"
    assert lines[1].startswith("画面の表示: 令和8年第4回定例会 12月4日 / ○藤山英美 議員")
    assert lines[2] == "直前の発言: " + "あ" * t.PROMPT_TAIL_CHARS


def test_playtext_at_picks_text_shown_at_that_time() -> None:
    events = [
        {"type": "source"},
        {"type": "playtext", "at": "2026-12-08T10:00:10+09:00", "text": "A"},
        {"type": "playtext", "at": "2026-12-08T10:20:00+09:00", "text": "B"},
    ]
    assert t.playtext_at(events, T0 + timedelta(minutes=5)) == "A"
    assert t.playtext_at(events, T0 + timedelta(minutes=30)) == "B"
    assert t.playtext_at(events, None) == "B"


def test_summary_due() -> None:
    lines = [{"start": 0, "end": 200.0, "text": "x"}]
    assert not t.summary_due({}, lines, closed=False, pending=False)
    lines.append({"start": 200.0, "end": 320.0, "text": "y"})
    assert t.summary_due({}, lines, closed=False, pending=False)
    assert not t.summary_due({"until": 320.0}, lines, closed=False, pending=False)
    assert not t.summary_due({"until": 100.0}, lines, closed=True, pending=True)  # 閉じても、残りを書き起こしてから
    assert t.summary_due({"until": 100.0}, lines, closed=True, pending=False)
    assert not t.summary_due({"until": 320.0}, lines, closed=True, pending=False)


def test_topic_start_snaps_to_transcript() -> None:
    lines = [{"start": 0.0, "end": 120.0, "at": "2026-12-08T10:00:00+09:00", "text": "a"},
             {"start": 120.0, "end": 240.0, "at": "2026-12-08T10:02:00+09:00", "text": "b"}]
    assert t.topic_start(lines, 120) == (120.0, "2026-12-08T10:02:00.000+09:00")
    assert t.topic_start(lines, 130) == (130.0, "2026-12-08T10:02:10.000+09:00")
    assert t.topic_start(lines, "?") == (0.0, "2026-12-08T10:00:00.000+09:00")


def test_speech_to_text_retries_without_hints_on_400(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    def fake(key: str, audio: bytes, filename: str, content_type: str, **kwargs: object) -> dict:
        calls.append(kwargs)
        if len(calls) == 1:
            raise ai.ApiError(400, "prompt too long")
        return {"text": " こんにちは ", "usage": {"type": "duration", "seconds": 3}}

    monkeypatch.setattr(t.ai, "transcribe", fake)
    worker = t.Transcriber(Path("."), Path("."), Path("."))
    worker.key = "test"
    assert worker.speech_to_text(b"x", "手がかり", ["川崎"]) == ("こんにちは", {"type": "duration", "seconds": 3})
    assert calls[0]["prompt"] == "手がかり" and calls[0]["keywords"] == ["川崎"] and calls[0]["languages"] == ["ja"]
    assert "prompt" not in calls[1] and "keywords" not in calls[1]


def test_multipart_fields() -> None:
    body, content_type = ai.multipart([("model", "gpt-transcribe"), ("languages[]", "ja"), ("keywords[]", "川崎")],
                                      [("file", "chunk.flac", "audio/flac", b"\x00\x01")])
    boundary = content_type.split("boundary=")[1]
    assert body.startswith(f"--{boundary}\r\n".encode())
    assert 'name="keywords[]"\r\n\r\n川崎\r\n'.encode() in body
    assert b'filename="chunk.flac"\r\nContent-Type: audio/flac\r\n\r\n\x00\x01\r\n' in body
    assert body.endswith(f"--{boundary}--\r\n".encode())


# ---------------------------------------------------------------- 書き起こしの流れ（ffmpeg が要る）

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg が無い")


class FakeTranscriber(t.Transcriber):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.key = "test"
        self.sent: list[tuple[int, str, list[str]]] = []
        self.summaries: list[str] = []
        self.fail: Exception | None = None

    def speech_to_text(self, audio: bytes, prompt: str, keywords: list[str]) -> tuple[str, dict]:
        if self.fail:
            raise self.fail
        assert audio.startswith(b"fLaC")
        self.sent.append((len(audio), prompt, keywords))
        return f"区間{len(self.sent)}の発言。" + "市の予算について伺います。" * 3, {"type": "duration", "seconds": 1}

    def ask_summary(self, user: str) -> tuple[dict, dict]:
        self.summaries.append(user)
        return ({"headline": "見出し", "overview": "あらまし", "decisions": [],
                 "topics": [{"start": 130, "title": "話題", "speakers": ["山田太郎議員"], "summary": "要旨"}]},
                {"total_tokens": 10})


def make_session(root: Path, seconds: int, status: str, *, silent: bool = False) -> Path:
    """音（70 秒目と 125 秒目に 1 秒の無音）を 4 秒ずつの TS にし、録音の置き場の形に並べる。"""
    work = root / "hls"
    work.mkdir()
    expression = "0" if silent else "if(between(t\\,70\\,71)+between(t\\,125\\,126)\\,0\\,0.3*sin(2*PI*440*t))"
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                    "-i", f"aevalsrc={expression}:s=48000:d={seconds}", "-c:a", "aac", "-b:a", "64k",
                    "-f", "hls", "-hls_time", "4", "-hls_list_size", "0", "-hls_segment_type", "mpegts",
                    str(work / "live.m3u8")], check=True, capture_output=True)
    directory = root / "14130" / "2026-12-08" / "room01-100000"
    directory.mkdir(parents=True)
    playlist = (work / "live.m3u8").read_text()
    entries = re.findall(r"#EXTINF:([\d.]+),\s*\n(\S+)", playlist)
    offset = 0
    position = 0.0
    with (directory / "part-001.ts").open("wb") as part, (directory / "segments.jsonl").open("w") as rows:
        for seq, (duration, name) in enumerate(entries):
            data = (work / name).read_bytes()
            part.write(data)
            rows.write(json.dumps({"part": "part-001.ts", "offset": offset, "bytes": len(data), "seq": seq,
                                   "duration": float(duration), "pdt": (T0 + timedelta(seconds=position)).isoformat()}) + "\n")
            offset += len(data)
            position += float(duration)
    (directory / "meta.json").write_text(json.dumps({"source": "14130", "council": "川崎市議会", "room_label": "本会議",
                                                     "title": "令和8年第4回定例会", "status": status}, ensure_ascii=False), encoding="utf-8")
    (directory / "events.jsonl").write_text(json.dumps({"type": "playtext", "at": T0.isoformat(),
                                                        "text": "令和8年第4回定例会\n○山田太郎 議員"}, ensure_ascii=False) + "\n", encoding="utf-8")
    return directory


def transcript(directory: Path) -> list[dict]:
    return [json.loads(line) for line in (directory / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]


@needs_ffmpeg
def test_step_transcribes_live_then_flushes_and_summarizes(tmp_path: Path) -> None:
    directory = make_session(tmp_path, 200, "recording")
    worker = FakeTranscriber(tmp_path, Path("."), Path("."))
    source = {"id": "14130", "keywords": ["川崎市"]}
    assert worker.step(directory, source) is False  # 録っている途中: 1 区間だけ（残り 75 秒は待つ）
    lines = transcript(directory)
    assert len(lines) == 1 and 125.0 <= lines[0]["end"] <= 126.0  # 無音の所で切る
    assert lines[0]["at"] == "2026-12-08T10:00:00.000+09:00" and lines[0]["text"].startswith("区間1の発言。")
    assert worker.sent[0][2] == ["山田太郎", "川崎市"] and "○山田太郎 議員" in worker.sent[0][1]
    assert not (directory / "summary.json").exists()  # 5 分たまるまでは要約しない

    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    meta["status"] = "done"
    (directory / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    assert worker.step(directory, source) is False
    lines = transcript(directory)
    assert len(lines) == 2 and lines[1]["start"] == lines[0]["end"] and lines[1]["end"] == pytest.approx(200.0, abs=0.1)
    assert "直前の発言: 区間1の発言。" in worker.sent[1][1]
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    assert summary["complete"] is True and summary["until"] == lines[1]["end"] and summary["headline"] == "見出し"
    assert summary["topics"][0]["start"] == 130.0
    assert abs((t.parse_time(summary["topics"][0]["at"]) - (T0 + timedelta(seconds=130))).total_seconds()) < 0.01
    assert "[0] 10:00:00: 区間1の発言。" in worker.summaries[0]
    usage = json.loads((tmp_path / "transcribe-usage.json").read_text(encoding="utf-8"))
    assert sum(usage.values()) == pytest.approx(200.0, abs=0.1)
    assert worker.step(directory, source) is False and len(worker.summaries) == 1  # もうすることが無い


@needs_ffmpeg
def test_turn_backs_off_on_failure_and_keeps_position(tmp_path: Path) -> None:
    directory = make_session(tmp_path, 40, "done")
    worker = FakeTranscriber(tmp_path, Path("."), Path("."))
    worker.fail = ai.ApiError(429, "insufficient_quota")
    worker.turn(directory, {"id": "14130"})
    state = json.loads((directory / "transcribe.json").read_text(encoding="utf-8"))
    assert state["failures"] == 1 and "insufficient_quota" in state["last_error"] and directory in worker.retry_at
    assert not (directory / "transcript.jsonl").exists()
    worker.fail = None
    worker.turn(directory, {"id": "14130"})
    assert len(transcript(directory)) == 1 and directory not in worker.retry_at
    assert json.loads((directory / "transcribe.json").read_text(encoding="utf-8"))["failures"] == 0


@needs_ffmpeg
def test_silent_and_unreadable_chunks_are_not_sent_and_daily_limit_stops(tmp_path: Path) -> None:
    quiet = tmp_path / "quiet"
    quiet.mkdir()
    directory = make_session(quiet, 30, "done", silent=True)
    worker = FakeTranscriber(quiet, Path("."), Path("."))
    worker.step(directory, {"id": "14130"})
    assert transcript(directory)[0]["silent"] is True and worker.sent == []
    assert json.loads((directory / "summary.json").read_text(encoding="utf-8"))["note"] == "書き起こすほどの発言が無い"

    directory = make_session(tmp_path, 20, "done")
    (directory / "part-001.ts").write_bytes(b"")  # 読めない区間
    worker = FakeTranscriber(tmp_path, Path("."), Path("."))
    for _ in range(t.DECODE_FAIL_SKIP - 1):
        with pytest.raises(t.DecodeError):
            worker.step(directory, {"id": "14130"})
    worker.step(directory, {"id": "14130"})
    assert transcript(directory)[0]["error"] == "音声が読めない" and worker.sent == []

    other = tmp_path / "other"
    other.mkdir()
    directory = make_session(other, 20, "done")
    (other / "transcribe-usage.json").write_text(json.dumps({t.now_jst().strftime("%Y-%m-%d"): t.DAILY_LIMIT_SECONDS}))
    worker = FakeTranscriber(other, Path("."), Path("."))
    assert worker.step(directory, {"id": "14130"}) is False and not (directory / "transcript.jsonl").exists()


def test_candidates_only_transcribe_sources_and_recording_first(tmp_path: Path) -> None:
    sources = tmp_path / "sources.json"
    sources.write_text(json.dumps([{"id": "14130", "base": "https://a.example/", "transcribe": True},
                                   {"id": "23000", "base": "https://b.example/"}]), encoding="utf-8")
    for name, status in (("14130/2026-12-08/room01-090000", "done"), ("14130/2026-12-08/room03-100000", "done"),
                         ("14130/2026-12-08/room04-080000", "recording"), ("23000/2026-12-08/room01-090000", "recording"),
                         ("_test/2026-12-08/room00-090000", "recording")):
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name / "meta.json").write_text(json.dumps({"status": status}), encoding="utf-8")
    worker = t.Transcriber(tmp_path, sources, Path("."))
    names = [str(directory.relative_to(tmp_path)).replace("\\", "/") for directory, _ in worker.candidates()]
    assert names == ["14130/2026-12-08/room04-080000", "14130/2026-12-08/room03-100000", "14130/2026-12-08/room01-090000"]
    done = tmp_path / "14130/2026-12-08/room01-090000"
    worker.finished[done] = worker.signature(done)
    assert len(worker.candidates()) == 2
