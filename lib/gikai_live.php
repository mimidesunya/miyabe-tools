<?php
declare(strict_types=1);

/**
 * 議会中継の録音（tools/gikai_live/recorder.py が work/gikai-live に書く物）と、その書き起こし・要約
 * （transcriber.py が同じ置き場に足す物）を読む。公開側は gikai_live_public.php を通す。録音は管理者だけに出す。
 *
 * 置き場: <root>/<団体>/<YYYY-MM-DD>/room<NN>-<HHMMSS>/{meta.json, events.jsonl, part-NNN.mp4|ts, audio.m4a,
 *         transcript.jsonl, summary.json, transcribe.json}
 */

const GIKAI_LIVE_SESSION_PATTERN = '#^([0-9A-Za-z-]+)/(\d{4}-\d{2}-\d{2})/(room\d{2}-\d{6})$#';
const GIKAI_LIVE_FILE_PATTERN = '#^(audio\.m4a|part-\d{3}\.(mp4|ts))$#';

function gikai_live_root(): string
{
    $override = getenv('MIYABE_GIKAI_LIVE_ROOT');
    if (is_string($override) && $override !== '') {
        return rtrim($override, '/\\');
    }
    return dirname(__DIR__) . '/work/gikai-live';
}

/** 録音の id（<団体>/<日>/<部屋>-<時刻>）が正しい形か。試し（_test）は形に合わない。 */
function gikai_live_valid_id(string $id): bool
{
    return preg_match(GIKAI_LIVE_SESSION_PATTERN, $id) === 1;
}

/**
 * 録音の一覧（新しい順）。各要素は meta.json に id を足した物。
 *
 * @return list<array<string, mixed>>
 */
function gikai_live_sessions(?string $root = null): array
{
    $root ??= gikai_live_root();
    $sessions = [];
    foreach (glob($root . '/*/*/room*-*/meta.json') ?: [] as $path) {
        $id = str_replace('\\', '/', substr(dirname($path), strlen($root) + 1));
        if (!gikai_live_valid_id($id)) {
            continue;
        }
        $meta = json_decode((string)@file_get_contents($path), true);
        if (!is_array($meta)) {
            continue;
        }
        $meta['id'] = $id;
        $sessions[] = $meta;
    }
    usort($sessions, static fn(array $a, array $b): int => strcmp((string)($b['started_at'] ?? ''), (string)($a['started_at'] ?? '')));
    return $sessions;
}

/**
 * 頁の文字（会議名・話している人）の移り変わりと、途切れ・再開。
 *
 * @return list<array<string, mixed>>
 */
function gikai_live_events(string $id, ?string $root = null): array
{
    return gikai_live_read_jsonl($id, 'events.jsonl', $root);
}

/**
 * 書き起こし（1 行 1 区間: start・end は録音の中の秒、at は配信の時刻、text）。声の無い区間（silent）・
 * 読めずに飛ばした区間（error）も入る。
 *
 * @return list<array<string, mixed>>
 */
function gikai_live_transcript(string $id, ?string $root = null): array
{
    return array_values(array_filter(gikai_live_read_jsonl($id, 'transcript.jsonl', $root),
        static fn(array $line): bool => is_numeric($line['start'] ?? null) && is_numeric($line['end'] ?? null)));
}

/**
 * 要約（headline・overview・topics・decisions、until・complete）。まだ無ければ null。
 *
 * @return array<string, mixed>|null
 */
function gikai_live_summary(string $id, ?string $root = null): ?array
{
    return gikai_live_read_json($id, 'summary.json', $root);
}

/**
 * 書き起こしの状態（failures・last_error・retry_at）。まだ無ければ null。
 *
 * @return array<string, mixed>|null
 */
function gikai_live_transcribe_state(string $id, ?string $root = null): ?array
{
    return gikai_live_read_json($id, 'transcribe.json', $root);
}

/** @return list<array<string, mixed>> */
function gikai_live_read_jsonl(string $id, string $name, ?string $root = null): array
{
    if (!gikai_live_valid_id($id)) {
        return [];
    }
    return gikai_live_cached_data(($root ?? gikai_live_root()) . '/' . $id . '/' . $name, true) ?? [];
}

/** @return array<string, mixed>|null */
function gikai_live_read_json(string $id, string $name, ?string $root = null): ?array
{
    if (!gikai_live_valid_id($id)) {
        return null;
    }
    return gikai_live_cached_data(($root ?? gikai_live_root()) . '/' . $id . '/' . $name, false);
}

/** 更新時刻とサイズで読み直す。APCu が無ければ、このリクエスト内だけ保持する。 */
function gikai_live_cached_data(string $path, bool $jsonl): ?array
{
    static $cache = [];
    clearstatcache(true, $path);
    $stat = @stat($path);
    if ($stat === false) {
        unset($cache[$path]);
        return null;
    }
    $version = $stat['mtime'] . ':' . $stat['size'];
    if (isset($cache[$path]) && $cache[$path]['version'] === $version) {
        return $cache[$path]['data'];
    }
    $key = 'gikai-live:v1:' . sha1((realpath($path) ?: $path) . ':' . (int)$jsonl . ':' . $version);
    $apcu = function_exists('apcu_enabled') && apcu_enabled();
    $found = false;
    $data = $apcu ? apcu_fetch($key, $found) : null;
    if (!$found) {
        $contents = @file_get_contents($path);
        if ($contents === false) {
            return null;
        }
        if ($jsonl) {
            $data = [];
            foreach (explode("\n", $contents) as $line) {
                $row = json_decode($line, true);
                if (is_array($row)) {
                    $data[] = $row;
                }
            }
        } else {
            $value = json_decode($contents, true);
            $data = is_array($value) ? $value : null;
        }
        if ($apcu) {
            apcu_store($key, $data, 60);
        }
    }
    $cache[$path] = ['version' => $version, 'data' => $data];
    return $data;
}

/** 聞かせてよいファイルなら、置き場からの相対の道（<id>/<名前>）を返す。 */
function gikai_live_file(string $id, string $name, ?string $root = null): ?string
{
    if (!gikai_live_valid_id($id) || preg_match(GIKAI_LIVE_FILE_PATTERN, $name) !== 1) {
        return null;
    }
    $path = ($root ?? gikai_live_root()) . '/' . $id . '/' . $name;
    return is_file($path) ? $id . '/' . $name : null;
}

/** 録音の中の位置（秒）を「1:02:03」「2:03」の形に。 */
function gikai_live_format_position(mixed $seconds): string
{
    $total = is_numeric($seconds) ? max(0, (int)floor((float)$seconds)) : 0;
    $hours = intdiv($total, 3600);
    return $hours > 0
        ? sprintf('%d:%02d:%02d', $hours, intdiv($total % 3600, 60), $total % 60)
        : sprintf('%d:%02d', intdiv($total, 60), $total % 60);
}

/** 秒を「1時間02分03秒」の形に。 */
function gikai_live_format_duration(mixed $seconds): string
{
    if (!is_numeric($seconds)) {
        return '—';
    }
    $total = (int)round((float)$seconds);
    $hours = intdiv($total, 3600);
    $minutes = intdiv($total % 3600, 60);
    $rest = $total % 60;
    return $hours > 0 ? sprintf('%d時間%02d分%02d秒', $hours, $minutes, $rest) : sprintf('%d分%02d秒', $minutes, $rest);
}
