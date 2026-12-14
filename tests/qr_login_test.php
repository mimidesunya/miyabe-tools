<?php
declare(strict_types=1);

// スマホでパソコンにログインする（domains/election_poster_boards/php/qr_login.php と app/login/qr.php）。
// 番号の状態の移り変わり・1 回きり・10 分の期限・掃除・作りすぎの歯止めと、画面の配線を確かめる。
// `php tests/qr_login_test.php` で走る。

$root = dirname(__DIR__);
require_once $root . '/domains/election_poster_boards/php/runtime.php';
require_once $root . '/domains/election_poster_boards/php/qr_login.php';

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

$pc = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
$iphone = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1';
$android = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36';
$lineApp = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Safari Line/14.20.0';
$macSafari = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15';
$edge = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0';

// ---- 機器の見分け ----
check('スマホ・LINE のブラウザはスマホとみなす', qr_login_is_mobile($iphone) && qr_login_is_mobile($android) && qr_login_is_mobile($lineApp));
check('パソコンはスマホとみなさない', !qr_login_is_mobile($pc) && !qr_login_is_mobile($macSafari) && !qr_login_is_mobile(''));
check('パソコンの種類の名前', qr_login_device($pc) === 'Windows・Chrome' && qr_login_device($edge) === 'Windows・Edge'
    && qr_login_device($macSafari) === 'Mac・Safari' && qr_login_device('') === '種類の分からない機器');

// ---- 番号の流れ ----
$pdo = qr_login_open(':memory:');
$now = 1_800_000_000;
$user = ['provider' => 'line', 'id' => 'U-phone', 'name' => 'スマホの人', 'avatar' => 'https://example.com/a.png'];

$t = qr_login_start($pdo, $pc, $now);
check('番号は 43 字の英数字', is_string($t) && qr_login_token_valid($t));
check('番号は毎回ちがう', $t !== qr_login_start($pdo, $pc, $now));
$stored = $pdo->query('SELECT id FROM qr_logins')->fetchAll(PDO::FETCH_COLUMN);
check('DB には番号そのものを置かない（SHA-256 だけ）', !in_array($t, $stored, true) && in_array(hash('sha256', $t), $stored, true));
$s = qr_login_status($pdo, $t, $now + 5);
check('作った直後はスマホを待つ', $s !== null && $s['state'] === 'pending' && $s['device'] === 'Windows・Chrome' && $s['created_at'] === $now);
check('スマホで押す前は、パソコンは受け取れない', qr_login_claim($pdo, $t, $now + 5) === null);
check('スマホで押すと結び付く', qr_login_approve($pdo, $t, $user, $now + 10));
check('同じ番号を 2 度押しても、結び付け直さない', !qr_login_approve($pdo, $t, ['id' => 'U-other', 'name' => '別の人'], $now + 11));
check('押したあとは approved', qr_login_status($pdo, $t, $now + 12)['state'] === 'approved');
$got = qr_login_claim($pdo, $t, $now + 12);
check('パソコンは押した人を受け取る', is_array($got) && $got['id'] === 'U-phone' && $got['name'] === 'スマホの人' && $got['provider'] === 'line');
check('受け取れるのは 1 回きり', qr_login_claim($pdo, $t, $now + 13) === null && qr_login_status($pdo, $t, $now + 13)['state'] === 'done');
$left = $pdo->prepare('SELECT user_json FROM qr_logins WHERE id = ?');
$left->execute([hash('sha256', $t)]);
check('受け取ったら人の情報は消す', $left->fetchColumn() === null);

$d = qr_login_start($pdo, $pc, $now);
check('スマホで「やめる」', qr_login_deny($pdo, $d, $now + 5) && qr_login_status($pdo, $d, $now + 6)['state'] === 'denied');
check('やめた番号は押せず、受け取れない', !qr_login_approve($pdo, $d, $user, $now + 7) && qr_login_claim($pdo, $d, $now + 7) === null);

$e = qr_login_start($pdo, $pc, $now);
check('10 分を過ぎた番号は期限切れ', qr_login_status($pdo, $e, $now + QR_LOGIN_TTL + 1)['state'] === 'expired');
check('期限切れの番号は押せない', !qr_login_approve($pdo, $e, $user, $now + QR_LOGIN_TTL + 1));
$f = qr_login_start($pdo, $pc, $now);
qr_login_approve($pdo, $f, $user, $now + 60);
check('押してから 10 分たつと、パソコンは受け取れない', qr_login_claim($pdo, $f, $now + 60 + QR_LOGIN_TTL + 1) === null
    && qr_login_status($pdo, $f, $now + 60 + QR_LOGIN_TTL + 1)['state'] === 'expired');

check('形の違う番号・知らない番号は相手にしない', qr_login_status($pdo, 'abc', $now) === null && qr_login_status($pdo, str_repeat('A', 43), $now) === null
    && !qr_login_approve($pdo, 'abc', $user, $now) && qr_login_claim($pdo, "x' OR 1=1 --", $now) === null && !qr_login_deny($pdo, '', $now));
