<?php
declare(strict_types=1);

// 行政文書の全文検索（/api/gyosei-search.php と MCP の search_gyosei_documents）。
//
// 索引は tools/gyosei/gyosei_search.py が作る OpenSearch の miyabe-gyosei-current。頁 1 つが 1 文書で、
// 検索では同じ文書（案件と番号）の頁を 1 件にまとめ（collapse）、当たった頁を 3 つまで番号と抜粋で返す。
//
// 条件の検査は、検索語の分かち書き（Python を 1 回起動する）より前に済ませる。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'opensearch_search.php';
require_once __DIR__ . DIRECTORY_SEPARATOR . 'gyosei_api.php';

const GYOSEI_SEARCH_MAX_QUERY_CHARS = 200;
const GYOSEI_SEARCH_MAX_PER_PAGE = 30;
// 1 件の文書の中で見せる、当たった頁の数。
const GYOSEI_SEARCH_MAX_PAGES = 3;
const GYOSEI_SEARCH_FACET_SIZE = 60;
// 地図に打つ団体（団体コードごと）の数。サイトの検索の画面の地図（app/search/assets/js/search.js）と合わせる。
const GYOSEI_SEARCH_AGENCY_CODE_FACET_SIZE = 50;

/** 日付（YYYY-MM-DD）。無ければ null。 */
function gyosei_search_date(array $query, string $key): ?string
{
    $value = gyosei_api_param($query, $key);
    if ($value === null) {
        return null;
    }
    if (preg_match('/^(\d{4})-(\d{2})-(\d{2})$/', $value, $m) !== 1 || !checkdate((int)$m[2], (int)$m[3], (int)$m[1])) {
        throw new GyoseiApiError(400, 'invalid_request', "{$key} は YYYY-MM-DD の日付です。");
    }
    return $value;
}

