<?php
declare(strict_types=1);

// 議会中継の録音の一覧（lib/gikai_live.php）。`php tests/gikai_live_test.php` で走る。置き場は一時フォルダに作る。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gikai_live.php';
require_once dirname(__DIR__) . '/lib/gikai_live_public.php';
require_once dirname(__DIR__) . '/lib/gikai_live_api.php';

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

check('検索語は100字まで、配列は受け付けない', mb_strlen(gikai_live_public_query(str_repeat('税', 101)), 'UTF-8') === 100 && gikai_live_public_query(['税']) === '');
check('全角・半角の英数字と空白、大文字小文字をそろえる', gikai_live_public_terms("ＡｂＣ１２３　税\tABC123") === ['abc123', '税']);
check('空白だけでは検索しない', gikai_live_public_terms(" 　\t\n") === []);
$terms = gikai_live_public_terms('abc123 副市長');
check('ANDは同じ区間にすべての語が必要', gikai_live_public_matches('副市長がＡＢＣ１２３を説明', $terms) && !gikai_live_public_matches('副市長のみ', $terms));
check('幅をそろえて元の表記をmarkで囲みHTMLを逃がす', gikai_live_public_excerpt('前 <script>ＡＢＣ１２３</script> & "後"', ['abc123', '<script>']) === '前 <mark>&lt;script&gt;</mark><mark>ＡＢＣ１２３</mark>&lt;/script&gt; &amp; &quot;後&quot;');
check('正規表現の記号は文字として探す', gikai_live_public_excerpt('税 C++ [x]', ['c++', '[x]']) === '税 <mark>C++</mark> <mark>[x]</mark>');
$excerpt = gikai_live_public_excerpt(str_repeat('前', 100) . '副市長' . str_repeat('中', 200) . '納税' . str_repeat('後', 100), ['副市長', '納税']);
check('離れたAND語も前後を短く抜き出す', str_contains($excerpt, '<mark>副市長</mark>') && str_contains($excerpt, '<mark>納税</mark>') && mb_strlen($excerpt, 'UTF-8') < 260 && str_starts_with($excerpt, '…') && str_ends_with($excerpt, '…'));

