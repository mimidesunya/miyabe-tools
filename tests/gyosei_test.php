<?php
declare(strict_types=1);

// 行政文書の画面の部品（lib/gyosei.php）。`php tests/gyosei_test.php` で走る。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei.php';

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

// 文字起こしの表示
$html = gyosei_render_ocr("### --右\n8川区田第441号\n令和8年10月29日\n### --\n\n# 開示請求承諾通知書\n\n| 名称 | 池上<br>文書 |\n| :--- | :--- |\n| 方法 | **電磁的記録** |\n\n<script>alert(1)</script>");
check('寄せの印は出さない', !str_contains($html, '###') && !str_contains($html, '--右'));
check('同じ段落の行は改行でつなぐ', str_contains($html, '<p>8川区田第441号<br>令和8年10月29日</p>'));
check('見出しは太字の段落', str_contains($html, '<p class="ocr-heading">開示請求承諾通知書</p>'));
check('表は表にし、区切りの行は出さない', substr_count($html, '<tr>') === 2 && !str_contains($html, ':---'));
check('表の中の <br> は改行に戻す', str_contains($html, '<td>池上<br>文書</td>'));
check('短い欄には印を付けない・長い欄には最低の幅の印を付ける', gyosei_ocr_cell_class(' 池上<br>文書 ') === '' && gyosei_ocr_cell_class('市協議会事務所の会議室') === ' class="ocr-m"' && gyosei_ocr_cell_class(str_repeat('長い理由', 6)) === ' class="ocr-l"');
check('太字', str_contains($html, '<strong>電磁的記録</strong>'));
check('ほかの HTML はエスケープする', str_contains($html, '&lt;script&gt;') && !str_contains($html, '<script>'));

// OCR のそのままの文字
$plain = gyosei_render_plain("| 表ではない\n# 見出しでもない\n\n<b>次</b>\n二行目");
check('OCR の文字は行のまま・段落は空いた行で', $plain === "<p>| 表ではない<br># 見出しでもない</p>\n<p>&lt;b&gt;次&lt;/b&gt;<br>二行目</p>");

// 一覧の分け方
$grouped = gyosei_case_groups([
    ['id' => 'a', 'group' => '神奈川県', 'agency_code' => '14130', 'subgroup' => '川崎市', 'requested_on' => '2026-10-15'],
    ['id' => 'b', 'group' => 'その他', 'agency_code' => '', 'subgroup' => '協議会', 'requested_on' => '2020-01-01'],
    ['id' => 'c', 'group' => '国', 'agency_code' => '', 'subgroup' => '法務省', 'requested_on' => '2021-01-01'],
    ['id' => 'd', 'group' => '北海道', 'agency_code' => '01000', 'subgroup' => '北海道', 'requested_on' => '2015-09-16'],
    ['id' => 'e', 'group' => '神奈川県', 'agency_code' => '14000', 'subgroup' => '神奈川県', 'requested_on' => '2009-09-13'],
]);
check('国・都道府県（コードの順）・その他', array_column($grouped, 'name') === ['国', '北海道', '神奈川県', 'その他']);
check('都道府県の中は県を先に、市町村はコードの順', array_column($grouped[2]['cases'], 'id') === ['e', 'a']);
check('地域の鍵（国・コードの上 2 桁・その他）', array_column($grouped, 'key') === ['kuni', '01', '14', 'sonota']);
check('年', gyosei_case_year(['requested_on' => '2025-00-00']) === '2025' && gyosei_case_year(['requested_on' => '0000-00-00']) === '' && gyosei_case_year([]) === '');
check('年ごとの件数は新しい年から', gyosei_year_counts([
    ['requested_on' => '2020-01-01'], ['requested_on' => '2026-10-15'], ['requested_on' => '2020-05-01'], ['requested_on' => ''],
]) === [2026 => 1, 2020 => 2]);
$agencies = gyosei_agency_years([
    ['id' => 'k1', 'subgroup' => '川崎市', 'agency' => '川崎市', 'requested_on' => '2026-10-15'],
    ['id' => 'k2', 'subgroup' => '川崎市', 'agency' => '川崎市', 'requested_on' => '2026-01-01'],
    ['id' => 'k3', 'subgroup' => '川崎市', 'agency' => '川崎市', 'requested_on' => '2024-03-01'],
    ['id' => 'y1', 'subgroup' => '横浜市', 'agency' => '横浜市', 'requested_on' => '2025-02-01'],
]);
check('団体ごと、その中は年ごと（並びはそのまま）', array_column($agencies, 'name') === ['川崎市', '横浜市']
    && $agencies[0]['count'] === 3 && array_column($agencies[0]['years'], 'year') === ['2026', '2024']
    && array_column($agencies[0]['years'][0]['cases'], 'id') === ['k1', 'k2']);
