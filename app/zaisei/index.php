<?php
declare(strict_types=1);

// 自治体の予算書・決算書・住民監査請求・審査会の答申・政務活動費。
//   /zaisei/                          入口（何があるか。探すのはサイトの検索 /search/?doc_type=zaisei）
//   /zaisei/?doc=<自治体>:<文書>[&page=N]  文書の文字（頁ごと。N 頁を含む 20 頁ずつ）
// 決まりは doc/municipal-docs.md。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'zaisei_search.php';

const ZAISEI_PAGES_PER_VIEW = 20;

function zaisei_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function zaisei_search_page_url(array $params): string
{
    return '/search/?' . http_build_query(['doc_type' => 'zaisei'] + array_filter($params, static fn($value) => $value !== ''));
}

$docParam = is_string($_GET['doc'] ?? null) ? trim($_GET['doc']) : '';
$target = max(1, (int)(is_string($_GET['page'] ?? null) ? $_GET['page'] : 1));
$document = null;
$pages = [];
$unit = 'page';
$lastPage = 0;
$status = 200;
$start = intdiv($target - 1, ZAISEI_PAGES_PER_VIEW) * ZAISEI_PAGES_PER_VIEW + 1;
$end = $start + ZAISEI_PAGES_PER_VIEW - 1;

if ($docParam !== '') {
    try {
        $first = zaisei_read_pages($docParam, 0, 1);
        $document = $first === null ? null : zaisei_shape_document($first[0]);
        if ($document === null) {
            $status = 404;
        } else {
            $unit = (string)($first[0]['unit'] ?? 'page');
            // 区切りの数は、索引に入っている数（parts）。頁の数は原本の頁の数。
            $lastPage = $unit === 'section' ? (int)($first[0]['parts'] ?? 0) : (int)$document['pages'];
            if ($document['has_text']) {
                $found = zaisei_read_pages($docParam, $start, ZAISEI_PAGES_PER_VIEW);
                $pages = array_filter($found[1] ?? [], static fn(int $number): bool => $number <= $end, ARRAY_FILTER_USE_KEY);
                $lastPage = max([$lastPage, ...array_keys($pages)]);
            }
        }
    } catch (Throwable $error) {
        error_log('[zaisei] ' . $error->getMessage());
        $status = 503;
    }
}

