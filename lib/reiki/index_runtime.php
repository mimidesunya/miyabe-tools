<?php
declare(strict_types=1);

require_once __DIR__ . DIRECTORY_SEPARATOR . 'view_helpers.php';
require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'municipalities.php';
require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'japanese_search.php';

// ここでは検索条件の解釈、一覧データの取得、詳細表示用データの組み立てを行う。
redirect_to_canonical_query_slug_if_needed();

// ─────────────────────────────────────
// 表示対象の自治体と例規集データの保存先を解決する
// ─────────────────────────────────────
$slug = get_slug();
if ($slug === '') {
    $slug = get_default_slug();
}
$requestSlug = municipality_public_slug($slug);
$municipality = municipality_entry($slug);
if ($municipality === null) {
    http_response_code(404);
    echo '自治体が見つかりません。';
    exit;
}
$reikiFeature = municipality_feature($slug, 'reiki') ?? [];
$featureAvailable = municipality_feature_enabled($slug, 'reiki');
$switcherItems = municipality_switcher_items('reiki');
$cleanHtmlDir = (string)($reikiFeature['clean_html_dir'] ?? '');
// 保存先は選挙ポスター掲示場と同じ canonical slug へ統一したので、既定画像 URL も slug から決め打ちできる。
$reikiImageUrl = (string)($reikiFeature['image_url'] ?? ('/data/reiki/' . rawurlencode($slug) . '/images'));
$pageTitle = (string)($reikiFeature['title'] ?? ($municipality['name'] . '例規集'));
$clearUrl = '/reiki/?slug=' . rawurlencode($requestSlug);
$featureNotice = $featureAvailable ? '' : ($municipality['name'] . 'の例規集は準備中です。');

// ─────────────────────────────────────
// クエリ文字列を正規化し、複数選択フィルタも配列へ揃える
// ─────────────────────────────────────
$q = trim((string)($_GET['q'] ?? ''));
$preparedQuery = japanese_search_prepare_query($q);
$file = $featureAvailable ? trim((string)($_GET['file'] ?? '')) : '';
// file はそのまま clean_html_dir 配下のパスへ連結されるため、ディレクトリを
// またぐ入力は拒否する（パストラバーサルによる任意ファイル読み出しの防止）。
if ($file !== '' && (
    strpbrk($file, "/\\") !== false
    || str_contains($file, '..')
    || $file !== basename($file)
    || str_starts_with($file, '.')
)) {
    $file = '';
}
$documentTypeOptions = ['条例', '規則', '規程', '要綱', 'その他'];
$hasDocTypeFilterParam = array_key_exists('doctype', $_GET);
$filterDocTypes = $_GET['doctype'] ?? [];
if (!is_array($filterDocTypes)) {
    $str = trim((string)$filterDocTypes);
    $filterDocTypes = $str !== '' ? [$str] : [];
}
$filterDocTypes = array_values(array_filter(array_map(
    static fn($v) => normalize_document_type((string)$v),
    $filterDocTypes
), static fn($v) => in_array($v, $documentTypeOptions, true)));
$filterDocTypes = array_values(array_unique($filterDocTypes));

$page = max(1, (int)($_GET['page'] ?? 1));
$perPage = 50;

// ─────────────────────────────────────
// Data Retrieval
// ─────────────────────────────────────
$records = [];
$titleCache = [];
$total = 0;
$reikiListing = null;

if ($featureAvailable && is_dir($cleanHtmlDir)) {
    // 一覧は SSD 側の覚えから取る（HDD をなめるのは、フォルダが変わったときと 1 日に 1 回だけ）。
    $reikiListing = reiki_load_listing($requestSlug, $cleanHtmlDir, $titleCache);
    $records = $reikiListing['records'];
}

if ($q !== '') {
    $titleIndex = reiki_load_title_index($requestSlug, $records, $titleCache);
    $needle = mb_strtolower($q, 'UTF-8');
    $records = array_values(array_filter($records, static function (array $record) use ($titleIndex, $needle): bool {
        $name = (string)($record['name'] ?? '');
        $title = (string)($titleIndex[$name] ?? '');
        $haystack = mb_strtolower($title, 'UTF-8');
        return $needle !== '' && mb_strpos($haystack, $needle, 0, 'UTF-8') !== false;
    }));
    foreach ($records as &$record) {
        $name = (string)($record['name'] ?? '');
        if ($name !== '' && isset($titleCache[$name])) {
            $record['title'] = $titleCache[$name];
        }
    }
    unset($record);
}

$total = count($records);
$totalPages = max(1, (int)ceil($total / $perPage));
if ($page > $totalPages) {
    $page = $totalPages;
}
$records = array_slice($records, ($page - 1) * $perPage, $perPage);

$pagedRecords = $records;

// ─────────────────────────────────────
// 一覧から選ばれた例規を決める
// ─────────────────────────────────────
$selectedRecord = null;
if ($file !== '') {
    foreach ($pagedRecords as $record) {
        if ($record['name'] === $file) {
            $selectedRecord = $record;
            break;
        }
    }
    if ($selectedRecord === null) {
        $selectedRecord = [
            'name' => $file,
            'path' => $cleanHtmlDir . DIRECTORY_SEPARATOR . $file,
        ];
    }
}

$start = ($page - 1) * $perPage + 1;
$end = min($total, $page * $perPage);

// ─────────────────────────────────────
// 選択された例規の本文を読み込む
// ─────────────────────────────────────
$selectedHtml = '';
$selectedContentHtml = '';
$selectedText = '';
$selectedTitle = '';
$selectedNotice = '';

if ($selectedRecord !== null) {
    $cleanHtmlPath = $cleanHtmlDir . DIRECTORY_SEPARATOR . $selectedRecord['name'];
    if (is_file($cleanHtmlPath)) {
        // HDD から読むのはこの 1 回だけにする（前は本文用と文字用で 2 回読んでいた）。
        $rawLawHtml = read_text_auto($cleanHtmlPath);
        $sourceDocumentUrl = law_html_has_external_relative_images($rawLawHtml)
            ? reiki_source_document_url((string)($reikiFeature['work_dir'] ?? ''), (string)$selectedRecord['name'])
            : '';
        $selectedContentHtml = sanitize_law_html($rawLawHtml, $reikiImageUrl, $sourceDocumentUrl);
        if (preg_match('/<div class="law-title">([^<]+)<\/div>/', $selectedContentHtml, $m)) {
            $selectedTitle = decode_html_text($m[1]);
        }
        $selectedText = normalize_text($rawLawHtml);
        $selectedNotice = reiki_withdrawn_notice(
            reiki_source_withdrawn_date((string)($reikiFeature['work_dir'] ?? ''), (string)$selectedRecord['name'])
        );
    }
}

foreach ($pagedRecords as $record) {
    resolve_record_title($record, $titleCache);
}

if ($reikiListing !== null) {
    // なめ直したか、新しく題名を読んだときだけ覚えを書き直す。
    reiki_save_listing($requestSlug, $cleanHtmlDir, $reikiListing, $titleCache);
}

$isLanding = ($selectedRecord === null && $q === '' && $page === 1 && !$hasDocTypeFilterParam);
