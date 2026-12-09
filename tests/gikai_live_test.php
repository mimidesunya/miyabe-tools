<?php
declare(strict_types=1);

// 議会中継の録音の一覧（lib/gikai_live.php）。`php tests/gikai_live_test.php` で走る。置き場は一時フォルダに作る。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gikai_live.php';
require_once dirname(__DIR__) . '/lib/gikai_live_public.php';

// 頁の描画も同じプロセスで確かめるので、HTTP ヘッダーより前の出力を控える。
ob_start();

$failures = 0;

function check(string $label, bool $ok): void
{
    global $failures;
    if (!$ok) {
        $failures++;
        fwrite(STDERR, "FAIL: {$label}\n");
        return;
    }
    echo "ok: {$label}\n";
}

$root = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'gikai-live-test-' . bin2hex(random_bytes(4));
$make = static function (string $id, array $meta, array $files = [], array $events = []) use ($root): void {
    $dir = $root . '/' . $id;
    mkdir($dir, 0777, true);
    file_put_contents($dir . '/meta.json', json_encode($meta, JSON_UNESCAPED_UNICODE));
    foreach ($files as $name) {
        file_put_contents($dir . '/' . $name, 'x');
    }
    if ($events !== []) {
        file_put_contents($dir . '/events.jsonl', implode("\n", array_map(static fn(array $event): string => json_encode($event, JSON_UNESCAPED_UNICODE), $events)) . "\n");
    }
};

$make('14130/2026-12-08/room01-095800', ['status' => 'done', 'room_label' => '本会議', 'started_at' => '2026-12-08T09:58:00.000+09:00'],
    ['audio.m4a', 'part-001.mp4'], [['at' => '2026-12-08T09:58:00+09:00', 'type' => 'playtext', 'text' => "令和8年第4回定例会\n代表質問"], ['type' => 'source']]);
$make('14130/2026-12-10/room03-100000', ['status' => 'recording', 'room_label' => '総務委員会', 'started_at' => '2026-12-10T10:00:00.000+09:00'], ['part-001.mp4']);
$make('_test/2026-12-04/room00-105505', ['status' => 'done', 'started_at' => '2026-12-04T10:55:05.000+09:00'], ['audio.m4a']);
mkdir($root . '/14130/2026-12-10/notes', 0777, true);
file_put_contents($root . '/14130/2026-12-10/notes/meta.json', '{}');

$sessions = gikai_live_sessions($root);
check('一覧は新しい順で、試しと形の違う置き場は出さない', array_column($sessions, 'id') === ['14130/2026-12-10/room03-100000', '14130/2026-12-08/room01-095800']);
check('一覧に meta の中身が乗る', ($sessions[1]['room_label'] ?? '') === '本会議');

$events = gikai_live_events('14130/2026-12-08/room01-095800', $root);
check('頁の文字の移り変わりを読む', count($events) === 2 && $events[0]['text'] === "令和8年第4回定例会\n代表質問");
check('形の違う id の events は読まない', gikai_live_events('14130/2026-12-08/../room01-095800', $root) === []);

check('m4a を渡せる', gikai_live_file('14130/2026-12-08/room01-095800', 'audio.m4a', $root) === '14130/2026-12-08/room01-095800/audio.m4a');
check('part を渡せる', gikai_live_file('14130/2026-12-10/room03-100000', 'part-001.mp4', $root) === '14130/2026-12-10/room03-100000/part-001.mp4');
check('無いファイルは渡さない', gikai_live_file('14130/2026-12-10/room03-100000', 'audio.m4a', $root) === null);
check('meta・events は渡さない', gikai_live_file('14130/2026-12-08/room01-095800', 'meta.json', $root) === null);
check('置き場の外を指す名前は渡さない', gikai_live_file('14130/2026-12-08/room01-095800', '../room01-095800/audio.m4a', $root) === null);
check('置き場の外を指す id は渡さない', gikai_live_file('14130/../../etc/2026-12-08/room01-095800', 'audio.m4a', $root) === null);
check('試しは渡さない', gikai_live_file('_test/2026-12-04/room00-105505', 'audio.m4a', $root) === null);

