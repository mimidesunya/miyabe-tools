<?php
declare(strict_types=1);

// ログインを 30 日保つ（domains/election_poster_boards/php/runtime.php の poster_boards_start_session ほか）。
// 使われなくなったセッションのファイルの掃除と、ログイン・ログアウト・プライバシーポリシーがそれに合っていること。
// `php tests/session_lifetime_test.php` で走る。

$root = dirname(__DIR__);
require_once $root . '/domains/election_poster_boards/php/runtime.php';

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

check('ログインは 30 日保つ', POSTER_BOARDS_SESSION_LIFETIME === 2592000);

// 掃除: 空で 1 時間たったものと、30 日使われていないものを消し、ほかは残す。
$dir = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'miyabe-session-test-' . bin2hex(random_bytes(4));
mkdir($dir, 0700);
$now = 1_800_000_000;
$files = [
    'sess_login_recent' => ['user|a:0:{}', $now - 10 * 86400],
    'sess_login_old' => ['user|a:0:{}', $now - 31 * 86400],
    'sess_empty_recent' => ['', $now - 30 * 60],
    'sess_empty_old' => ['', $now - 2 * 3600],
];
foreach ($files as $name => [$body, $mtime]) {
    file_put_contents($dir . DIRECTORY_SEPARATOR . $name, $body);
    touch($dir . DIRECTORY_SEPARATOR . $name, $mtime);
}
file_put_contents($dir . DIRECTORY_SEPARATOR . 'other_file', '');
touch($dir . DIRECTORY_SEPARATOR . 'other_file', $now - 40 * 86400);
poster_boards_clean_sessions($dir, $now);
$left = array_map('basename', glob($dir . DIRECTORY_SEPARATOR . '*') ?: []);
sort($left);
check('10 日前に使ったログインは残す', in_array('sess_login_recent', $left, true));
check('31 日使っていないログインは消す', !in_array('sess_login_old', $left, true));
check('30 分前の空のセッションは残す', in_array('sess_empty_recent', $left, true));
check('2 時間前の空のセッションは消す', !in_array('sess_empty_old', $left, true));
check('セッションでないファイルには触らない', in_array('other_file', $left, true));
foreach (glob($dir . DIRECTORY_SEPARATOR . '*') ?: [] as $file) {
    unlink($file);
}
rmdir($dir);

$_SERVER['HTTPS'] = 'on';
check('HTTPS なら Secure を付ける', poster_boards_request_is_https());
unset($_SERVER['HTTPS']);
$_SERVER['HTTP_X_FORWARDED_PROTO'] = 'https';
check('前の proxy が https と言えば Secure を付ける', poster_boards_request_is_https());
$_SERVER['HTTP_X_FORWARDED_PROTO'] = 'http';
check('http なら Secure を付けない（手元で確かめられるように）', !poster_boards_request_is_https());
unset($_SERVER['HTTP_X_FORWARDED_PROTO']);

$read = static fn(string $path): string => (string)file_get_contents($root . '/' . $path);
$runtime = $read('domains/election_poster_boards/php/runtime.php');
check('Cookie の期限を 30 日にし、JavaScript から読ませない', str_contains($runtime, "'lifetime' => POSTER_BOARDS_SESSION_LIFETIME") && str_contains($runtime, "'httponly' => true") && str_contains($runtime, "'samesite' => 'Lax'"));
check('サーバーのセッションも 30 日保つ', str_contains($runtime, "ini_set('session.gc_maxlifetime', (string)POSTER_BOARDS_SESSION_LIFETIME)"));
check('知らない番号のセッションは受け付けない', str_contains($runtime, "ini_set('session.use_strict_mode', '1')"));

$callback = $read('domains/election_poster_boards/http/line/callback.php');
$begin = strpos($callback, 'poster_boards_begin_login_session();');
$user = strpos($callback, "\$_SESSION['user'] = [");
check('ログインした直後にセッションの番号を新しくする', $begin !== false && $user !== false && $begin < $user);
check('ログアウトで Cookie も消す', str_contains($read('domains/election_poster_boards/http/line/logout.php'), 'poster_boards_end_session();'));
check('プライバシーポリシーに 30 日と書く', str_contains($read('app/privacy/index.php'), '最後に使ってから30日たつか、ログアウトすると無効になります。'));

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件の失敗\n");
    exit(1);
}
echo "すべて OK\n";
