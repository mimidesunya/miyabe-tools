<?php
declare(strict_types=1);

// 自治体の予算書・決算書・住民監査請求・審査会の答申・政務活動費の全文検索と、文書 1 つの文字
// （/api/zaisei-search.php・/api/zaisei-document.php・/zaisei/ と MCP の道具）。
//
// 索引は tools/municipal_docs/zaisei_search.py が作る OpenSearch の miyabe-zaisei-current。頁 1 つが 1 文書で、
// 検索では同じ文書の頁を 1 件にまとめ（collapse）、当たった頁を 3 つまで番号と抜粋で返す。文書の文字もここから読む
// （取得の置き場は 1 自治体の台帳が数 MB あり、画面から読むには重い）。
//
// 条件の検査は、検索語の分かち書き（Python を 1 回起動する）より前に済ませる。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'opensearch_search.php';
require_once __DIR__ . DIRECTORY_SEPARATOR . 'municipalities.php';

const ZAISEI_KINDS = [
    'yosan' => '予算書',
    'kessan' => '決算書',
    'jumin_kansa' => '住民監査請求',
    'kansa' => '監査結果',
    'toshin' => '審査会の答申',
    'seimu' => '政務活動費',
];
// 文字を検索に入れていない文書の断り書き（索引の text_status）。
const ZAISEI_NO_TEXT_NOTES = [
    'needs_ocr' => '画像のみの PDF で、テキスト化が完了していません。検索対象はタイトルのみです。内容は自治体のサイトの原本をご覧ください。',
    'receipts' => '領収書などのため、本文は検索対象外です（店舗や個人の名称・住所が含まれるため）。内容は自治体のサイトの原本をご覧ください。',
    'unreadable' => 'テキストを抽出できない形式のファイルです。内容は自治体のサイトの原本をご覧ください。',
];
const ZAISEI_ID_PATTERN = '/^(?:zaisei:)?([0-9]{5}-[a-z0-9-]{1,80}):([0-9A-Za-z_-]{4,64})$/';
const ZAISEI_MAX_QUERY_CHARS = 200;
const ZAISEI_MAX_PER_PAGE = 30;
// 1 件の文書の中で見せる、当たった頁の数。
const ZAISEI_MATCHED_PAGES = 3;
// 地図に打つ自治体の数。サイトの検索の画面の地図（app/search/assets/js/search.js）と合わせる。
const ZAISEI_MUNICIPALITY_FACET_SIZE = 50;
const ZAISEI_DEFAULT_CHARS = 20000;
const ZAISEI_MAX_CHARS = 200000;
// 文書の文字を読むとき、索引から 1 度に取る頁の数。
const ZAISEI_READ_BATCH = 40;

final class ZaiseiApiError extends RuntimeException
{
    public function __construct(
        public readonly int $httpStatus,
        public readonly string $statusCode,
        string $message,
        public readonly array $extra = []
    ) {
        parent::__construct($message);
    }
}

function zaisei_param(array $query, string $key): ?string
{
    $value = $query[$key] ?? null;
    if ($value === null) {
        return null;
    }
    if (!is_string($value) && !is_int($value)) {
        throw new ZaiseiApiError(400, 'invalid_request', "{$key} は 1 つの値で指定してください。");
    }
    $value = trim((string)$value);
    return $value === '' ? null : $value;
}

function zaisei_int(array $query, string $key, int $default, int $min, int $max): int
{
    $value = zaisei_param($query, $key);
    if ($value === null) {
        return $default;
    }
    if (preg_match('/^\d{1,7}$/', $value) !== 1 || (int)$value < $min || (int)$value > $max) {
        throw new ZaiseiApiError(400, 'invalid_request', "{$key} は {$min}〜{$max} の整数です。");
    }
    return (int)$value;
}

function zaisei_year(array $query, string $key): ?int
{
    $value = zaisei_param($query, $key);
    if ($value !== null && preg_match('/^(19|20)\d{2}$/', $value) !== 1) {
        throw new ZaiseiApiError(400, 'invalid_request', "{$key} は西暦 4 桁の年度で指定してください（令和7年度は 2025）。");
    }
    return $value === null ? null : (int)$value;
}