$sessionDir = $root . '/14130/2026-12-08/room01-095800';
file_put_contents($sessionDir . '/transcript.jsonl', implode("
", [
    json_encode(['start' => 0, 'end' => 125.5, 'at' => '2026-12-08T09:58:10.000+09:00', 'text' => 'ただいまから本会議を開きます。'], JSON_UNESCAPED_UNICODE),
    json_encode(['start' => 125.5, 'end' => 140.0, 'text' => '', 'silent' => true]),
    '{"start": 140.0, "end": null}',
    '{壊れた行',
]) . "
");
file_put_contents($sessionDir . '/summary.json', json_encode(['headline' => '本会議を開いた', 'until' => 140.0, 'complete' => true, 'topics' => []], JSON_UNESCAPED_UNICODE));
file_put_contents($sessionDir . '/transcribe.json', json_encode(['failures' => 2, 'last_error' => 'HTTP 503']));
$transcript = gikai_live_transcript('14130/2026-12-08/room01-095800', $root);
check('書き起こしを読む（終わりの無い行・壊れた行は外す）', count($transcript) === 2 && $transcript[0]['text'] === 'ただいまから本会議を開きます。' && $transcript[1]['silent'] === true);
check('要約を読む', (gikai_live_summary('14130/2026-12-08/room01-095800', $root)['headline'] ?? '') === '本会議を開いた');
check('書き起こしの状態を読む', (gikai_live_transcribe_state('14130/2026-12-08/room01-095800', $root)['failures'] ?? 0) === 2);
check('要約が無ければ null', gikai_live_summary('14130/2026-12-10/room03-100000', $root) === null);
check('形の違う id の書き起こしは読まない', gikai_live_transcript('14130/2026-12-08/../room01-095800', $root) === [] && gikai_live_summary('../x/2026-12-08/room01-095800', $root) === null);
check('書き起こしは渡さない（音声だけ）', gikai_live_file('14130/2026-12-08/room01-095800', 'transcript.jsonl', $root) === null);

check('位置（時間あり）', gikai_live_format_position(3723.9) === '1:02:03');
check('位置（分だけ）', gikai_live_format_position(125.5) === '2:05');
check('位置（無い）', gikai_live_format_position(null) === '0:00');

check('長さ（時間あり）', gikai_live_format_duration(3723.4) === '1時間02分03秒');
check('長さ（分だけ）', gikai_live_format_duration(59.6) === '1分00秒');
check('長さ（無い）', gikai_live_format_duration(null) === '—');

check('公開 id は管理者と同じ形', gikai_live_valid_id('14130/2026-12-08/room01-095800'));
foreach (['../14130/2026-12-08/room01-095800', '_test/2026-12-08/room01-095800', '14130/2026-12-08/room01-095800/audio.m4a', '14130%2F2026-12-08%2Froom01-095800'] as $badId) {
    check('不正な公開 id を拒む: ' . $badId, gikai_live_public_session($badId, $root) === null);
}
$closedId = '14130/2026-12-08/room01-095800';
$liveId = '14130/2026-12-10/room03-100000';
$writeTranscript = static function (string $id, array $rows) use ($root): void {
    file_put_contents($root . '/' . $id . '/transcript.jsonl', implode("\n", array_map(static fn(array $row): string => json_encode($row, JSON_UNESCAPED_UNICODE), $rows)) . "\n");
};
$spokenRows = [['start' => 0, 'end' => 120, 'at' => '2026-12-10T01:00:00Z', 'text' => '委員会を開きます。<script>alert(1)</script>', 'usage' => ['cost' => 'PRIVATE_USAGE']]];
check('書き起こしのない中継は出さない', gikai_live_public_session($liveId, $root) === null);
$writeTranscript($liveId, $spokenRows);
foreach (['failed', 'empty', 'done'] as $status) {
    $testId = '14130/2026-12-11/room0' . ['failed' => 3, 'empty' => 4, 'done' => 5][$status] . '-100000';
    $make($testId, ['status' => $status, 'started_at' => '2026-12-11T10:00:00+09:00']);
    check($status . ' で本文なしは非公開', gikai_live_public_session($testId, $root) === null);
    $writeTranscript($testId, [['start' => 0, 'end' => 120, 'text' => '', 'silent' => true], ['start' => 120, 'end' => 240, 'text' => '', 'error' => 'PRIVATE_ERROR']]);
    check($status . ' で無音・失敗だけは非公開', gikai_live_public_session($testId, $root) === null);
    if ($status !== 'done') {
        $writeTranscript($testId, $spokenRows);
        check($status . ' に本文がある場合', (gikai_live_public_session($testId, $root) !== null) === ($status === 'failed'));
    }
}
$live = gikai_live_public_session($liveId, $root);
$closed = gikai_live_public_session($closedId, $root);
check('無音を省くが進捗には含める', count($closed['transcript']) === 1 && $closed['until'] === 140.0);
check('中継中は途中の文言と分数を出す', $live['live'] && $live['updating'] && gikai_live_public_progress($live) === '中継中・録音の2分までの書き起こし。あとで書き直されます。');
check('配信時刻は日本時間', gikai_live_public_time($live['transcript'][0]) === '10:00:00');
check('配信時刻がなければ位置と明記', gikai_live_public_time(['at' => '', 'start' => 120]) === '録音の 2:00');
check('中継中を含むと60秒キャッシュ', gikai_live_public_cache_control([$closed, $live]) === 'public, max-age=60');
check('完了だけなら600秒キャッシュ', !$closed['updating'] && gikai_live_public_cache_control([$closed]) === 'public, max-age=600');
foreach ([['status' => 'finalizing'], ['status' => 'done', 'duration' => 600]] as $partialMeta) {
    $partial = gikai_live_public_session($closedId, $root, $partialMeta);
    check('録音終了後も作成途中なら60秒', $partial['updating'] && !$partial['live'] && gikai_live_public_cache_control([$partial]) === 'public, max-age=60');
}
$publicIds = array_column(gikai_live_public_sessions($root), 'id');
check('公開一覧は本文のある物だけ、新しい日から', $publicIds === ['14130/2026-12-11/room03-100000', $liveId, $closedId]);

