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
$write = static function (string $name, string $verdict, int $order, bool $draft = false) use ($dir): void {
    file_put_contents($dir . DIRECTORY_SEPARATOR . $name . '.md', "---\ntitle: {$name}の入札の分析\nplace: {$name}\nverdict: {$verdict}\ncases: 1200\norder: {$order}\nsummary: まとめ\n" . ($draft ? "draft: true\n" : '') . "---\n本文\n");
};
$write('b-shi', 'nashi', 2);
$write('a-shi', 'nashi', 1);
$write('c-shi', 'fushin', 3);
$write('d-shi', 'kininaru', 4, true);
$write('e-shi', 'okashii', 5);
putenv('MIYABE_NYUSATSU_DIR=' . $dir);

putenv('MIYABE_NOTES_SHOW_DRAFTS=0');
$groups = nyusatsu_by_verdict();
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
$real = nyusatsu_by_verdict();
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
                && substr_count($item['body'], '### 偶然でこうなる確率') === $n
                && substr_count($item['body'], '### 不審と考える根拠') === $n
                && substr_count($item['body'], '### 正常な入札でも説明がつくか') === $n
                && substr_count($item['body'], '### 確かめる方法') === $n);
        }
    }
}
check('頁がある', $slugs !== []);

exit($failures === 0 ? 0 : 1);
