<?php
declare(strict_types=1);

// 行政文書の API（lib/gyosei_api.php の一覧・1 件、lib/gyosei_search.php の全文検索）。`php tests/gyosei_search_test.php` で走る。
// 束は一時フォルダに作り、OpenSearch は手元の固定応答に差し替える。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_search.php';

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

function fails(callable $action, int $status, string $code): bool
{
    try {
        $action();
    } catch (GyoseiApiError $error) {
        return $error->httpStatus === $status && $error->statusCode === $code;
    }
    return false;
}

function remove_tree(string $path): void
{
    if (!is_dir($path)) {
        @unlink($path);
        return;
    }
    foreach (scandir($path) ?: [] as $name) {
        if ($name !== '.' && $name !== '..') {
            remove_tree($path . DIRECTORY_SEPARATOR . $name);
        }
    }
    @rmdir($path);
}

$root = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'gyosei-search-test-' . bin2hex(random_bytes(4));
register_shutdown_function(static fn() => remove_tree($root));
$json = static fn(array $value): string => json_encode($value, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
mkdir("{$root}/14130-2026-10-15-ikegami", 0777, true);
mkdir("{$root}/kuni-2024-08-00-bb014f", 0777, true);
$ikegami = [
    'id' => '14130-2026-10-15-ikegami', 'agency' => '川崎市', 'agency_code' => '14130', 'group' => '神奈川県', 'subgroup' => '川崎市',
    'title' => '池上環境改善連絡会', 'route' => '公開請求', 'requested_on' => '2026-10-15', 'tags' => ['gikai', 'unknown'],
    'request_text' => '池上環境改善連絡会に関する一切の文書',
    'decisions' => [['date' => '2026-10-29', 'number' => '8川区田第441号', 'result' => '部分公開', 'withheld_reason' => '個人の名前']],
    'documents' => [
        ['file' => '01.pdf', 'text' => '01.json', 'kind' => '開示文書', 'detail' => '第1回_次第', 'date' => '2016-03-01', 'pages' => 3,
            'text_source' => 'transcript'],
    ],
];
file_put_contents("{$root}/14130-2026-10-15-ikegami/case.json", $json($ikegami));
file_put_contents("{$root}/14130-2026-10-15-ikegami/01.json", $json(['format' => 'markdown', 'pages' => [
    "### --右\n令和8年\n\n# 池上 **連絡会**\n| 名称 | 池上<br>町内会 |\n| :--- | :--- |",
    '',
    str_repeat('あ', 50),
]]));
$kuni = [
    'id' => 'kuni-2024-08-00-bb014f', 'agency' => '国税庁', 'group' => '国', 'subgroup' => '財務省', 'title' => '確認事項の保有状況',
    'route' => '議会', 'requested_on' => '2024-08-00', 'tags' => ['dowa'],
    'documents' => [['file' => '01.pdf', 'text' => '01.json', 'kind' => '資料', 'detail' => '保有状況の回答', 'pages' => 1]],
];
file_put_contents("{$root}/kuni-2024-08-00-bb014f/case.json", $json($kuni));
file_put_contents("{$root}/kuni-2024-08-00-bb014f/01.json", $json(['format' => 'plain', 'pages' => ['保有していない']]));
$summary = static fn(array $case): array => array_diff_key($case, ['documents' => true, 'decisions' => true, 'request_text' => true])
    + ['documents' => count($case['documents']), 'pages' => array_sum(array_column($case['documents'], 'pages')), 'summary' => ''];
file_put_contents("{$root}/index.json", $json([
    'tags' => [
        ['key' => 'dowa', 'label' => '同和・部落問題', 'description' => '同和行政'],
        ['key' => 'gikai', 'label' => '議会・会議録', 'description' => '会議録'],
    ],
    'cases' => [$summary($ikegami), $summary($kuni)],
]));
putenv('MIYABE_GYOSEI_DIR=' . $root);

// 案件の一覧
$all = gyosei_cases_api([]);
check('一覧は日付の新しい順', $all['total'] === 2 && $all['items'][0]['id'] === '14130-2026-10-15-ikegami');
check('一覧の 1 件の形', $all['items'][0]['area'] === '14' && $all['items'][0]['area_name'] === '神奈川県'
    && $all['items'][0]['year'] === '2026' && $all['items'][0]['documents'] === 1 && $all['items'][0]['pages'] === 3
    && $all['items'][0]['url'] === '/gyosei/?case=14130-2026-10-15-ikegami'
    && $all['items'][0]['tags'] === [['key' => 'gikai', 'label' => '議会・会議録']]);
check('分野の決まりを件数つきで添える', $all['tags'][0] === ['key' => 'dowa', 'label' => '同和・部落問題', 'description' => '同和行政', 'cases' => 1]);
check('国で絞る', array_column(gyosei_cases_api(['area' => 'kuni'])['items'], 'id') === ['kuni-2024-08-00-bb014f']);
check('都道府県コードで絞る', array_column(gyosei_cases_api(['pref_code' => '14'])['items'], 'id') === ['14130-2026-10-15-ikegami']);
check('分野・年・機関・言葉で絞る', gyosei_cases_api(['tag' => 'dowa'])['total'] === 1
    && gyosei_cases_api(['year' => '2024'])['items'][0]['id'] === 'kuni-2024-08-00-bb014f'
    && gyosei_cases_api(['agency' => '財務省'])['total'] === 1
    && gyosei_cases_api(['q' => '池上 連絡会'])['total'] === 1 && gyosei_cases_api(['q' => '池上 保有'])['total'] === 0);
check('頁送り', gyosei_cases_api(['per_page' => '1', 'page' => '2'])['items'][0]['id'] === 'kuni-2024-08-00-bb014f');
check('一覧の条件を確かめる', fails(fn() => gyosei_cases_api(['area' => '48']), 400, 'invalid_request')
    && fails(fn() => gyosei_cases_api(['area' => 'kuni', 'pref_code' => '13']), 400, 'invalid_request')
    && fails(fn() => gyosei_cases_api(['tag' => 'nope']), 400, 'invalid_request')
    && fails(fn() => gyosei_cases_api(['year' => '26']), 400, 'invalid_request')
    && fails(fn() => gyosei_cases_api(['per_page' => '101']), 400, 'invalid_request'));

// 案件 1 件と文書の文字
$case = gyosei_document_api(['case' => '14130-2026-10-15-ikegami']);
check('案件の中身', $case['case']['request_text'] === '池上環境改善連絡会に関する一切の文書'
    && $case['case']['decisions'][0]['result'] === '部分公開' && !isset($case['document']));
check('文書の一覧', $case['case']['document_list'][0]['doc'] === '01' && $case['case']['document_list'][0]['label'] === '第1回（次第）'
    && $case['case']['document_list'][0]['pdf_url'] === '/data/gyosei/14130-2026-10-15-ikegami/01.pdf');
$doc = gyosei_document_api(['case' => '14130-2026-10-15-ikegami', 'doc' => '01']);
check('頁ごとに印を付け、文字起こしの印は外す', $doc['document']['text']
    === "〔1頁〕\n令和8年\n\n池上 連絡会\n名称 池上 町内会\n\n〔2頁〕\n（文字なし）\n\n〔3頁〕\n" . str_repeat('あ', 50));
check('全部返したら続きは無い', $doc['document']['next_page'] === null && $doc['document']['truncated'] === false
    && $doc['document']['id'] === 'gyosei:14130-2026-10-15-ikegami:01');
$cut = gyosei_document_api(['case' => '14130-2026-10-15-ikegami', 'doc' => '01', 'max_chars' => '40']);
check('字数の上限で切り、続きの頁を知らせる', $cut['document']['page_to'] === 2 && $cut['document']['next_page'] === 3
    && $cut['document']['truncated'] === true);
$head = gyosei_document_api(['case' => '14130-2026-10-15-ikegami', 'doc' => '01', 'page_from' => '3', 'max_chars' => '10']);
check('1 頁目から上限を超えるときは頭だけ', mb_strlen($head['document']['text']) === 10 && $head['document']['truncated'] === true
    && $head['document']['page_from'] === 3 && $head['document']['page_to'] === 3);
check('検索の結果の id で読む', gyosei_document_api(['id' => 'gyosei:kuni-2024-08-00-bb014f:01'])['document']['text'] === "〔1頁〕\n保有していない");
check('無い案件・文書は 404、形の違う id は 400', fails(fn() => gyosei_document_api(['case' => 'nope']), 404, 'not_found')
    && fails(fn() => gyosei_document_api(['case' => '14130-2026-10-15-ikegami', 'doc' => '02']), 404, 'not_found')
    && fails(fn() => gyosei_document_api(['id' => 'gyosei:../x']), 400, 'invalid_request')
    && fails(fn() => gyosei_document_api([]), 400, 'invalid_request')
    && fails(fn() => gyosei_document_api(['case' => '14130-2026-10-15-ikegami', 'doc' => '01', 'page_from' => '3', 'page_to' => '2']), 400, 'invalid_request'));

// 全文検索の条件
$request = gyosei_search_build_request(['q' => '池上', 'area' => '14', 'tag' => 'gikai', 'agency' => '川崎市', 'case' => '14130-2026-10-15-ikegami',
    'year_from' => '2020', 'year_to' => '2026', 'route' => '公開請求', 'page' => '2', 'per_page' => '5']);
$filters = $request['body']['query']['bool']['filter'];
check('地域・分野・入手の経路・案件で絞る', in_array(['term' => ['area' => '14']], $filters, true)
    && in_array(['term' => ['tags' => 'gikai']], $filters, true) && in_array(['term' => ['route' => '公開請求']], $filters, true)
    && in_array(['term' => ['case_id' => '14130-2026-10-15-ikegami']], $filters, true));
check('機関は機関名か府省で絞る', in_array(['bool' => ['should' => [['term' => ['agency' => '川崎市']], ['term' => ['subgroup' => '川崎市']]],
    'minimum_should_match' => 1]], $filters, true));
check('年の範囲は日付で絞る', in_array(['range' => ['requested_on' => ['gte' => '2020-01-01', 'lte' => '2026-12-31', 'format' => 'yyyy-MM-dd']]], $filters, true));
check('頁送りと、文書ごとにまとめる', $request['body']['from'] === 5 && $request['body']['size'] === 5
    && $request['body']['collapse']['field'] === 'doc_key' && $request['body']['collapse']['inner_hits']['name'] === 'pages');
check('既定は関連度順', $request['sort'] === 'relevance' && array_keys($request['body']['sort'][0])[0] === '_score');
check('日付順', array_keys(gyosei_search_build_request(['q' => '池上', 'sort' => 'date'])['body']['sort'][0])[0] === 'requested_on');
$and = gyosei_search_build_request(['q' => '池上 町内会']);
check('2 語の AND は、近くに現れた頁を先に', $and['proximity_ranked'] === true
    && isset($and['body']['query']['bool']['should'][0]['constant_score']));
$fields = $and['body']['query']['bool']['must'][0]['bool']['should'][0]['simple_query_string']['fields'];
check('機関と文書の名前も引く', in_array('agency_text^2', $fields, true) && in_array('doc_label^1.5', $fields, true));
check('お知らせの検索の項目は変わらない', !in_array('agency_text^2',
    miyabe_search_build_query_clause('ごみ', 'news')['must'][0]['bool']['should'][0]['simple_query_string']['fields'], true));
check('検索の条件を確かめる', fails(fn() => gyosei_search_build_request([]), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => str_repeat('あ', 201)]), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => 'x', 'sort' => 'z']), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => 'x', 'tag' => 'nope']), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => 'x', 'case' => '../x']), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => 'x', 'year_from' => '2026', 'year_to' => '2020']), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => 'x', 'per_page' => '31']), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => 'x', 'agency_code' => '1413']), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => 'x', 'since' => '2024-02-30']), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['q' => 'x', 'since' => '2025-01-01', 'until' => '2024-12-31']), 400, 'invalid_request')
    && fails(fn() => gyosei_search_build_request(['sort' => 'date']), 400, 'invalid_request'));

