<?php
declare(strict_types=1);

// 入札の分析（lib/nyusatsu.php と lib/nyusatsu/*.md）。`php tests/nyusatsu_test.php` で走る。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'nyusatsu.php';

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

$dir = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'nyusatsu_test_' . getmypid();
mkdir($dir);
$write = static function (string $name, string $verdict, int $order, bool $draft = false, string $pref = '神奈川県') use ($dir): void {
    file_put_contents($dir . DIRECTORY_SEPARATOR . $name . '.md', "---\ntitle: {$name}の入札の分析\nplace: {$name}\npref: {$pref}\nverdict: {$verdict}\ncases: 1200\norder: {$order}\nsummary: まとめ\n" . ($draft ? "draft: true\n" : '') . "---\n本文\n");
};
$write('b-shi', 'nashi', 2);
$write('a-shi', 'nashi', 1);
$write('c-shi', 'fushin', 3);
$write('d-shi', 'kininaru', 4, true);
$write('e-shi', 'okashii', 5);
$write('f-shi', 'nashi', 1, false, '大分県');
$write('g-shi', 'nashi', 1, false, '埼玉県');
putenv('MIYABE_NYUSATSU_DIR=' . $dir);

putenv('MIYABE_NOTES_SHOW_DRAFTS=0');
$prefs = nyusatsu_by_prefecture();
check('都道府県は国のコードの順', array_keys($prefs) === ['埼玉県', '神奈川県', '大分県']);
$groups = $prefs['神奈川県'];
check('不審な点ありを先に、下書きだけの判定は出さない', array_keys($groups) === ['fushin', 'nashi']);
check('同じ判定の中は自治体の順', array_column($groups['nashi'], 'slug') === ['a-shi', 'b-shi']);
check('下書きは開けない', nyusatsu_load('d-shi') === null);
check('判定の値がおかしい頁は出さない', nyusatsu_load('e-shi') === null);
check('名前のおかしい頁は出さない', nyusatsu_load('../notes') === null && nyusatsu_load('nai') === null);
check('件数を数として読む', nyusatsu_load('a-shi')['cases'] === 1200);
putenv('MIYABE_NOTES_SHOW_DRAFTS=1');
check('手元では下書きも出す', nyusatsu_load('d-shi')['draft'] === true);
array_map('unlink', glob($dir . DIRECTORY_SEPARATOR . '*.md') ?: []);
rmdir($dir);
putenv('MIYABE_NYUSATSU_DIR');

// 載せている頁
$real = [];
foreach (nyusatsu_by_prefecture() as $pref => $groups) {
    check("{$pref}: 都道府県の名前が正しい", in_array($pref, municipality_prefecture_names(), true));
    foreach ($groups as $verdict => $items) {
        $real[$verdict] = array_merge($real[$verdict] ?? [], $items);
    }
}
$slugs = [];
foreach ($real as $verdict => $items) {
    foreach ($items as $item) {
        $slugs[] = $item['slug'];
        $label = $item['slug'];
        check("{$label}: 題・自治体名・まとめがある", $item['title'] !== '' && $item['place'] !== '' && $item['summary'] !== '');
        check("{$label}: 計算の失敗や、会社名の差し替えの印が残っていない", preg_match('/〔|〕|\bnan\b|None|\{|\}/u', $item['body'] . $item['summary']) === 0);
        if ($verdict === 'fushin' || $verdict === 'kininaru') {
            // 不審な点には、結論・確率・根拠・正常な説明・確かめる方法をいつもそろえる
            $n = preg_match_all('/^\*\*結論：/mu', $item['body']);
            check("{$label}: どの不審な点にも5つの項目がある", $n > 0
                && substr_count($item['body'], '### 偶然に起こる確率') === $n
                && substr_count($item['body'], '### 不審と考える根拠') === $n
                && substr_count($item['body'], '### 正常な入札として説明できるか') === $n
                && substr_count($item['body'], '### 確認する方法') === $n);
        }
    }
}
check('頁がある', $slugs !== []);

// ページのない自治体の一覧。ページのある都道府県は、ページとこの一覧で、都道府県と全市町村がちょうどそろう（東京都は都だけを調べている。北方領土の6村は除く）
$master = [];
foreach (array_slice(file(dirname(__DIR__) . '/data/municipalities/municipality_master.tsv', FILE_IGNORE_NEW_LINES) ?: [], 1) as $line) {
    $row = explode("\t", $line);
    if ($row[1] === 'prefecture' || ($row[1] === 'municipality' && str_ends_with($row[3], '000') && !in_array($row[2], ['01695', '01696', '01697', '01698', '01699', '01700'], true))) {
        $master[$row[5]][] = $row[7];
    }
}
$pages = [];
foreach ($real as $items) {
    foreach ($items as $item) {
        $pages[$item['pref']][] = $item['place'];
    }
}
foreach ($pages as $pref => $places) {
    if ($pref === '東京都') {
        continue;
    }
    $missing = array_merge([], ...array_column(NYUSATSU_MISSING[$pref] ?? [], 'places'));
    check("{$pref}: ページのある市町村を「ページのない自治体」に載せていない", array_intersect($missing, $places) === []);
    check("{$pref}: 同じ自治体を2回載せていない", count($missing) === count(array_unique($missing)));
    check("{$pref}: 都道府県と全市町村に、ページか、ページのない理由がある", array_diff($master[$pref], $missing, $places) === [] && array_diff($missing, $master[$pref]) === []);
}
check('ページのない都道府県を一覧に載せていない', array_diff(array_keys(NYUSATSU_MISSING), array_keys($pages)) === []);

exit($failures === 0 ? 0 : 1);