/** 検索の条件を読み、OpenSearch に送る本文を作る。 */
function gyosei_search_build_request(array $query, ?array $tags = null): array
{
    $tags ??= gyosei_tags();
    $q = japanese_search_normalize_query_text(gyosei_api_param($query, 'q') ?? '');
    if (mb_strlen($q) > GYOSEI_SEARCH_MAX_QUERY_CHARS) {
        throw new GyoseiApiError(400, 'invalid_request', 'q は ' . GYOSEI_SEARCH_MAX_QUERY_CHARS . ' 文字以内で指定してください。');
    }
    $area = gyosei_api_area($query);
    $agency = gyosei_api_param($query, 'agency');
    $agencyCode = gyosei_api_param($query, 'agency_code');
    if ($agencyCode !== null && preg_match('/^\d{5}$/', $agencyCode) !== 1) {
        throw new GyoseiApiError(400, 'invalid_request', 'agency_code は団体コード 5 桁です（例: 14130、県は 14000）。');
    }
    $tag = gyosei_api_tag($query, $tags);
    $route = gyosei_api_param($query, 'route');
    $caseId = gyosei_api_param($query, 'case');
    if ($caseId !== null && preg_match(GYOSEI_ID_PATTERN, $caseId) !== 1) {
        throw new GyoseiApiError(400, 'invalid_request', 'case は案件の id です。');
    }
    // 検索語が無いときは、団体・地域などで絞った中の文書を日付の新しい順に並べる（サイトの検索の画面で団体を選んだとき）。
    if ($q === '' && $area === null && $agency === null && $agencyCode === null && $tag === null && $route === null && $caseId === null) {
        throw new GyoseiApiError(400, 'invalid_request', 'q（検索語）を指定してください。検索語を省略する場合は area・agency_code・tag などで絞り込んでください。案件の一覧だけが必要な場合は /api/gyosei-cases.php も利用できます。');
    }
    $sort = gyosei_api_param($query, 'sort') ?? ($q === '' ? 'date' : 'relevance');
    if (!in_array($sort, ['relevance', 'date'], true)) {
        throw new GyoseiApiError(400, 'invalid_request', 'sort は relevance（関連度順）か date（日付の新しい順）です。');
    }
    $yearFrom = gyosei_api_year($query, 'year_from');
    $yearTo = gyosei_api_year($query, 'year_to');
    if ($yearFrom !== null && $yearTo !== null && $yearFrom > $yearTo) {
        throw new GyoseiApiError(400, 'invalid_request', 'year_from は year_to 以下にしてください。');
    }
    $since = gyosei_search_date($query, 'since');
    $until = gyosei_search_date($query, 'until');
    if ($since !== null && $until !== null && $since > $until) {
        throw new GyoseiApiError(400, 'invalid_request', 'since は until 以前の日付にしてください。');
    }
    $page = gyosei_api_int($query, 'page', 1, 1, MIYABE_SEARCH_MAX_RESULT_WINDOW);
    $perPage = gyosei_api_int($query, 'per_page', 10, 1, GYOSEI_SEARCH_MAX_PER_PAGE);
    if ($page * $perPage > MIYABE_SEARCH_MAX_RESULT_WINDOW) {
        throw new GyoseiApiError(400, 'invalid_request', 'page × per_page は ' . MIYABE_SEARCH_MAX_RESULT_WINDOW . ' までです。条件を追加して絞り込んでください。');
    }
    $includeFacets = in_array(gyosei_api_param($query, 'include_facets'), ['1', 'true', 'yes'], true);

    $clause = $q !== '' ? miyabe_search_build_query_clause($q, 'gyosei') : ['must' => [], 'proximity' => []];
    $must = $clause['must'];
    $proximity = $clause['proximity'];
    $filters = [];
    if ($area !== null) {
        $filters[] = ['term' => ['area' => $area]];
    }
    if ($agency !== null) {
        $filters[] = ['bool' => ['should' => [['term' => ['agency' => $agency]], ['term' => ['subgroup' => $agency]]], 'minimum_should_match' => 1]];
    }
    if ($agencyCode !== null) {
        $filters[] = ['term' => ['agency_code' => $agencyCode]];
    }
    if ($tag !== null) {
        $filters[] = ['term' => ['tags' => $tag]];
    }
    if ($route !== null) {
        $filters[] = ['term' => ['route' => $route]];
    }
    if ($caseId !== null) {
        $filters[] = ['term' => ['case_id' => $caseId]];
    }
    // 年と日付の両方があれば、狭いほう（遅い始まり・早い終わり）にする。
    $starts = array_values(array_filter([$yearFrom !== null ? $yearFrom . '-01-01' : null, $since], static fn($value) => $value !== null));
    $ends = array_values(array_filter([$yearTo !== null ? $yearTo . '-12-31' : null, $until], static fn($value) => $value !== null));
    $gte = $starts === [] ? null : max($starts);
    $lte = $ends === [] ? null : min($ends);
    if ($gte !== null || $lte !== null) {
        $range = array_filter(['gte' => $gte, 'lte' => $lte], static fn($value) => $value !== null);
        $filters[] = ['range' => ['requested_on' => $range + ['format' => 'yyyy-MM-dd']]];
    }

    // 語を 2 つ以上並べた AND 検索（演算子なし）は、語が近くに現れた頁を先に置く（/api/search と同じ）。
    $proximityRanked = $sort === 'relevance' && $proximity !== [] && $must !== [];
    if ($proximityRanked) {
        $should = [];
        foreach ($proximity as $entry) {
            $should[] = ['constant_score' => ['filter' => $entry['clause'], 'boost' => $entry['boost']]];
        }
        $bodyQuery = ['bool' => ['must' => $must, 'filter' => $filters, 'should' => $should]];
    } else {
        $bodyQuery = ['bool' => ['must' => $must === [] ? [['match_all' => (object)[]]] : $must, 'filter' => $filters]];
    }
    $sortSpec = $sort === 'date'
        ? [['requested_on' => ['order' => 'desc', 'missing' => '_last']], ['_score' => ['order' => 'desc']]]
        : [['_score' => ['order' => 'desc']], ['requested_on' => ['order' => 'desc', 'missing' => '_last']]];

    $body = [
        'from' => ($page - 1) * $perPage,
        'size' => $perPage,
        'track_total_hits' => MIYABE_SEARCH_MAX_RESULT_WINDOW,
        'query' => $bodyQuery,
        'sort' => $sortSpec,
        // 文書 1 つの中で、当たった頁を 1 件にまとめる。
        'collapse' => [
            'field' => 'doc_key',
            'inner_hits' => [
                'name' => 'pages',
                'size' => GYOSEI_SEARCH_MAX_PAGES,
                'sort' => [['_score' => ['order' => 'desc']], ['page' => ['order' => 'asc']]],
                '_source' => ['page'],
                'highlight' => [
                    'pre_tags' => ['[[['],
                    'post_tags' => [']]]'],
                    'fields' => ['body' => ['fragment_size' => 160, 'number_of_fragments' => 1, 'no_match_size' => 120]],
                ],
            ],
            'max_concurrent_group_searches' => 4,
        ],
        '_source' => ['doc_key', 'case_id', 'doc', 'pages', 'area', 'group', 'subgroup', 'agency', 'tags', 'route',
            'kind', 'detail', 'doc_label', 'doc_date', 'title', 'requested_on', 'text_source'],
        'highlight' => [
            'pre_tags' => ['[[['],
            'post_tags' => [']]]'],
            'fields' => ['title' => ['number_of_fragments' => 0]],
        ],
        'aggs' => ['documents' => ['cardinality' => ['field' => 'doc_key', 'precision_threshold' => 10000]]],
    ];
    if ($includeFacets) {
        $byDocuments = ['documents' => ['cardinality' => ['field' => 'doc_key', 'precision_threshold' => 1000]]];
        foreach (['areas' => 'area', 'tags' => 'tags', 'agencies' => 'agency'] as $name => $field) {
            $body['aggs'][$name] = [
                'terms' => ['field' => $field, 'size' => GYOSEI_SEARCH_FACET_SIZE, 'order' => ['documents' => 'desc']],
                'aggs' => $byDocuments,
            ];
        }
        // 団体コード（5 桁）ごとの数。地図に打つ（国の機関には団体コードが無いので入らない）。
        $body['aggs']['agency_codes'] = [
            'terms' => ['field' => 'agency_code', 'size' => GYOSEI_SEARCH_AGENCY_CODE_FACET_SIZE, 'order' => ['documents' => 'desc']],
            'aggs' => $byDocuments,
        ];
    }

    return [
        'q' => $q,
        'sort' => $sort,
        'page' => $page,
        'per_page' => $perPage,
        'filters' => array_filter(['area' => $area, 'agency' => $agency, 'agency_code' => $agencyCode, 'tag' => $tag, 'route' => $route,
            'case' => $caseId, 'year_from' => $yearFrom, 'year_to' => $yearTo, 'since' => $since, 'until' => $until],
            static fn($value) => $value !== null),
        'proximity_ranked' => $proximityRanked,
        'include_facets' => $includeFacets,
        'tags' => $tags,
        'body' => $body,
    ];
}