// サイトの検索の画面から: 団体コード・日付で絞る。検索語が無ければ、絞った中を日付の新しい順に。
$byCode = gyosei_search_build_request(['q' => '池上', 'agency_code' => '14130', 'since' => '2024-04-01', 'until' => '2026-03-31',
    'year_from' => '2025']);
$codeFilters = $byCode['body']['query']['bool']['filter'];
check('団体コードで絞る', in_array(['term' => ['agency_code' => '14130']], $codeFilters, true));
check('年と日付の両方なら狭いほう', in_array(['range' => ['requested_on' => ['gte' => '2025-01-01', 'lte' => '2026-03-31',
    'format' => 'yyyy-MM-dd']]], $codeFilters, true));
$listing = gyosei_search_build_request(['agency_code' => '14130']);
check('検索語なしは、絞った中を日付順に', $listing['q'] === '' && $listing['sort'] === 'date'
    && array_keys($listing['body']['query']['bool']['must'][0]) === ['match_all']
    && array_keys($listing['body']['sort'][0])[0] === 'requested_on' && $listing['proximity_ranked'] === false);

// 全文検索の応答の形
$hit = [
    '_source' => ['doc_key' => 'gyosei:14130-2026-10-15-ikegami:01', 'case_id' => '14130-2026-10-15-ikegami', 'doc' => '01', 'pages' => 3,
        'area' => '14', 'group' => '神奈川県', 'subgroup' => '川崎市', 'agency' => '川崎市', 'tags' => ['gikai', 'zzz'], 'route' => '公開請求',
        'kind' => '開示文書', 'doc_label' => '第1回（次第）', 'doc_date' => '2016-03-01', 'title' => '池上環境改善連絡会',
        'requested_on' => '2026-10-15', 'text_source' => 'transcript'],
    'highlight' => ['title' => ['[[[池上]]]環境改善連絡会']],
    'inner_hits' => ['pages' => ['hits' => ['hits' => [
        ['_source' => ['page' => 3], 'highlight' => ['body' => ["[[[池上]]]町\n内会"]]],
        ['_source' => ['page' => 1], 'highlight' => []],
    ]]]],
];
$calls = [];
$http = static function (string $method, string $path, array $body) use (&$calls, $hit): array {
    $calls[] = [$method, $path];
    return ['hits' => ['hits' => [$hit, ['_source' => ['case_id' => '../x', 'doc' => '01']]]], 'aggregations' => ['documents' => ['value' => 7]]];
};
$result = gyosei_search_execute(['q' => '池上'], $http);
check('OpenSearch の別名 miyabe-gyosei-current を引く', $calls[0] === ['POST', '/miyabe-gyosei-current/_search']);
check('文書の数を返し、形の違う当たりは捨てる', $result['total'] === 7 && count($result['items']) === 1);
$item = $result['items'][0];
check('文書の id と行き先', $item['id'] === 'gyosei:14130-2026-10-15-ikegami:01'
    && $item['url'] === '/gyosei/?case=14130-2026-10-15-ikegami&doc=01'
    && $item['pdf_url'] === '/data/gyosei/14130-2026-10-15-ikegami/01.pdf'
    && $item['api_document_url'] === '/api/gyosei-document.php?case=14130-2026-10-15-ikegami&doc=01');
