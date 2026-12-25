<?php
declare(strict_types=1);

// 自治体が例規集から外した例規に「もう載っていない」と出す（lib/reiki/source_manifest.php）。
// `php tests/reiki_withdrawn_test.php` で走る。大船渡市は 2026-12 に要綱・規程など 222 件を
// まとめて外し、前に取った本文だけが残っている。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'opensearch_search.php';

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

$work = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'reiki_withdrawn_' . bin2hex(random_bytes(4));
mkdir($work, 0777, true);
$coverage = $work . DIRECTORY_SEPARATOR . 'source_coverage.json';
$manifest = $work . DIRECTORY_SEPARATOR . 'source_manifest.json.gz';
file_put_contents($manifest, gzencode(json_encode([
    ['source_file' => 'c104RG00000019_j.html', 'source_withdrawn_at' => '2026-12-24T19:59:52+00:00'],
    ['source_file' => 'c104RG00000020_j.html', 'detail_url' => 'https://example.test/c104RG00000020.html'],
])));

file_put_contents($coverage, json_encode(['withdrawn' => 1]));
check('外された例規は、日本時間の日付が返る', reiki_source_withdrawn_date($work, 'c104RG00000019_j.html') === '2026-12-25');
check('保存名が .gz でも引ける', reiki_source_withdrawn_date($work, 'c104RG00000019_j.html.gz') === '2026-12-25');
check('載っている例規には出ない', reiki_source_withdrawn_date($work, 'c104RG00000020_j.html') === '');
check('一覧に無い名前には出ない', reiki_source_withdrawn_date($work, '../../etc/passwd') === '');
check('原典の URL は今までどおり', reiki_source_document_url($work, 'c104RG00000020_j.html') === 'https://example.test/c104RG00000020.html');
check('URL が無ければ空', reiki_source_document_url($work, 'c104RG00000019_j.html') === '');

file_put_contents($coverage, json_encode(['withdrawn' => 0]));
check('外れた例規が 0 件と記録された自治体では、一覧を見ない', reiki_source_withdrawn_date($work, 'c104RG00000019_j.html') === '');
unlink($coverage);
check('記録が無い自治体では出ない', reiki_source_withdrawn_date($work, 'c104RG00000019_j.html') === '');
check('置き場が空なら出ない', reiki_source_withdrawn_date('', 'c104RG00000019_j.html') === '');

$notice = reiki_withdrawn_notice('2026-12-05');
check('日付の頭の 0 を外して出す', str_contains($notice, '2026年12月5日に確認'));
check('廃止と決めつけない', str_contains($notice, '分かりません'));
check('日付が無ければ何も出さない', reiki_withdrawn_notice('') === '');

$minutes = ['doc_type' => 'minutes', 'slug' => '03203-ofunato-shi', 'source_file' => 'c104RG00000019_j.html'];
check('会議録には印を付けない', miyabe_search_mark_withdrawn_reiki($minutes) === $minutes);
$strange = ['doc_type' => 'reiki', 'slug' => '../x', 'source_file' => 'a.html'];
check('おかしな自治体名では置き場を見に行かない', miyabe_search_mark_withdrawn_reiki($strange) === $strange);

unlink($manifest);
rmdir($work);
exit($failures === 0 ? 0 : 1);
