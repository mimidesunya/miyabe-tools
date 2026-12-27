<?php
declare(strict_types=1);

// 議会中継の録音の一覧と、その要約・書き起こし。管理者だけが開ける。録音は配らない（一般に出すのは書き起こし）。
require_once dirname(__DIR__, 3) . '/lib/gikai_live_admin.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';

gikai_live_require_admin();

$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$clock = static function (mixed $value): string {
    if (!is_string($value) || $value === '') {
        return '';
    }
    try {
        return (new DateTimeImmutable($value))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format('H:i');
    } catch (Exception) {
        return '';
    }
};
$clockSeconds = static function (mixed $value): string {
    if (!is_string($value) || $value === '') {
        return '';
    }
    try {
        return (new DateTimeImmutable($value))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format('H:i:s');
    } catch (Exception) {
        return '';
    }
};
// 要約・書き起こしの時刻。聞ける位置なら押すとそこから聞く（録っている途中は、いまの区間より前は聞けない）。
$seek = static function (array $item, float $offset, bool $playable) use ($h, $clockSeconds): string {
    $start = is_numeric($item['start'] ?? null) ? (float)$item['start'] : 0.0;
    $label = $clockSeconds($item['at'] ?? '');
    $label = $label !== '' ? $label : gikai_live_format_position($start);
    if ($playable && $start >= $offset) {
        return '<button type="button" class="recording-seek" data-seek="' . $h(round($start, 3)) . '" title="録音の '
            . $h(gikai_live_format_position($start)) . ' から再生">' . $h($label) . '</button>';
    }
    return '<span class="recording-seek recording-seek-off">' . $h($label) . '</span>';
};
$audioUrl = static fn(string $id, string $name, bool $download = false): string =>
    '/gikai-live/recordings/audio.php?' . http_build_query(['id' => $id, 'f' => $name] + ($download ? ['download' => '1'] : []));
$statusLabels = [
    'recording' => '録音中',
    'finalizing' => '処理中',
    'done' => '完了',
    'empty' => '音声なし',
    'failed' => '失敗',
];

$sessions = gikai_live_sessions();
$days = [];
foreach ($sessions as $session) {
    $day = explode('/', (string)$session['id'])[1] ?? '';
    $days[$day][] = $session;
}
$weekdays = ['日', '月', '火', '水', '木', '金', '土'];
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="robots" content="noindex, nofollow">
    <title>議会中継の録音｜管理｜自治体マップ</title>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo $h(site_asset_url('gikai-live/recordings/recordings.css')); ?>">
    <script src="<?php echo $h(site_asset_url('gikai-live/recordings/recordings.js')); ?>" defer></script>
</head>
<body>
<?php echo site_render_header(); ?>

<main id="main" class="page recordings">
    <header class="page-head">
        <h1>議会中継の録音</h1>
        <p>中継が始まると、会議室ごとに音声のみを録音します。録音を再生できるのはサイト管理者だけで、外部には公開しません。</p>
        <p>録音は約 2 分ごとに AI が書き起こし、10 分ごとに要約を更新します。書き起こしと要約は AI が自動で作成したもので、誤りを含みます。時刻を選択すると、その位置から再生します。</p>
    </header>
<?php if ($days === []): ?>
    <p class="recordings-empty">録音はまだありません。中継が始まると、約 1 分で表示されます。</p>
<?php endif; ?>
<?php foreach ($days as $day => $daySessions): ?>
<?php
    $date = DateTimeImmutable::createFromFormat('!Y-m-d', $day, new DateTimeZone('Asia/Tokyo'));
    $dayLabel = $date ? $date->format('Y年n月j日') . '（' . $weekdays[(int)$date->format('w')] . '）' : $day;
?>
    <section class="recordings-day" aria-labelledby="day-<?php echo $h($day); ?>">
        <h2 id="day-<?php echo $h($day); ?>"><?php echo $h($dayLabel); ?></h2>