check('ID の無い人は結び付けない', !qr_login_approve($pdo, qr_login_start($pdo, $pc, $now), ['id' => '', 'name' => 'x'], $now));

// 掃除: 1 時間より古い記録は、次に番号を作るときに消す。
qr_login_start($pdo, $pc, $now + QR_LOGIN_KEEP + 1);
check('1 時間たった記録は消す', (int)$pdo->query('SELECT COUNT(*) FROM qr_logins')->fetchColumn() === 1);

// 作りすぎの歯止め: 10 分のうちに QR_LOGIN_MAX_RECENT 個まで。
$cap = qr_login_open(':memory:');
$cap->exec('BEGIN');
$ins = $cap->prepare('INSERT INTO qr_logins (id, created_at) VALUES (?, ?)');
for ($i = 0; $i < QR_LOGIN_MAX_RECENT; $i++) {
    $ins->execute(['x' . $i, $now]);
}
$cap->exec('COMMIT');
check('10 分に作れる数を超えたら作らない', qr_login_start($cap, $pc, $now + 1) === null && is_string(qr_login_start($cap, $pc, $now + QR_LOGIN_TTL + 1)));

// 置き場所が無ければ作る。
$dir = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'miyabe-qr-test-' . bin2hex(random_bytes(4));
$file = $dir . DIRECTORY_SEPARATOR . 'sub' . DIRECTORY_SEPARATOR . 'qr_login.sqlite';
$filePdo = qr_login_open($file);
check('置き場所を作って DB を開く', is_file($file) && is_string(qr_login_start($filePdo, $pc, $now)));
$filePdo = null;
@unlink($file);
@rmdir(dirname($file));
@rmdir($dir);

// ---- ログインのあとに戻る道 ----
$_SESSION['login_return_path'] = '/login/qr.php?t=' . $t;
check('スマホで LINE にログインしたら、確認の画面に戻る', poster_boards_after_login_location() === '/login/qr.php?t=' . $t);
$_SESSION['login_return_path'] = '/login/qr.php?t=short';
check('形の違う確認の画面には戻さない', poster_boards_after_login_location() !== '/login/qr.php?t=short');

// ---- 配線 ----
$read = static fn(string $path): string => (string)file_get_contents($root . '/' . $path);
$login = $read('domains/election_poster_boards/http/line/login.php');
$redirect = strpos($login, "header('Location: /login/?choose=1');");
check('パソコンは LINE へ進む前にログインの入口を出す（via=line なら LINE へ）', $redirect !== false && $redirect < strpos($login, '$state = bin2hex(random_bytes(16));')
    && str_contains($login, "(\$_GET['via'] ?? '') !== 'line' && !qr_login_is_mobile("));
$portal = $read('app/login/index.php');
check('入口: パソコンに QR を出し、LINE のボタンは via=line で LINE へ', str_contains($portal, 'data-qr-login') && str_contains($portal, "'/line/login.php?via=line'")
    && str_contains($portal, "header('Location: /line/login.php?via=line');") && str_contains($portal, '<?php if (!$isMobile): ?>'));
check('入口: スマホでログイン中なら、パソコンでもログインする方法を出す', str_contains($portal, 'パソコンでもログインする'));
$qr = $read('app/login/qr.php');
$begin = strpos($qr, 'poster_boards_begin_login_session();');
$set = strpos($qr, "\$_SESSION['user'] = \$user;");
check('パソコンがログインするとき、セッションの番号を新しくしてから人を置く', $begin !== false && $set !== false && $begin < $set);
check('確認の画面はほかのサイトの枠に入れさせない', str_contains($qr, "header('X-Frame-Options: DENY');") && str_contains($qr, "frame-ancestors 'none'"));
check('押すのは POST で、CSRF の札を確かめる', str_contains($qr, "qr_login_check_csrf(\$_POST['csrf'] ?? null)") && str_contains($qr, '<form method="post" class="qr-approve-form">'));
check('確認の画面にパソコンの種類と注意を出す', str_contains($qr, 'QR コードを出した時刻') && str_contains($qr, '人から送られてきた QR コードやリンクなら、押さないでください。'));
check('LINE のログインも同じ戻り先の決まりを使う', str_contains($read('domains/election_poster_boards/http/line/callback.php'), 'poster_boards_after_login_location()'));
check('プライバシーポリシーに書く', str_contains($read('app/privacy/index.php'), 'パソコンがログインしたら消します。この記録は1時間で消します。'));
check('配備で data/login をほかの人に読ませない', str_contains($read('deploy/deploy.py'), 'for d in canvass groups boards/records alerts login; do'));
check('名簿の取り込みに、パソコンで開く案内', str_contains($read('domains/canvass/http/admin.php'), 'Excel がパソコンにあるときは、パソコンでこの画面を開いてください。'));

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件失敗\n");
    exit(1);
}
echo "すべて OK\n";