$searchRows = [
    ['start' => 0, 'end' => 120, 'at' => '2026-12-10T01:00:00Z', 'text' => '副市長がＡＢＣ１２３とふるさと納税を説明。<script>alert(1)</script>'],
    ['start' => 120, 'end' => 121, 'text' => '副市長だけ'],
    ['start' => 121, 'end' => 122, 'text' => 'ABC123だけ'],
    ['start' => 122, 'end' => 123, 'text' => '声なし専用 副市長 ABC123', 'silent' => true],
    ['start' => 123, 'end' => 124, 'text' => '失敗専用 副市長 ABC123', 'error' => 'PRIVATE_ERROR'],
    ['start' => 124, 'end' => 125, 'text' => ''],
    ['start' => 125.1, 'end' => 125.4, 'text' => '同じ秒'],
    ['start' => 125.5, 'end' => 126, 'text' => '同じ秒'],
];
$writeTranscript($liveId, $searchRows);
$searchSessions = gikai_live_public_sessions($root, true);
$found = gikai_live_public_search($searchSessions, 'ＡｂＣ１２３　副市長');
check('区間単位のAND・声なしと読めなかった区間を除く', $found['count'] === 1 && $found['transcript_count'] === 1 && $found['groups'][$liveId]['hits'][0]['anchor'] === 't-0');
check('検索結果に配信の日本時間', $found['groups'][$liveId]['hits'][0]['time'] === '10:00:00');
check('声なし・失敗の本文を検索しない', gikai_live_public_search($searchSessions, '声なし専用')['count'] === 0 && gikai_live_public_search($searchSessions, '失敗専用')['count'] === 0);
check('非公開会議は検索しない', gikai_live_public_search($searchSessions, '委員会')['count'] === 1);
$ordered = gikai_live_public_search(array_reverse($searchSessions), 'script');
check('会議を新しい順にまとめる', array_keys($ordered['groups']) === ['14130/2026-12-11/room03-100000', $liveId]);
$summaryHit = gikai_live_public_search($searchSessions, '本会議 市長');
check('要約の見出しとあらましもANDで検索', $summaryHit['count'] === 1 && $summaryHit['summary_count'] === 1 && $summaryHit['groups'][$closedId]['hits'][0]['anchor'] === 'summary');
$topicHit = gikai_live_public_search($searchSessions, '議案 市長 説明');
check('要約の話題・話者・要旨を検索', $topicHit['summary_count'] === 1 && $topicHit['groups'][$closedId]['hits'][0]['anchor'] === 'summary-topic-0');
check('空の検索は0件', gikai_live_public_search($searchSessions, '　')['count'] === 0);
check('検索結果は完了会議だけでも60秒', gikai_live_public_cache_control([$closed], true) === 'public, max-age=60');
$searchHtml = $render(['q' => 'abc123 副市長'])['html'];
check('検索欄・件数・mark・区間リンクを表示', str_contains($searchHtml, 'name="q"') && str_contains($searchHtml, '1件（書き起こし 1区間・要約 0件）') && str_contains($searchHtml, '<mark>ＡＢＣ１２３</mark>') && str_contains($searchHtml, '/gikai-live/' . $liveId . '/#t-0'));
check('検索頁はnoindex・注意を出す', str_contains($searchHtml, 'name="robots" content="noindex"') && str_contains($searchHtml, '公式の会議録ではありません') && str_contains($searchHtml, '誤りを含みます'));
$attackHtml = $render(['q' => '<script>'])['html'];
check('検索語と本文のscriptは実行されない', !str_contains($attackHtml, '<script>') && str_contains($attackHtml, 'value="&lt;script&gt;"') && str_contains($attackHtml, '<mark>&lt;script&gt;</mark>'));
$quoteHtml = $render(['q' => '"><script>alert(1)</script>'])['html'];
check('検索語は属性から抜け出さない', str_contains($quoteHtml, 'value="&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"'));
$onlyMeeting = $render(['id' => $closedId, 'q' => '副市長'])['html'];
check('個別頁ではその会議だけを探す', str_contains($onlyMeeting, '0件（') && str_contains($onlyMeeting, 'この会議の書き起こしと要約を探す'));
$detailWithAnchors = $render(['id' => $liveId])['html'];
check('同じ整数秒の区間でもアンカーを重ねない', str_contains($detailWithAnchors, 'id="t-125"') && str_contains($detailWithAnchors, 'id="t-125-2"'));
check('要約のリンク先がある', str_contains($render(['id' => $closedId])['html'], 'id="summary-topic-0"'));
check('検索で要約と分かる表示', str_contains($render(['q' => '市長 説明'])['html'], '/#summary-topic-0">要約 ／ 09:58:10'));

// APIの検索は公開頁と同じ公開条件・AND・正規化。
$apiSearch = gikai_live_api_search(['q' => 'ＡｂＣ１２３　副市長'], $root);
check('APIのANDと正規化は公開頁と同じ', $apiSearch['total'] === 1 && $apiSearch['items'][0]['id'] === $liveId);
check('APIの抜粋は原文のまま、markを付けない', $apiSearch['items'][0]['excerpt'] === $searchRows[0]['text']);
check('APIの区間は開始秒・配信時刻・公開URLを返す', $apiSearch['items'][0]['start'] === 0.0
    && $apiSearch['items'][0]['at'] === $searchRows[0]['at'] && $apiSearch['items'][0]['url'] === 'https://tools.miya.be/gikai-live/' . $liveId . '/#t-0');
$apiSummary = gikai_live_api_search(['q' => '本会議 市長'], $root)['items'][0];
check('APIは要約の見出しも含み時刻を創作しない', $apiSummary['kind'] === 'summary' && $apiSummary['start'] === null
    && $apiSummary['at'] === '' && str_ends_with($apiSummary['url'], '/#summary'));
$apiTopic = gikai_live_api_search(['q' => '議案 市長 説明'], $root)['items'][0];
check('APIは話題に当たった場合も要約へのリンクと時刻を返す', $apiTopic['kind'] === 'summary'
    && (float)$apiTopic['start'] === 0.0 && str_ends_with($apiTopic['url'], '/#summary-topic-0'));
$sameSecond = gikai_live_api_search(['q' => '同じ秒', 'page' => 2, 'per_page' => 1], $root);
check('APIはページ分割と同じ秒の連番を保つ', $sameSecond['total'] === 2 && count($sameSecond['items']) === 1
    && $sameSecond['items'][0]['start'] === 125.5 && str_ends_with($sameSecond['items'][0]['url'], '#t-125-2'));
