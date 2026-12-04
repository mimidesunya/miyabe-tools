<?php
declare(strict_types=1);

// 議会中継の録音の一覧。管理者だけが開ける。録音は配らない（一般に出すのは書き起こし）。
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
$audioUrl = static fn(string $id, string $name, bool $download = false): string =>
    '/gikai-live/recordings/audio.php?' . http_build_query(['id' => $id, 'f' => $name] + ($download ? ['download' => '1'] : []));
$statusLabels = [
    'recording' => '録音中',
    'finalizing' => 'まとめ中',
    'done' => '済み',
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
</head>
<body>
<?php echo site_render_header(); ?>

<main id="main" class="page recordings">
    <header class="page-head">
        <h1>議会中継の録音</h1>
        <p>中継が始まると、部屋ごとに音声だけを録ります。録音は管理者だけが聞けます。外へは出しません。</p>
    </header>
<?php if ($days === []): ?>
    <p class="recordings-empty">まだ録音はありません。中継が始まると、1 分ほどでここに出ます。</p>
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
                <div><dt>再開</dt><dd><?php echo $h((int)$session['resumed'] . ' 回（休憩のあとなど）'); ?></dd></div>
<?php endif; ?>
            </dl>
<?php if (!empty($session['error'])): ?>
            <p class="recording-error"><?php echo $h($session['error']); ?></p>
<?php endif; ?>
<?php if ($hasAudio): ?>
            <audio controls preload="none" src="<?php echo $h($audioUrl($id, 'audio.m4a')); ?>"></audio>
            <p class="recording-links"><a href="<?php echo $h($audioUrl($id, 'audio.m4a', true)); ?>">m4a を落とす</a></p>
<?php elseif ($lastPart !== ''): ?>
            <p class="recording-note">録っている途中です。いまの区間（<?php echo $h($lastPart); ?>）を、ここまで聞けます。</p>
            <audio controls preload="none" src="<?php echo $h($audioUrl($id, $lastPart)); ?>"></audio>
<?php endif; ?>
<?php if ($playtexts !== []): ?>
            <details class="recording-playtext">
                <summary>中継の頁に出ていた文字（<?php echo count($playtexts); ?> 回）</summary>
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
