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
    $title = ($status === 404 ? '見つかりません' : 'いま読めません') . '｜' . $siteTitle;
    $description = 'この文書は表示できません。';
    $canonical = '/zaisei/';
} elseif ($document !== null) {
    $place = $document['municipality_name'];
    $title = $document['title'] . '（' . $place . '）｜' . $siteTitle;
    $description = $place . 'の' . $document['kind_label'] . '。' . ($document['year_label'] !== '' ? $document['year_label'] . '。' : '');
    $canonical = $document['url'];
} else {
    $title = $siteTitle;
    $description = '全国の自治体がサイトで公開している予算書・決算書・住民監査請求の結果・情報公開審査会の答申・政務活動費の文書を、言葉で探して、何頁に書いてあるかまでたどれます。';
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
    <h1><?php echo $status === 404 ? '見つかりません' : 'いま読めません'; ?></h1>
    <p><?php echo $status === 404 ? 'この文書は置いていないか、入れ替わりました。' : '文書を読む仕組みが止まっています。しばらくしてから開き直してください。'; ?><a href="<?php echo zaisei_h(zaisei_search_page_url([])); ?>">予算・決算などの検索</a>から探せます。</p>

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
            $document['file_type'] === 'pdf' && $document['pages'] > 0 ? number_format($document['pages']) . '頁' : strtoupper($document['file_type']),
            $document['fetched_on'] !== null ? $document['fetched_on'] . ' に取得' : '',
        ]))); ?></p>
        <p class="zaisei-actions">
<?php if ($document['source_url'] !== null): ?>
            <a class="button" href="<?php echo zaisei_h($document['source_url']); ?>" target="_blank" rel="noopener nofollow">自治体のサイトで原本を見る</a>
<?php endif; ?>
<?php if ($document['page_url'] !== null): ?>
            <a class="button-quiet" href="<?php echo zaisei_h($document['page_url']); ?>" target="_blank" rel="noopener nofollow">載っている頁</a>
<?php endif; ?>
        </p>
<?php if ($document['missing_since'] !== null): ?>
        <p class="note">この文書は <?php echo zaisei_h($document['missing_since']); ?> に見たとき、自治体のサイトから外れていました。原本は開けないかもしれません。</p>
<?php endif; ?>
<?php if ($document['has_text']): ?>
        <p class="note"><?php echo $document['ocr']
            ? '画像の頁から機械で読み取った文字（OCR）です。読み違いがあるので、名前や数字は原本で確かめてください。'
            : '原本から機械で取り出した文字です。表や段組みが崩れていることがあるので、数字は原本で確かめてください。'; ?></p>
<?php endif; ?>
    </header>

<?php if (!$document['has_text']): ?>
    <p class="zaisei-empty"><?php echo zaisei_h($document['text_note'] ?? 'この文書の文字はありません。自治体のサイトの原本で見てください。'); ?></p>
<?php else: ?>
<?php ob_start(); ?>
<?php if ($lastPage > ZAISEI_PAGES_PER_VIEW): ?>
    <nav class="zaisei-pager" aria-label="頁の移動">
<?php if ($start > 1): ?>
        <a class="button-quiet" href="<?php echo zaisei_h($document['url'] . '&page=' . ($start - ZAISEI_PAGES_PER_VIEW)); ?>">前の <?php echo ZAISEI_PAGES_PER_VIEW; ?> <?php echo $unit === 'section' ? '区切り' : '頁'; ?></a>
<?php endif; ?>
        <span><?php echo number_format($start); ?>〜<?php echo number_format(min($end, $lastPage)); ?> / 全 <?php echo number_format($lastPage); ?> <?php echo $unit === 'section' ? '区切り' : '頁'; ?></span>
<?php if ($end < $lastPage): ?>
        <a class="button-quiet" href="<?php echo zaisei_h($document['url'] . '&page=' . ($end + 1)); ?>">次の <?php echo ZAISEI_PAGES_PER_VIEW; ?> <?php echo $unit === 'section' ? '区切り' : '頁'; ?></a>
<?php endif; ?>
        <form action="/zaisei/" method="get">
            <input type="hidden" name="doc" value="<?php echo zaisei_h($docParam); ?>">
            <label>開く頁 <input type="number" name="page" min="1" max="<?php echo $lastPage; ?>" value="<?php echo min($target, $lastPage); ?>" inputmode="numeric"></label>
            <button class="button-quiet" type="submit">開く</button>
        </form>
    </nav>
<?php endif; ?>
<?php $pager = (string)ob_get_clean(); echo $pager; ?>
<?php if ($pages === []): ?>
    <p class="zaisei-empty">この範囲の頁には文字がありません（図や画像だけの頁）。</p>
<?php else: ?>
    <ol class="zaisei-pages">
<?php foreach ($pages as $number => $text): $sourcePage = zaisei_source_page_url($first[0], $number); ?>
        <li id="p<?php echo $number; ?>">
            <div class="zaisei-page-head">
                <h2><?php echo zaisei_h(zaisei_page_label($unit, $number)); ?></h2>
<?php if ($sourcePage !== null): ?>
                <a href="<?php echo zaisei_h($sourcePage); ?>" target="_blank" rel="noopener nofollow">原本のこの頁</a>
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
        <p>全国の都道府県と市区町村がサイトで公開している次の文書を集めて、中の言葉で探せるようにしています。当たった頁の番号と、自治体のサイトの原本への行き先が出ます。</p>
    </header>
    <ul class="zaisei-kinds">
<?php foreach ([
    'yosan' => '当初予算・補正予算の予算書と説明書。どの事業にいくら付けたか。',
    'kessan' => '決算書と説明書。実際にいくら使ったか。',
    'jumin_kansa' => '市民が「お金の使い方がおかしい」と監査を求めた件と、監査委員の結論。',
    'kansa' => '定期監査・外部監査・補助を受けた団体の監査など、住民監査請求のほかの監査の結果。',
    'toshin' => '情報公開・個人情報保護の審査会の答申。黒塗りや非公開が正しかったか。',
    'seimu' => '議員の政務活動費の収支報告書など。領収書の束は題名だけで、文字は検索に入れていません。',
] as $kind => $about): ?>
        <li>
            <a href="<?php echo zaisei_h(zaisei_search_page_url(['kind' => $kind])); ?>"><?php echo zaisei_h(ZAISEI_KINDS[$kind]); ?></a>
            <p><?php echo zaisei_h($about); ?></p>
        </li>
<?php endforeach; ?>
    </ul>
    <section class="zaisei-notes">
        <h2>使う前に</h2>
        <ul>
            <li>まだ集めている途中です。見つからないことは、その自治体に文書が無いことを意味しません。</li>
            <li>文字は機械で取り出したものです。画像の頁は機械で読み取っていて（OCR）、読み違いがあります。数字や名前は原本で確かめてください。</li>
            <li>画像だけの文書は、文字にする作業が終わるまで題名だけで探せます。</li>
        </ul>
    </section>
<?php endif; ?>
</main>

<?php echo site_render_footer(); ?>
</body>
</html>
