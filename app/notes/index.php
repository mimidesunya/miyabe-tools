<?php
declare(strict_types=1);

// 調査メモ。/notes/ は一覧、/notes/<名前>/ は 1 本（nginx が index.php?slug= へ書き換える）。
// 記事は lib/notes/<名前>.md。書き方は doc/notes.md。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'notes.php';

// 管理者には下書きも出す。応答の頭（控えに残さない）を本文より先に送るため、ここで決める。
notes_show_drafts();

$slug = is_string($_GET['slug'] ?? null) ? (string)$_GET['slug'] : '';
$note = $slug !== '' ? notes_load($slug) : null;

if ($slug !== '' && $note === null) {
    http_response_code(404);
}

if ($note !== null) {
    $pageTitle = $note['title'] . '｜調査メモ｜自治体マップ';
    $description = $note['summary'] !== '' ? $note['summary'] : $note['title'];
    $canonical = '/notes/' . $note['slug'] . '/';
} elseif ($slug !== '') {
    $pageTitle = '見つかりません｜調査メモ｜自治体マップ';
    $description = 'この調査メモは見つかりません。';
    $canonical = '/notes/';
} else {
    $pageTitle = '調査メモ｜自治体マップ';
    $description = '自治体の会議録などの公開資料を調べて分かったことを、短くまとめています。どの話にも元の資料へのリンクを付けています。';
    $canonical = '/notes/';
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo notes_h($pageTitle); ?></title>
    <?php echo site_render_page_meta($pageTitle, $description, $canonical); ?>
    <?php if ($slug !== '' && $note === null || ($note !== null && $note['draft'])): ?>
    <meta name="robots" content="noindex">
    <?php endif; ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
</head>
<body>
<?php echo site_render_header(''); ?>

    <main id="main" class="docs-page notes-page">
<?php if ($note !== null): ?>
        <p class="notes-crumb"><a href="/notes/">調査メモ</a></p>
        <header class="docs-hero">
            <h1><?php echo notes_h($note['title']); ?></h1>
            <p class="notes-meta">
                <?php if ($note['place'] !== ''): ?>
                    <?php if ($note['municipality'] !== ''): ?>
                        <a href="/search/?slug=<?php echo rawurlencode($note['municipality']); ?>"><?php echo notes_h($note['place']); ?></a>
                    <?php else: ?>
                        <span><?php echo notes_h($note['place']); ?></span>
                    <?php endif; ?>
                <?php endif; ?>
                <span><?php echo notes_h(notes_format_date($note['date'])); ?></span>
                <?php if ($note['updated'] !== ''): ?>
                    <span>（<?php echo notes_h(notes_format_date($note['updated'])); ?> 更新）</span>
                <?php endif; ?>
                <?php if ($note['draft']): ?>
                    <span class="notes-draft">下書き（管理者にだけ見える）</span>
                <?php endif; ?>
            </p>
        </header>

        <article class="notes-body">
<?php echo notes_render_markdown($note['body']); ?>
        </article>

        <section class="docs-section notes-about">
            <h2>このメモについて</h2>
            <p>
                議会の会議録や自治体が公開している資料をもとに書いています。
                疑いや指摘は、だれがどこで言ったことかを書き添えています。
                くわしくは、それぞれの元の資料を確かめてください。
            </p>
            <p>
                誤りに気づいたときは<a href="/support/">お問い合わせ</a>からお知らせください。確かめて直します。
            </p>
        </section>
<?php elseif ($slug !== ''): ?>
        <section class="docs-hero">
            <h1>見つかりません</h1>
            <p>この調査メモはありません。<a href="/notes/">調査メモの一覧</a>から探してください。</p>
        </section>
<?php else: ?>
        <section class="docs-hero">
            <h1>調査メモ</h1>
            <p>
                自治体の会議録などの公開資料を調べて分かったことを、ときどき短くまとめています。
                どの話にも元の資料へのリンクを付けています。
            </p>
        </section>

        <?php $notes = notes_all(); ?>
        <?php if ($notes === []): ?>
            <p class="notes-empty">まだありません。</p>
        <?php else: ?>
            <ul class="notes-list">
                <?php foreach ($notes as $item): ?>
                    <li>
                        <a href="/notes/<?php echo notes_h($item['slug']); ?>/"><?php echo notes_h($item['title']); ?></a>
                        <p class="notes-meta">
                            <?php if ($item['place'] !== ''): ?><span><?php echo notes_h($item['place']); ?></span><?php endif; ?>
                            <span><?php echo notes_h(notes_format_date($item['date'])); ?></span>
                            <?php if ($item['draft']): ?><span class="notes-draft">下書き</span><?php endif; ?>
                        </p>
                        <?php if ($item['summary'] !== ''): ?>
                            <p><?php echo notes_h($item['summary']); ?></p>
                        <?php endif; ?>
                    </li>
                <?php endforeach; ?>
            </ul>
        <?php endif; ?>
<?php endif; ?>
    </main>

<?php echo site_render_footer(); ?>
</body>
</html>
