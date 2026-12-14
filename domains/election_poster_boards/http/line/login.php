<?php
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'php' . DIRECTORY_SEPARATOR . 'runtime.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'php' . DIRECTORY_SEPARATOR . 'qr_login.php';
$config = load_config();

$clientId = $config['LINE_CHANNEL_ID'] ?? '';
$redirectUri = $config['REDIRECT_URI'] ?? '';

if (!$clientId || !$redirectUri) {
    http_response_code(500);
    echo 'LINE の設定が見つかりません。';
    exit;
}

// クエリパラメータまたは Referer ヘッダーからスラッグを抽出
$slug = $_GET['slug'] ?? '';
if (!$slug && isset($_SERVER['HTTP_REFERER'])) {
    // /boards/kawasaki-shi/ のようなリファラー URL からスラッグの抽出を試みる
    if (preg_match('#/boards/([a-z0-9_-]+)/?#', $_SERVER['HTTP_REFERER'], $m)) {
        $slug = $m[1];
    }
}
// スラッグのバリデーション
if ($slug && preg_match('/^[a-z0-9_-]+$/', $slug)) {
    if (poster_boards_municipality_entry($slug) !== null) {
        $_SESSION['login_return_slug'] = $slug;
    }
}

// パソコンでは、先にログインの入口（/login/）を出し、スマホで QR コードを読んでログインする道も選べるようにする（php/qr_login.php）。
// 入口の「LINE でログイン」は via=line を付けて来るので、そのまま LINE へ進む。戻り先（login_return_path・login_return_slug）はセッションに残したまま。
if (($_GET['via'] ?? '') !== 'line' && !qr_login_is_mobile((string)($_SERVER['HTTP_USER_AGENT'] ?? ''))) {
    header('Location: /login/?choose=1');
    exit;
}

$state = bin2hex(random_bytes(16));
$nonce = bin2hex(random_bytes(16));
$_SESSION['line_oauth_state'] = $state;
$_SESSION['line_oauth_nonce'] = $nonce;

$params = [
    'response_type' => 'code',
    'client_id' => $clientId,
    'redirect_uri' => $redirectUri,
    'state' => $state,
    'scope' => 'openid profile',
    'nonce' => $nonce,
];

$authUrl = 'https://access.line.me/oauth2/v2.1/authorize?' . http_build_query($params);
header('Location: ' . $authUrl);
exit;
?>
