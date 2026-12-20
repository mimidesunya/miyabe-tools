<?php
declare(strict_types=1);

// 国連の人権文書（lib/un_docs.php・lib/un_docs_api.php の一覧・1 件、lib/un_docs_search.php の全文検索）。
// `php tests/un_docs_test.php` で走る。束は一時フォルダに作り、OpenSearch は手元の固定応答に差し替える。

$root = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'un-docs-test-' . bin2hex(random_bytes(4));
putenv('MIYABE_UN_DIR=' . $root);

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'un_docs_search.php';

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
    } catch (UnApiError $error) {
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

register_shutdown_function(static fn() => remove_tree($root));
$json = static fn(array $value): string => json_encode($value, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
mkdir("{$root}/docs", 0777, true);
file_put_contents("{$root}/index.json", $json([
    'topics' => [['key' => 'buraku', 'label' => '部落（世系による差別）', 'pattern' => 'buraku'], ['key' => 'ainu', 'label' => 'アイヌ', 'pattern' => 'ainu']],
    'bodies' => [['key' => 'CERD', 'label' => '人種差別撤廃委員会'], ['key' => 'UPR', 'label' => '普遍的定期的審査（UPR）']],
    'sources' => [['key' => 'tb', 'label' => '条約機関の日本の審査'], ['key' => 'upr', 'label' => 'UPR']],
    'documents' => [
        ['id' => 'cerd-c-jpn-co-10-11', 'symbol' => 'CERD/C/JPN/CO/10-11', 'source' => 'tb', 'body' => 'CERD', 'type' => 'Concluding observations',
            'type_ja' => '総括所見', 'title' => '', 'title_ja' => '人種差別撤廃委員会の総括所見', 'date' => '2018-09-26', 'year' => 2018,
            'pages' => 3, 'paged' => true, 'chars' => 30, 'topics' => ['buraku' => 2, 'ainu' => 5], 'ocr_pages' => [3],
            'page_url' => 'https://example.org/page', 'file_url' => 'https://example.org/file.pdf', 'file_type' => 'pdf',
            'ja' => ['source' => 'gender', 'source_name' => '内閣府', 'site' => '内閣府ホームページ', 'terms' => '公共データ利用規約（第1.0版）',
                'title' => '総括所見（仮訳）', 'url' => 'https://example.go.jp/co_j.pdf', 'page_url' => 'https://example.go.jp/',
                'pages' => 2, 'paged' => true, 'ocr_pages' => [2], 'chars' => 20]],
        ['id' => 'int-cerd-ngo-jpn-1', 'symbol' => 'INT/CERD/NGO/JPN/1', 'source' => 'tb', 'body' => 'CERD', 'type' => 'NGO',
            'type_ja' => 'NGO などの情報', 'title' => '', 'lead' => 'IMADR Buraku Liberation League', 'title_ja' => '人種差別撤廃委員会のNGO などの情報',
            'date' => null, 'year' => null, 'pages' => 1, 'paged' => false, 'chars' => 10, 'topics' => ['buraku' => 9]],
        ['id' => 'bad id', 'symbol' => 'x'],
    ],
]));
file_put_contents("{$root}/docs/cerd-c-jpn-co-10-11.json", $json(['id' => 'cerd-c-jpn-co-10-11', 'pages' => ['Page one text', 'Ainu people', 'Buraku'],
    'ja_pages' => ['総括所見の訳', '部落の人々']]));
file_put_contents("{$root}/docs/int-cerd-ngo-jpn-1.json", $json(['id' => 'int-cerd-ngo-jpn-1', 'pages' => ['Buraku report']]));
file_put_contents("{$root}/recommendations.json", $json(['items' => [
    ['id' => 'rec-0123456789ab', 'symbol' => 'A/HRC/53/15', 'body' => 'UPR', 'type' => 'Recommendations', 'date' => '2023-02-22', 'year' => 2023,
        'upr_cycle' => 'Cycle 4', 'recommending' => ['Sierra Leone'], 'positions' => ['Noted'], 'themes' => ['Racial discrimination'],
        'persons' => [], 'topics' => ['buraku'], 'text' => 'Adopt a comprehensive anti-discrimination law.'],
]]));

// 束を読む
check('壊れた id の文書は読まない', count(un_documents()) === 2 && un_document('bad id') === null);
check('主題は言及の多い順', array_column(un_document_topics(un_document('cerd-c-jpn-co-10-11')), 'key') === ['ainu', 'buraku']);
check('頁ありの PDF は元の頁へのリンク', un_file_page_url(un_document('cerd-c-jpn-co-10-11'), 2) === 'https://example.org/file.pdf#page=2');
check('Word などは区切り', un_page_word(un_document('int-cerd-ngo-jpn-1')) === '区切り');
check('日付の見出し', un_date_label(un_document('cerd-c-jpn-co-10-11')) === '2018年9月26日');
check('仮訳の頁', un_document_pages('cerd-c-jpn-co-10-11', 'ja') === ['総括所見の訳', '部落の人々']
    && un_translation(un_document('int-cerd-ngo-jpn-1')) === null);
check('仮訳の元の PDF の頁', un_file_page_url(un_translation(un_document('cerd-c-jpn-co-10-11')), 2) === 'https://example.go.jp/co_j.pdf#page=2');

// 一覧
$list = un_api_list(['topic' => 'buraku']);
check('主題の一覧は言及の多い順', array_column($list['items'], 'id') === ['un:int-cerd-ngo-jpn-1', 'un:cerd-c-jpn-co-10-11']);
check('主題の一覧は言及の数を添える', ($list['items'][0]['topic_mentions'] ?? 0) === 9);
check('委員会は小文字でも', un_api_list(['body' => 'cerd'])['total'] === 2);
check('知らない委員会は 400', fails(static fn() => un_api_list(['body' => 'XYZ']), 400, 'invalid_request'));
check('言葉は記号・見出し・書き出しから', array_column(un_api_list(['q' => 'imadr'])['items'], 'id') === ['un:int-cerd-ngo-jpn-1']);
check('年まで: 年の無い文書は外す', un_api_list(['year_to' => '2020'])['total'] === 1);
check('topic の無い sort=topic は 400', fails(static fn() => un_api_list(['sort' => 'topic']), 400, 'invalid_request'));

// 1 件
$doc = un_api_document(['id' => 'un:cerd-c-jpn-co-10-11', 'page_from' => '2']);
check('頁の印つきの文字（OCR の頁は印に OCR）', $doc['document']['text']['text'] === "〔2頁〕\nAinu people\n\n〔3頁・OCR〕\nBuraku"
    && $doc['document']['text']['next_page'] === null && $doc['document']['ocr_pages'] === [3]);
$ja = un_api_document(['id' => 'un:cerd-c-jpn-co-10-11', 'lang' => 'ja']);
check('lang=ja は仮訳の頁（印に仮訳）', $ja['document']['text']['text'] === "〔1頁・仮訳〕\n総括所見の訳\n\n〔2頁・仮訳・OCR〕\n部落の人々"
    && $ja['document']['text']['lang'] === 'ja' && $ja['document']['translation_ja']['credit'] === '出典：内閣府ホームページ「総括所見（仮訳）」'
    && $ja['document']['translation_ja']['url'] === '/un/?doc=cerd-c-jpn-co-10-11&lang=ja');
check('仮訳の無い文書の lang=ja は 404', fails(static fn() => un_api_document(['id' => 'un:int-cerd-ngo-jpn-1', 'lang' => 'ja']), 404, 'not_found'));
check('仮訳の無い文書は translation_ja が null', un_api_document(['id' => 'un:int-cerd-ngo-jpn-1'])['document']['translation_ja'] === null);
$cut = un_api_document(['id' => 'cerd-c-jpn-co-10-11', 'max_chars' => '20']);
check('max_chars で頁の切れ目で止める', $cut['document']['text']['page_to'] === 1 && $cut['document']['text']['next_page'] === 2
    && $cut['document']['text']['truncated'] === true);
$rec = un_api_document(['id' => 'un:rec-0123456789ab']);
check('勧告の id は段落を返す', $rec['kind'] === 'recommendation' && $rec['recommendation']['recommending_states'] === ['Sierra Leone']);
check('無い文書は 404', fails(static fn() => un_api_document(['id' => 'un:nope']), 404, 'not_found'));
check('形の違う id は 400', fails(static fn() => un_api_document(['id' => '../etc']), 400, 'invalid_request'));

// 検索語の日本語の置き換え
check('部落は日本語か英語の言い回しに', un_search_expand_query('部落') === '(部落 | (buraku | dowa | "descent-based"))');
check('OR・NOT', un_search_expand_query('アイヌ OR 琉球 NOT 沖縄') === '(アイヌ | ainu) | (琉球 | (ryukyu | "lew chew")) -(沖縄 | okinawa)');
check('置き換えた言葉の否定', un_search_expand_query('差別 -部落') === '(差別 | discrimination) -(部落 | (buraku | dowa | "descent-based"))');
check('長い言葉を先に', un_search_expand_query('部落差別') === '(部落差別 | (buraku | dowa | "descent-based"))');
check('引用符の中は置き換えない', un_search_expand_query('"部落"') === '"部落"');
check('英語はそのまま', un_search_expand_query('hate speech') === 'hate speech');

// 検索の組み立て
$request = un_search_build_request(['q' => '部落', 'body' => 'cerd', 'topic' => 'buraku', 'year_from' => '2010', 'doc' => 'un:cerd-c-jpn-co-10-11']);
$filters = $request['body']['query']['bool']['filter'];
check('委員会・主題・文書で絞る', in_array(['term' => ['committee' => 'CERD']], $filters, true) && in_array(['term' => ['topics' => 'buraku']], $filters, true)
    && in_array(['term' => ['doc_id' => 'cerd-c-jpn-co-10-11']], $filters, true));
check('年の範囲', in_array(['range' => ['year' => ['gte' => 2010]]], $filters, true));
check('文書ごとにまとめる', $request['body']['collapse']['field'] === 'doc_key');
check('検索語も絞り込みも無いと 400', fails(static fn() => un_search_build_request([]), 400, 'invalid_request'));
check('勧告の id で doc は 400', fails(static fn() => un_search_build_request(['q' => 'x', 'doc' => 'un:rec-0123456789ab']), 400, 'invalid_request'));
check('検索語なしは日付の順', un_search_build_request(['topic' => 'ainu'])['sort'] === 'date');

// 検索の結果
$sent = null;
$http = static function (string $method, string $path, array $body) use (&$sent): array {
    $sent = [$method, $path];
    return [
        'hits' => ['hits' => [
            ['_source' => ['doc_id' => 'cerd-c-jpn-co-10-11', 'kind' => 'document'], 'inner_hits' => ['pages' => ['hits' => ['hits' => [
                ['_source' => ['page' => 3], 'highlight' => ['text' => ['the [[[Buraku]]] people']]],
            ]]]]],
            ['_source' => ['doc_id' => 'cerd-c-jpn-co-10-11', 'kind' => 'document'], 'inner_hits' => ['pages' => ['hits' => ['hits' => [
                ['_source' => ['page' => 2, 'lang' => 'ja'], 'highlight' => ['text.cjk' => ['[[[部落]]]の人々']]],
            ]]]]],
            ['_source' => ['doc_id' => 'rec-0123456789ab', 'kind' => 'recommendation'], 'inner_hits' => ['pages' => ['hits' => ['hits' => [
                ['_source' => ['page' => 1], 'highlight' => ['text' => ['Adopt a [[[law]]]']]],
            ]]]]],
            ['_source' => ['doc_id' => 'gone', 'kind' => 'document']],
        ]],
        'aggregations' => ['documents' => ['value' => 2]],
    ];
};
$found = un_search_execute(['q' => 'buraku'], $http);
check('別名に送る', $sent === ['POST', '/miyabe-un-current/_search']);
check('束に無い当たりは落とす', count($found['items']) === 3 && $found['total'] === 2);
check('文書の当たりは頁と元の PDF の頁', $found['items'][0]['matches'][0]['url'] === '/un/?doc=cerd-c-jpn-co-10-11&page=3#p3'
    && $found['items'][0]['matches'][0]['original_file_page_url'] === 'https://example.org/file.pdf#page=3'
    && $found['items'][0]['matches'][0]['excerpt_has_hit'] === true && $found['items'][0]['matches'][0]['ocr'] === true);
check('仮訳の頁の当たりは仮訳の頁へ', $found['items'][1]['matches'][0]['lang'] === 'ja'
    && $found['items'][1]['matches'][0]['url'] === '/un/?doc=cerd-c-jpn-co-10-11&lang=ja&page=2#p2'
    && $found['items'][1]['matches'][0]['original_file_page_url'] === 'https://example.go.jp/co_j.pdf#page=2'
    && $found['items'][1]['matches'][0]['ocr'] === true && $found['items'][0]['matches'][0]['lang'] === 'en');
check('勧告の当たりは抜粋と勧告した国', $found['items'][2]['kind'] === 'recommendation' && $found['items'][2]['excerpt'] === 'Adopt a [[[law]]]'
    && !isset($found['items'][2]['text']));

if ($failures > 0) {
    fwrite(STDERR, "{$failures} failure(s)\n");
    exit(1);
}
echo "all ok\n";