<?php foreach ($daySessions as $session): ?>
<?php
    $id = (string)$session['id'];
    $status = (string)($session['status'] ?? '');
    $parts = is_array($session['parts'] ?? null) ? $session['parts'] : [];
    $gaps = is_array($session['gaps'] ?? null) ? $session['gaps'] : [];
    $gapSeconds = array_sum(array_map(static fn($gap): float => (float)($gap['seconds'] ?? 0), $gaps));
    $hasAudio = gikai_live_file($id, 'audio.m4a') !== null && $status !== 'recording' && $status !== 'finalizing';
    $lastPart = $parts !== [] ? (string)($parts[array_key_last($parts)]['name'] ?? '') : '';
    $lastPart = $lastPart !== '' && gikai_live_file($id, $lastPart) !== null ? $lastPart : '';
    $duration = $session['audio_duration'] ?? $session['duration'] ?? null;
    $started = $clock($session['started_at'] ?? '');
    $ended = $status === 'recording' ? '' : $clock($session['ended_at'] ?? '');
    $playtexts = array_values(array_filter(gikai_live_events($id), static fn(array $event): bool => ($event['type'] ?? '') === 'playtext'));
    // 録っている途中に聞けるのは、いまの part だけ。その part が録音の何秒目から始まるか。
    $audioOffset = 0.0;
    if (!$hasAudio) {
        foreach (array_slice($parts, 0, -1) as $part) {
            $audioOffset += (float)($part['duration'] ?? 0);
        }
    }
    $playable = $hasAudio || $lastPart !== '';
    $summary = gikai_live_summary($id);
    $transcript = gikai_live_transcript($id);
    $spoken = array_values(array_filter($transcript, static fn(array $line): bool =>
        trim((string)($line['text'] ?? '')) !== '' || !empty($line['error'])));
    $transcribedUntil = $transcript !== [] ? (float)$transcript[array_key_last($transcript)]['end'] : 0.0;
    $transcribeState = gikai_live_transcribe_state($id);
    $topics = is_array($summary['topics'] ?? null) ? $summary['topics'] : [];
    $decisions = is_array($summary['decisions'] ?? null) ? $summary['decisions'] : [];
?>
        <article class="recording recording-<?php echo $h($status); ?>">
            <header class="recording-head">
                <h3><?php echo $h(($session['council'] ?? '') . '　' . ($session['room_label'] ?? '')); ?></h3>
                <p class="recording-status"><?php echo $h($statusLabels[$status] ?? $status); ?></p>
            </header>
<?php if (($session['title'] ?? '') !== ''): ?>
            <p class="recording-title"><?php echo $h($session['title']); ?></p>
<?php endif; ?>
            <dl class="recording-facts">
                <div><dt>時刻</dt><dd><?php echo $h($started . '〜' . $ended); ?></dd></div>
                <div><dt>長さ</dt><dd><?php echo $h(gikai_live_format_duration($duration)); ?></dd></div>
                <div><dt>途切れ</dt><dd><?php echo $gaps === [] ? 'なし' : $h(count($gaps) . ' か所・計 ' . gikai_live_format_duration($gapSeconds)); ?></dd></div>
<?php if (!empty($session['resumed'])): ?>
                <div><dt>再開</dt><dd><?php echo $h((int)$session['resumed'] . ' 回（休憩後など）'); ?></dd></div>
<?php endif; ?>
            </dl>
<?php if (!empty($session['error'])): ?>
            <p class="recording-error"><?php echo $h($session['error']); ?></p>
<?php endif; ?>
<?php if ($hasAudio): ?>
            <audio controls preload="none" data-offset="0" src="<?php echo $h($audioUrl($id, 'audio.m4a')); ?>"></audio>
            <p class="recording-links"><a href="<?php echo $h($audioUrl($id, 'audio.m4a', true)); ?>">m4a をダウンロード</a></p>
<?php elseif ($lastPart !== ''): ?>
            <p class="recording-note">録音中です。現在の区間（<?php echo $h($lastPart); ?>）は、ここまで再生できます。</p>
            <audio controls preload="none" data-offset="<?php echo $h(round($audioOffset, 3)); ?>" src="<?php echo $h($audioUrl($id, $lastPart)); ?>"></audio>
