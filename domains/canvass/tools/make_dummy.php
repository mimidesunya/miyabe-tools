<?php
declare(strict_types=1);

// 戸別訪問マップの開発・試験用のダミーの名簿（xlsx）を作る。
// 列の形は南河内オンブズマンから届いた署名簿（2026-12-12）に合わせてある。名前と番地はでたらめ。町名は富田林市の実在の町。
//   php domains/canvass/tools/make_dummy.php 出力先.xlsx [人数]
// 本物の名簿は個人情報なので、リポジトリにも試験にも入れない（doc/canvass.md）。

require_once dirname(__DIR__) . '/php/xlsx.php';

/** @return list<array{name: string, rows: list<list<string|int|float|null>>}> */
function canvass_dummy_sheets(int $count = 120, int $seed = 20261213): array
{
    mt_srand($seed);
    $family = [['山田', 'ヤマダ'], ['田中', 'タナカ'], ['中村', 'ナカムラ'], ['松本', 'マツモト'], ['井上', 'イノウエ'], ['木村', 'キムラ'], ['林', 'ハヤシ'], ['清水', 'シミズ'], ['森', 'モリ'], ['池田', 'イケダ']];
    $given = [['太郎', 'タロウ'], ['花子', 'ハナコ'], ['一郎', 'イチロウ'], ['幸子', 'サチコ'], ['茂', 'シゲル'], ['和子', 'カズコ'], ['実', 'ミノル'], ['節子', 'セツコ'], ['勇', 'イサム'], ['弘子', 'ヒロコ']];
    $towns = ['若松町', '喜志町', '富田林町', '寺池台', '金剛伏山台', '津々山台', '甲田', '錦織中', '須賀', '新堂'];
    $people = [];
    for ($i = 0; $i < $count; $i++) {
        [$f, $fk] = $family[mt_rand(0, count($family) - 1)];
        [$g, $gk] = $given[mt_rand(0, count($given) - 1)];
        $town = $towns[mt_rand(0, count($towns) - 1)];
        $addr2 = mt_rand(0, 3) === 0
            ? mt_rand(1, 999) . '番地'
            : mt_rand(1, 5) . '丁目' . mt_rand(1, 20) . '-' . mt_rand(1, 30);
        // 半分くらいは同じ家にもう 1 人いる。
        $people[] = ['name' => $f . '　' . $g, 'kana' => $fk . ' ' . $gk, 'addr1' => '富田林市' . $town, 'addr2' => $addr2, 'serial' => mt_rand(10000, 25000)];
        if (mt_rand(0, 1) === 1) {
            [$g2, $gk2] = $given[mt_rand(0, count($given) - 1)];
            $people[] = ['name' => $f . '　' . $g2, 'kana' => $fk . ' ' . $gk2, 'addr1' => '富田林市' . $town, 'addr2' => $addr2, 'serial' => mt_rand(10000, 25000)];
        }
    }
    $sheet1 = [['番号', '氏名', 'フリガナ', '姓', '名', '郵便番号', '住所１', '住所２', '生年月日']];
    $sheet2 = [['氏名', '氏名②', 'フリガナ', '郵便番号', '住所１', '住所２', '生年月日']];
    foreach ($people as $n => $p) {
        $inFirst = $n % 3 !== 2;      // 3 人に 2 人は 1 つ目の署名
        $inSecond = $n % 2 === 0;     // 2 人に 1 人は 2 つ目の署名（両方の人もいる）
        if ($inFirst) {
            // 1 つ目のシートの生年月日は、Excel の日付の通し番号がほとんどで、ときどき和暦の文字。
            $birth = $n % 25 === 0 ? 'S' . mt_rand(5, 40) . '.' . mt_rand(1, 12) . '.' . mt_rand(1, 28) : $p['serial'];
            $sheet1[] = [count($sheet1), $p['name'], $p['kana'], null, null, null, $p['addr1'], $p['addr2'], $birth];
        }
        if ($inSecond) {
            $second = $n % 20 === 0 ? mb_substr($p['name'], 0, 2) . '　' . '正' : null;
            $sheet2[] = [$p['name'], $second, $p['kana'], null, $p['addr1'], $p['addr2'], (float)$p['serial']];
        }
    }
    // 表の下の空行（Excel のテーブルの残り）も真似る。
    $sheet1[] = [null, null, null, null, null, null, null, null, null];
    return [['name' => '政活費', 'rows' => $sheet1], ['name' => '政活費冨病退職金', 'rows' => $sheet2]];
}

if (PHP_SAPI === 'cli' && realpath($_SERVER['SCRIPT_FILENAME'] ?? '') === realpath(__FILE__)) {
    $out = $argv[1] ?? '';
    if ($out === '') {
        fwrite(STDERR, "使い方: php make_dummy.php 出力先.xlsx [人数]\n");
        exit(2);
    }
    file_put_contents($out, canvass_xlsx_build(canvass_dummy_sheets((int)($argv[2] ?? 120)), true));
    echo "ダミーの名簿を書きました: {$out}\n";
}
