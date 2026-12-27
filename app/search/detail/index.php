<?php
declare(strict_types=1);

require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'opensearch_search.php';
require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'hyoka_display.php';

// 取り込んだ原典の URL をそのまま href に入れない。http(s) だけ通す。
function search_detail_safe_url(string $value): string
{
    $value = trim($value);
    return preg_match('#^https?://#i', $value) === 1 ? $value : '';
}

function search_detail_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function search_detail_asset_url(string $relativePath): string
{
    $normalized = trim(str_replace('\\', '/', $relativePath), '/');
    $publicPath = '/search/assets/' . $normalized;
    $diskPath = dirname(__DIR__) . DIRECTORY_SEPARATOR . 'assets' . DIRECTORY_SEPARATOR
        . str_replace('/', DIRECTORY_SEPARATOR, $normalized);
    $version = is_file($diskPath) ? (string)filemtime($diskPath) : '';
    return $version !== '' ? $publicPath . '?v=' . rawurlencode($version) : $publicPath;
}

function search_detail_display_date(array $document): string
{
    if (($document['doc_type'] ?? '') === 'hyoka') {
        return '';
    }
    foreach (['held_on', 'promulgated_on', 'sort_date', 'updated_at'] as $key) {
        $value = trim((string)($document[$key] ?? ''));
        if ($value !== '') {
            return $value;
        }
    }
    return '';
}

// 値が配列で来ても Warning を出さないよう、文字列だけを受ける部品で読む。
$id = miyabe_search_request_string('id');
$docType = miyabe_search_normalize_doc_type(miyabe_search_request_string('doc_type', miyabe_search_request_string('type', 'minutes')));
$query = miyabe_search_request_string('q');
$document = null;
$error = '';

try {
    $document = miyabe_search_fetch_detail_document($id, $docType);
    if ($document === null) {
        http_response_code($id === '' ? 422 : 404);
        $error = $id === '' ? '詳細表示に必要な ID がありません。' : '文書が見つかりませんでした。';
    }
} catch (MiyabeOpenSearchException $exception) {
    error_log('[search/detail] ' . $exception->getMessage());
    http_response_code($exception->httpStatus);
    $error = '検索システムに接続できませんでした。時間をおいてもう一度お試しください。';
} catch (Throwable $exception) {
    error_log('[search/detail] ' . $exception->getMessage());
    http_response_code(500);
    $error = '文書を読み込めませんでした。';
}

// 重なりとしてまとめた会議録の古い番号なら、残した方の頁へ移す。検索エンジンにも移転先が伝わる。
$currentId = (string)($document['id'] ?? '');
if ($docType === 'minutes' && $currentId !== '' && $currentId !== trim($id)) {
    header('Location: /search/detail/?' . http_build_query(array_filter([
        'id' => $currentId,
        'doc_type' => 'minutes',
        'q' => $query,
    ], static fn(string $value): bool => $value !== '')), true, 301);
    exit;
}

// ID の頭（hyoka: など）で引いた種別を使う。doc_type を付け忘れた URL でも事務事業評価の欄を出す。
if (is_array($document) && isset($document['doc_type'])) {
    $docType = miyabe_search_normalize_doc_type((string)$document['doc_type']);
}
$title = trim((string)($document['title'] ?? ($docType === 'hyoka' ? '事務事業評価詳細' : '会議録詳細')));
$sourceUrl = search_detail_safe_url((string)($document['source_url'] ?? ''));
$sourcePageUrl = search_detail_safe_url((string)($document['source_page_url'] ?? ''));
$sourcePageLink = $docType === 'hyoka' ? search_detail_safe_url((string)($document['source_page_link'] ?? '')) : '';
$sourceLink = $sourcePageLink !== '' ? $sourcePageLink : $sourceUrl;
$pageNumber = $docType === 'hyoka' ? (int)($document['page'] ?? 0) : 0;
// 事業のシートが何頁にもわたるとき（索引の page_end）、「21〜22頁」と出す。
$pageEnd = $docType === 'hyoka' ? max($pageNumber, (int)($document['page_end'] ?? 0)) : 0;
$pageLabel = $pageNumber > 0 ? ($pageEnd > $pageNumber ? $pageNumber . '〜' . $pageEnd . 'ページ' : $pageNumber . 'ページ') : '';
$hyokaKindLabels = [
    'project_evaluation' => '事務事業評価',
    'policy_evaluation' => '施策・政策評価',
    'external_review' => '外部評価',
    'overview' => '概要・一覧',
];
$yearLabel = trim((string)($document['year_label'] ?? ''));
if ($docType === 'hyoka' && $yearLabel === '') {
    $yearLabel = !empty($document['fiscal_year']) ? (string)$document['fiscal_year'] . '年度' : '年度不明';
}
$meta = array_values(array_filter([
    trim((string)($document['pref_name'] ?? '')),
    trim((string)($document['municipality_name'] ?? '')),
    trim((string)($document['assembly_name'] ?? '')),
    trim((string)($document['meeting_name'] ?? '')),
    $yearLabel,
    search_detail_display_date($document ?? []),
    $docType === 'hyoka' ? ($hyokaKindLabels[(string)($document['kind'] ?? '')] ?? '') : '',
    $docType === 'hyoka' ? ($pageNumber > 0 ? $pageLabel : 'ページ区切りなし（文書全体）') : '',
], static fn(string $value): bool => $value !== ''));