<?php endif; ?>
<?php if ($transcribeState !== null && (int)($transcribeState['failures'] ?? 0) > 0): ?>
            <p class="recording-error">書き起こしが止まっています（<?php echo $h((int)$transcribeState['failures']); ?> 回連続で失敗。次回の再試行は <?php echo $h($clock($transcribeState['retry_at'] ?? '')); ?>）: <?php echo $h($transcribeState['last_error'] ?? ''); ?></p>
<?php endif; ?>
<?php if ($summary !== null && (($summary['headline'] ?? '') !== '' || ($summary['note'] ?? '') !== '')): ?>
            <section class="recording-summary" aria-label="要約">
                <p class="recording-summary-label"><?php echo !empty($summary['complete']) ? '要約' : $h('要約（中継中。録音の ' . gikai_live_format_position($summary['until'] ?? 0) . ' まで）'); ?></p>
<?php if (($summary['headline'] ?? '') !== ''): ?>
                <p class="recording-headline"><?php echo $h($summary['headline']); ?></p>
<?php endif; ?>
<?php if (($summary['overview'] ?? '') !== ''): ?>
                <p><?php echo $h($summary['overview']); ?></p>
<?php endif; ?>
<?php if (($summary['note'] ?? '') !== ''): ?>
                <p class="recording-note"><?php echo $h($summary['note']); ?></p>
<?php endif; ?>
<?php if ($topics !== []): ?>
                <ol class="recording-topics">
<?php foreach ($topics as $topic): ?>
<?php if (!is_array($topic)) { continue; } ?>
                    <li>
                        <?php echo $seek($topic, $audioOffset, $playable); ?>
                        <div>
                            <p class="recording-topic-title"><?php echo $h($topic['title'] ?? ''); ?><?php if (!empty($topic['speakers']) && is_array($topic['speakers'])): ?><span class="recording-speakers"><?php echo $h(implode('、', array_map('strval', $topic['speakers']))); ?></span><?php endif; ?></p>
                            <p><?php echo $h($topic['summary'] ?? ''); ?></p>
                        </div>
                    </li>
<?php endforeach; ?>
                </ol>
<?php endif; ?>
<?php if ($decisions !== []): ?>
                <p class="recording-summary-label">決定事項</p>
                <ul class="recording-decisions">
<?php foreach ($decisions as $decision): ?>
                    <li><?php echo $h($decision); ?></li>
<?php endforeach; ?>
                </ul>
<?php endif; ?>
            </section>
<?php endif; ?>
<?php if ($spoken !== []): ?>
            <details class="recording-transcript">
                <summary>書き起こし（録音の <?php echo $h(gikai_live_format_position($transcribedUntil)); ?> まで、<?php echo count($spoken); ?> 区間）</summary>
                <ol>
<?php foreach ($spoken as $line): ?>
                    <li><?php echo $seek($line, $audioOffset, $playable); ?><p><?php echo trim((string)($line['text'] ?? '')) !== '' ? $h($line['text']) : '<span class="recording-note">（音声を認識できず省略）</span>'; ?></p></li>
<?php endforeach; ?>
                </ol>
            </details>
<?php elseif ($status === 'recording'): ?>
            <p class="recording-note">書き起こしは、録音開始から約 2 分半後に始まります。</p>
<?php endif; ?>
<?php if ($playtexts !== []): ?>
            <details class="recording-playtext">
                <summary>中継ページに表示されていた文字（<?php echo count($playtexts); ?> 回）</summary>
                <ol>
<?php foreach ($playtexts as $event): ?>
                    <li><time><?php echo $h($clock($event['at'] ?? '')); ?></time><pre><?php echo $h($event['text'] ?? ''); ?></pre></li>
<?php endforeach; ?>
                </ol>
            </details>
<?php endif; ?>
        </article>
<?php endforeach; ?>
    </section>
<?php endforeach; ?>
</main>

<?php echo site_render_footer(); ?>
</body>
</html>