check('当たった頁の番号・抜粋・頁への行き先', $item['matches'][0] === ['page' => 3, 'excerpt' => '[[[池上]]]町 内会', 'excerpt_has_hit' => true,
    'url' => '/gyosei/?case=14130-2026-10-15-ikegami&doc=01#p3', 'pdf_url' => '/data/gyosei/14130-2026-10-15-ikegami/01.pdf#page=3']
    && $item['matches'][1]['excerpt_has_hit'] === false);
check('分野は名前つき（決まりに無い鍵は落とす）', $item['tags'] === [['key' => 'gikai', 'label' => '議会・会議録']]);
check('件名の強調と文書の名前', $item['title_highlight'] === '[[[池上]]]環境改善連絡会' && $item['document_label'] === '第1回（次第）');
$faceted = gyosei_search_build_request(['q' => '池上', 'include_facets' => '1']);
check('集計は頼まれたときだけ、文書の数で', !isset($request['body']['aggs']['areas'])
    && $faceted['body']['aggs']['tags']['terms']['field'] === 'tags'
    && $faceted['body']['aggs']['areas']['aggs']['documents']['cardinality']['field'] === 'doc_key'
    && $faceted['body']['aggs']['agency_codes']['terms']['field'] === 'agency_code'
    && $faceted['body']['aggs']['agency_codes']['terms']['size'] === 50);
$facets = gyosei_search_shape_response(['aggregations' => ['documents' => ['value' => 2],
    'areas' => ['buckets' => [['key' => '14', 'doc_count' => 5, 'documents' => ['value' => 2]], 'x']],
    'agency_codes' => ['buckets' => [['key' => '14130', 'doc_count' => 5, 'documents' => ['value' => 2]]]]]], $faceted);
check('集計の形', $facets['aggregations']['areas'] === [['key' => '14', 'count' => 2]] && $facets['aggregations']['tags'] === []
    && $facets['aggregations']['agency_codes'] === [['key' => '14130', 'count' => 2]]);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件失敗\n");
    exit(1);
}
echo "すべて通過\n";