$docTypeLabel = match ($docType) { 'reiki' => '例規', 'hyoka' => '事務事業評価', default => '会議録' };
$docTypeBadge = match ($docType) { 'reiki' => '例規集', 'hyoka' => '事務事業評価', default => '会議録' };
$placeParts = array_values(array_unique(array_filter([
    trim((string)($document['pref_name'] ?? '')),
    trim((string)($document['municipality_name'] ?? '')),
], static fn(string $value): bool => $value !== '')));
$placeLabel = implode(' ', $placeParts);
$metaWithPlace = $meta;
$meta = array_values(array_filter($meta, static fn(string $value): bool => !in_array($value, $placeParts, true) && $value !== $title));
$backUrl = '/search/?' . http_build_query(array_filter([
    'q' => $query,
    'doc_type' => $docType,
], static fn(string $value): bool => $value !== ''));
$bodyLabel = $pageNumber > 0 ? $pageLabel . 'の本文' : '全文';
// 抽出済みの自治体の文書だけ、事業ごとの欄を先に出す。本文は PDF の文字の並びのままで読みにくい。
$hyokaDisplay = ($docType === 'hyoka' && $document !== null) ? miyabe_hyoka_display_document($id) : ['records' => [], 'source_url' => ''];
$hyokaRecords = $hyokaDisplay['records'];
$hyokaRecordSource = $sourceUrl !== '' ? $sourceUrl : $hyokaDisplay['source_url'];
$hyokaLazy = count($hyokaRecords) > MIYABE_HYOKA_INLINE_RECORDS;
$hyokaHasSheet = $docType === 'hyoka' && $document !== null && miyabe_hyoka_display_sheet_path($id) !== null;

$boot = [
    'query' => $query,
    'document' => $document,
    'error' => $error,
];
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo search_detail_h($title); ?>｜自治体マップ</title>
    <?php if ($document !== null): ?>
        <?php echo site_render_page_meta(
            $title . '｜自治体マップ',
            ($metaWithPlace !== [] ? implode('・', $metaWithPlace) . 'の' : '') . $docTypeLabel . '「' . $title . '」の' . $bodyLabel . 'を掲載しています。原典へのリンク付き。',
            '/search/detail/?id=' . rawurlencode($id) . '&doc_type=' . rawurlencode($docType)
        ); ?>
    <?php else: ?>
        <meta name="robots" content="noindex">
    <?php endif; ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo search_detail_h(search_detail_asset_url('css/search.css')); ?>">