/**
 * 自治体を 1 つに決めて、団体コード 5 桁を返す。slug・municipality_code・municipality（名前）のどれか。無ければ null。
 * 同じ名前の自治体が複数あれば、候補を添えて断る。
 */
function zaisei_municipality_code(array $query, ?string $prefCode): ?string
{
    $value = zaisei_param($query, 'slug') ?? zaisei_param($query, 'municipality_code');
    if ($value !== null) {
        if (preg_match('/^(\d{5})(?:\d|-[a-z0-9-]+)?$/', $value, $m) !== 1) {
            throw new ZaiseiApiError(400, 'invalid_request', 'slug は 14130-kawasaki-shi の形式、municipality_code は団体コード 5 桁で指定してください。');
        }
        return $m[1];
    }
    $name = zaisei_param($query, 'municipality');
    if ($name === null) {
        return null;
    }
    $name = preg_replace('/[\s　]+/u', '', $name) ?? $name;
    if (mb_strlen($name) > 40) {
        throw new ZaiseiApiError(400, 'invalid_request', 'municipality は 40 文字以内で指定してください。');
    }
    $found = [];
    foreach (municipality_catalog() as $entry) {
        $code = (string)($entry['code'] ?? '');
        if ($prefCode !== null && !str_starts_with($code, $prefCode)) {
            continue;
        }
        if ($name === (string)($entry['name'] ?? '') || $name === preg_replace('/\s+/u', '', (string)($entry['full_name'] ?? ''))) {
            $found[$code] = (string)($entry['full_name'] ?? $entry['name'] ?? '');
        }
    }
    if ($found === []) {
        throw new ZaiseiApiError(422, 'municipality_not_found', "「{$name}」という自治体が見つかりません。「町田市」のように、市・町・村・区まで入力してください。");
    }
    if (count($found) > 1) {
        throw new ZaiseiApiError(422, 'ambiguous_municipality', "「{$name}」という自治体が複数あります。pref_code か municipality_code で 1 つに特定してください。", [
            'candidates' => array_map(static fn($code, string $label): array => ['municipality_code' => (string)$code, 'name' => $label],
                array_keys($found), array_values($found)),
        ]);
    }
    return (string)array_key_first($found);
}

