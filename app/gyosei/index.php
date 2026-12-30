<?php
declare(strict_types=1);

// 行政文書（情報公開請求などで得た文書）の置き場。
//   /gyosei/                     入口（地域・分野・年の目次と、日付の新しい物）
//   /gyosei/?area=<kuni|01〜47|sonota>  地域の一覧（団体ごと。件数の多い団体は年ごと）
//   /gyosei/?year=<YYYY>         年の一覧（地域ごと）
//   /gyosei/?tag=<分野の鍵>       分野の一覧（地域ごと。分野は tools/gyosei/publish.json の tags）
//   /gyosei/?case=<id>           案件（請求の中身・決定・文書の一覧）
//   /gyosei/?case=<id>&doc=<nn>  文書の文字起こし（頁ごと）と PDF
// 決まりは doc/gyosei.md。ナビの「行政文書」から入る。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_submit.php';

// 地域の頁で、この件数以上の団体は年の見出しで区切る。
const GYOSEI_YEAR_HEADINGS_FROM = 6;
// 一覧のトップに出す、日付の新しい物の数。
const GYOSEI_LATEST_COUNT = 10;
// 分野のタグの断り（HTML。台帳の決まりは tools/gyosei/publish.json の tags）。
const GYOSEI_TAG_NOTE = '分野は、件名と内容をもとに AI（Claude）が付けた独自の分類で、誤りを含む場合があります。1 件に複数の分野が付くことがあります。';

function gyosei_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function gyosei_case_url(array $case): string
{
    return '/gyosei/?case=' . rawurlencode((string)$case['id']);
}

function gyosei_doc_url(array $case, array $document): string
{
    return gyosei_case_url($case) . '&doc=' . rawurlencode(gyosei_doc_id($document));
}

function gyosei_download_name(array $case, array $document): string
{
    $name = (string)($case['agency'] ?? '') . '_' . (string)($case['title'] ?? '') . '_' . basename((string)($document['name'] ?? ''));
    return str_replace(['/', '\\'], '_', $name) . '.pdf';
}

/** 請求で得た案件か（請求書・決定通知のある案件）。 */
function gyosei_is_request(array $case): bool
{
    return gyosei_date_heading($case) === '請求した日';
}

/** 文書の一覧の見出し。審査請求のフォルダの物は「審査請求（日付）の答申」のように。 */
function gyosei_group_heading(string $group, string $kind): string
{
    if ($group === '') {
        return $kind;
    }
    if (preg_match('/^審査請求_(\d{4}-\d{2}-\d{2})$/', $group, $m) === 1) {
        return '審査請求（' . gyosei_date_label($m[1]) . '）の' . $kind;
    }
    $label = preg_replace('/^\d{4}-\d{2}-\d{2}_/', '', $group) ?? $group;
    return str_starts_with($label, $kind) ? $label : $kind . '（' . $label . '）';
}

function gyosei_case_description(array $case): string
{
    if ((string)($case['summary'] ?? '') !== '') {
        return (string)$case['summary'];
    }
    $route = (string)($case['route'] ?? '');
    if (gyosei_is_request($case)) {
        return $case['agency'] . 'への' . ($route !== '' ? $route : '情報公開請求') . 'で開示された「' . $case['title'] . '」の文書。';
    }
    return $case['agency'] . 'の「' . $case['title'] . '」の文書（' . ($route === 'ウェブ' ? 'ウェブで公開されていたものを保存' : $route) . '）。';
}

function gyosei_area_url(string $key): string
{
    return '/gyosei/?area=' . rawurlencode($key);
}

function gyosei_year_url(string $year): string
{
    return '/gyosei/?year=' . rawurlencode($year);
}

function gyosei_tag_url(string $key): string
{
    return '/gyosei/?tag=' . rawurlencode($key);
}

/** 分野の跳び先の並び。$current の分野に印を付ける。 */
function gyosei_render_tag_nav(array $tags, array $counts, string $current, string $indent): string
{
    $html = $indent . '<nav class="gyosei-jump" aria-label="分野">' . "\n" . $indent . '    <ul>' . "\n";
    foreach ($counts as $key => $count) {
        $html .= $indent . '        <li><a href="' . gyosei_h(gyosei_tag_url((string)$key)) . '"' . ((string)$key === $current ? ' aria-current="page"' : '')
            . ' title="' . gyosei_h($tags[$key]['description']) . '">' . gyosei_h($tags[$key]['label']) . '<span>' . $count . '</span></a></li>' . "\n";
    }
    return $html . $indent . '    </ul>' . "\n" . $indent . '</nav>' . "\n";
}