</head>
<body class="detail-page" data-doc="<?php echo search_detail_h($docType); ?>">
<?php echo site_render_header('search'); ?>

    <main id="main" class="detail-layout">
        <?php /* 検索の結果から来た人は「戻る」で同じ結果に戻れる（detail.js）。直接来た人には検索の画面への入口になる。 */ ?>
        <a class="detail-back" href="<?php echo search_detail_h($backUrl); ?>" data-detail-back>検索結果に戻る</a>
        <?php if ($error !== ''): ?>
            <div class="message is-error"><?php echo search_detail_h($error); ?></div>
        <?php else: ?>
            <section class="detail-head">
                <div class="detail-head-top">
                    <span class="doc-badge"><?php echo search_detail_h($docTypeBadge); ?></span>
                    <?php if ($placeLabel !== ''): ?><strong><?php echo search_detail_h($placeLabel); ?></strong><?php endif; ?>
                </div>
                <h1><?php echo search_detail_h($title); ?></h1>
                <?php if ($meta !== []): ?>
                    <div class="detail-meta">
                        <?php foreach ($meta as $value): ?>
                            <span><?php echo search_detail_h($value); ?></span>
                        <?php endforeach; ?>
                    </div>
                <?php endif; ?>
                <?php if ($sourceLink !== ''): ?>
                    <div class="detail-actions">
                        <a class="result-link is-main" href="<?php echo search_detail_h($sourceLink); ?>" target="_blank" rel="noopener noreferrer"><?php echo $docType === 'hyoka' && $pageNumber > 0 ? '自治体のサイトで見る（' . search_detail_h($pageLabel) . '）' : '自治体のサイトで見る'; ?></a>
                    </div>
                <?php endif; ?>
                <?php if ($docType === 'hyoka' && ($document['status'] ?? '') === 'gone'): ?>
                    <p class="message">この文書は公開元のページに掲載されていません。最後に取得した本文を表示しています。</p>
                <?php endif; ?>
                <?php if ($docType === 'reiki' && ($document['source_withdrawn_on'] ?? '') !== ''): ?>
                    <p class="message"><?php echo search_detail_h(reiki_withdrawn_notice((string)$document['source_withdrawn_on'])); ?></p>
                <?php endif; ?>
                <?php if ($docType === 'hyoka' && $pageNumber === 0): ?>
                    <p>保存済みの本文にページ区切りがないため、文書全体を表示しています。</p>
                <?php endif; ?>
                <?php if ($docType === 'hyoka' && $sourcePageUrl !== ''): ?>
                    <p><a href="<?php echo search_detail_h($sourcePageUrl); ?>" target="_blank" rel="noopener noreferrer">文書の掲載ページ</a></p>
                <?php endif; ?>
                <?php if ($hyokaRecords !== []): ?>
                    <nav class="detail-toc" aria-label="このページの目次">
                        <a href="#hyoka-records">事業の一覧（<?php echo number_format(count($hyokaRecords)); ?>件）</a>
                        <a href="#detail-text">本文（原典から抽出したテキスト）</a>
                    </nav>
                <?php elseif ($docType === 'hyoka'): ?>
                    <p class="detail-note">この文書は事業ごとのデータ化が済んでいないため、原典から抽出したテキストをそのまま表示しています。表の並びが崩れている場合があります。</p>
                <?php endif; ?>
            </section>

            <?php if ($hyokaRecords !== []): ?>
                <section class="hyoka-records" id="hyoka-records" aria-labelledby="hyoka-records-title"<?php echo $hyokaLazy ? ' data-detail-id="' . search_detail_h($id) . '"' : ''; ?>>
                    <div class="hyoka-records-head">
                        <h2 id="hyoka-records-title">この文書の事業<span class="hyoka-records-total"><?php echo number_format(count($hyokaRecords)); ?>件</span></h2>
                        <?php if (array_filter($hyokaRecords, 'miyabe_hyoka_display_is_form') !== []): ?>
                        <p class="hyoka-records-note">原典の表を、この自治体の様式に対応したプログラムで転記したデータです。プログラムは AI（OpenAI の Codex）で作成し、検算と原典の見本による確認を行いました。転記した文字は原典の該当欄と自動照合し、金額は合計と内訳を検算しています。人による確認は行っていないため、数字や表現は各事業の「原典」のページで確認してください。</p>
                        <?php elseif (array_filter($hyokaRecords, 'miyabe_hyoka_display_is_ai') !== []): ?>
                        <p class="hyoka-records-note">原典の表を AI（<?php echo search_detail_h(miyabe_hyoka_display_ai_model_label($hyokaRecords)); ?>）が転記したデータです。転記した文字は原典と自動照合し、一致しない値は表示していませんが、人による確認は行っていません。項目名は原典のとおりで、欄内の改行は省いています。数字や表現は、各事業の「原典」のページで確認してください。</p>
                        <?php else: ?>
                        <p class="hyoka-records-note">原典の表からプログラムで転記したデータです。人による確認は行っていません。項目名は原典のとおりで、欄内の改行は省いています。数字や表現は、各事業の「原典」のページで確認してください。</p>
                        <?php endif; ?>
                        <?php if (count($hyokaRecords) > 5): ?>
                            <label class="field hyoka-records-filter" for="hyoka-record-filter">
                                <span>事業を絞り込む</span>
                                <input id="hyoka-record-filter" type="search" autocomplete="off" placeholder="事業名・部署・方向性など">
                            </label>
                            <p class="hyoka-records-count" id="hyoka-record-count" aria-live="polite"></p>
                        <?php endif; ?>
                    </div>
                    <ol class="hyoka-record-list">
                        <?php foreach ($hyokaRecords as $record): ?>
                            <?php
                            $recordName = miyabe_hyoka_display_field($record, 'project_name');
                            $recordTags = array_values(array_filter([
                                ['', miyabe_hyoka_display_field($record, 'department')],
                                ['', miyabe_hyoka_display_field($record, 'target_year') ?: miyabe_hyoka_display_field($record, 'evaluation_year')],
                                ['is-rating', miyabe_hyoka_display_field($record, 'evaluation_rating')],
                                ['is-direction', miyabe_hyoka_display_field($record, 'future_direction')],
                                ['is-page', miyabe_hyoka_display_location_label($record)],
                            ], static fn(array $tag): bool => $tag[1] !== ''));
                            ?>
                            <li class="hyoka-record" id="<?php echo search_detail_h('record-' . preg_replace('/[^0-9A-Za-z_-]/', '-', (string)($record['id'] ?? ''))); ?>">
                                <details<?php echo $hyokaLazy ? ' data-record-id="' . search_detail_h((string)($record['id'] ?? '')) . '"' : ''; ?>>
                                    <summary>
                                        <span class="hyoka-record-name"><?php echo search_detail_h($recordName !== '' ? $recordName : '（事業名なし）'); ?></span>
                                        <?php if ($recordTags !== []): ?>
                                            <span class="hyoka-record-tags">
                                                <?php foreach ($recordTags as [$tagClass, $tagText]): ?>
                                                    <span<?php echo $tagClass !== '' ? ' class="' . $tagClass . '"' : ''; ?>><?php echo search_detail_h(miyabe_hyoka_display_short($tagText)); ?></span>
                                                <?php endforeach; ?>
                                            </span>
                                        <?php endif; ?>
                                    </summary>
                                    <?php if ($hyokaLazy): ?>
                                        <div class="hyoka-record-body" data-pending>読み込み中</div>
                                    <?php else: ?>
                                        <div class="hyoka-record-body"><?php echo miyabe_hyoka_display_record_body_html($record, $hyokaRecordSource); ?></div>
                                    <?php endif; ?>
                                </details>
                            </li>
                        <?php endforeach; ?>
                    </ol>
                </section>
            <?php endif; ?>

            <?php if ($hyokaHasSheet): ?>
                <details class="hyoka-sheet" id="hyoka-sheet" data-sheet-id="<?php echo search_detail_h($id); ?>">
                    <summary>シート全体（原典の表の形式）</summary>
                    <p class="detail-note">原典の PDF の表を自動で読み取り、同じ形式で表示しています。記号や列の読み取りに誤りを含む場合があります。重要な値は原典で確認してください。</p>
                    <div class="hyoka-sheet-body" data-pending></div>
                </details>
            <?php endif; ?>

            <?php if ($docType === 'hyoka'): ?>
                <h2 class="detail-section-title" id="detail-text">本文（原典から抽出したテキスト）</h2>
            <?php endif; ?>

            <section class="detail-search" aria-label="この文書内を検索">
                <label class="field" for="detail-search-input">
                    <span>この文書内を検索</span>
                    <input id="detail-search-input" type="search" autocomplete="off" placeholder="この文書内を検索">
                </label>
                <div class="detail-search-actions">
                    <button id="detail-prev" type="button">前</button>
                    <button id="detail-next" type="button">次</button>
                    <span id="detail-count" class="detail-count">0 / 0</span>
                </div>
            </section>

            <article id="detail-body" class="detail-body" aria-label="<?php echo search_detail_h($docTypeLabel . $bodyLabel); ?>"></article>
        <?php endif; ?>
    </main>

<?php echo site_render_footer(); ?>

<script id="search-detail-boot" type="application/json"><?php echo json_encode($boot, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE | JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT); ?></script>
<script src="<?php echo search_detail_h(search_detail_asset_url('js/detail.js')); ?>"></script>
</body>
</html>
