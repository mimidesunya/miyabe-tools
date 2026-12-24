#!/usr/bin/env php
<?php
declare(strict_types=1);

// 取得元が目録からまとめて外した例規の、前回の写しを残すことを確かめる。
//
// 大船渡市と香美町が要綱・規程を 222 件・272 件外し、減りすぎとして正本を
// 置き換えなかったため、残っている例規の更新まで止まっていた（2026-12）。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'scrapers' . DIRECTORY_SEPARATOR . 'taikei.php';

$failures = 0;

function check(string $label, bool $condition): void
{
    global $failures;
    if ($condition) {
        echo "ok   {$label}\n";
        return;
    }
    $failures += 1;
    echo "FAIL {$label}\n";
}

function entry(string $file, string $title, array $extra = []): array
{
    return array_merge([
        'source_file' => $file,
        'title' => $title,
        'enactment_date' => '2001-04-01',
        'number' => '第' . $title . '号',
    ], $extra);
}

function files(array $entries): array
{
    return array_column($entries, 'source_file');
}

$now = '2026-12-24T00:00:00+00:00';
$previous = [entry('a.html', '条例甲'), entry('b.html', '規則乙'), entry('c.html', '要綱丙'), entry('d.html', '要綱丁')];
$current = [entry('a.html', '条例甲'), entry('b.html', '規則乙')];

$kept = taikei_withdrawn_entries($previous, $current, true, $now);
check('大きく減ったら消えた分を残す', files($kept) === ['c.html', 'd.html']);
check('残した分に印が付く', array_unique(array_column($kept, 'source_withdrawn_at')) === [$now]);
check('少しだけ減ったときは残さない', taikei_withdrawn_entries($previous, $current, false, $now) === []);

$again = taikei_withdrawn_entries(array_merge($current, $kept), $current, false, '2027-01-24T00:00:00+00:00');
check('印のある分は次からも残る', files($again) === ['c.html', 'd.html']);
check('最初に外れた日を保つ', $again[0]['source_withdrawn_at'] === $now);

$renamed = [entry('a.html', '条例甲'), entry('b.html', '規則乙'), entry('c-new.html', '要綱 丙')];
$renamed[2]['number'] = '第要綱丙号';
check('URL だけ変わった例規は二重に残さない', files(taikei_withdrawn_entries($previous, $renamed, true, $now)) === ['d.html']);

$many = array_map(static fn(int $i): array => entry("m{$i}.html", "例規{$i}"), range(1, 20));
check('ほとんど消えた走査は信じない', taikei_withdrawn_entries($many, array_slice($many, 0, 3), true, $now) === []);
check('0 件の走査は信じない', taikei_withdrawn_entries($previous, [], true, $now) === []);

$back = merge_manifest_record($kept[0], ['title' => '要綱丙', 'detail_url' => 'https://example.jp/c.html'], 'c.html');
check('目録に戻ったら印を消す', !array_key_exists('source_withdrawn_at', $back));

exit($failures === 0 ? 0 : 1);