/** 検索の条件を読み、OpenSearch に送る本文を作る。 */
function zaisei_search_request(array $query): array
{
    $q = japanese_search_normalize_query_text(zaisei_param($query, 'q') ?? '');
    if (mb_strlen($q) > ZAISEI_MAX_QUERY_CHARS) {
        throw new ZaiseiApiError(400, 'invalid_request', 'q は ' . ZAISEI_MAX_QUERY_CHARS . ' 文字以内で指定してください。');
    }
    $prefCode = zaisei_param($query, 'pref_code');
    if ($prefCode !== null) {
        if (preg_match('/^(0?[1-9]|[1-3][0-9]|4[0-7])$/', $prefCode) !== 1) {
            throw new ZaiseiApiError(400, 'invalid_request', 'pref_code は 1〜47 の都道府県コードです。');
        }
        $prefCode = sprintf('%02d', (int)$prefCode);
    }
    $code = zaisei_municipality_code($query, $prefCode);
    if ($q === '' && $code === null) {
        throw new ZaiseiApiError(400, 'invalid_request', 'q（検索語）を指定してください。検索語を省略する場合は、自治体（slug・municipality_code・municipality）を 1 つ指定してください。');
    }
    $kind = zaisei_param($query, 'kind');
    if ($kind !== null && !isset(ZAISEI_KINDS[$kind])) {
        throw new ZaiseiApiError(400, 'invalid_request', 'kind は次のいずれかを指定してください: ' . implode('・', array_map(
            static fn(string $key, string $label): string => "{$key}（{$label}）", array_keys(ZAISEI_KINDS), ZAISEI_KINDS)) . '。');
    }
    $fiscalYear = zaisei_year($query, 'fiscal_year');
    $yearFrom = $fiscalYear ?? zaisei_year($query, 'year_from');
    $yearTo = $fiscalYear ?? zaisei_year($query, 'year_to');
    if ($yearFrom !== null && $yearTo !== null && $yearFrom > $yearTo) {
        throw new ZaiseiApiError(400, 'invalid_request', 'year_from は year_to 以下にしてください。');
    }
    $sort = zaisei_param($query, 'sort') ?? ($q === '' ? 'date' : 'relevance');
    if (!in_array($sort, ['relevance', 'date'], true)) {
        throw new ZaiseiApiError(400, 'invalid_request', 'sort は relevance（関連度順）か date（年度の新しい順）です。');
    }
    $page = zaisei_int($query, 'page', 1, 1, MIYABE_SEARCH_MAX_RESULT_WINDOW);
    $perPage = zaisei_int($query, 'per_page', 10, 1, ZAISEI_MAX_PER_PAGE);
    if ($page * $perPage > MIYABE_SEARCH_MAX_RESULT_WINDOW) {
        throw new ZaiseiApiError(400, 'invalid_request', 'page × per_page は ' . MIYABE_SEARCH_MAX_RESULT_WINDOW . ' までです。条件を追加して絞り込んでください。');
    }
    $includeFacets = in_array(zaisei_param($query, 'include_facets'), ['1', 'true', 'yes'], true);

    $filters = [];
    if ($code !== null) {
        $filters[] = ['term' => ['code' => $code]];
    } elseif ($prefCode !== null) {
        $filters[] = ['term' => ['pref_code' => $prefCode]];
    }
    if ($kind !== null) {
        $filters[] = ['term' => ['kind' => $kind]];
    }
    if ($yearFrom !== null || $yearTo !== null) {
        $filters[] = ['range' => ['fiscal_year' => array_filter(['gte' => $yearFrom, 'lte' => $yearTo], static fn($value) => $value !== null)]];
    }

    $clause = $q !== '' ? miyabe_search_build_query_clause($q, 'zaisei') : ['must' => [], 'proximity' => []];
    // 語を 2 つ以上並べた AND 検索（演算子なし）は、語が近くに現れた頁を先に置く（/api/search と同じ）。
    $proximityRanked = $sort === 'relevance' && $clause['proximity'] !== [] && $clause['must'] !== [];
    $bool = ['must' => $clause['must'] === [] ? [['match_all' => (object)[]]] : $clause['must'], 'filter' => $filters];
    if ($proximityRanked) {
        $bool['should'] = array_map(static fn(array $entry): array => ['constant_score' => ['filter' => $entry['clause'], 'boost' => $entry['boost']]],
            $clause['proximity']);
    }
    $byYear = ['fiscal_year' => ['order' => 'desc', 'missing' => '_last']];
    $byScore = ['_score' => ['order' => 'desc']];
    $body = [
        'from' => ($page - 1) * $perPage,
        'size' => $perPage,
        'track_total_hits' => false,
        'query' => ['bool' => $bool],
        'sort' => $sort === 'date' ? [$byYear, $byScore] : [$byScore, $byYear],
        // 文書 1 つの中で、当たった頁を 1 件にまとめる。
        'collapse' => [
            'field' => 'doc_key',
            'inner_hits' => [
                'name' => 'pages',
                'size' => ZAISEI_MATCHED_PAGES,
                'sort' => [$byScore, ['page' => ['order' => 'asc']]],
                '_source' => ['page'],
                'highlight' => [
                    'pre_tags' => ['[[['],
                    'post_tags' => [']]]'],
                    'fields' => ['body' => ['fragment_size' => 160, 'number_of_fragments' => 1, 'no_match_size' => 120]],
                ],
            ],
            'max_concurrent_group_searches' => 4,
        ],
        '_source' => ['excludes' => ['body']],
        'highlight' => [
            'pre_tags' => ['[[['],
            'post_tags' => [']]]'],
            'fields' => ['title' => ['number_of_fragments' => 0]],
        ],
        'aggs' => ['documents' => ['cardinality' => ['field' => 'doc_key', 'precision_threshold' => 10000]]],
    ];
    if ($includeFacets) {
        $byDocuments = ['documents' => ['cardinality' => ['field' => 'doc_key', 'precision_threshold' => 500]]];
        foreach (['prefectures' => ['pref_code', 47], 'municipalities' => ['slug', ZAISEI_MUNICIPALITY_FACET_SIZE], 'kinds' => ['kind', 10]] as $name => [$field, $size]) {
            $body['aggs'][$name] = [
                'terms' => ['field' => $field, 'size' => $size, 'order' => ['documents' => 'desc']],
                'aggs' => $byDocuments,
            ];
        }
    }
    return [
        'q' => $q,
        'sort' => $sort,
        'page' => $page,
        'per_page' => $perPage,
        'filters' => array_filter(['municipality_code' => $code, 'pref_code' => $code === null ? $prefCode : null, 'kind' => $kind,
            'year_from' => $yearFrom, 'year_to' => $yearTo], static fn($value) => $value !== null),
        'proximity_ranked' => $proximityRanked,
        'include_facets' => $includeFacets,
        'body' => $body,
    ];
}

