<?php
declare(strict_types=1);

// 国連の人権文書の全文検索（/api/un-search.php・MCP の search_un_documents・/un/ の検索）。
//
// 索引は tools/un_docs/un_search.py が作る OpenSearch の miyabe-un-current。文書の頁 1 つと、UHRI の勧告の
// 段落 1 つがそれぞれ 1 文書。検索では同じ文書の頁を 1 件にまとめ（collapse）、当たった頁を 3 つまで返す。
//
// 本文は英語なので、本文は english 分析器（語幹をそろえる）で引く。日本語の検索語のうち、決まった言葉
// （部落・ヘイトスピーチ・アイヌなど。UN_SEARCH_GLOSSARY）は、その日本語か英語の言い回しのどれかに広げる。
// 日本語は、日本語の見出し（委員会・種類）と、日本語の NGO の文書の本文と、政府の仮訳の頁（lang=ja）に当たる。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'opensearch_search.php';
require_once __DIR__ . DIRECTORY_SEPARATOR . 'un_docs_api.php';

const UN_SEARCH_MAX_QUERY_CHARS = 200;
const UN_SEARCH_MAX_PER_PAGE = 30;
const UN_SEARCH_MAX_PAGES = 3;

// 日本語の検索語 → 英語の言い回し（simple_query_string の書き方）。長い言葉から先に置き換える。
const UN_SEARCH_GLOSSARY = [
    '部落差別' => '(buraku | dowa | "descent-based")',
    '部落' => '(buraku | dowa | "descent-based")',
    '同和' => '(buraku | dowa | "descent-based")',
    '世系' => 'descent',
    'アイヌ' => 'ainu',
    '琉球' => '(ryukyu | "lew chew")',
    '沖縄' => 'okinawa',
    '在日コリアン' => '(zainichi | korean)',
    '在日朝鮮人' => '(zainichi | korean)',
    '在日韓国人' => '(zainichi | korean)',
    '朝鮮学校' => '("korean schools" | "korean school" | chosen | choson)',
    '朝鮮' => 'korean',
    'ヘイトスピーチ' => '"hate speech"',
    'ヘイトクライム' => '("hate crime" | "hate crimes")',
    '憎悪' => 'hatred',
    '人種差別' => '("racial discrimination" | racism)',
    '人種' => 'racial',
    '差別禁止法' => '("anti-discrimination law" | "anti-discrimination legislation" | "comprehensive legislation")',
    '差別' => 'discrimination',
    '技能実習' => '"technical intern"',
    '外国人労働者' => '("foreign workers" | "migrant workers")',
    '移住労働者' => '"migrant workers"',
    '移住者' => 'migrants',
    '移民' => '(migrants | immigrants)',
    '外国人' => '(foreigners | "non-citizens" | "foreign nationals")',
    '難民' => 'refugees',
    '庇護' => 'asylum',
    '入管' => 'immigration',
    '収容' => 'detention',
    '慰安婦' => '"comfort women"',
    '性奴隷' => '"sexual slavery"',
    '女性差別' => '"discrimination against women"',
    '女性' => 'women',
    '性的指向' => '"sexual orientation"',
    '性自認' => '"gender identity"',
    '同性婚' => '"same-sex"',
    '同性' => '"same-sex"',
    'ハンセン病' => '(leprosy | hansen)',
    '婚外子' => '("out of wedlock" | "non-marital")',
    '先住民族' => 'indigenous',
    '先住民' => 'indigenous',
    '少数者' => 'minorities',
    'マイノリティ' => 'minorities',
    '障害者' => '"persons with disabilities"',
    '障害' => 'disabilities',
    '宗教' => '(religion | religious)',
    '死刑' => '"death penalty"',
    '代用監獄' => '("substitute detention" | daiyo)',
    '拷問' => 'torture',
    '国内人権機関' => '"national human rights institution"',
    '子ども' => 'children',
    '児童' => 'children',
    '表現の自由' => '"freedom of expression"',
];

