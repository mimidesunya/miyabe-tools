<?php
declare(strict_types=1);

// 自治体の予算書・決算書などの検索と文書 1 つ（lib/zaisei_search.php）。`php tests/zaisei_search_test.php` で走る。
// OpenSearch は手元の固定応答に差し替える。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'zaisei_search.php';

$failures = 0;

function check(string $label, bool $ok): void
{
    global $failures;
    if (!$ok) {
        $failures++;
        fwrite(STDERR, "FAIL: {$label}\n");
        return;
    }
    echo "ok: {$label}\n";
}

function fails(array $query, int $status = 400, string $code = 'invalid_request', string $action = 'zaisei_search_request'): bool
{
    try {
        $action($query);
    } catch (ZaiseiApiError $error) {
        return $error->httpStatus === $status && $error->statusCode === $code;
    }
    return false;
}

// 条件
$request = zaisei_search_request(['q' => '隣保館', 'slug' => '14130-kawasaki-shi', 'pref_code' => '14', 'kind' => 'yosan',
    'year_from' => '2020', 'year_to' => '2025', 'page' => '2', 'per_page' => '5']);
$filters = $request['body']['query']['bool']['filter'];
check('自治体・種類・年度で絞る', $filters === [['term' => ['code' => '14130']], ['term' => ['kind' => 'yosan']],
    ['range' => ['fiscal_year' => ['gte' => 2020, 'lte' => 2025]]]]);
check('文書ごとにまとめて頁を送る', $request['body']['from'] === 5 && $request['body']['size'] === 5
    && $request['body']['collapse']['field'] === 'doc_key' && $request['body']['_source'] === ['excludes' => ['body']]);
check('既定は関連度順、日付順は年度', $request['sort'] === 'relevance'
    && array_key_first(zaisei_search_request(['q' => '隣保館', 'sort' => 'date'])['body']['sort'][0]) === 'fiscal_year');
check('都道府県と年度 1 つ', zaisei_search_request(['q' => '隣保館', 'pref_code' => '8', 'fiscal_year' => '2024'])['body']['query']['bool']['filter']
    === [['term' => ['pref_code' => '08']], ['range' => ['fiscal_year' => ['gte' => 2024, 'lte' => 2024]]]]);
$fields = $request['body']['query']['bool']['must'][0]['bool']['should'][0]['simple_query_string']['fields'];
check('自治体の名前・種類・年度も引く', in_array('label^1.5', $fields, true));
check('2 語の AND は、近くに現れた頁を先に', zaisei_search_request(['q' => '隣保館 工事'])['proximity_ranked'] === true);
$listing = zaisei_search_request(['municipality_code' => '141305']);
check('検索語なしは、自治体の文書を年度の順に', $listing['sort'] === 'date' && array_keys($listing['body']['query']['bool']['must'][0]) === ['match_all']
    && $listing['filters'] === ['municipality_code' => '14130']);
check('自治体は名前でも', zaisei_search_request(['q' => 'x', 'municipality' => '川崎市'])['filters']['municipality_code'] === '14130'
    && zaisei_search_request(['q' => 'x', 'municipality' => '東京都 府中市'])['filters']['municipality_code'] === '13206'
    && zaisei_search_request(['q' => 'x', 'municipality' => '府中市', 'pref_code' => '34'])['filters']['municipality_code'] === '34208');
check('同じ名前が 2 つなら候補を出す', fails(['q' => 'x', 'municipality' => '府中市'], 422, 'ambiguous_municipality')
    && fails(['q' => 'x', 'municipality' => 'ない市'], 422, 'municipality_not_found'));
check('条件を確かめる', fails([]) && fails(['pref_code' => '14']) && fails(['q' => str_repeat('あ', 201)]) && fails(['q' => 'x', 'kind' => 'nope'])
    && fails(['q' => 'x', 'pref_code' => '48']) && fails(['q' => 'x', 'slug' => '../x']) && fails(['q' => 'x', 'fiscal_year' => 'R7'])
    && fails(['q' => 'x', 'year_from' => '2025', 'year_to' => '2020']) && fails(['q' => 'x', 'sort' => 'z'])
    && fails(['q' => 'x', 'per_page' => '31']) && fails(['q' => 'x', 'page' => '1000', 'per_page' => '30']) && fails(['q' => ['x']]));

// 応答の形
$source = ['doc_key' => 'zaisei:14130-kawasaki-shi:ab12cd34ef56', 'slug' => '14130-kawasaki-shi', 'code' => '14130', 'pref_code' => '14',
    'pref_name' => '神奈川県', 'municipality_name' => '川崎市', 'kind' => 'yosan', 'title' => '一般会計予算書', 'heading' => '令和7年度',
    'fiscal_year' => 2025, 'year_label' => '令和7年度', 'file_type' => 'pdf', 'pages' => 300, 'unit' => 'page', 'parts' => 290,
    'text_status' => 'ok', 'text_source' => 'ocr:ndlocr-lite', 'fetched_on' => '2026-12-20', 'missing_since' => '2026-12-01',
    'source_url' => 'https://example.jp/yosan.pdf#x', 'page_url' => 'javascript:alert(1)', 'page_title' => '予算'];