function gyosei_search_highlight(array $hit, string $field): string
{
    $values = $hit['highlight'][$field] ?? null;
    return is_array($values) ? trim(implode(' … ', array_map('strval', $values))) : '';
}

function gyosei_search_shape_hit(array $hit, array $tags): ?array
{
    $source = is_array($hit['_source'] ?? null) ? $hit['_source'] : [];
    $caseId = (string)($source['case_id'] ?? '');
    $doc = (string)($source['doc'] ?? '');
    if (preg_match(GYOSEI_ID_PATTERN, $caseId) !== 1 || preg_match('/^[0-9]{2,3}$/', $doc) !== 1) {
        return null;
    }
    $docUrl = gyosei_api_doc_url($caseId, $doc);
    $pdfUrl = '/data/gyosei/' . rawurlencode($caseId) . '/' . rawurlencode($doc) . '.pdf';
    $matches = [];
    foreach ($hit['inner_hits']['pages']['hits']['hits'] ?? [] as $inner) {
        if (!is_array($inner)) {
            continue;
        }
        $number = (int)($inner['_source']['page'] ?? 0);
        $excerpt = trim(preg_replace('/\s+/u', ' ', gyosei_search_highlight($inner, 'body')) ?? '');
        $matches[] = [
            'page' => $number,
            'excerpt' => $excerpt,
            // 抜粋に当たった語が入っているか。件名・文書の名前・機関の名前だけで当たったときは入らず、頁の頭が出る。
            'excerpt_has_hit' => str_contains($excerpt, '[[['),
            'url' => $docUrl . '#p' . $number,
            'pdf_url' => $pdfUrl . '#page=' . $number,
        ];
    }
    $label = (string)($source['doc_label'] ?? '');
    return [
        'id' => "gyosei:{$caseId}:{$doc}",
        'case_id' => $caseId,
        'doc' => $doc,
        'title' => (string)($source['title'] ?? ''),
        'title_highlight' => gyosei_search_highlight($hit, 'title'),
        'document_label' => $label !== '' ? $label : (string)($source['kind'] ?? ''),
        'kind' => (string)($source['kind'] ?? ''),
        'agency' => (string)($source['agency'] ?? ''),
        'subgroup' => (string)($source['subgroup'] ?? ''),
        'area' => (string)($source['area'] ?? ''),
        'area_name' => (string)($source['area'] ?? '') === 'kuni' ? '国' : (string)($source['group'] ?? ''),
        'route' => (string)($source['route'] ?? ''),
        'requested_on' => isset($source['requested_on']) ? (string)$source['requested_on'] : null,
        'document_date' => (string)($source['doc_date'] ?? '') !== '' ? (string)$source['doc_date'] : null,
        'tags' => gyosei_api_tag_list((array)($source['tags'] ?? []), $tags),
        'pages' => (int)($source['pages'] ?? 0),
        'text_source' => (string)($source['text_source'] ?? ''),
        'url' => $docUrl,
        'case_url' => gyosei_api_case_url($caseId),
        'pdf_url' => $pdfUrl,
        'api_document_url' => '/api/gyosei-document.php?case=' . rawurlencode($caseId) . '&doc=' . rawurlencode($doc),
        'matches' => $matches,
    ];
}

