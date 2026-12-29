<?php
declare(strict_types=1);

// 自治体一覧。会議録・例規集・事務事業評価の**取得元（自治体サイト）**へ
// 直接つなぐ表を、地方・都道府県ごとに並べる。
//
// トップページの地図は「こちらで何を持っているか」を見せる画面で、こちらは
// 「自治体自身がどこに出しているか」を見せる画面。原典へ 1 手で行けるように
// しておくと、こちらの収録を疑ったときに読者が自分で確かめられる。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'municipalities.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'hyoka_display.php';

function municipalities_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function municipalities_asset_url(string $relativePath): string
{
    $normalized = trim(str_replace('\\', '/', $relativePath), '/');
    $publicPath = '/assets/' . $normalized;
    $diskPath = dirname(__DIR__) . DIRECTORY_SEPARATOR . 'assets' . DIRECTORY_SEPARATOR
        . str_replace('/', DIRECTORY_SEPARATOR, $normalized);
    $version = is_file($diskPath) ? (string)filemtime($diskPath) : '';
    return $version !== '' ? $publicPath . '?v=' . rawurlencode($version) : $publicPath;
}

/** 取得元のセル 1 つ分。URL が無い理由も短く見せる。 */
function municipalities_source_cell(array $entry, string $label): string
{
    $url = trim((string)($entry['url'] ?? ''));
    $status = trim((string)($entry['crawl_status'] ?? ''));
    $reason = trim((string)($entry['exclusion_reason'] ?? ''));
    if ($url === '') {
        $none = match ($reason) {
            'not_published' => '公開なし',
            'video_only' => '映像のみ',
            'login_required' => '要ログイン',
            'source_url_unresolved', '' => '未特定',
            default => '未特定',
        };
        return '<span class="source-none">' . municipalities_h($none) . '</span>';
    }

    $host = (string)(parse_url($url, PHP_URL_HOST) ?: '');
    $note = '';
    if ($status === 'review_required') {
        $note = '<span class="source-note" title="掲載ページは見つかったが、内容は未確認">要確認</span>';
    } elseif ($status === 'excluded') {
        $note = '<span class="source-note">収集対象外</span>';
    }
    // スマホではアドレスの代わりに資料の名前（data-label）を出す（municipalities.css）
    return '<a class="source-link" data-label="' . municipalities_h($label) . '" href="' . municipalities_h($url) . '" rel="noopener nofollow"'
        . ' target="_blank" title="' . municipalities_h($url) . '"><span>'
        . municipalities_h($host !== '' ? $host : $url) . '</span></a>' . $note;
}

/** 自治体名。会議録か例規集の公開先が分かっている自治体は、当サイトの検索（その自治体の文書の一覧）へのリンクにする。 */
function municipalities_name_cell(string $code, string $name, bool $hasMinutes, bool $hasReiki): string
{
    if (!$hasMinutes && !$hasReiki) {
        return municipalities_h($name);
    }
    $href = '/search/?slug=' . rawurlencode($code) . ($hasMinutes ? '' : '&doc_type=reiki');
    return '<a href="' . municipalities_h($href) . '">' . municipalities_h($name) . '</a>';
}

/** 事務事業評価をこちらで取り込んだ分。検索に載った本数と、事業ごとの欄に分けた件数。 */
function municipalities_hyoka_note(?array $row): string
{
    $indexed = (int)($row['indexed_documents'] ?? 0);
    if ($row === null || $indexed <= 0) {
        return '';
    }
    $href = '/search/?' . http_build_query(['doc_type' => 'hyoka', 'slug' => (string)($row['slug'] ?? '')]);
    $note = '<a class="source-note" href="' . municipalities_h($href) . '" title="当サイトで取り込み済みの検索可能な文書">検索 '
        . number_format($indexed) . '本</a>';
    $records = (int)($row['records'] ?? 0);
    if ($records > 0) {
        $note .= '<span class="source-note" title="原典の表から転記した事業データ">事業 ' . number_format($records) . '件</span>';
    }
    return $note;
}