/** 頁（区切り）の呼び名。PDF は頁、頁の番号が分からないもの（Excel・Word など）は区切り。 */
function zaisei_page_label(string $unit, int $number): string
{
    return $unit === 'section' ? "区切り{$number}" : "{$number}ページ";
}

function zaisei_document_url(string $id): string
{
    return '/zaisei/?doc=' . str_replace('%3A', ':', rawurlencode(preg_replace('/^zaisei:/', '', $id) ?? $id));
}

/** 原本のその頁。PDF だけ。 */
function zaisei_source_page_url(array $source, int $number): ?string
{
    $url = (string)($source['source_url'] ?? '');
    return ($source['file_type'] ?? '') === 'pdf' && ($source['unit'] ?? '') === 'page' && $number > 0 && preg_match('#^https?://#', $url) === 1
        ? preg_replace('/#.*$/', '', $url) . '#page=' . $number : null;
}

/** 索引の 1 件から、文書の題名・出どころなど（検索と文書 1 つで共通の形）。 */
function zaisei_shape_document(array $source): ?array
{
    $id = (string)($source['doc_key'] ?? '');
    if (preg_match(ZAISEI_ID_PATTERN, $id) !== 1) {
        return null;
    }
    $kind = (string)($source['kind'] ?? '');
    $status = (string)($source['text_status'] ?? '');
    $web = static fn(string $url): ?string => preg_match('#^https?://#', $url) === 1 ? $url : null;
    return [
        'id' => $id,
        'title' => (string)($source['title'] ?? ''),
        'heading' => (string)($source['heading'] ?? ''),
        'kind' => $kind,
        'kind_label' => ZAISEI_KINDS[$kind] ?? '',
        'municipality_name' => (string)($source['municipality_name'] ?? ''),
        'municipality_code' => (string)($source['code'] ?? ''),
        'pref_name' => (string)($source['pref_name'] ?? ''),
        'pref_code' => (string)($source['pref_code'] ?? ''),
        'slug' => (string)($source['slug'] ?? ''),
        'fiscal_year' => isset($source['fiscal_year']) ? (int)$source['fiscal_year'] : null,
        'year_label' => (string)($source['year_label'] ?? ''),
        'file_type' => (string)($source['file_type'] ?? ''),
        'pages' => (int)($source['pages'] ?? 0),
        'has_text' => $status === 'ok',
        'text_note' => ZAISEI_NO_TEXT_NOTES[$status] ?? null,
        // 画像から機械で読み取った文字か（誤りがある）。
        'ocr' => str_starts_with((string)($source['text_source'] ?? ''), 'ocr:'),
        'fetched_on' => (string)($source['fetched_on'] ?? '') !== '' ? (string)$source['fetched_on'] : null,
        // 自治体のサイトから外されたのに気づいた日。外されていなければ null。
        'missing_since' => (string)($source['missing_since'] ?? '') !== '' ? (string)$source['missing_since'] : null,
        'source_url' => $web((string)($source['source_url'] ?? '')),
        'page_title' => (string)($source['page_title'] ?? ''),
        'page_url' => $web((string)($source['page_url'] ?? '')),
        'url' => zaisei_document_url($id),
        'api_document_url' => '/api/zaisei-document.php?id=' . rawurlencode($id),
    ];
}