$siteTitle = '自治体の予算・決算など｜自治体マップ';
if ($status !== 200) {
    http_response_code($status);
    $title = ($status === 404 ? '見つかりません' : '現在表示できません') . '｜' . $siteTitle;
    $description = 'この文書は表示できません。';
    $canonical = '/zaisei/';
} elseif ($document !== null) {
    $place = $document['municipality_name'];
    $title = $document['title'] . '（' . $place . '）｜' . $siteTitle;
    $description = $place . 'の' . $document['kind_label'] . '。' . ($document['year_label'] !== '' ? $document['year_label'] . '。' : '');
    $canonical = $document['url'];
} else {
    $title = $siteTitle;
    $description = '全国の自治体がサイトで公開している予算書・決算書・住民監査請求の結果・情報公開審査会の答申・政務活動費の文書を全文検索できます。該当するページ番号も表示します。';
    $canonical = '/zaisei/';
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo zaisei_h($title); ?></title>
<?php echo site_render_page_meta($title, $description, $canonical); ?>
<?php if ($docParam !== ''): /* 原本は自治体のサイトにある。文字だけの写しを、検索エンジンに原本より先に出させない */ ?>
    <meta name="robots" content="noindex">
<?php endif; ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo zaisei_h(site_asset_url('zaisei/zaisei.css')); ?>">
</head>
<body data-doc="zaisei">
<?php echo site_render_header('search'); ?>

<main id="main" class="zaisei-page">
<?php if ($status !== 200): ?>
    <h1><?php echo $status === 404 ? '見つかりません' : '現在表示できません'; ?></h1>
    <p><?php echo $status === 404 ? 'この文書は掲載していないか、差し替えられました。' : '現在、文書を表示できません。しばらくしてからもう一度お試しください。'; ?><a href="<?php echo zaisei_h(zaisei_search_page_url([])); ?>">予算・決算などの検索</a>から探してください。</p>

<?php elseif ($document !== null): ?>
    <nav class="zaisei-trail" aria-label="現在地">
        <a href="/zaisei/">予算・決算など</a>
        <span aria-hidden="true">›</span>
        <a href="<?php echo zaisei_h(zaisei_search_page_url(['slug' => $document['slug'], 'kind' => $document['kind']])); ?>"><?php echo zaisei_h($document['municipality_name'] . 'の' . $document['kind_label']); ?></a>
    </nav>
    <header class="zaisei-head">
        <h1><?php echo zaisei_h($document['title']); ?></h1>
<?php if ($document['heading'] !== '' && $document['heading'] !== $document['title']): ?>
        <p class="zaisei-heading"><?php echo zaisei_h($document['heading']); ?></p>
<?php endif; ?>
        <p class="zaisei-meta"><?php echo zaisei_h(implode('、', array_filter([
            implode(' ', array_unique(array_filter([$document['pref_name'], $document['municipality_name']]))),
            $document['kind_label'], $document['year_label'],
            $document['file_type'] === 'pdf' && $document['pages'] > 0 ? number_format($document['pages']) . 'ページ' : strtoupper($document['file_type']),
            $document['fetched_on'] !== null ? $document['fetched_on'] . ' に取得' : '',
        ]))); ?></p>
        <p class="zaisei-actions">
<?php if ($document['source_url'] !== null): ?>
            <a class="button" href="<?php echo zaisei_h($document['source_url']); ?>" target="_blank" rel="noopener nofollow">原本を見る（自治体のサイト）</a>
<?php endif; ?>
<?php if ($document['page_url'] !== null): ?>
            <a class="button-quiet" href="<?php echo zaisei_h($document['page_url']); ?>" target="_blank" rel="noopener nofollow">掲載ページ</a>
<?php endif; ?>
        </p>
<?php if ($document['missing_since'] !== null): ?>
        <p class="note"><?php echo zaisei_h($document['missing_since']); ?> の確認時点で、この文書は自治体のサイトに掲載されていませんでした。原本を開けない場合があります。</p>
<?php endif; ?>
<?php if ($document['has_text']): ?>
        <p class="note"><?php echo $document['ocr']
            ? 'テキストは画像から自動で読み取ったもの（OCR）で、誤りを含みます。名前や数字は原本で確認してください。'
            : 'テキストは原本から自動で抽出しています。表や段組みが崩れている場合があるため、数字は原本で確認してください。'; ?></p>
<?php endif; ?>
    </header>

<?php if (!$document['has_text']): ?>
    <p class="zaisei-empty"><?php echo zaisei_h($document['text_note'] ?? 'この文書にはテキストがありません。自治体のサイトの原本をご覧ください。'); ?></p>
<?php else: ?>
<?php ob_start(); ?>
<?php if ($lastPage > ZAISEI_PAGES_PER_VIEW): ?>
    <nav class="zaisei-pager" aria-label="ページの移動">
<?php if ($start > 1): ?>
        <a class="button-quiet" href="<?php echo zaisei_h($document['url'] . '&page=' . ($start - ZAISEI_PAGES_PER_VIEW)); ?>">前の <?php echo ZAISEI_PAGES_PER_VIEW; ?> <?php echo $unit === 'section' ? '区切り' : 'ページ'; ?></a>
<?php endif; ?>
        <span><?php echo number_format($start); ?>〜<?php echo number_format(min($end, $lastPage)); ?> / 全 <?php echo number_format($lastPage); ?> <?php echo $unit === 'section' ? '区切り' : 'ページ'; ?></span>
<?php if ($end < $lastPage): ?>
        <a class="button-quiet" href="<?php echo zaisei_h($document['url'] . '&page=' . ($end + 1)); ?>">次の <?php echo ZAISEI_PAGES_PER_VIEW; ?> <?php echo $unit === 'section' ? '区切り' : 'ページ'; ?></a>
<?php endif; ?>
        <form action="/zaisei/" method="get">
            <input type="hidden" name="doc" value="<?php echo zaisei_h($docParam); ?>">
            <label>ページ番号 <input type="number" name="page" min="1" max="<?php echo $lastPage; ?>" value="<?php echo min($target, $lastPage); ?>" inputmode="numeric"></label>
            <button class="button-quiet" type="submit">移動</button>
        </form>
    </nav>
<?php endif; ?>
<?php $pager = (string)ob_get_clean(); echo $pager; ?>
<?php if ($pages === []): ?>
    <p class="zaisei-empty">この範囲にはテキストがありません（図や画像のみのページ）。</p>
<?php else: ?>
    <ol class="zaisei-pages">
<?php foreach ($pages as $number => $text): $sourcePage = zaisei_source_page_url($first[0], $number); ?>
        <li id="p<?php echo $number; ?>">
            <div class="zaisei-page-head">
                <h2><?php echo zaisei_h(zaisei_page_label($unit, $number)); ?></h2>
<?php if ($sourcePage !== null): ?>
                <a href="<?php echo zaisei_h($sourcePage); ?>" target="_blank" rel="noopener nofollow">原本の該当ページ</a>
<?php endif; ?>
            </div>
            <div class="zaisei-text"><?php echo zaisei_h($text); ?></div>
        </li>
<?php endforeach; ?>
    </ol>
<?php echo $pager; ?>
<?php endif; ?>
<?php endif; ?>

<?php else: ?>
    <header class="zaisei-head">
        <h1>自治体の予算・決算など</h1>
        <p>全国の都道府県と市区町村がサイトで公開している次の文書を収集し、全文検索できるようにしています。検索結果には、該当するページ番号と自治体のサイトにある原本へのリンクを表示します。</p>
    </header>
    <ul class="zaisei-kinds">
<?php foreach ([
    'yosan' => '当初予算・補正予算の予算書と説明書。事業ごとの予算額が分かります。',
    'kessan' => '決算書と説明書。実際の支出額が分かります。',
    'jumin_kansa' => '公金の支出などに問題があるとして住民が監査を求めた案件と、監査委員の結論。',
    'kansa' => '定期監査・外部監査・補助金を受けた団体の監査など、住民監査請求以外の監査の結果。',
    'toshin' => '情報公開・個人情報保護の審査会の答申。黒塗りや非公開とした決定の当否を判断したもの。',
    'seimu' => '議員の政務活動費の収支報告書など。領収書はタイトルのみを検索対象としています。',
] as $kind => $about): ?>
        <li>
            <a href="<?php echo zaisei_h(zaisei_search_page_url(['kind' => $kind])); ?>"><?php echo zaisei_h(ZAISEI_KINDS[$kind]); ?></a>
            <p><?php echo zaisei_h($about); ?></p>
        </li>
<?php endforeach; ?>
    </ul>
    <section class="zaisei-notes">
        <h2>ご利用にあたって</h2>
        <ul>
            <li>収集を進めている途中のため、公開されている文書でも検索結果に表示されない場合があります。</li>
            <li>テキストは自動で抽出しています。画像のページは OCR で読み取っており、誤りを含みます。数字や名前は原本で確認してください。</li>
            <li>画像のみの文書は、テキスト化が完了するまでタイトルだけが検索対象になります。</li>
        </ul>
    </section>
<?php endif; ?>
</main>

<?php echo site_render_footer(); ?>
</body>
</html>