check('APIの空結果と範囲外ページ', gikai_live_api_search(['q' => '存在しない専用語'], $root)['items'] === []
    && gikai_live_api_search(['q' => '同じ秒', 'page' => 200], $root)['items'] === []);
$apiFull = gikai_live_api_session(['id' => $liveId], $root);
$apiCut = gikai_live_api_session(['id' => $liveId, 'max_chars' => 5], $root);
check('APIは既定30000字で全行を返す', $apiFull['max_chars'] === 30000 && !$apiFull['truncated'] && count($apiFull['session']['lines']) === 5);
check('APIは日本語を文字数で途中の行も切る', $apiCut['truncated'] && count($apiCut['session']['lines']) === 1
    && $apiCut['session']['lines'][0]['text'] === mb_substr($searchRows[0]['text'], 0, 5, 'UTF-8'));
$fullLength = array_sum(array_map(static fn(array $line): int => mb_strlen($line['text'], 'UTF-8'), $apiFull['session']['lines']));
check('APIはちょうど上限ならtruncatedを付けない', !gikai_live_api_session(['id' => $liveId, 'max_chars' => $fullLength], $root)['truncated']);
check('APIは0字なら要約だけ', gikai_live_api_session(['id' => $closedId, 'max_chars' => 0], $root)['session']['lines'] === []
    && gikai_live_api_session(['id' => $closedId, 'max_chars' => 0], $root)['truncated']);
$apiClosed = gikai_live_api_session(['id' => $closedId], $root);
check('APIの会議状態と要約の公開項目', !$apiClosed['session']['live'] && $apiFull['session']['live']
    && $apiClosed['session']['summary']['headline'] === $closed['summary']['headline']
    && array_keys($apiClosed['session']['summary']) === ['headline', 'overview', 'topics', 'decisions']);
$apiList = gikai_live_api_session(['limit' => 1], $root);
check('APIはid省略で公開会議の新しい順の一覧', $apiList['total'] === count($searchSessions) && count($apiList['items']) === 1
    && $apiList['items'][0]['id'] === $searchSessions[0]['id'] && !isset($apiList['items'][0]['lines']));
$apiJson = json_encode([$apiSearch, $apiFull, $apiClosed, $apiList]);
check('APIは内部の情報を出さない', !str_contains($apiJson, 'PRIVATE_') && !str_contains($apiJson, 'audio.m4a')
    && !str_contains($apiJson, 'recordings/') && !str_contains($apiJson, 'events') && !str_contains($apiJson, 'usage'));
check('APIの行は公開3項目だけ', array_keys($apiFull['session']['lines'][0]) === ['start', 'at', 'text']);

// 入口のJSONとHTTPステータスも検証する。
$apiRender = static function (string $action, array $query): array {
    $_GET = $query;
    http_response_code(200);
    ob_start();
    gikai_live_api_handle('gikai_live_api_' . $action);
    $body = (string)ob_get_clean();
    return ['status' => http_response_code(), 'payload' => json_decode($body, true, 512, JSON_THROW_ON_ERROR)];
};
check('API入口は同じ検索結果をJSONで返す', $apiRender('search', ['q' => 'ＡｂＣ１２３　副市長'])['payload'] == $apiSearch);
check('API入口は同じ会議をJSONで返す', $apiRender('session', ['id' => $closedId])['payload'] == $apiClosed);
foreach ([[], ['q' => '　'], ['q' => ['税']], ['q' => '税', 'per_page' => 51], ['q' => '税', 'page' => 0]] as $badQuery) {
    $bad = $apiRender('search', $badQuery);
    check('API検索の不正な入力は400', $bad['status'] === 400 && $bad['payload']['status'] === 'invalid_request');
}
foreach (['../x', '', '14130%2F2026-12-10%2Froom03-100000', '14130/2026-12-10/room03-100000/audio.m4a'] as $badId) {
    check('APIの不正なidは400', $apiRender('session', ['id' => $badId])['status'] === 400);
}
foreach ([['id' => []], ['max_chars' => 200001], ['max_chars' => -1], ['max_chars' => '1.5'], ['limit' => 51]] as $badQuery) {
    check('API会議の不正な入力は400', $apiRender('session', $badQuery)['status'] === 400);
}
check('APIはemptyと無音だけの会議を404にする', $apiRender('session', ['id' => '14130/2026-12-11/room04-100000'])['status'] === 404
    && $apiRender('session', ['id' => '14130/2026-12-11/room05-100000'])['status'] === 404);