function zaisei_shape_hit(array $hit): ?array
{
    $source = is_array($hit['_source'] ?? null) ? $hit['_source'] : [];
    $item = zaisei_shape_document($source);
    if ($item === null) {
        return null;
    }
    $matches = [];
    foreach ($hit['inner_hits']['pages']['hits']['hits'] ?? [] as $inner) {
        $number = (int)($inner['_source']['page'] ?? 0);
        $excerpt = trim(preg_replace('/\s+/u', ' ', implode(' … ', array_map('strval', (array)($inner['highlight']['body'] ?? [])))) ?? '');
        if ($number < 1 || $excerpt === '') {
            continue;
        }
        $matches[] = [
            'page' => $number,
            'page_label' => zaisei_page_label((string)($source['unit'] ?? ''), $number),
            'excerpt' => $excerpt,
            // 抜粋に当たった語が入っているか。題名・自治体の名前などだけで当たったときは入らず、頁の頭が出る。
            'excerpt_has_hit' => str_contains($excerpt, '[[['),
            'url' => $item['url'] . '&page=' . $number . '#p' . $number,
            'source_page_url' => zaisei_source_page_url($source, $number),
        ];
    }
    return $item + [
        'title_highlight' => trim(implode(' ', array_map('strval', (array)($hit['highlight']['title'] ?? [])))),
        'matches' => $matches,
    ];
}

function zaisei_search_response(array $response, array $request): array
{
    $items = array_values(array_filter(array_map(
        static fn($hit): ?array => is_array($hit) ? zaisei_shape_hit($hit) : null, $response['hits']['hits'] ?? [])));
    $total = (int)($response['aggregations']['documents']['value'] ?? count($items));
    $payload = [
        'status' => 'ok',
        'query' => $request['q'],
        'sort' => $request['sort'],
        'proximity_ranked' => $request['proximity_ranked'],
        // 当たった文書（ファイル 1 つ）の数。1 つの文書で頁がいくつ当たっても 1 件。
        'total' => $total,
        'total_relation' => $total > 10000 ? 'approximate' : 'eq',
        'page' => $request['page'],
        'per_page' => $request['per_page'],
        'filters' => (object)$request['filters'],
        'items' => $items,
    ];
    if ($request['include_facets']) {
        foreach (['prefectures', 'municipalities', 'kinds'] as $name) {
            $payload['aggregations'][$name] = array_map(static fn(array $bucket): array => [
                'key' => (string)$bucket['key'],
                'count' => (int)($bucket['documents']['value'] ?? $bucket['doc_count'] ?? 0),
            ], $response['aggregations'][$name]['buckets'] ?? []);
        }
    }
    return $payload;
}

function zaisei_search_execute(array $query, ?callable $http = null): array
{
    $request = zaisei_search_request($query);
    $http ??= 'miyabe_search_http_request';
    $response = $http('POST', '/' . miyabe_search_alias_for_type('zaisei') . '/_search', $request['body']);
    return zaisei_search_response(is_array($response) ? $response : [], $request);
}

/** 文書 1 つの頁を、番号の順に取る。[文書の情報, [番号 => 文字]]。無ければ null。 */
function zaisei_read_pages(string $id, int $from, int $size, ?callable $http = null): ?array
{
    if (preg_match(ZAISEI_ID_PATTERN, $id, $m) !== 1) {
        return null;
    }
    $http ??= 'miyabe_search_http_request';
    $response = $http('POST', '/' . miyabe_search_alias_for_type('zaisei') . '/_search', [
        'size' => $size,
        'track_total_hits' => false,
        'query' => ['bool' => ['filter' => [
            ['term' => ['doc_key' => "zaisei:{$m[1]}:{$m[2]}"]],
            ['range' => ['page' => ['gte' => $from]]],
        ]]],
        'sort' => [['page' => ['order' => 'asc']]],
    ]);
    $hits = is_array($response) ? ($response['hits']['hits'] ?? []) : [];
    if ($hits === []) {
        return null;
    }
    $pages = [];
    foreach ($hits as $hit) {
        $number = (int)($hit['_source']['page'] ?? 0);
        if ($number > 0) {
            $pages[$number] = (string)($hit['_source']['body'] ?? '');
        }
    }
    $source = $hits[0]['_source'];
    unset($source['body']);
    return [$source, $pages];
}

