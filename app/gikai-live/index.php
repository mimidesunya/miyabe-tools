<?php
declare(strict_types=1);

require_once dirname(__DIR__, 2) . '/lib/site_assets.php';
require_once dirname(__DIR__, 2) . '/lib/gikai_live_public.php';

$h = 'gikai_live_public_h';
$query = gikai_live_public_query($_GET['q'] ?? null);
$isSearch = array_key_exists('q', $_GET);
$hasTerms = gikai_live_public_terms($query) !== [];
$isDetail = array_key_exists('id', $_GET);
$id = is_string($_GET['id'] ?? null) ? $_GET['id'] : '';
$session = $isDetail ? gikai_live_public_session($id) : null;
$sessions = $isDetail ? ($session !== null ? [$session] : []) : gikai_live_public_sessions(null, $hasTerms);
$results = $hasTerms ? gikai_live_public_search($sessions, $query) : null;
$notFound = $isDetail && $session === null;
if ($notFound) {
    http_response_code(404);
}
header('Content-Type: text/html; charset=utf-8');
header('Cache-Control: ' . ($notFound ? 'public, max-age=60' : gikai_live_public_cache_control($sessions, $isSearch)));
$title = $session !== null
    ? trim($session['council'] . ' ' . $session['room_label'] . ' ' . $session['title']) . ' の書き起こしと要約'
    : ($notFound ? '見つかりません' : '議会中継の書き起こしと要約');
$description = $session !== null && $session['summary']['headline'] !== ''
    ? $session['summary']['headline'] . '。AI による書き起こしと要約です。公式の会議録ではありません。'
    : '川崎市議会の中継を AI で書き起こし、要約しています。公式の会議録ではなく、誤りを含みます。';
$canonical = $session !== null ? '/gikai-live/' . $session['id'] . '/' : '/gikai-live/';
$days = [];
// 議会中継の新着通知（/alerts/）への案内。一覧の上と、会議の要約の下に出す。
$alertsInvite = '<aside class="gikai-live-alerts" aria-labelledby="gikai-live-alerts-title"><div>'
    . '<p id="gikai-live-alerts-title" class="gikai-live-alerts-title">議会中継の新着を通知で受け取る</p>'
    . '<p>要約がそろった日の夕方に、スマホやパソコンへ通知を 1 つ送ります。登録やログインは要りません。</p>'
    . '</div><a class="button" href="/alerts/">通知を受け取る</a></aside>';