check('APIで公開されていない会議は404', $apiRender('session', ['id' => '14130/2026-01-01/room01-000000'])['status'] === 404);

$manyRows = [];
for ($i = 0; $i < 201; $i++) {
    $manyRows[] = ['start' => $i * 120, 'end' => ($i + 1) * 120, 'text' => '打ち切り用の税'];
}
$writeTranscript($liveId, $manyRows);
$apiLimited = gikai_live_api_search(['q' => '打ち切り用', 'page' => 4, 'per_page' => 50], $root);
check('API検索は200件で打ち切り4ページ目に50件', $apiLimited['total'] === 200 && $apiLimited['truncated'] && count($apiLimited['items']) === 50);
$limited = gikai_live_public_search(gikai_live_public_sessions($root, true), '打ち切り用');
check('201区間は200区間で打ち切る', $limited['count'] === 200 && count($limited['groups'][$liveId]['hits']) === 200 && $limited['truncated']);
check('打ち切りを頁で知らせる', str_contains($render(['q' => '打ち切り用'])['html'], '200件まで表示しています'));
$writeTranscript($liveId, array_slice($manyRows, 0, 200));
$exact = gikai_live_public_search(gikai_live_public_sessions($root, true), '打ち切り用');
check('ちょうど200区間は打ち切りではない', $exact['count'] === 200 && !$exact['truncated']);
$capSessions = gikai_live_public_sessions($root, true);
foreach ($capSessions as &$capSession) {
    if ($capSession['id'] === $liveId) {
        $capSession['transcript'] = array_slice($capSession['transcript'], 0, 199);
        $capSession['summary']['headline'] = '打ち切り用の要約';
    } elseif ($capSession['id'] === $closedId) {
        $capSession['summary']['headline'] = '打ち切り用の古い要約';
    }
}
unset($capSession);
$combinedCap = gikai_live_public_search($capSessions, '打ち切り用');
check('会議をまたいだ要約も上限200件に含める', $combinedCap['count'] === 200 && $combinedCap['transcript_count'] === 199 && $combinedCap['summary_count'] === 1 && $combinedCap['truncated']);
$writeTranscript($liveId, [['start' => 0, 'end' => 1, 'text' => '更新前']]);
touch($root . '/' . $liveId . '/transcript.jsonl', time() - 10);
$beforeUpdate = gikai_live_transcript($liveId, $root);
$writeTranscript($liveId, [['start' => 0, 'end' => 1, 'text' => '更新後']]);
touch($root . '/' . $liveId . '/transcript.jsonl', time() - 5);
check('同じサイズでもmtimeが替わればキャッシュを読み直す', $beforeUpdate[0]['text'] === '更新前' && gikai_live_transcript($liveId, $root)[0]['text'] === '更新後');
$tickerRows = [];
for ($i = 0; $i < 8; $i++) {
    $tickerRows[] = ['start' => $i * 120, 'end' => ($i + 1) * 120, 'at' => '2026-12-10T01:00:00Z',
        'text' => '発言' . $i . ' <img src=x onerror="alert(1)"> & 原文', 'usage' => 'PRIVATE_USAGE'];
}
$tickerRows[] = ['start' => 960, 'end' => 980, 'text' => 'PRIVATE_SILENT', 'silent' => true];
$tickerRows[] = ['start' => 980, 'end' => 1000, 'text' => 'PRIVATE_FAILED', 'error' => 'PRIVATE_ERROR'];
$tickerRows[] = ['start' => 1000, 'end' => 1020, 'text' => '  '];
$tickerRows[] = ['start' => -1, 'end' => 5, 'text' => 'PRIVATE_INVALID'];
$writeTranscript($liveId, array_reverse($tickerRows));
$otherLiveId = '14130/2026-12-12/room04-100000';
$otherMeta = ['status' => 'recording', 'started_at' => '2026-12-12T10:00:00+09:00',
    'council' => '川崎市議会', 'room_label' => '<b>文教委員会</b>', 'title' => '会議 " & <script>alert(1)</script>',
    'audio' => 'PRIVATE_AUDIO', 'last_error' => 'PRIVATE_ERROR', 'cost' => 'PRIVATE_COST'];
