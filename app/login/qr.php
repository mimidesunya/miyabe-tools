<?php
declare(strict_types=1);

// スマホでパソコンにログインする（仕組みと注意は domains/election_poster_boards/php/qr_login.php）。
// - POST action=start（パソコン）: 使い捨ての番号を作り、QR コードを返す。
// - GET action=poll（パソコン）: スマホで押されたかを見る。押されていれば、この場でログインして行き先を返す。
// - GET ?t=番号（スマホ）: 「パソコンでログインしますか」の確認。ログインしていなければ、先に LINE でログインする。
// - POST t=番号 action=approve|deny（スマホ）: 押した結果。

require_once dirname(__DIR__, 2) . '/domains/election_poster_boards/php/runtime.php';
require_once dirname(__DIR__, 2) . '/domains/election_poster_boards/php/qr_login.php';
require_once dirname(__DIR__, 2) . '/lib/site_assets.php';
require_once dirname(__DIR__, 2) . '/lib/qr.php';

header('Cache-Control: private, no-store');
header('X-Robots-Tag: noindex, nofollow, noarchive');
header('Referrer-Policy: no-referrer');
// 確認の画面をほかのサイトの枠に入れて押させる手口を防ぐ。
header('X-Frame-Options: DENY');
header("Content-Security-Policy: frame-ancestors 'none'");

$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$isPost = ($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST';
$action = (string)($isPost ? ($_POST['action'] ?? '') : ($_GET['action'] ?? ''));
$now = time();

function qr_login_json(array $data, int $status = 200): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=UTF-8');
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

// ---- パソコン: QR コードを出す ----
if ($isPost && $action === 'start') {
    if (!qr_login_check_csrf($_POST['csrf'] ?? null)) {
        qr_login_json(['error' => 'ページを再読み込みしてください。'], 400);
    }
    try {
        $token = qr_login_start(qr_login_open(), (string)($_SERVER['HTTP_USER_AGENT'] ?? ''), $now);
    } catch (Throwable $e) {
        error_log('qr login start failed: ' . $e->getMessage());
        $token = null;
    }
    if ($token === null) {
        qr_login_json(['error' => 'QR コードを表示できませんでした。しばらくしてから再表示してください。'], 503);
    }
    $_SESSION['qr_login_token'] = $token;
    $url = site_base_url() . '/login/qr.php?t=' . $token;
    qr_login_json(['svg' => qr_svg($url, 'ログイン用の QR コード'), 'expires_in' => QR_LOGIN_TTL]);
}

// ---- パソコン: スマホで押されたかを見る ----
if (!$isPost && $action === 'poll') {
    if (poster_boards_current_user()) {
        qr_login_json(['state' => 'done', 'next' => '/login/']);
    }
    $token = (string)($_SESSION['qr_login_token'] ?? '');
    try {
        $pdo = qr_login_open();
        $status = qr_login_status($pdo, $token, $now);
        if ($status !== null && $status['state'] === 'approved') {
            $user = qr_login_claim($pdo, $token, $now);
            if ($user !== null) {
                unset($_SESSION['qr_login_token']);
                // LINE のログイン（line/callback.php）と同じく、番号を新しくしてから人を置く。
                poster_boards_begin_login_session();
                $_SESSION['user'] = $user;
                qr_login_json(['state' => 'done', 'next' => poster_boards_after_login_location()]);
            }
        }
    } catch (Throwable $e) {
        error_log('qr login poll failed: ' . $e->getMessage());
        qr_login_json(['state' => 'pending']);
    }
    qr_login_json(['state' => $status['state'] ?? 'expired']);
}

// ---- スマホ: 確認の画面と、押した結果 ----
$token = (string)($isPost ? ($_POST['t'] ?? '') : ($_GET['t'] ?? ''));
$user = poster_boards_current_user();
$title = 'この QR コードは無効です';
$body = '<p>表示から 10 分が経過したか、すでに使用されています。パソコンの画面で「QR コードを再表示」を押して、もう一度読み取ってください。</p>';
$code = 404;

try {
    $pdo = qr_login_open();
    $status = qr_login_status($pdo, $token, $now);
} catch (Throwable $e) {
    error_log('qr login page failed: ' . $e->getMessage());
    $pdo = null;
    $status = null;
    $title = '処理できませんでした';
    $body = '<p>しばらくしてから、もう一度 QR コードを読み取ってください。</p>';
    $code = 500;
}

if ($status !== null && $status['state'] === 'pending' && !$user) {
    // スマホでまだログインしていない。先に LINE でログインし、済んだらこの画面に戻る（poster_boards_after_login_location）。
    $_SESSION['login_return_path'] = '/login/qr.php?t=' . $token;
    header('Location: /line/login.php?via=line');
    exit;
}

if ($pdo !== null && $status !== null && $user) {
    $name = trim((string)($user['name'] ?? '')) !== '' ? (string)$user['name'] : '名前未設定';
    if ($isPost && !qr_login_check_csrf($_POST['csrf'] ?? null)) {
        $title = 'もう一度読み取ってください';
        $body = '<p>画面の有効期限が切れました。パソコンの QR コードを、もう一度読み取ってください。</p>';
        $code = 400;
    } elseif ($isPost && $action === 'approve' && qr_login_approve($pdo, $token, $user, $now)) {
        $title = 'パソコンでログインしました';
        $body = '<p>数秒後に、パソコンの画面がログイン後の画面に切り替わります。</p>'
            . '<p>このスマホのログインも継続します。</p>';
        $code = 200;
    } elseif ($isPost && $action === 'deny' && qr_login_deny($pdo, $token, $now)) {
        $title = 'キャンセルしました';
        $body = '<p>パソコンでのログインを中止しました。</p>';
        $code = 200;
    } elseif (!$isPost && $status['state'] === 'pending') {
        $shown = (new DateTimeImmutable('@' . $status['created_at']))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format('G:i');
        $title = 'パソコンでログインしますか？';
        $body = '<p><strong>' . $h($name) . '</strong> さん（LINE でログイン中）として、次のパソコンでログインします。</p>'
            . '<dl class="qr-approve-device"><dt>パソコン</dt><dd>' . $h($status['device']) . '</dd>'
            . '<dt>QR コードの表示時刻</dt><dd>' . $h($shown) . '</dd></dl>'
            . '<p class="docs-note qr-approve-warn">目の前のパソコンに表示されている QR コードの場合のみ、「パソコンでログインする」を押してください。'
            . '他人から送られてきた QR コードやリンクの場合は、押さないでください。相手があなたになりすまして、名簿やグループを閲覧できるようになります。</p>'
            . '<form method="post" class="qr-approve-form">'
            . '<input type="hidden" name="t" value="' . $h($token) . '">'
            . '<input type="hidden" name="csrf" value="' . $h(qr_login_csrf()) . '">'
            . '<button type="submit" name="action" value="approve" class="button">パソコンでログインする</button>'
            . '<button type="submit" name="action" value="deny" class="button-quiet">キャンセル</button>'
            . '</form>';
        $code = 200;
    }
}

http_response_code($code);
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo $h($title); ?>｜自治体マップ</title>
    <meta name="robots" content="noindex, nofollow">
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
</head>
<body>
<?php echo site_render_header('login'); ?>
    <main id="main" class="docs-page login-page qr-approve">
        <header class="docs-hero">
            <h1><?php echo $h($title); ?></h1>
        </header>
        <section class="docs-section">
            <?php echo $body; ?>
        </section>
    </main>
<?php echo site_render_footer(); ?>
</body>
</html>