file_put_contents($sessionDir . '/summary.json', json_encode([
    'headline' => '本会議を開いた', 'overview' => '市長が説明しました。', 'until' => 140, 'complete' => true,
    'topics' => [['start' => 0, 'at' => '2026-12-08T09:58:10+09:00', 'title' => '議案', 'speakers' => ['市長'], 'summary' => '議案を説明しました。']],
    'decisions' => ['翌日に再開する。'], 'note' => 'PRIVATE_NOTE', 'usage' => 'PRIVATE_USAGE',
], JSON_UNESCAPED_UNICODE));
file_put_contents($sessionDir . '/transcribe.json', '{"last_error":"PRIVATE_TRANSCRIBE_ERROR"}');
file_put_contents($sessionDir . '/events.jsonl', '{"type":"source","url":"PRIVATE_EVENT_URL"}');

$previousRoot = getenv('MIYABE_GIKAI_LIVE_ROOT');
putenv('MIYABE_GIKAI_LIVE_ROOT=' . $root);
$render = static function (array $query): array {
    $_GET = $query;
    http_response_code(200);
    ob_start();
    require dirname(__DIR__) . '/app/gikai-live/index.php';
    return ['html' => (string)ob_get_clean(), 'status' => http_response_code()];
};
foreach ([[], ['id' => $closedId], ['id' => $liveId]] as $query) {
    $page = $render($query);
    $html = $page['html'];
    check('公開頁はログインなしで200', $page['status'] === 200);
    check('注意と公式録画へのリンク', str_contains($html, '公式の会議録ではありません') && str_contains($html, 'AI による機械の書き起こしと要約で、誤りを含みます') && str_contains($html, '正確な内容は、議会の会議録') && str_contains($html, 'https://kawasaki-city.stream.jfit.co.jp/'));
    check('音声・管理者リンク・内部情報を出さない', preg_match('/<audio|audio\.php|audio\.m4a|part-\d+|recordings\/|_gikai_live|PRIVATE_|HTTP 503/', $html) === 0);
    check('共通メタ情報とフッター', str_contains($html, 'name="description"') && str_contains($html, 'rel="canonical"') && str_contains($html, '議会中継の要約'));
    check('HTMLとして実行しない', !str_contains($html, '<script>alert'));
}
$detailHtml = $render(['id' => $closedId])['html'];
check('要約・話者・決定・配信時刻と全文を表示', str_contains($detailHtml, '市長が説明しました。') && str_contains($detailHtml, '発言した人：市長') && str_contains($detailHtml, '翌日に再開する。') && str_contains($detailHtml, '09:58:10') && str_contains($detailHtml, 'ただいまから本会議を開きます。'));
check('個別頁のcanonical', str_contains($detailHtml, 'href="https://tools.miya.be/gikai-live/' . $closedId . '/"'));
check('要約なしでも途中の全文を読める', str_contains($render(['id' => $liveId])['html'], '要約はまだありません。') && str_contains($render(['id' => $liveId])['html'], '&lt;script&gt;'));
foreach (['../x', '14130/2026-12-11/room04-100000', '14130/2026-12-11/room05-100000', '14130/2026-12-30/room01-100000', []] as $missing) {
    check('非公開・不正・存在しないidは404', $render(['id' => $missing])['status'] === 404);
}
putenv($previousRoot === false ? 'MIYABE_GIKAI_LIVE_ROOT' : 'MIYABE_GIKAI_LIVE_ROOT=' . $previousRoot);
$_GET = [];

$iterator = new RecursiveIteratorIterator(new RecursiveDirectoryIterator($root, FilesystemIterator::SKIP_DOTS), RecursiveIteratorIterator::CHILD_FIRST);
foreach ($iterator as $item) {
    $item->isDir() ? rmdir($item->getPathname()) : unlink($item->getPathname());
}
rmdir($root);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} failed\n");
    exit(1);
}
echo "all ok\n";
ob_end_flush();