/** 集計を key と count（文書の数）の並びにする。 */
function gyosei_search_shape_facets(array $aggregations): array
{
    $facets = [];
    foreach (['areas', 'tags', 'agencies', 'agency_codes'] as $name) {
        $facets[$name] = [];
        foreach ($aggregations[$name]['buckets'] ?? [] as $bucket) {
            // 国の機関は団体コードが空なので、団体コードの集計には入れない。
            if (is_array($bucket) && isset($bucket['key']) && (string)$bucket['key'] !== '') {
                $facets[$name][] = ['key' => (string)$bucket['key'], 'count' => (int)($bucket['documents']['value'] ?? $bucket['doc_count'] ?? 0)];
            }
        }
    }
    return $facets;
}

function gyosei_search_shape_response(array $response, array $request): array
{
    $items = [];
    foreach ($response['hits']['hits'] ?? [] as $hit) {
        $item = is_array($hit) ? gyosei_search_shape_hit($hit, $request['tags']) : null;
        if ($item !== null) {
            $items[] = $item;
        }
    }
    $total = (int)($response['aggregations']['documents']['value'] ?? count($items));
    $payload = [
        'status' => 'ok',
        'query' => $request['q'],
        'sort' => $request['sort'],
        'proximity_ranked' => $request['proximity_ranked'],
        // 当たった文書（案件の中の 1 つの PDF）の数。1 つの文書で頁がいくつ当たっても 1 件。
        'total' => $total,
        'total_relation' => $total > 10000 ? 'approximate' : 'eq',
        'page' => $request['page'],
        'per_page' => $request['per_page'],
        'filters' => (object)$request['filters'],
        'items' => $items,
    ];
    if ($request['include_facets']) {
        $payload['aggregations'] = gyosei_search_shape_facets(is_array($response['aggregations'] ?? null) ? $response['aggregations'] : []);
    }
    return $payload;
}

function gyosei_search_execute(array $query, ?callable $http = null, ?array $tags = null): array
{
    $request = gyosei_search_build_request($query, $tags);
    $http ??= 'miyabe_search_http_request';
    $response = $http('POST', '/' . miyabe_search_alias_for_type('gyosei') . '/_search', $request['body']);
    return gyosei_search_shape_response(is_array($response) ? $response : [], $request);
}

// /api/gyosei-search.php の入口。OpenSearch の生のエラーには索引の世代名が入るので、応答には出さない。
function gyosei_search_handle(): never
{
    try {
        gyosei_api_respond(gyosei_search_execute($_GET), 200, true);
    } catch (GyoseiApiError $error) {
        gyosei_api_respond(['status' => $error->statusCode, 'error' => $error->getMessage()], $error->httpStatus);
    } catch (MiyabeOpenSearchException $error) {
        error_log('[api/gyosei-search] ' . $error->getMessage());
        gyosei_api_respond(['status' => $error->errorCode, 'error' => '行政文書の全文検索は現在利用できません。'], $error->httpStatus);
    } catch (Throwable $error) {
        error_log('[api/gyosei-search] ' . $error->getMessage());
        gyosei_api_respond(['status' => 'error', 'error' => '行政文書を検索できませんでした。'], 500);
    }
}
