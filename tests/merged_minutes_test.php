<?php
declare(strict_types=1);

// 同じ会議録が 2 つ載っていたのを 1 つにしたとき、落とした方の番号から残した方を引く
// （lib/opensearch_search.php の miyabe_search_merged_minutes_id）。
// `php tests/merged_minutes_test.php` で走る。川崎市は 2,695 件が 2 つずつ載っていた。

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

$root = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'merged_minutes_' . bin2hex(random_bytes(4));
$slug = '14130-kawasaki-shi';
mkdir($root . DIRECTORY_SEPARATOR . $slug, 0777, true);
$path = $root . DIRECTORY_SEPARATOR . $slug . DIRECTORY_SEPARATOR . 'merged_documents.json';
[$dropped, $kept, $loop, $self, $broken] = array_map(static fn(string $c): string => str_repeat($c, 40), ['a', 'b', 'c', 'd', 'e']);
file_put_contents($path, json_encode(['version' => 1, 'documents' => [
    $dropped => $kept, $loop => $dropped, $self => $self, $broken => '../x',
]]));

$of = static fn(string $id): string => miyabe_search_merged_minutes_id($id, $root);
check('落とした番号は、残した方になる', $of("minutes:{$slug}:{$dropped}") === "minutes:{$slug}:{$kept}");
check('残っている番号には何もしない', $of("minutes:{$slug}:{$kept}") === '');
check('残した方も落ちていれば使わない（指し合いで止まらなくなる）', $of("minutes:{$slug}:{$loop}") === '');
check('自分を指していれば使わない', $of("minutes:{$slug}:{$self}") === '');
check('番号の形でない行き先は使わない', $of("minutes:{$slug}:{$broken}") === '');
check('対応の無い自治体では空', $of("minutes:14131-kawasaki-ku:{$dropped}") === '');
check('おかしな自治体名では置き場を見に行かない', $of("minutes:../{$slug}:{$dropped}") === '');
check('会議録でなければ見ない', $of("reiki:{$slug}:{$dropped}") === '');
file_put_contents($path, 'こわれた');
check('壊れた対応では空', $of("minutes:{$slug}:{$dropped}") === '');

unlink($path);
rmdir(dirname($path));
rmdir($root);
exit($failures === 0 ? 0 : 1);