$make($otherLiveId, $otherMeta, [], [['url' => 'PRIVATE_EVENT']]);
$writeTranscript($otherLiveId, [['start' => 0, 'end' => 120, 'text' => '別の部屋の発言']]);
$privateCheck = json_encode([gikai_live_api_search(['q' => '発言'], $root), gikai_live_api_session(['id' => $otherLiveId], $root), gikai_live_api_session([], $root)]);
check('両APIと一覧はmetaの音声・失敗・費用とeventsを漏らさない', !str_contains($privateCheck, 'PRIVATE_'));
$latest = gikai_live_public_latest($root);
check('latestは中継中の部屋ごとに返しrecentはnull', array_column($latest['live'], 'id') === [$otherLiveId, $liveId] && $latest['recent'] === null);
check('latestは発言のある最新6行を録音順で返す', array_column($latest['live'][1]['lines'], 'start') === [240.0, 360.0, 480.0, 600.0, 720.0, 840.0]);
check('latestは配信時刻と原文を保持する', $latest['live'][1]['lines'][0]['at'] === '2026-12-10T01:00:00Z' && $latest['live'][1]['lines'][0]['text'] === $tickerRows[2]['text']);
check('latestの録音と行は公開項目だけ', array_keys($latest['live'][0]) === ['id', 'day', 'council', 'room_label', 'title', 'url', 'lines']
    && array_keys($latest['live'][1]['lines'][0]) === ['start', 'at', 'text']);
check('latestのリンクは公開頁', $latest['live'][0]['url'] === '/gikai-live/' . $otherLiveId . '/');
ob_start();
require dirname(__DIR__) . '/app/gikai-live/latest.php';
$latestJson = (string)ob_get_clean();
check('latest.phpは同じ公開データのJSONを返す', json_decode($latestJson, true) == $latest);
check('latestのJSONに内部情報が混ざらない', !str_contains($latestJson, 'PRIVATE_') && !str_contains($latestJson, 'recordings/') && !str_contains($latestJson, 'audio.m4a'));
check('latestのJSONはタグをエスケープし原文を復元できる', !str_contains($latestJson, '<script>') && !str_contains($latestJson, '<img')
    && json_decode($latestJson, true)['live'][0]['title'] === $otherMeta['title']);
$tickerHtml = gikai_live_public_ticker($latest);
check('掲示板は部屋ごとのリンクとサーバー側本文を持つ', substr_count($tickerHtml, 'class="gikai-ticker-row"') === 2 && str_contains($tickerHtml, '発言7') && str_contains($tickerHtml, '● 中継中'));
check('掲示板の会議名・本文・属性はHTMLをエスケープする', !str_contains($tickerHtml, '<script>') && !str_contains($tickerHtml, '<img') && !str_contains($tickerHtml, '<b>')
    && str_contains($tickerHtml, '&lt;img') && str_contains($tickerHtml, '&quot;') && str_contains($tickerHtml, '&amp;'));
check('掲示板は読み上げ用本文を別に持ちaria-liveを使わない', str_contains($tickerHtml, 'class="gikai-ticker-readable"') && str_contains($tickerHtml, 'aria-hidden="true"') && !str_contains($tickerHtml, 'aria-live'));
check('一覧だけに掲示板を置く', str_contains($render([])['html'], 'data-gikai-ticker') && !str_contains($render(['id' => $liveId])['html'], 'data-gikai-ticker'));
file_put_contents($root . '/' . $liveId . '/meta.json', json_encode(['status' => 'done']));
$otherMeta['status'] = 'done';
file_put_contents($root . '/' . $otherLiveId . '/meta.json', json_encode($otherMeta));
$recent = gikai_live_public_latest($root);
check('中継中が無いときは最新の公開録音1件をrecentに返す', $recent['live'] === [] && $recent['recent']['id'] === $otherLiveId);
check('前回は日付と会議名を出す', str_contains(gikai_live_public_ticker($recent), '前回 2026-12-12') && !str_contains(gikai_live_public_ticker($recent), '● 中継中'));
check('公開録音が無ければ空配列とnull', gikai_live_public_latest($root . '/missing') === ['live' => [], 'recent' => null]);
check('空の掲示板も後から中継を読み込める', str_contains(gikai_live_public_ticker(['live' => [], 'recent' => null]), 'data-gikai-ticker'));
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