/** 日本語の決まった言葉を英語の言い回しに広げ、AND・OR・NOT を simple_query_string の書き方にする。 */
function un_search_expand_query(string $q): string
{
    $q = preg_replace('/\s+(?:OR|ＯＲ)\s+/u', ' | ', $q) ?? $q;
    $q = preg_replace('/(^|\s)(?:NOT|ＮＯＴ)\s+/u', '$1-', $q) ?? $q;
    $q = preg_replace('/\s+(?:AND|ＡＮＤ)\s+/u', ' ', $q) ?? $q;
    $terms = array_keys(UN_SEARCH_GLOSSARY);
    usort($terms, static fn(string $a, string $b): int => mb_strlen($b) <=> mb_strlen($a));
    $parts = preg_split('/("[^"]*")/u', $q, -1, PREG_SPLIT_DELIM_CAPTURE) ?: [$q];
    foreach ($parts as $index => $part) {
        if (str_starts_with($part, '"')) {
            continue;  // 引用符の中（完全一致）はそのまま
        }
        // 長い言葉から、印（\x01番号\x02）に置き換えてから戻す（短い言葉が長い言葉の英語に二重に当たらないように）。
        $marks = [];
        foreach ($terms as $number => $term) {
            if (str_contains($part, $term)) {
                $part = str_replace($term, " \x01{$number}\x02 ", $part);
                $marks[$number] = UN_SEARCH_GLOSSARY[$term];
            }
        }
        // 日本語の言葉そのもの（政府の仮訳・日本語の NGO の文書に当たる）と英語の言い回しの、どれかに当たればよい。
        $parts[$index] = preg_replace_callback('/\x01(\d+)\x02/', static fn(array $m): string => '(' . $terms[(int)$m[1]] . ' | ' . $marks[(int)$m[1]] . ')', $part) ?? $part;
    }
    $joined = preg_replace('/\s+/u', ' ', implode('', $parts)) ?? '';
    // 置き換えで「-」と言葉の間に空白が入ると否定にならないので詰める。
    return trim(preg_replace('/(^|[\s(])-\s+/u', '$1-', $joined) ?? $joined);
}

