<?php
declare(strict_types=1);

// 行政文書（情報公開請求などで得た文書）の置き場。
//   /gyosei/                     案件の一覧
//   /gyosei/?case=<id>           案件（請求の中身・決定・文書の一覧）
//   /gyosei/?case=<id>&doc=<nn>  文書の文字起こし（頁ごと）と PDF
// 決まりは doc/gyosei.md。まだナビにもトップにも出さず、検索エンジンにも載せない（GYOSEI_NOINDEX）。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei.php';

const GYOSEI_NOINDEX = true;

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

$caseId = trim((string)($_GET['case'] ?? ''));
$docId = trim((string)($_GET['doc'] ?? ''));
$case = $caseId !== '' ? gyosei_case($caseId) : null;
$document = $case !== null && $docId !== '' ? gyosei_document($case, $docId) : null;
$notFound = ($caseId !== '' && $case === null) || ($docId !== '' && $document === null);
if ($notFound) {
    http_response_code(404);
}

if ($notFound) {
    $title = '見つかりません｜行政文書｜自治体マップ';
    $description = 'お探しの行政文書は見つかりませんでした。';
    $canonical = '/gyosei/';
} elseif ($document !== null) {
    $title = gyosei_document_label($document) . '｜' . $case['agency'] . ' ' . $case['title'] . '｜行政文書｜自治体マップ';
    $description = $case['agency'] . 'の「' . $case['title'] . '」の' . $document['kind'] . '（' . $document['pages'] . '頁）の画像と文字。';
    $canonical = gyosei_doc_url($case, $document);
} elseif ($case !== null) {
    $title = $case['agency'] . ' ' . $case['title'] . '｜行政文書｜自治体マップ';
    $description = gyosei_case_description($case);
    $canonical = gyosei_case_url($case);
} else {
    $title = '行政文書｜自治体マップ';
    $description = '情報公開請求などで手に入れた国と自治体の行政文書を、PDF と文字で読めるようにしています。';
    $canonical = '/gyosei/';
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo gyosei_h($title); ?></title>
    <?php if (GYOSEI_NOINDEX): ?><meta name="robots" content="noindex, nofollow">
    <?php endif; ?>
<?php echo site_render_page_meta($title, $description, $canonical); ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo gyosei_h(site_asset_url('gyosei/gyosei.css')); ?>">
</head>
<body>
<?php echo site_render_header(''); ?>

<main id="main" class="gyosei-page">
<?php if ($notFound): ?>
    <nav class="gyosei-trail" aria-label="現在地"><a href="/gyosei/">行政文書</a></nav>
    <h1>見つかりません</h1>
    <p>この文書は置いていないか、場所が変わりました。<a href="/gyosei/">行政文書の一覧</a>から探してください。</p>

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
        <a href="<?php echo gyosei_h(gyosei_case_url($case)); ?>"><?php echo gyosei_h($case['agency'] . ' ' . $case['title']); ?></a>
    </nav>
    <header class="gyosei-head">
        <p class="gyosei-kind"><?php echo gyosei_h($document['kind']); ?></p>
        <h1><?php echo gyosei_h(gyosei_document_label($document)); ?></h1>
        <p class="gyosei-meta"><?php echo gyosei_h(gyosei_date_label((string)$document['date'])); ?><?php echo $document['kind'] === '開示文書' && gyosei_is_request($case) ? 'に開示' : ''; ?>
            ／ <?php echo (int)$document['pages']; ?>頁<?php echo (int)($document['dropped_pages'] ?? 0) > 0 ? '（封筒など' . (int)$document['dropped_pages'] . '頁を抜いた）' : ''; ?> ／ PDF <?php echo gyosei_h(gyosei_bytes_label((int)$document['bytes'])); ?></p>
        <p class="gyosei-actions">
            <a class="button" href="<?php echo gyosei_h($pdfUrl); ?>" download="<?php echo gyosei_h(gyosei_download_name($case, $document)); ?>">PDF を保存する</a>
            <a class="button-quiet" href="<?php echo gyosei_h($pdfUrl); ?>" target="_blank" rel="noopener">PDF を開く</a>
        </p>
<?php if ($sourceUrl !== ''): ?>
        <p class="gyosei-meta">元の場所: <a href="<?php echo gyosei_h($sourceUrl); ?>" rel="noopener nofollow"><?php echo gyosei_h($sourceUrl); ?></a>（保存した後に消えたり変わったりしていることがあります）</p>
<?php endif; ?>
        <p class="note">下の文字は画像から機械で読み取ったもので、誤りがあります。引くときは PDF の画像で確かめてください。黒塗りの部分は読んでいません。</p>
    </header>

    <ol class="gyosei-pages">
<?php foreach ($pages as $index => $markdown): $number = $index + 1; ?>
        <li class="gyosei-page-text" id="p<?php echo $number; ?>">
            <div class="gyosei-page-head">
                <h2><?php echo $number; ?>頁</h2>
                <a href="<?php echo gyosei_h($pdfUrl . '#page=' . $number); ?>" target="_blank" rel="noopener">画像で見る</a>
            </div>
<?php if (trim($markdown) === ''): ?>
            <p class="gyosei-empty">読み取れる文字がありません（頁の全体が黒塗りのものなど）。</p>
<?php else: ?>
            <div class="gyosei-ocr"><?php echo $text['format'] === 'plain' ? gyosei_render_plain($markdown) : gyosei_render_ocr($markdown); ?></div>
<?php endif; ?>
        </li>
<?php endforeach; ?>
    </ol>
<?php if ($pages === []): ?>
    <p class="gyosei-empty">この文書の文字はまだ読み取っていません。PDF で読んでください。</p>
<?php endif; ?>

    <nav class="gyosei-pager" aria-label="同じ案件のほかの文書">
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
    <nav class="gyosei-trail" aria-label="現在地"><a href="/gyosei/">行政文書</a></nav>
    <header class="gyosei-head">
        <p class="gyosei-kind"><?php echo gyosei_h($case['agency']); ?></p>
        <h1><?php echo gyosei_h($case['title']); ?></h1>
<?php if ((string)($case['summary'] ?? '') !== ''): ?>
        <p class="gyosei-summary"><?php echo gyosei_h((string)$case['summary']); ?></p>
<?php endif; ?>
    </header>

    <dl class="gyosei-facts">
        <div><dt><?php echo gyosei_h(gyosei_date_heading($case)); ?></dt><dd><?php echo gyosei_h(gyosei_date_label((string)($case['requested_on'] ?? ''))); ?></dd></div>
<?php if (gyosei_is_request($case)): ?>
        <div><dt>請求の種類</dt><dd><?php echo gyosei_h((string)(($case['request_kind'] ?? '') !== '' ? $case['request_kind'] : ($case['route'] ?? ''))); ?></dd></div>
        <div><dt>請求先</dt><dd><?php echo gyosei_h((string)(($case['body'] ?? '') !== '' ? $case['body'] : $case['agency'])); ?></dd></div>
<?php else: ?>
        <div><dt>手に入れた経路</dt><dd><?php echo gyosei_h((string)($case['route'] ?? '')); ?></dd></div>
        <div><dt>機関</dt><dd><?php echo gyosei_h((string)(($case['body'] ?? '') !== '' ? $case['body'] : $case['agency'])); ?></dd></div>
<?php endif; ?>
<?php if ((string)($case['legal_basis'] ?? '') !== ''): ?>
        <div><dt>根拠</dt><dd><?php echo gyosei_h((string)$case['legal_basis']); ?></dd></div>
<?php endif; ?>
<?php if ((string)($case['request_text'] ?? '') !== ''): ?>
        <div class="gyosei-facts-wide"><dt><?php echo gyosei_is_request($case) ? '請求した文書' : '中身'; ?></dt><dd><blockquote><?php echo gyosei_h((string)$case['request_text']); ?></blockquote></dd></div>
<?php endif; ?>
    </dl>

<?php if ((array)($case['decisions'] ?? []) !== []): ?>
    <section class="gyosei-section">
        <h2>決定</h2>
        <div class="table-scroll">
            <table class="gyosei-table">
                <thead><tr><th scope="col">日付</th><th scope="col">番号</th><th scope="col">結果</th><th scope="col">出さなかった部分</th></tr></thead>
                <tbody>
<?php foreach ((array)$case['decisions'] as $decision): ?>
                    <tr>
                        <td class="nowrap"><?php echo gyosei_h(gyosei_date_label((string)($decision['date'] ?? ''))); ?></td>
                        <td class="nowrap"><?php echo gyosei_h((string)($decision['number'] ?? '')); ?></td>
                        <td class="nowrap"><?php echo gyosei_h((string)($decision['result'] ?? '')); ?></td>
                        <td><?php echo gyosei_h((string)($decision['withheld_reason'] ?? '')); ?></td>
                    </tr>
<?php endforeach; ?>
                </tbody>
            </table>
        </div>
    </section>
<?php endif; ?>

    <section class="gyosei-section">
        <h2>文書</h2>
        <p class="note"><?php echo count((array)$case['documents']); ?>件・<?php echo $totalPages; ?>頁。「読む」で頁ごとの文字と画像、「PDF」で画像の PDF を開きます。</p>
<?php foreach ($groups as $kind => $items): ?>
        <h3><?php echo gyosei_h($kind); ?></h3>
        <ul class="gyosei-docs">
<?php foreach ($items as $item): ?>
            <li>
                <a class="gyosei-doc-title" href="<?php echo gyosei_h(gyosei_doc_url($case, $item)); ?>"><?php echo gyosei_h(gyosei_document_label($item)); ?></a>
                <span class="gyosei-doc-meta"><?php echo (int)$item['pages']; ?>頁 ／ <?php echo gyosei_h(gyosei_bytes_label((int)$item['bytes'])); ?></span>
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
        <h2>載せ方</h2>
        <ul class="gyosei-notes">
<?php if (gyosei_is_request($case)): ?>
            <li>PDF は、交付された文書の各頁を画像にして作り直したものです。黒塗りは交付されたときのままです。</li>
            <li>請求書・決定通知・送付状など、請求者あての手続きの書面は載せていません。決定の中身は上の「決定」にまとめています。</li>
<?php elseif (($case['route'] ?? '') === 'ウェブ'): ?>
            <li>ウェブで公開されていた文書を保存し、各頁を画像にして作り直したものです。元の場所は文書の頁にあります。</li>
<?php else: ?>
            <li>PDF は、手に入れた文書の各頁を画像にして作り直したものです。</li>
<?php endif; ?>
<?php if ($droppedPages > 0): ?>
            <li>文書と一緒に綴じられていた封筒・送付状・納付書など、請求者あての頁（<?php echo $droppedPages; ?>頁）は抜いています。</li>
<?php endif; ?>
            <li>文字は画像から機械で読み取ったもので、誤りがあります。</li>
<?php foreach ((array)($case['omitted'] ?? []) as $omitted): ?>
            <li>「<?php echo gyosei_h((string)$omitted['name']); ?>」は載せていません。<?php echo gyosei_h((string)$omitted['reason']); ?>。</li>
<?php endforeach; ?>
        </ul>
    </section>

<?php else: ?>
<?php
    $cases = gyosei_cases();
    $caseGroups = gyosei_case_groups($cases);
    $allDocuments = array_sum(array_map(static fn(array $item): int => (int)($item['documents'] ?? 0), $cases));
    $allPages = array_sum(array_map(static fn(array $item): int => (int)($item['pages'] ?? 0), $cases));
?>
    <header class="gyosei-head">
        <h1>行政文書</h1>
        <p class="gyosei-summary">情報公開請求などで手に入れた国と自治体の行政文書を置いています。PDF の画像と、頁ごとに読み取った文字で読めます。</p>
<?php if ($cases !== []): ?>
        <p class="gyosei-meta"><?php echo number_format(count($cases)); ?>件の請求など・文書<?php echo number_format($allDocuments); ?>件・<?php echo number_format($allPages); ?>頁</p>
<?php endif; ?>
    </header>
<?php if ($cases === []): ?>
    <p class="gyosei-empty">まだ文書を置いていません。</p>
<?php else: ?>
<?php if (count($caseGroups) > 1): ?>
    <nav class="gyosei-jump" aria-label="国・都道府県">
        <ul>
<?php foreach ($caseGroups as $index => $group): ?>
            <li><a href="#g<?php echo $index; ?>"><?php echo gyosei_h($group['name']); ?><span><?php echo count($group['cases']); ?></span></a></li>
<?php endforeach; ?>
        </ul>
    </nav>
<?php endif; ?>
<?php foreach ($caseGroups as $index => $group): ?>
    <section class="gyosei-section gyosei-group" id="g<?php echo $index; ?>">
        <h2><?php echo gyosei_h($group['name']); ?></h2>
        <ul class="gyosei-cases">
<?php foreach ($group['cases'] as $item): ?>
            <li>
                <span class="gyosei-case-agency"><?php echo gyosei_h((string)(($item['subgroup'] ?? '') !== '' ? $item['subgroup'] : $item['agency'])); ?></span>
                <a class="gyosei-case-title" href="<?php echo gyosei_h(gyosei_case_url($item)); ?>"><?php echo gyosei_h((string)$item['title']); ?></a>
                <span class="gyosei-meta"><?php echo gyosei_h(gyosei_date_label((string)($item['requested_on'] ?? ''))); ?> ／ <?php echo (int)($item['documents'] ?? 0); ?>件・<?php echo (int)($item['pages'] ?? 0); ?>頁</span>
<?php if ((string)($item['summary'] ?? '') !== ''): ?>
                <p class="gyosei-case-summary"><?php echo gyosei_h((string)$item['summary']); ?></p>
<?php endif; ?>
            </li>
<?php endforeach; ?>
        </ul>
    </section>
<?php endforeach; ?>
<?php endif; ?>
<?php endif; ?>
</main>

<?php echo site_render_footer(); ?>
</body>
</html>
