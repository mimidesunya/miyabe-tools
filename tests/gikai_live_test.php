<?php
declare(strict_types=1);

// 議会中継の録音の一覧（lib/gikai_live.php）。`php tests/gikai_live_test.php` で走る。置き場は一時フォルダに作る。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gikai_live.php';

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