$hit = ['_source' => $source, 'highlight' => ['title' => ['一般会計[[[予算]]]書']], 'inner_hits' => ['pages' => ['hits' => ['hits' => [
    ['_source' => ['page' => 120], 'highlight' => ['body' => ["[[[隣保館]]]\n工事費"]]],
    ['_source' => ['page' => 1], 'highlight' => ['body' => ['頁の頭']]],
]]]]];
$noText = ['_source' => ['doc_key' => 'zaisei:14130-kawasaki-shi:ffff0000ffff', 'kind' => 'seimu', 'title' => '領収書等', 'text_status' => 'receipts',
    'unit' => 'none', 'file_type' => 'pdf', 'source_url' => 'https://example.jp/r.pdf'],
    'inner_hits' => ['pages' => ['hits' => ['hits' => [['_source' => ['page' => 0]]]]]]];
$calls = [];
$http = static function (string $method, string $path, array $body) use (&$calls, $hit, $noText): array {
    $calls[] = [$method, $path];
    return ['hits' => ['hits' => [$hit, $noText, ['_source' => ['doc_key' => 'zaisei:../x:1']]]], 'aggregations' => [
        'documents' => ['value' => 12000],
        'prefectures' => ['buckets' => [['key' => '14', 'doc_count' => 9, 'documents' => ['value' => 2]]]],
        'municipalities' => ['buckets' => [['key' => '14130-kawasaki-shi', 'doc_count' => 9, 'documents' => ['value' => 2]]]],
        'kinds' => ['buckets' => []]]];
};
$result = zaisei_search_execute(['q' => '隣保館', 'include_facets' => '1'], $http);
check('別名 miyabe-zaisei-current を引く', $calls === [['POST', '/miyabe-zaisei-current/_search']]);
check('文書の数と、形の違う当たりを捨てること', $result['total'] === 12000 && $result['total_relation'] === 'approximate' && count($result['items']) === 2);
$item = $result['items'][0];
check('題名・出どころ・断り', $item['kind_label'] === '予算書' && $item['fiscal_year'] === 2025 && $item['ocr'] === true && $item['has_text'] === true
    && $item['missing_since'] === '2026-12-01' && $item['title_highlight'] === '一般会計[[[予算]]]書'
    && $item['url'] === '/zaisei/?doc=14130-kawasaki-shi:ab12cd34ef56' && $item['page_url'] === null);
check('当たった頁と原本のその頁', $item['matches'][0] === ['page' => 120, 'page_label' => '120ページ', 'excerpt' => '[[[隣保館]]] 工事費',
    'excerpt_has_hit' => true, 'url' => '/zaisei/?doc=14130-kawasaki-shi:ab12cd34ef56&page=120#p120',
    'source_page_url' => 'https://example.jp/yosan.pdf#page=120'] && $item['matches'][1]['excerpt_has_hit'] === false);
check('文字の無い文書は理由を書く', $result['items'][1]['has_text'] === false && $result['items'][1]['matches'] === []
    && str_contains((string)$result['items'][1]['text_note'], '領収書'));
check('集計の形', $result['aggregations']['prefectures'] === [['key' => '14', 'count' => 2]]
    && $result['aggregations']['municipalities'] === [['key' => '14130-kawasaki-shi', 'count' => 2]] && $result['aggregations']['kinds'] === []);

// 文書 1 つ
$texts = [1 => '一', 3 => str_repeat('三', 30), 4 => '四'];
$read = static function (string $method, string $path, array $body) use ($source, $texts): array {
    $filter = $body['query']['bool']['filter'];
    if ($filter[0]['term']['doc_key'] !== 'zaisei:14130-kawasaki-shi:ab12cd34ef56') {
        return ['hits' => ['hits' => []]];
    }
    $hits = [];
    foreach ($texts as $number => $text) {
        if ($number >= $filter[1]['range']['page']['gte'] && count($hits) < $body['size']) {
            $hits[] = ['_source' => $source + ['page' => $number, 'body' => $text]];
        }
    }
    return ['hits' => ['hits' => $hits]];
};
$id = 'zaisei:14130-kawasaki-shi:ab12cd34ef56';
$document = zaisei_document_api(['id' => $id], $read)['document'];
check('頁ごとに印を付け、文字のない頁は飛ばす', $document['text'] === "〔1頁〕\n一\n\n〔3頁〕\n" . $texts[3] . "\n\n〔4頁〕\n四"
    && $document['page_to'] === 4 && $document['next_page'] === null && $document['truncated'] === false);
$cut = zaisei_document_api(['id' => '14130-kawasaki-shi:ab12cd34ef56', 'max_chars' => '20'], $read)['document'];
check('字数の上限で、頁の切れ目で止める', $cut['text'] === "〔1頁〕\n一" && $cut['next_page'] === 3 && $cut['truncated'] === true);
$long = zaisei_document_api(['id' => $id, 'page_from' => '2', 'page_to' => '3', 'max_chars' => '10'], $read)['document'];
check('1 頁で上限を超えるときは、その頁を切る', mb_strlen($long['text']) === 10 && $long['page_to'] === 3 && $long['truncated'] === true);
check('無い文書・形の違う id', (static function () use ($read): bool {
    try {
        zaisei_document_api(['id' => 'zaisei:14130-kawasaki-shi:0000'], $read);
    } catch (ZaiseiApiError $error) {
        return $error->httpStatus === 404;
    }
    return false;
})() && fails(['id' => 'zaisei:../x:1'], 400, 'invalid_request', 'zaisei_document_api') && fails([], 400, 'invalid_request', 'zaisei_document_api'));

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件失敗\n");
    exit(1);
}
echo "すべて通過\n";