/** 検索の条件を読み、OpenSearch に送る本文を作る。 */
function un_search_build_request(array $query): array
{
    $q = trim((string)(un_api_param($query, 'q') ?? ''));
    if (mb_strlen($q) > UN_SEARCH_MAX_QUERY_CHARS) {
        throw new UnApiError(400, 'invalid_request', 'q は ' . UN_SEARCH_MAX_QUERY_CHARS . ' 文字以内で指定してください。');
    }
    $kind = un_api_choice($query, 'kind', ['document', 'recommendation'], '文書か勧告か');
    $committee = un_api_body($query);
    $source = un_api_choice($query, 'source', array_keys(un_sources()), '出典');
    $topic = un_api_choice($query, 'topic', array_keys(un_topics()), '主題');
    $type = un_api_param($query, 'type');
    $docId = un_api_param($query, 'doc');
    if ($docId !== null) {
        [$docKind, $docId] = un_api_parse_id($docId);
        if ($docKind !== 'document') {
            throw new UnApiError(400, 'invalid_request', 'doc は文書の id（un:<文書>）です。');
        }
    }
    if ($q === '' && $committee === null && $source === null && $topic === null && $type === null && $docId === null) {
        throw new UnApiError(400, 'invalid_request', 'q（検索語）を指定してください。検索語を省略する場合は body・topic・source・type で絞り込んでください。文書の一覧だけが必要な場合は /api/un-documents.php も利用できます。');
    }
    $sort = un_api_choice($query, 'sort', ['relevance', 'date'], '並び順') ?? ($q === '' ? 'date' : 'relevance');
    $yearFrom = un_api_year($query, 'year_from');
    $yearTo = un_api_year($query, 'year_to');
    if ($yearFrom !== null && $yearTo !== null && $yearFrom > $yearTo) {
        throw new UnApiError(400, 'invalid_request', 'year_from は year_to 以下にしてください。');
    }
    $page = un_api_int($query, 'page', 1, 1, MIYABE_SEARCH_MAX_RESULT_WINDOW);
    $perPage = un_api_int($query, 'per_page', 10, 1, UN_SEARCH_MAX_PER_PAGE);
    if ($page * $perPage > MIYABE_SEARCH_MAX_RESULT_WINDOW) {
        throw new UnApiError(400, 'invalid_request', 'page × per_page は ' . MIYABE_SEARCH_MAX_RESULT_WINDOW . ' までです。');
    }
    $includeFacets = in_array(un_api_param($query, 'include_facets'), ['1', 'true', 'yes'], true);

    $expanded = $q === '' ? '' : un_search_expand_query($q);
    $must = $expanded === '' ? [['match_all' => (object)[]]] : [[
        'simple_query_string' => [
            'query' => $expanded,
            'fields' => ['text', 'text.cjk', 'title^2', 'title_ja^2', 'type_ja^2', 'symbol.text^4'],
            'default_operator' => 'and',
            'flags' => 'AND|OR|NOT|PHRASE|PRECEDENCE|WHITESPACE|ESCAPE',
        ],
    ]];
    $filters = [];
    foreach (['kind' => $kind, 'committee' => $committee, 'source' => $source, 'topics' => $topic, 'type_ja.keyword' => $type,
        'doc_id' => $docId] as $field => $value) {
        if ($value !== null) {
            $filters[] = ['term' => [$field => $value]];
        }
    }
    if ($yearFrom !== null || $yearTo !== null) {
        $filters[] = ['range' => ['year' => array_filter(['gte' => $yearFrom, 'lte' => $yearTo], static fn($value) => $value !== null)]];
    }
    $sortSpec = $sort === 'date'
        ? [['year' => ['order' => 'desc', 'missing' => '_last']], ['date' => ['order' => 'desc', 'missing' => '_last']], ['_score' => ['order' => 'desc']]]
        : [['_score' => ['order' => 'desc']], ['year' => ['order' => 'desc', 'missing' => '_last']]];
    $highlight = [
        'pre_tags' => ['[[['],
        'post_tags' => [']]]'],
        'fields' => [
            'text' => ['fragment_size' => 200, 'number_of_fragments' => 1, 'no_match_size' => 160],
            'text.cjk' => ['fragment_size' => 120, 'number_of_fragments' => 1],
        ],
    ];
    $body = [
        'from' => ($page - 1) * $perPage,
        'size' => $perPage,
        'track_total_hits' => MIYABE_SEARCH_MAX_RESULT_WINDOW,
        'query' => ['bool' => ['must' => $must, 'filter' => $filters]],
        'sort' => $sortSpec,
        'collapse' => [
            'field' => 'doc_key',
            'inner_hits' => [
                'name' => 'pages',
                'size' => UN_SEARCH_MAX_PAGES,
                'sort' => [['_score' => ['order' => 'desc']], ['page' => ['order' => 'asc']]],
                '_source' => ['page', 'lang'],
                'highlight' => $highlight,
            ],
            'max_concurrent_group_searches' => 4,
        ],
        '_source' => ['excludes' => ['text']],
        'aggs' => ['documents' => ['cardinality' => ['field' => 'doc_key', 'precision_threshold' => 10000]]],
    ];
    if ($includeFacets) {
        $byDocuments = ['documents' => ['cardinality' => ['field' => 'doc_key', 'precision_threshold' => 1000]]];
        foreach (['kinds' => 'kind', 'bodies' => 'committee', 'topics' => 'topics', 'sources' => 'source'] as $name => $field) {
            $body['aggs'][$name] = ['terms' => ['field' => $field, 'size' => 40, 'order' => ['documents' => 'desc']], 'aggs' => $byDocuments];
        }
    }
    return [
        'q' => $q,
        'expanded' => $expanded,
        'sort' => $sort,
        'page' => $page,
        'per_page' => $perPage,
        'filters' => array_filter(['kind' => $kind, 'body' => $committee, 'source' => $source,
            'topic' => $topic, 'type' => $type, 'doc' => $docId === null ? null : 'un:' . $docId,
            'year_from' => $yearFrom, 'year_to' => $yearTo], static fn($value) => $value !== null),
        'include_facets' => $includeFacets,
        'body' => $body,
    ];
}

function un_search_highlight(array $hit): string
{
    foreach (['text', 'text.cjk'] as $field) {
        $values = $hit['highlight'][$field] ?? null;
        if (is_array($values) && $values !== []) {
            $text = trim(preg_replace('/\s+/u', ' ', implode(' … ', array_map('strval', $values))) ?? '');
            if ($field === 'text.cjk' || str_contains($text, '[[[')) {
                return $text;
            }
            $fallback = $text;
        }
    }
    return $fallback ?? '';
}