/**
 * /api/zaisei-document.php: 文書 1 つの題名・出どころと、頁の文字。page_from〜page_to、max_chars まで。
 * 文字のない頁は索引に無いので、返すのは文字のある頁だけ（頁ごとに〔N頁〕の印）。
 */
function zaisei_document_api(array $query, ?callable $http = null): array
{
    $id = zaisei_param($query, 'id');
    if ($id === null || preg_match(ZAISEI_ID_PATTERN, $id) !== 1) {
        throw new ZaiseiApiError(400, 'invalid_request', 'id は検索結果の id（zaisei:<自治体>:<文書>）です。');
    }
    $from = zaisei_int($query, 'page_from', 1, 1, 1000000);
    $to = zaisei_int($query, 'page_to', 1000000, 1, 1000000);
    $maxChars = zaisei_int($query, 'max_chars', ZAISEI_DEFAULT_CHARS, 0, ZAISEI_MAX_CHARS);
    if ($from > $to) {
        throw new ZaiseiApiError(400, 'invalid_request', 'page_from は page_to 以下にしてください。');
    }
    // 頁が 0 の 1 件（文字の無い文書）も、題名と出どころは返す。
    $first = zaisei_read_pages($id, 0, 1, $http);
    $document = $first === null ? null : zaisei_shape_document($first[0]);
    if ($document === null) {
        throw new ZaiseiApiError(404, 'not_found', '該当する文書がありません。');
    }
    $unit = (string)($first[0]['unit'] ?? '');
    $parts = [];
    $used = 0;
    $last = 0;
    $next = null;
    $truncated = false;
    $cursor = $from;
    while ($document['has_text'] && $maxChars > 0 && $cursor <= $to) {
        $batch = zaisei_read_pages($id, $cursor, ZAISEI_READ_BATCH, $http);
        if ($batch === null) {
            break;
        }
        foreach ($batch[1] as $number => $text) {
            if ($number > $to) {
                break 2;
            }
            // 印は MCP の説明にある〔N頁〕の形。画面の「ページ」とは別に決める。
            $part = ($unit === 'section' ? "〔区切り{$number}〕\n" : "〔{$number}頁〕\n") . $text;
            $length = mb_strlen($part);
            if ($used > 0 && $used + $length > $maxChars) {
                $next = $number;
                $truncated = true;
                break 2;
            }
            if ($length > $maxChars) {
                // 1 頁だけで上限を超えるときは、その頁を切る。
                $part = mb_substr($part, 0, $maxChars);
                $truncated = true;
            }
            $parts[] = $part;
            $used += mb_strlen($part) + 2;
            $last = $number;
        }
        $cursor = $last + 1;
        if (count($batch[1]) < ZAISEI_READ_BATCH) {
            break;
        }
    }
    return [
        'status' => 'ok',
        'document' => $document + [
            'page_unit' => $unit === 'section' ? 'section' : 'page',
            'page_from' => $from,
            'page_to' => $last > 0 ? $last : null,
            'next_page' => $next,
            'truncated' => $truncated,
            'text' => implode("\n\n", $parts),
        ],
    ];
}

function zaisei_respond(array $payload, int $status = 200): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=UTF-8');
    header('X-Content-Type-Options: nosniff');
    header($status === 200 ? 'Cache-Control: public, max-age=600' : 'Cache-Control: no-store');
    echo json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE) . "\n";
    exit;
}

/** API の入口。OpenSearch の生のエラーには索引の世代名が入るので、応答には出さない。 */
function zaisei_handle(callable $action, string $label): never
{
    try {
        zaisei_respond($action($_GET));
    } catch (ZaiseiApiError $error) {
        zaisei_respond(['status' => $error->statusCode, 'error' => $error->getMessage()] + $error->extra, $error->httpStatus);
    } catch (MiyabeOpenSearchException $error) {
        error_log("[api/{$label}] " . $error->getMessage());
        zaisei_respond(['status' => $error->errorCode, 'error' => '予算・決算などの文書の検索は現在利用できません。'], $error->httpStatus);
    } catch (Throwable $error) {
        error_log("[api/{$label}] " . $error->getMessage());
        zaisei_respond(['status' => 'error', 'error' => '予算・決算などの文書を読めませんでした。'], 500);
    }
}