/**
 * 文書の中の言葉で探す箱。サイトの検索の画面（/search/ の「行政文書」のタブ）へ送る。
 * 都道府県の一覧の頁では、その都道府県（県と県内の市町村）に絞って送る。
 */
function gyosei_render_search_box(string $prefCode = '', string $prefName = ''): string
{
    $hidden = '<input type="hidden" name="doc_type" value="gyosei">';
    if ($prefCode !== '') {
        $hidden .= '<input type="hidden" name="pref_code" value="' . gyosei_h($prefCode) . '">';
    }
    $note = $prefCode !== ''
        ? gyosei_h($prefName) . 'と' . gyosei_h($prefName) . '内の市町村の文書を全文検索します。'
        : '文書の全文を検索します。都道府県・自治体・期間でも絞り込めます。';
    return <<<HTML
    <form class="gyosei-search" data-doc="gyosei" action="/search/" method="get" role="search" aria-label="行政文書の全文検索">
        {$hidden}
        <div class="search-row">
            <label class="visually-hidden" for="gyosei-search-q">検索キーワード</label>
            <input id="gyosei-search-q" name="q" type="search" enterkeyhint="search" autocomplete="off" required placeholder="キーワードを入力">
            <button class="button" type="submit">検索</button>
        </div>
        <p class="note">{$note}</p>
    </form>

HTML;
}

/** 地域の名前を見出しの言葉にする（「国」「その他の団体」）。 */
function gyosei_area_title(array $area): string
{
    return $area['key'] === 'sonota' ? 'その他の団体' : (string)$area['name'];
}

/** 案件の地域（地域の頁へのリンクに使う）。 */
function gyosei_case_area(array $case): array
{
    $key = gyosei_area_key($case);
    $name = $key === 'kuni' ? '国' : ($key === 'sonota' ? 'その他' : (string)($case['group'] ?? ''));
    return ['key' => $key, 'name' => $name];
}

/** 一覧の 1 件。$agency が真なら団体の名前を先に出す。 */
function gyosei_render_case_item(array $item, bool $agency): string
{
    $html = '            <li>' . "\n";
    if ($agency) {
        $label = (string)(($item['subgroup'] ?? '') !== '' ? $item['subgroup'] : $item['agency']);
        if ((string)$item['agency'] !== $label) {
            $label .= '（' . (string)$item['agency'] . '）';
        }
        $html .= '                <span class="gyosei-case-agency">' . gyosei_h($label) . '</span>' . "\n";
    }
    // 団体の節の中では、府省の下の機関（中小企業庁など）だけ日付の前に添える。
    $prefix = !$agency && (string)($item['subgroup'] ?? '') !== '' && (string)$item['agency'] !== (string)$item['subgroup']
        ? gyosei_h((string)$item['agency']) . ' ／ ' : '';
    $html .= '                <a class="gyosei-case-title" href="' . gyosei_h(gyosei_case_url($item)) . '">' . gyosei_h((string)$item['title']) . '</a>' . "\n";
    $html .= '                <span class="gyosei-meta">' . $prefix . gyosei_h(gyosei_date_label((string)($item['requested_on'] ?? ''))) . ' ／ '
        . (int)($item['documents'] ?? 0) . '件・' . number_format((int)($item['pages'] ?? 0)) . 'ページ</span>' . "\n";
    if ((string)($item['summary'] ?? '') !== '') {
        $html .= '                <p class="gyosei-case-summary">' . gyosei_h((string)$item['summary']) . '</p>' . "\n";
    }
    return $html . '            </li>' . "\n";
}

/** 件数・文書・頁の行。 */
function gyosei_count_label(array $cases): string
{
    $documents = array_sum(array_map(static fn(array $item): int => (int)($item['documents'] ?? 0), $cases));
    $pages = array_sum(array_map(static fn(array $item): int => (int)($item['pages'] ?? 0), $cases));
    return number_format(count($cases)) . '件の請求など・文書' . number_format($documents) . '件・' . number_format($pages) . 'ページ';
}