check('日付の見出し', gyosei_date_heading(['route' => '公開請求']) === '請求した日' && gyosei_date_heading(['route' => 'ウェブ']) === '保存した日' && gyosei_date_heading(['route' => '窓口']) === '入手した日');

// 名前と日付
check('補足の 2 つ目からは括弧', gyosei_document_label(['kind' => '決定通知', 'detail' => '部分公開_田島支所']) === '部分公開（田島支所）');
check('補足が無ければ種類', gyosei_document_label(['kind' => '請求書', 'detail' => '']) === '請求書');
check('日付', gyosei_date_label('2026-10-29') === '2026年10月29日');
check('日の分からない日付', gyosei_date_label('2025-12-00') === '2025年12月' && gyosei_date_label('2025-00-00') === '2025年');
check('大きさ', gyosei_bytes_label(24472249) === '24.5MB' && gyosei_bytes_label(90727) === '91KB');

// 読み込み（id と文書の番号は決まった形だけ）
$dir = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'gyosei-test-' . getmypid();
mkdir($dir . DIRECTORY_SEPARATOR . 'a-1', 0777, true);
file_put_contents($dir . '/a-1/case.json', json_encode([
    'id' => 'a-1', 'agency' => '川崎市', 'title' => '池上', 'requested_on' => '2026-10-15',
    'documents' => [['file' => '01.pdf', 'text' => '01.json', 'kind' => '開示文書', 'detail' => '第1回', 'pages' => 2]],
]));
file_put_contents($dir . '/a-1/01.json', json_encode(['pages' => ['一頁', '']]));
putenv('MIYABE_GYOSEI_DIR=' . $dir);
$case = gyosei_case('a-1');
check('案件を読む', $case !== null && $case['agency'] === '川崎市');
check('決まった形でない id は読まない', gyosei_case('../a-1') === null && gyosei_case('A-1') === null);
check('一覧', count(gyosei_cases()) === 1);
$document = $case !== null ? gyosei_document($case, '01') : null;
check('文書を読む', $document !== null && gyosei_document_pages($case, $document) === ['一頁', '']);
check('無い文書・形の違う番号', $case !== null && gyosei_document($case, '02') === null && gyosei_document($case, '1') === null && gyosei_document($case, '../01') === null);
check('PDF の URL', $document !== null && gyosei_pdf_url($case, $document) === '/data/gyosei/a-1/01.pdf');
check('一覧は case.json から件数と頁数を数える', ($cases = gyosei_cases()) !== [] && $cases[0]['documents'] === 1 && $cases[0]['pages'] === 2);
file_put_contents($dir . '/a-1/01.json', json_encode(['pages' => ['一行'], 'format' => 'plain']));
check('OCR の文字の書き方', $document !== null && gyosei_document_text($case, $document)['format'] === 'plain');
file_put_contents($dir . '/index.json', json_encode(['cases' => [['id' => 'a-1', 'title' => '池上', 'documents' => 3, 'pages' => 9], ['id' => '../x']]]));
check('index.json があればそれを読む（形の違う id は捨てる）', ($cases = gyosei_cases()) !== [] && count($cases) === 1 && $cases[0]['documents'] === 3);
check('index.json に分野が無ければ分野は空', gyosei_tags() === []);
file_put_contents($dir . '/index.json', json_encode([
    'tags' => [
        ['key' => 'dowa', 'label' => '同和・部落問題', 'description' => '説明'],
        ['key' => 'jutaku', 'label' => '住宅', 'description' => ''],
        ['key' => 'Bad Key', 'label' => '形の違う鍵'],
    ],
    'cases' => [['id' => 'a-1', 'title' => '池上', 'tags' => ['dowa'], 'documents' => 3, 'pages' => 9]],
]));
$tags = gyosei_tags();
check('分野の決まりを順に読む（形の違う鍵は捨てる）', array_keys($tags) === ['dowa', 'jutaku'] && $tags['dowa']['label'] === '同和・部落問題');
check('分野ごとの件数（0 件の分野は出さない）', gyosei_tag_counts(gyosei_cases(), $tags) === ['dowa' => 1]);
unlink($dir . '/index.json');
array_map('unlink', glob($dir . '/a-1/*') ?: []);
rmdir($dir . '/a-1');
rmdir($dir);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件失敗\n");
    exit(1);
}
echo "すべて通過\n";