$hyokaByCode = [];
foreach (miyabe_hyoka_display_status_by_slug() as $row) {
    $hyokaByCode[(string)($row['code'] ?? '')] = $row;
}
$master = load_municipality_master_index();
$prefectureNames = municipality_prefecture_names();
$regionNames = municipality_region_names();
$sources = [
    'gijiroku' => load_system_url_index('municipalities/assembly_minutes_system_urls.tsv'),
    'reiki' => load_system_url_index('municipalities/reiki_system_urls.tsv'),
    'hyoka' => load_system_url_index('municipalities/hyoka_system_urls.tsv'),
];

// 地方 → 都道府県 → 自治体（コード順）に積む。master は既にコード順だが、
// 読み込み順に頼らず並べ直す。
$tree = [];
$counts = ['total' => 0, 'gijiroku' => 0, 'reiki' => 0, 'hyoka' => 0];
// PHP は「13101」のような数字だけのキーを int にする。5 桁へ戻してから扱う。
// 「01000」は先頭の 0 で文字列のまま残るので、混ざったまま比べると並びが崩れる。
$codes = array_map(
    static fn ($code): string => str_pad((string)$code, 5, '0', STR_PAD_LEFT),
    array_keys($master)
);
sort($codes, SORT_STRING);
foreach ($codes as $code) {
    $prefCode = municipality_prefecture_code_from_code($code);
    $region = municipality_region_for_prefecture($prefCode);
    if ($region === '' || !isset($prefectureNames[$prefCode])) {
        continue;
    }
    $tree[$region][$prefCode][] = $code;
    $counts['total'] += 1;
    foreach (['gijiroku', 'reiki', 'hyoka'] as $key) {
        if (trim((string)($sources[$key][$code]['url'] ?? '')) !== '') {
            $counts[$key] += 1;
        }
    }
}

$generatedAt = app_now_tokyo('Y-m-d');
?><!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>自治体一覧｜自治体マップ</title>
    <?php echo site_render_page_meta(
        '自治体一覧｜自治体マップ',
        '全国1,700超の自治体の会議録・例規集・事務事業評価の公開先を、地方別・都道府県別の表にまとめています。自治体コード順。公開元のサイトへのリンク付き。',
        '/municipalities/'
    ); ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo municipalities_h(municipalities_asset_url('css/municipalities.css')); ?>">