foreach ($sessions as $item) {
    $days[$item['day']][] = $item;
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo $h($title . '｜自治体マップ'); ?></title>
    <?php echo site_render_page_meta($title, $description, $canonical); ?>
    <?php if ($notFound || $isSearch): ?><meta name="robots" content="noindex"><?php endif; ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo $h(site_asset_url('gikai-live/gikai-live.css')); ?>">
    <?php if (!$isDetail): ?>
    <link rel="stylesheet" href="<?php echo $h(site_asset_url('assets/css/gikai-ticker.css')); ?>">
    <script defer src="<?php echo $h(site_asset_url('assets/js/gikai-ticker.js')); ?>"></script>
    <?php endif; ?>
</head>
<body>
<?php echo site_render_header(''); ?>
<main id="main" class="docs-page gikai-live-page">
    <?php if ($isDetail): ?><p class="gikai-live-back"><a href="/gikai-live/">議会中継の一覧</a></p><?php endif; ?>
    <header class="docs-hero">
        <h1><?php echo $h($title); ?></h1>
        <?php if (!$isDetail): echo gikai_live_public_ticker(gikai_live_public_latest()); endif; ?>
        <?php if (!$isDetail): ?><p>川崎市議会の中継の書き起こしと要約を、新しい日から載せています。中継中のものも、書き起こせた分から読めます。</p><?php endif; ?>
        <?php if ($session !== null): ?>
        <p><?php echo $h(gikai_live_public_clock($session['day'], 'Y年n月j日')); ?> ／ <?php echo $h(gikai_live_public_clock($session['started_at'], 'H:i') . '〜' . gikai_live_public_clock($session['ended_at'], 'H:i')); ?>（日本時間） ／ 長さ <?php echo $h(gikai_live_format_duration($session['duration'])); ?></p>
        <?php endif; ?>
    </header>
    <?php if (!$isDetail && !$isSearch): echo $alertsInvite; endif; ?>
    <?php echo gikai_live_public_notice(); ?>
<?php if (!$notFound): ?>
    <form method="get" action="<?php echo $h($canonical); ?>" class="gikai-live-search" role="search">
        <label for="gikai-live-q"><?php echo $isDetail ? 'この会議の書き起こしと要約を探す' : '書き起こしと要約を探す'; ?></label>
        <div class="gikai-live-search-controls">
            <input type="search" id="gikai-live-q" name="q" maxlength="100" value="<?php echo $h($query); ?>" aria-describedby="gikai-live-search-help">
            <button type="submit">検索</button>
        </div>
        <p id="gikai-live-search-help" class="gikai-live-meta">空白で区切ると、すべての言葉を含む区間を探します。100字まで。</p>
    </form>
    <?php if ($results !== null): ?>
    <section class="docs-section" aria-labelledby="search-results">
        <h2 id="search-results">「<?php echo $h($query); ?>」の検索結果</h2>
        <p><?php echo $results['count']; ?>件（書き起こし <?php echo $results['transcript_count']; ?>区間・要約 <?php echo $results['summary_count']; ?>件） ／ <?php echo count($results['groups']); ?>会議</p>
        <p class="gikai-live-meta">時刻は配信の日本時間です。分からない場合は録音内の位置を示します。</p>
        <?php if ($results['truncated']): ?><p>結果が多いため、要約を含めて200件まで表示しています。言葉を足すと絞り込めます。</p><?php endif; ?>
        <?php if ($results['count'] === 0): ?><p>一致する書き起こしや要約はありません。</p><?php endif; ?>
        <?php foreach ($results['groups'] as $group): $meeting = $group['session']; ?>
        <section class="gikai-live-topic">
            <h3><a href="/gikai-live/<?php echo $h($meeting['id']); ?>/"><?php echo $h(gikai_live_public_clock($meeting['day'], 'Y年n月j日') . ' ' . trim($meeting['council'] . ' ' . $meeting['room_label'] . ' ' . $meeting['title'])); ?></a></h3>
            <?php if ($meeting['updating']): ?><p class="gikai-live-meta"><?php echo $h(gikai_live_public_progress($meeting)); ?></p><?php endif; ?>
            <ul class="gikai-live-list">
            <?php foreach ($group['hits'] as $hit): ?>
                <li>
                    <p><a href="/gikai-live/<?php echo $h($meeting['id']); ?>/#<?php echo $h($hit['anchor']); ?>"><?php echo $hit['kind'] === 'summary' ? '要約' : '書き起こし'; ?><?php if ($hit['time'] !== ''): ?> ／ <?php echo $h($hit['time']); ?><?php endif; ?></a></p>
                    <p class="gikai-live-text"><?php echo $hit['excerpt']; ?></p>
                </li>
            <?php endforeach; ?>
            </ul>
        </section>
        <?php endforeach; ?>
        <p><a href="<?php echo $h($canonical); ?>">検索を解除</a></p>
    </section>
    <?php endif; ?>
<?php endif; ?>
<?php if ($notFound): ?>
    <p>この書き起こしは見つかりません。<a href="/gikai-live/">一覧</a>から探してください。</p>
<?php elseif ($session !== null): ?>
    <?php if ($session['updating']): ?><p class="docs-note"><?php echo $h(gikai_live_public_progress($session)); ?></p><?php endif; ?>
    <p class="gikai-live-jump"><a href="#summary">要約</a> ／ <a href="#transcript">書き起こし全文</a></p>
    <section id="summary" class="docs-section">
        <h2>要約</h2>
        <?php $summary = $session['summary']; ?>
        <?php if ($summary['headline'] === '' && $summary['overview'] === '' && $summary['topics'] === [] && $summary['decisions'] === []): ?>
        <p>要約はまだありません。下の書き起こしを読めます。</p>
        <?php else: ?>
        <?php if (!$summary['complete'] || $session['updating']): ?><p class="gikai-live-meta">録音の<?php echo (int)floor($summary['until'] / 60); ?>分までの要約。あとで書き直されます。</p><?php endif; ?>
        <?php if ($summary['headline'] !== ''): ?><h3><?php echo $h($summary['headline']); ?></h3><?php endif; ?>
        <?php if ($summary['overview'] !== ''): ?><p class="gikai-live-text"><?php echo $h($summary['overview']); ?></p><?php endif; ?>
        <?php foreach ($summary['topics'] as $topicIndex => $topic): ?>
        <section id="summary-topic-<?php echo $topicIndex; ?>" class="gikai-live-topic">
            <p class="gikai-live-meta">配信時刻 <?php echo $h(gikai_live_public_time($topic)); ?></p>
            <h3><?php echo $h($topic['title']); ?></h3>
            <?php if ($topic['speakers'] !== []): ?><p>発言した人：<?php echo $h(implode('、', $topic['speakers'])); ?></p><?php endif; ?>
            <p class="gikai-live-text"><?php echo $h($topic['summary']); ?></p>
        </section>
        <?php endforeach; ?>
        <h3>決まったこと</h3>
        <?php if ($summary['decisions'] === []): ?><p>この要約には、決まったことの記載はありません。</p><?php else: ?>
        <ul><?php foreach ($summary['decisions'] as $decision): ?><li><?php echo $h($decision); ?></li><?php endforeach; ?></ul>
        <?php endif; ?>
        <?php endif; ?>
    </section>
    <?php echo $alertsInvite; ?>
    <section id="transcript" class="docs-section">
        <h2>書き起こし全文</h2>
        <p>録音の<?php echo (int)floor($session['until'] / 60); ?>分まで。時刻は配信の日本時間です。時刻が分からない区間は録音内の位置を示します。声のない区間や読み取れなかった区間は省いています。</p>
        <ol class="gikai-live-transcript">
        <?php foreach ($session['transcript'] as $line): ?>
            <li id="<?php echo $h($line['anchor']); ?>"><p class="gikai-live-meta"><?php echo $h(gikai_live_public_time($line)); ?></p><p class="gikai-live-text"><?php echo $h($line['text']); ?></p></li>
        <?php endforeach; ?>
        </ol>
    </section>
<?php elseif (!$hasTerms): ?>
    <?php if ($days === []): ?><p>まだ書き起こしはありません。</p><?php endif; ?>
    <?php foreach ($days as $day => $items): ?>
    <section class="docs-section">
        <h2><?php echo $h(gikai_live_public_clock($day, 'Y年n月j日')); ?></h2>
        <ul class="gikai-live-list">
        <?php foreach ($items as $item): ?>
            <li>
                <h3><a href="/gikai-live/<?php echo $h($item['id']); ?>/"><?php echo $h(trim($item['council'] . ' ' . $item['room_label'] . ' ' . $item['title'])); ?></a></h3>
                <p class="gikai-live-meta"><?php echo $h(gikai_live_public_clock($item['started_at'], 'H:i') . '〜' . gikai_live_public_clock($item['ended_at'], 'H:i')); ?>（日本時間） ／ 長さ <?php echo $h(gikai_live_format_duration($item['duration'])); ?></p>
                <?php if ($item['live']): ?><p>中継中（<?php echo (int)floor($item['until'] / 60); ?>分まで）</p><?php endif; ?>
                <?php if ($item['updating']): ?><p class="gikai-live-meta"><?php echo $h(gikai_live_public_progress($item)); ?></p><?php endif; ?>
                <p><?php echo $h($item['summary']['headline'] !== '' ? $item['summary']['headline'] : '要約はまだありません。書き起こしを読めます。'); ?></p>
            </li>
        <?php endforeach; ?>
        </ul>
    </section>
    <?php endforeach; ?>
<?php endif; ?>
</main>
<?php echo site_render_footer(); ?>
</body>
</html>