$caseId = trim((string)($_GET['case'] ?? ''));
$docId = trim((string)($_GET['doc'] ?? ''));
$areaKey = trim((string)($_GET['area'] ?? ''));
$yearKey = trim((string)($_GET['year'] ?? ''));
$tagKey = trim((string)($_GET['tag'] ?? ''));
$case = $caseId !== '' ? gyosei_case($caseId) : null;
$document = $case !== null && $docId !== '' ? gyosei_document($case, $docId) : null;
$tags = gyosei_tags();

// 一覧（トップ・地域・年・分野）は案件の索引から組む。
$cases = [];
$areas = [];
$area = null;
$yearCases = [];
$tag = null;
$tagCases = [];
if ($case === null && $caseId === '') {
    $cases = gyosei_cases();
    $areas = gyosei_case_groups($cases);
    if ($tagKey !== '' && isset($tags[$tagKey])) {
        $tag = $tags[$tagKey];
        $tagCases = array_values(array_filter($cases, static fn(array $item): bool => in_array($tagKey, (array)($item['tags'] ?? []), true)));
    }
    if ($areaKey !== '') {
        foreach ($areas as $item) {
            if ($item['key'] === $areaKey) {
                $area = $item;
            }
        }
    }
    if ($yearKey !== '' && preg_match('/^\d{4}$/', $yearKey) === 1) {
        $yearCases = array_values(array_filter($cases, static fn(array $item): bool => gyosei_case_year($item) === $yearKey));
    }
}
$notFound = ($caseId !== '' && $case === null) || ($docId !== '' && $document === null)
    || ($areaKey !== '' && $area === null) || ($yearKey !== '' && $yearCases === []) || ($tagKey !== '' && $tagCases === []);
if ($notFound) {
    http_response_code(404);
}