function un_search_shape_hit(array $hit): ?array
{
    $source = is_array($hit['_source'] ?? null) ? $hit['_source'] : [];
    $docId = (string)($source['doc_id'] ?? '');
    $matches = [];
    foreach ($hit['inner_hits']['pages']['hits']['hits'] ?? [] as $inner) {
        if (!is_array($inner)) {
            continue;
        }
        $matches[] = ['page' => (int)($inner['_source']['page'] ?? 0), 'lang' => (string)($inner['_source']['lang'] ?? 'en') === 'ja' ? 'ja' : 'en',
            'excerpt' => un_search_highlight($inner)];
    }
    if (($source['kind'] ?? '') === 'recommendation') {
        $item = un_recommendation($docId);
        if ($item === null) {
            return null;
        }
        $shaped = un_api_recommendation_item($item);
        $excerpt = $matches[0]['excerpt'] ?? '';
        unset($shaped['text']);
        return ['kind' => 'recommendation'] + $shaped + ['excerpt' => $excerpt, 'excerpt_has_hit' => str_contains($excerpt, '[[[')];
    }
    $document = un_document($docId);
    if ($document === null) {
        return null;
    }
    $shaped = un_api_document_item($document);
    $translation = un_translation($document);
    foreach ($matches as &$match) {
        // 政府の仮訳の頁に当たったもの（lang=ja）は、仮訳の頁の呼び名・OCR・元の PDF の頁にする。
        $pageSource = $match['lang'] === 'ja' && $translation !== null ? $translation : $document;
        $match['page_unit'] = un_page_word($pageSource);
        $match['ocr'] = in_array($match['page'], un_ocr_pages($pageSource), true);
        $match['excerpt_has_hit'] = str_contains($match['excerpt'], '[[[');
        $match['url'] = ($match['lang'] === 'ja' ? un_translation_url($docId) : un_doc_url($docId)) . '&page=' . $match['page'] . '#p' . $match['page'];
        $filePage = un_file_page_url($pageSource, $match['page']);
        if ($filePage !== '') {
            $match['original_file_page_url'] = $filePage;
        }
    }
    unset($match);
    return ['kind' => 'document'] + $shaped + ['matches' => $matches];
}

function un_search_shape_facets(array $aggregations): array
{
    $facets = [];
    foreach (['kinds', 'bodies', 'topics', 'sources'] as $name) {
        $facets[$name] = [];
        foreach ($aggregations[$name]['buckets'] ?? [] as $bucket) {
            if (is_array($bucket) && isset($bucket['key']) && (string)$bucket['key'] !== '') {
                $facets[$name][] = ['key' => (string)$bucket['key'], 'count' => (int)($bucket['documents']['value'] ?? $bucket['doc_count'] ?? 0)];
            }
        }
    }
    return $facets;
}

function un_search_shape_response(array $response, array $request): array
{
    $items = [];
    foreach ($response['hits']['hits'] ?? [] as $hit) {
        $item = is_array($hit) ? un_search_shape_hit($hit) : null;
        if ($item !== null) {
            $items[] = $item;
        }
    }
    $total = (int)($response['aggregations']['documents']['value'] ?? count($items));
    $payload = [
        'status' => 'ok',
        'query' => $request['q'],
        // 日本語の決まった言葉を英語に広げたあとの検索語（OpenSearch に渡したもの）。
        'query_expanded' => $request['expanded'],
        'sort' => $request['sort'],
        // 当たった文書（頁がいくつ当たっても 1 件）と勧告の段落の数。
        'total' => $total,
        'total_relation' => $total > 10000 ? 'approximate' : 'eq',
        'page' => $request['page'],
        'per_page' => $request['per_page'],
        'filters' => (object)$request['filters'],
        'items' => $items,
        'note' => UN_LANGUAGE_NOTE,
    ];
    if ($request['include_facets']) {
        $payload['aggregations'] = un_search_shape_facets(is_array($response['aggregations'] ?? null) ? $response['aggregations'] : []);
    }
    return $payload;
}

function un_search_execute(array $query, ?callable $http = null): array
{
    $request = un_search_build_request($query);
    $http ??= 'miyabe_search_http_request';
    $response = $http('POST', '/' . miyabe_search_alias_for_type('un') . '/_search', $request['body']);
    return un_search_shape_response(is_array($response) ? $response : [], $request);
}

// /api/un-search.php の入口。OpenSearch の生のエラーには索引の世代名が入るので、応答には出さない。
function un_search_handle(): never
{
    try {
        un_api_respond(un_search_execute($_GET), 200, true);
    } catch (UnApiError $error) {
        un_api_respond(['status' => $error->statusCode, 'error' => $error->getMessage()], $error->httpStatus);
    } catch (MiyabeOpenSearchException $error) {
        error_log('[api/un-search] ' . $error->getMessage());
        un_api_respond(['status' => $error->errorCode, 'error' => '国連の文書の全文検索は現在利用できません。'], $error->httpStatus);
    } catch (Throwable $error) {
        error_log('[api/un-search] ' . $error->getMessage());
        un_api_respond(['status' => 'error', 'error' => '国連の文書を検索できませんでした。'], 500);
    }
}