</head>
<body>
<?php echo site_render_header('municipalities'); ?>

    <div class="page">
        <section class="page-head">
            <h1>自治体一覧</h1>
            <p>
                自治体名を選択すると、その自治体の文書を当サイトで検索できます。
                会議録・例規集・事務事業評価の欄は、各自治体の<strong>公開先</strong>へのリンクです。
                収集の進捗は<a href="/status/">収集状況</a>をご覧ください。
            </p>
            <div class="page-meta">
                <span>自治体 <?php echo number_format($counts['total']); ?></span>
                <span>会議録の公開先 <?php echo number_format($counts['gijiroku']); ?></span>
                <span>例規集の公開先 <?php echo number_format($counts['reiki']); ?></span>
                <span>事務事業評価の公開先 <?php echo number_format($counts['hyoka']); ?></span>
                <span><?php echo municipalities_h($generatedAt); ?> 時点</span>
            </div>
        </section>

        <?php // JavaScript が使えないときは表示しない（一覧と地方別のリンクはそのまま使える） ?>
        <form class="list-filter" role="search" aria-label="自治体の絞り込み" data-list-filter hidden>
            <label class="field" for="municipality-name">
                <span>自治体名で絞り込む</span>
                <input id="municipality-name" type="search" autocomplete="off" enterkeyhint="search" placeholder="例：川崎市" data-list-filter-name>
            </label>
            <label class="field" for="municipality-pref">
                <span>都道府県</span>
                <select id="municipality-pref" data-list-filter-pref>
                    <option value="">全国</option>
                    <?php foreach ($prefectureNames as $prefCode => $prefName): ?>
                    <option value="<?php echo municipalities_h(str_pad((string)$prefCode, 2, '0', STR_PAD_LEFT)); ?>"><?php echo municipalities_h($prefName); ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <p class="list-filter-status" aria-live="polite" data-list-filter-status></p>
        </form>

        <nav class="region-index" aria-label="地方別" data-list-regions>
            <span class="region-index-label">地方別</span>
            <?php foreach ($regionNames as $regionKey => $regionLabel): ?>
                <?php if (!isset($tree[$regionKey])) { continue; } ?>
                <a href="#region-<?php echo municipalities_h($regionKey); ?>"><?php echo municipalities_h($regionLabel); ?></a>
            <?php endforeach; ?>
        </nav>

        <details class="list-note">
            <summary>一覧の表記について</summary>
            <p>
            「未特定」は、当サイトの調査で公開先を確認できていないことを示します。
            公開されている可能性もあります。事務事業評価の「要確認」は、
            掲載ページは見つかったものの、内容を確認していないものです。
            事務事業評価の「検索 N本」は検索可能な文書の数、「事業 N件」は事業ごとにデータ化した件数です。
            最新の収集状況は<a href="/status/">収集状況</a>をご覧ください。
            </p>
        </details>

        <main id="main">
        <?php foreach ($regionNames as $regionKey => $regionLabel): ?>
            <?php if (!isset($tree[$regionKey])) { continue; } ?>
            <section class="region" id="region-<?php echo municipalities_h($regionKey); ?>">
                <h2 class="region-heading"><?php echo municipalities_h($regionLabel); ?></h2>
                <?php foreach ($tree[$regionKey] as $prefKey => $codesInPref): ?>
                    <?php // 「13」のような数字だけのキーは int になる。2 桁へ戻す。
                        $prefCode = str_pad((string)$prefKey, 2, '0', STR_PAD_LEFT); ?>
                    <section class="prefecture" id="pref-<?php echo municipalities_h($prefCode); ?>" data-pref="<?php echo municipalities_h($prefCode); ?>" data-pref-name="<?php echo municipalities_h($prefectureNames[$prefCode]); ?>">
                        <h3 class="prefecture-heading">
                            <?php echo municipalities_h($prefectureNames[$prefCode]); ?>
                            <span class="prefecture-count"><?php echo count($codesInPref); ?>件</span>
                        </h3>
                        <div class="table-scroll">
                        <table class="municipality-table">
                            <caption class="visually-hidden">
                                <?php echo municipalities_h($prefectureNames[$prefCode]); ?>の自治体と、会議録・例規集・事務事業評価の公開先
                            </caption>
                            <thead>
                                <tr>
                                    <th scope="col" class="col-code">コード</th>
                                    <th scope="col" class="col-name">自治体</th>
                                    <th scope="col">会議録</th>
                                    <th scope="col">例規集</th>
                                    <th scope="col">事務事業評価</th>
                                </tr>
                            </thead>
                            <tbody>
                            <?php foreach ($codesInPref as $code): ?>
                                <?php
                                    $name = (string)($master[$code]['name'] ?? '');
                                    $hasMinutes = trim((string)($sources['gijiroku'][$code]['url'] ?? '')) !== '';
                                    $hasReiki = trim((string)($sources['reiki'][$code]['url'] ?? '')) !== '';
                                ?>
                                <tr>
                                    <td class="col-code"><?php echo municipalities_h($code); ?></td>
                                    <th scope="row" class="col-name"><?php echo municipalities_name_cell($code, $name, $hasMinutes, $hasReiki); ?></th>
                                    <td data-label="会議録"><?php echo municipalities_source_cell($sources['gijiroku'][$code] ?? [], '会議録'); ?></td>
                                    <td data-label="例規集"><?php echo municipalities_source_cell($sources['reiki'][$code] ?? [], '例規集'); ?></td>
                                    <td data-label="事務事業評価"><?php echo municipalities_source_cell($sources['hyoka'][$code] ?? [], '事務事業評価'); ?><?php echo municipalities_hyoka_note($hyokaByCode[$code] ?? null); ?></td>
                                </tr>
                            <?php endforeach; ?>
                            </tbody>
                        </table>
                        </div>
                    </section>
                <?php endforeach; ?>
            </section>
        <?php endforeach; ?>
        </main>

    </div>

<?php echo site_render_footer(); ?>
<script src="<?php echo municipalities_h(municipalities_asset_url('js/municipalities.js')); ?>" defer></script>
</body>
</html>