if ($notFound) {
    $title = '見つかりません｜行政文書｜自治体マップ';
    $description = '指定された行政文書は見つかりませんでした。';
    $canonical = '/gyosei/';
} elseif ($document !== null) {
    $title = gyosei_document_label($document) . '｜' . $case['agency'] . ' ' . $case['title'] . '｜行政文書｜自治体マップ';
    $description = $case['agency'] . 'の「' . $case['title'] . '」の' . $document['kind'] . '（' . $document['pages'] . 'ページ）の画像とテキスト。';
    $canonical = gyosei_doc_url($case, $document);
} elseif ($case !== null) {
    $title = $case['agency'] . ' ' . $case['title'] . '｜行政文書｜自治体マップ';
    $description = gyosei_case_description($case);
    $canonical = gyosei_case_url($case);
} elseif ($area !== null) {
    $title = gyosei_area_title($area) . 'の行政文書｜自治体マップ';
    $description = match ($area['key']) {
        'kuni' => '国の府省などについて',
        'sonota' => '自治体の協議会などについて',
        default => $area['name'] . 'と' . mb_substr((string)$area['name'], -1) . '内の市町村について',
    } . '、情報公開請求などで入手した行政文書（' . count($area['cases']) . '件）を、団体別・年別に掲載しています。';
    $canonical = gyosei_area_url($area['key']);
} elseif ($tagCases !== []) {
    $title = $tag['label'] . 'の行政文書｜自治体マップ';
    $description = '分野「' . $tag['label'] . '」の行政文書（' . count($tagCases) . '件）。' . $tag['description'];
    $canonical = gyosei_tag_url($tagKey);
} elseif ($yearCases !== []) {
    $title = $yearKey . '年の行政文書｜自治体マップ';
    $description = $yearKey . '年に請求・保存・入手した行政文書（' . count($yearCases) . '件）を、地域別に掲載しています。';
    $canonical = gyosei_year_url($yearKey);
} else {
    $title = '行政文書｜自治体マップ';
    $description = '情報公開請求などで入手した国と自治体の行政文書を、PDF とテキストで公開しています。';
    $canonical = '/gyosei/';
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo gyosei_h($title); ?></title>
<?php echo site_render_page_meta($title, $description, $canonical); ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo gyosei_h(site_asset_url('gyosei/gyosei.css')); ?>">
</head>
<body>
<?php echo site_render_header('gyosei'); ?>

<main id="main" class="gyosei-page">
<?php if ($notFound): ?>
    <nav class="gyosei-trail" aria-label="現在地"><a href="/gyosei/">行政文書</a></nav>
    <h1>見つかりません</h1>
    <p>この文書は掲載していないか、アドレスが変更されました。<a href="/gyosei/">行政文書の一覧</a>から探してください。</p>

<?php elseif ($document !== null): ?>
<?php
    $text = gyosei_document_text($case, $document);
    $pages = $text['pages'];
    $pdfUrl = gyosei_pdf_url($case, $document);
    $sourceUrl = (string)($document['source_url'] ?? '');
    $documents = array_values((array)$case['documents']);
    $position = array_search($document, $documents, true);
    $previous = $position !== false && $position > 0 ? $documents[$position - 1] : null;
    $next = $position !== false && $position + 1 < count($documents) ? $documents[$position + 1] : null;
?>
    <nav class="gyosei-trail" aria-label="現在地">
        <a href="/gyosei/">行政文書</a>
        <span aria-hidden="true">›</span>
        <a href="<?php echo gyosei_h(gyosei_area_url(gyosei_case_area($case)['key'])); ?>"><?php echo gyosei_h(gyosei_case_area($case)['name']); ?></a>
        <span aria-hidden="true">›</span>
        <a href="<?php echo gyosei_h(gyosei_case_url($case)); ?>"><?php echo gyosei_h($case['agency'] . ' ' . $case['title']); ?></a>
    </nav>
    <header class="gyosei-head">
        <p class="gyosei-kind"><?php echo gyosei_h($document['kind']); ?></p>
        <h1><?php echo gyosei_h(gyosei_document_label($document)); ?></h1>
        <p class="gyosei-meta"><?php echo gyosei_h(gyosei_date_label((string)$document['date'])); ?><?php echo $document['kind'] === '開示文書' && gyosei_is_request($case) ? 'に開示' : ''; ?>
            ／ <?php echo (int)$document['pages']; ?>ページ<?php echo (int)($document['dropped_pages'] ?? 0) > 0 ? '（封筒など' . (int)$document['dropped_pages'] . 'ページを除く）' : ''; ?> ／ PDF <?php echo gyosei_h(gyosei_bytes_label((int)$document['bytes'])); ?></p>
        <p class="gyosei-actions">
            <a class="button" href="<?php echo gyosei_h($pdfUrl); ?>" download="<?php echo gyosei_h(gyosei_download_name($case, $document)); ?>">PDF をダウンロード</a>
            <a class="button-quiet" href="<?php echo gyosei_h($pdfUrl); ?>" target="_blank" rel="noopener">PDF を開く</a>
        </p>
<?php if ($sourceUrl !== ''): ?>
        <p class="gyosei-meta">公開元: <a href="<?php echo gyosei_h($sourceUrl); ?>" rel="noopener nofollow"><?php echo gyosei_h($sourceUrl); ?></a>（保存後に削除・変更されている場合があります）</p>
<?php endif; ?>
        <p class="note">以下のテキストは画像から自動で読み取ったもの（OCR）で、誤りを含みます。引用する際は PDF の画像で確認してください。黒塗りの部分は含まれません。</p>
    </header>

    <ol class="gyosei-pages">
<?php foreach ($pages as $index => $markdown): $number = $index + 1; ?>
        <li class="gyosei-page-text" id="p<?php echo $number; ?>">
            <div class="gyosei-page-head">
                <h2><?php echo $number; ?>ページ</h2>
                <a href="<?php echo gyosei_h($pdfUrl . '#page=' . $number); ?>" target="_blank" rel="noopener">画像で見る</a>
            </div>
<?php if (trim($markdown) === ''): ?>
            <p class="gyosei-empty">読み取れる文字がありません（ページ全体が黒塗りの場合など）。</p>
<?php else: ?>
            <div class="gyosei-ocr"><?php echo $text['format'] === 'plain' ? gyosei_render_plain($markdown) : gyosei_render_ocr($markdown); ?></div>
<?php endif; ?>
        </li>
<?php endforeach; ?>
    </ol>
<?php if ($pages === []): ?>
    <p class="gyosei-empty">この文書のテキストは準備中です。PDF をご覧ください。</p>
<?php endif; ?>

    <nav class="gyosei-pager" aria-label="同じ案件の他の文書">
<?php if ($previous !== null): ?>
        <a href="<?php echo gyosei_h(gyosei_doc_url($case, $previous)); ?>"><span>前の文書</span><?php echo gyosei_h(gyosei_document_label($previous)); ?></a>
<?php endif; ?>
<?php if ($next !== null): ?>
        <a class="gyosei-pager-next" href="<?php echo gyosei_h(gyosei_doc_url($case, $next)); ?>"><span>次の文書</span><?php echo gyosei_h(gyosei_document_label($next)); ?></a>
<?php endif; ?>
    </nav>

<?php elseif ($case !== null): ?>
<?php
    $groups = [];
    foreach ((array)$case['documents'] as $item) {
        $groups[gyosei_group_heading((string)($item['group'] ?? ''), (string)$item['kind'])][] = $item;
    }
    $totalPages = array_sum(array_map(static fn(array $item): int => (int)$item['pages'], (array)$case['documents']));
    $droppedPages = array_sum(array_map(static fn(array $item): int => (int)($item['dropped_pages'] ?? 0), (array)$case['documents']));
?>
    <nav class="gyosei-trail" aria-label="現在地">
        <a href="/gyosei/">行政文書</a>
        <span aria-hidden="true">›</span>
        <a href="<?php echo gyosei_h(gyosei_area_url(gyosei_case_area($case)['key'])); ?>"><?php echo gyosei_h(gyosei_case_area($case)['name']); ?></a>
    </nav>
    <header class="gyosei-head">
        <p class="gyosei-kind"><?php echo gyosei_h($case['agency']); ?></p>
        <h1><?php echo gyosei_h($case['title']); ?></h1>
<?php if ((string)($case['summary'] ?? '') !== ''): ?>
        <p class="gyosei-summary"><?php echo gyosei_h((string)$case['summary']); ?></p>
<?php endif; ?>
<?php $caseTags = array_values(array_filter((array)($case['tags'] ?? []), static fn($key): bool => isset($tags[(string)$key]))); ?>
<?php if ($caseTags !== []): ?>
        <ul class="gyosei-tags" aria-label="分野">
<?php foreach ($caseTags as $key): ?>
            <li><a href="<?php echo gyosei_h(gyosei_tag_url((string)$key)); ?>"><?php echo gyosei_h($tags[(string)$key]['label']); ?></a></li>
<?php endforeach; ?>
        </ul>
<?php endif; ?>
    </header>

    <dl class="gyosei-facts">
        <div><dt><?php echo gyosei_h(gyosei_date_heading($case)); ?></dt><dd><?php echo gyosei_h(gyosei_date_label((string)($case['requested_on'] ?? ''))); ?></dd></div>
<?php if (gyosei_is_request($case)): ?>
        <div><dt>請求の種類</dt><dd><?php echo gyosei_h((string)(($case['request_kind'] ?? '') !== '' ? $case['request_kind'] : ($case['route'] ?? ''))); ?></dd></div>
        <div><dt>請求先</dt><dd><?php echo gyosei_h((string)(($case['body'] ?? '') !== '' ? $case['body'] : $case['agency'])); ?></dd></div>
<?php else: ?>
        <div><dt>入手経路</dt><dd><?php echo gyosei_h((string)($case['route'] ?? '')); ?></dd></div>
        <div><dt>機関</dt><dd><?php echo gyosei_h((string)(($case['body'] ?? '') !== '' ? $case['body'] : $case['agency'])); ?></dd></div>
<?php endif; ?>
<?php $source = is_array($case['source'] ?? null) ? $case['source'] : []; ?>
<?php if ((string)($source['label'] ?? '') !== ''): ?>
        <div class="gyosei-facts-wide"><dt>出典</dt><dd><?php if (preg_match('#^https://#', (string)($source['url'] ?? ''))): ?><a href="<?php echo gyosei_h((string)$source['url']); ?>" rel="nofollow noopener"><?php echo gyosei_h((string)$source['label']); ?></a><?php else: ?><?php echo gyosei_h((string)$source['label']); ?><?php endif; ?>が公開したもの<?php $posts = array_values(array_filter((array)($source['posts'] ?? []), static fn($post): bool => is_array($post) && preg_match('#^https://#', (string)($post['url'] ?? '')) === 1)); ?><?php if ($posts !== []): ?>（元の投稿: <?php foreach ($posts as $i => $post): ?><?php echo $i > 0 ? '、' : ''; ?><a href="<?php echo gyosei_h((string)$post['url']); ?>" rel="nofollow noopener"><?php echo gyosei_h((string)($post['date'] ?? '') !== '' ? gyosei_date_label((string)$post['date']) : '投稿'); ?></a><?php endforeach; ?>）<?php endif; ?>。</dd></div>
<?php endif; ?>
<?php if ((string)($case['legal_basis'] ?? '') !== ''): ?>
        <div><dt>根拠</dt><dd><?php echo gyosei_h((string)$case['legal_basis']); ?></dd></div>
<?php endif; ?>
<?php if ((string)($case['request_text'] ?? '') !== ''): ?>
        <div class="gyosei-facts-wide"><dt><?php echo gyosei_is_request($case) ? '請求した文書' : '内容'; ?></dt><dd><blockquote><?php echo gyosei_h((string)$case['request_text']); ?></blockquote></dd></div>
<?php endif; ?>
    </dl>

<?php if ((array)($case['decisions'] ?? []) !== []): ?>
    <section class="gyosei-section">
        <h2>決定</h2>
        <div class="table-scroll">
            <table class="gyosei-table gyosei-decisions">
                <thead><tr><th scope="col">日付</th><th scope="col">番号</th><th scope="col">結果</th><th scope="col">不開示の部分</th></tr></thead>
                <tbody>
<?php foreach ((array)$case['decisions'] as $decision): ?>
                    <tr>
                        <td class="nowrap"><?php echo gyosei_h(gyosei_date_label((string)($decision['date'] ?? ''))); ?></td>
                        <td class="nowrap"><?php echo gyosei_h((string)($decision['number'] ?? '')); ?></td>
                        <td class="nowrap gyosei-decision-result"><?php echo gyosei_h((string)($decision['result'] ?? '')); ?></td>
                        <td class="gyosei-decision-reason"><?php echo gyosei_h((string)($decision['withheld_reason'] ?? '')); ?></td>
                    </tr>
<?php endforeach; ?>
                </tbody>
            </table>
        </div>
    </section>
<?php endif; ?>

    <section class="gyosei-section">
        <h2>文書</h2>
        <p class="note"><?php echo count((array)$case['documents']); ?>件・<?php echo $totalPages; ?>ページ。「読む」でページごとのテキストと画像を、「PDF」で画像の PDF を表示します。</p>
<?php foreach ($groups as $kind => $items): ?>
        <h3><?php echo gyosei_h($kind); ?></h3>
        <ul class="gyosei-docs">
<?php foreach ($items as $item): ?>
            <li>
                <a class="gyosei-doc-title" href="<?php echo gyosei_h(gyosei_doc_url($case, $item)); ?>"><?php echo gyosei_h(gyosei_document_label($item)); ?></a>
                <span class="gyosei-doc-meta"><?php echo (int)$item['pages']; ?>ページ ／ <?php echo gyosei_h(gyosei_bytes_label((int)$item['bytes'])); ?></span>
                <span class="gyosei-doc-links">
                    <a href="<?php echo gyosei_h(gyosei_doc_url($case, $item)); ?>">読む</a>
                    <a href="<?php echo gyosei_h(gyosei_pdf_url($case, $item)); ?>" target="_blank" rel="noopener">PDF</a>
                </span>
            </li>
<?php endforeach; ?>
        </ul>
<?php endforeach; ?>
    </section>

    <section class="gyosei-section">
        <h2>掲載方法</h2>
        <ul class="gyosei-notes">
<?php if (gyosei_is_request($case)): ?>
            <li>PDF は、交付された文書の各ページを画像化して作成しました。黒塗りは交付時のものです。</li>
            <li>請求書・決定通知・送付状など、請求者宛ての手続き書類は掲載していません。決定の内容は上の「決定」にまとめています。</li>
<?php elseif (($case['route'] ?? '') === 'ウェブ'): ?>
            <li>ウェブで公開されていた文書を保存し、各ページを画像化しました。公開元のアドレスは文書のページに記載しています。</li>
<?php else: ?>
            <li>PDF は、入手した文書の各ページを画像化して作成しました。</li>
<?php endif; ?>
<?php if (!empty($case['publish_procedural'])): ?>
            <li>請求書・決定通知などの手続き書類も、請求者が公開したとおりに掲載しています。</li>
<?php endif; ?>
<?php if ($droppedPages > 0): ?>
            <li>文書に綴じ込まれていた封筒・送付状・納付書など、請求者宛てのページ（<?php echo $droppedPages; ?>ページ）は除いています。</li>
<?php endif; ?>
            <li>テキストは画像から自動で読み取ったもの（OCR）で、誤りを含みます。</li>
<?php foreach ((array)($case['omitted'] ?? []) as $omitted): ?>
            <li>「<?php echo gyosei_h((string)$omitted['name']); ?>」は掲載していません。<?php echo gyosei_h((string)$omitted['reason']); ?>。</li>
<?php endforeach; ?>
        </ul>
    </section>

<?php elseif ($area !== null): ?>
<?php $agencies = gyosei_agency_years($area['cases']); ?>
    <nav class="gyosei-trail" aria-label="現在地"><a href="/gyosei/">行政文書</a></nav>
    <header class="gyosei-head">
        <h1><?php echo gyosei_h(gyosei_area_title($area)); ?></h1>
        <p class="gyosei-meta"><?php echo gyosei_h(gyosei_count_label($area['cases'])); ?></p>
    </header>
<?php if (preg_match('/^\d{2}$/', (string)$area['key']) === 1): ?>
<?php echo gyosei_render_search_box((string)$area['key'], (string)$area['name']); ?>
<?php endif; ?>
<?php if (count($agencies) > 1): ?>
    <nav class="gyosei-jump" aria-label="団体">
        <ul>
<?php foreach ($agencies as $index => $agency): ?>
            <li><a href="#a<?php echo $index; ?>"><?php echo gyosei_h($agency['name']); ?><span><?php echo $agency['count']; ?></span></a></li>
<?php endforeach; ?>
        </ul>
    </nav>
<?php endif; ?>
<?php foreach ($agencies as $index => $agency): ?>
    <section class="gyosei-section gyosei-group" id="a<?php echo $index; ?>">
        <h2><?php echo gyosei_h($agency['name']); ?></h2>
<?php
    // 件数の多い団体だけ年で区切る（1〜2 件の団体に年の見出しを付けても読みにくいだけ）。
    $byYear = $agency['count'] >= GYOSEI_YEAR_HEADINGS_FROM && count($agency['years']) > 1;
    $blocks = $byYear ? $agency['years'] : [['year' => '', 'cases' => array_merge(...array_column($agency['years'], 'cases'))]];
?>
<?php foreach ($blocks as $block): ?>
<?php if ($byYear): ?>
        <h3><?php echo $block['year'] !== '' ? gyosei_h($block['year']) . '年' : '年不明'; ?></h3>
<?php endif; ?>
        <ul class="gyosei-cases gyosei-cases-plain">
<?php foreach ($block['cases'] as $item): ?>
<?php echo gyosei_render_case_item($item, false); ?>
<?php endforeach; ?>
        </ul>
<?php endforeach; ?>
    </section>
<?php endforeach; ?>

<?php elseif ($tagCases !== []): ?>
<?php $tagAreas = gyosei_case_groups($tagCases); ?>
    <nav class="gyosei-trail" aria-label="現在地"><a href="/gyosei/">行政文書</a></nav>
    <header class="gyosei-head">
        <p class="gyosei-kind">分野</p>
        <h1><?php echo gyosei_h($tag['label']); ?></h1>
        <p class="gyosei-summary"><?php echo gyosei_h($tag['description']); ?></p>
        <p class="gyosei-meta"><?php echo gyosei_h(gyosei_count_label($tagCases)); ?></p>
    </header>
<?php echo gyosei_render_tag_nav($tags, gyosei_tag_counts($cases, $tags), $tagKey, '    '); ?>
    <p class="note"><?php echo GYOSEI_TAG_NOTE; ?></p>
<?php foreach ($tagAreas as $tagArea): ?>
    <section class="gyosei-section gyosei-group">
        <h2><a href="<?php echo gyosei_h(gyosei_area_url($tagArea['key'])); ?>"><?php echo gyosei_h(gyosei_area_title($tagArea)); ?></a></h2>
        <ul class="gyosei-cases">
<?php foreach ($tagArea['cases'] as $item): ?>
<?php echo gyosei_render_case_item($item, true); ?>
<?php endforeach; ?>
        </ul>
    </section>
<?php endforeach; ?>

<?php elseif ($yearCases !== []): ?>
<?php $yearAreas = gyosei_case_groups($yearCases); ?>
    <nav class="gyosei-trail" aria-label="現在地"><a href="/gyosei/">行政文書</a></nav>
    <header class="gyosei-head">
        <h1><?php echo gyosei_h($yearKey); ?>年</h1>
        <p class="gyosei-summary">請求した日（ウェブで保存したものは保存日、その他は入手日）が<?php echo gyosei_h($yearKey); ?>年の文書です。</p>
        <p class="gyosei-meta"><?php echo gyosei_h(gyosei_count_label($yearCases)); ?></p>
    </header>
    <nav class="gyosei-jump" aria-label="年">
        <ul>
<?php foreach (gyosei_year_counts($cases) as $year => $count): ?>
            <li><a href="<?php echo gyosei_h(gyosei_year_url((string)$year)); ?>"<?php echo (string)$year === $yearKey ? ' aria-current="page"' : ''; ?>><?php echo gyosei_h((string)$year); ?><span><?php echo $count; ?></span></a></li>
<?php endforeach; ?>
        </ul>
    </nav>
<?php foreach ($yearAreas as $yearArea): ?>
    <section class="gyosei-section gyosei-group">
        <h2><a href="<?php echo gyosei_h(gyosei_area_url($yearArea['key'])); ?>"><?php echo gyosei_h(gyosei_area_title($yearArea)); ?></a></h2>
        <ul class="gyosei-cases">
<?php foreach ($yearArea['cases'] as $item): ?>
<?php echo gyosei_render_case_item($item, true); ?>
<?php endforeach; ?>
        </ul>
    </section>
<?php endforeach; ?>

<?php else: ?>
    <header class="gyosei-head">
        <h1>行政文書</h1>
        <p class="gyosei-summary">情報公開請求などで入手した国と自治体の行政文書を、PDF の画像と読み取ったテキストで公開しています。</p>
        <p class="gyosei-meta">国連の人権機関が公表した日本に関する文書（総括所見・政府報告・UPR の勧告など）は<a href="/un/">国連の人権文書</a>に掲載しています。</p>
<?php if ($cases !== []): ?>
        <p class="gyosei-meta"><?php echo gyosei_h(gyosei_count_label($cases)); ?></p>
<?php endif; ?>
    </header>
<?php if ($cases !== []): ?>
<?php echo gyosei_render_search_box(); ?>
<?php endif; ?>
<?php $postToken = gyosei_post_token(); ?>
<?php if ($postToken !== null): ?>
    <?php echo gyosei_post_assets(); ?>
    <div class="gyosei-entry-post"><?php echo gyosei_post_render($postToken, ['prefix' => 'entry-post', 'heading_class' => 'gyosei-post-head']); ?></div>
<?php endif; ?>
<?php if ($cases === []): ?>
    <p class="gyosei-empty">掲載している文書はありません。</p>
<?php else: ?>
    <section class="gyosei-section">
        <h2>地域別</h2>
        <nav class="gyosei-jump" aria-label="国・都道府県">
            <ul>
<?php foreach ($areas as $item): ?>
                <li><a href="<?php echo gyosei_h(gyosei_area_url($item['key'])); ?>"><?php echo gyosei_h($item['name']); ?><span><?php echo count($item['cases']); ?></span></a></li>
<?php endforeach; ?>
            </ul>
        </nav>
    </section>
<?php $tagCounts = gyosei_tag_counts($cases, $tags); ?>
<?php if ($tagCounts !== []): ?>
    <section class="gyosei-section">
        <h2>分野別</h2>
        <p class="note"><?php echo GYOSEI_TAG_NOTE; ?></p>
<?php echo gyosei_render_tag_nav($tags, $tagCounts, '', '        '); ?>
    </section>
<?php endif; ?>
    <section class="gyosei-section">
        <h2>年別</h2>
        <p class="note">請求した年（ウェブで保存したものは保存した年、その他は入手した年）で分類しています。</p>
        <nav class="gyosei-jump" aria-label="年">
            <ul>
<?php foreach (gyosei_year_counts($cases) as $year => $count): ?>
                <li><a href="<?php echo gyosei_h(gyosei_year_url((string)$year)); ?>"><?php echo gyosei_h((string)$year); ?><span><?php echo $count; ?></span></a></li>
<?php endforeach; ?>
            </ul>
        </nav>
    </section>
    <section class="gyosei-section">
        <h2>新着の文書</h2>
        <ul class="gyosei-cases">
<?php foreach (array_slice($cases, 0, GYOSEI_LATEST_COUNT) as $item): ?>
<?php echo gyosei_render_case_item($item, true); ?>
<?php endforeach; ?>
        </ul>
    </section>
<?php endif; ?>
<?php endif; ?>
</main>

<?php echo site_render_footer(); ?>
</body>
</html>
