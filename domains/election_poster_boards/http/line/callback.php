<?php
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'php' . DIRECTORY_SEPARATOR . 'runtime.php';

$config = load_config();

$clientId = $config['LINE_CHANNEL_ID'] ?? '';
$clientSecret = $config['LINE_CHANNEL_SECRET'] ?? '';
$redirectUri = $config['REDIRECT_URI'] ?? '';

if (!$clientId || !$clientSecret || !$redirectUri) {
    http_response_code(500);
    echo 'LINE の設定が見つかりません。';
    exit;
}

// state の検証
// セッションに state が無いとき（ログインを始めていない人が直接来たとき）に、空の state どうしが
// 一致して通ってしまわないよう、空は断る。
$expectedState = is_string($_SESSION['line_oauth_state'] ?? null) ? (string)$_SESSION['line_oauth_state'] : '';
$givenState = is_string($_GET['state'] ?? null) ? (string)$_GET['state'] : '';
if (!is_string($_GET['code'] ?? null) || $expectedState === '' || !hash_equals($expectedState, $givenState)) {
    http_response_code(400);
    echo '無効な state です。';
    exit;
}
$code = $_GET['code'];
unset($_SESSION['line_oauth_state']);

// コードをトークンに交換
$ch = curl_init('https://api.line.me/oauth2/v2.1/token');
curl_setopt_array($ch, [
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_POST => true,
    CURLOPT_POSTFIELDS => http_build_query([
        'grant_type' => 'authorization_code',
        'code' => $code,
        'redirect_uri' => $redirectUri,
        'client_id' => $clientId,
        'client_secret' => $clientSecret,
    ]),
]);
$resp = curl_exec($ch);
if ($resp === false) {
    http_response_code(502);
    echo 'トークンリクエストに失敗しました。';
    exit;
}
$token = json_decode($resp, true);
if (!is_array($token) || empty($token['id_token'])) {
    http_response_code(400);
    echo '無効なトークンレスポンスです。';
    exit;
}

$idToken = $token['id_token'];
// ID トークンの検証
$ch = curl_init('https://api.line.me/oauth2/v2.1/verify');
curl_setopt_array($ch, [
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_POST => true,
    CURLOPT_POSTFIELDS => http_build_query([
        'id_token' => $idToken,
        'client_id' => $clientId,
        'nonce' => $_SESSION['line_oauth_nonce'] ?? '',
    ]),
]);
$verifyResp = curl_exec($ch);
$verify = json_decode($verifyResp, true);
unset($_SESSION['line_oauth_nonce']);

if (!is_array($verify) || empty($verify['sub'])) {
    http_response_code(400);
    echo 'ID トークンの検証に失敗しました。';
    exit;
}

$userId = $verify['sub'];
$displayName = $verify['name'] ?? '';
$picture = $verify['picture'] ?? '';

// プロフィールの取得（オプション）
$accessToken = $token['access_token'] ?? '';
if ($accessToken) {
    $ch = curl_init('https://api.line.me/v2/profile');
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_HTTPHEADER => [
            'Authorization: Bearer ' . $accessToken,
        ],
    ]);
    $profileResp = curl_exec($ch);
    $profile = json_decode($profileResp, true);
    if (is_array($profile) && !empty($profile['userId'])) {
        $userId = $profile['userId'];
        $displayName = $profile['displayName'] ?? $displayName;
        $picture = $profile['pictureUrl'] ?? $picture;
    }
}

// ログイン時にユーザーをデータベースに自動追加
try {
    $pdo = poster_boards_open_users_pdo();
    poster_boards_upsert_user($pdo, [
        'id' => $userId,
        'name' => $displayName,
        'avatar' => $picture
    ], false);
} catch (Throwable $e) {
    error_log('ユーザーの登録/更新に失敗しました: ' . $e->getMessage());
}

// セッションにユーザーを保存（掲示場ドメインの認証形式）。番号を新しくし、ログインを 30 日保つ。
poster_boards_begin_login_session();
$_SESSION['user'] = [
    'provider' => 'line',
    'id' => $userId,
    'name' => $displayName,
    'avatar' => $picture,
];

// ログインのポータル（/login/）やサイト管理者だけの画面（議会中継の録音）から来たときは、そこへ戻す。戻り先は決まった道だけにする。
$returnPath = (string)($_SESSION['login_return_path'] ?? '');
unset($_SESSION['login_return_path']);
// 署名マップ（/canvass/）は名簿（?p=）付きでも戻す（形は domains/canvass の canvass_is_return_path と同じ）。
// グループ（/groups/）は一覧・グループの画面（?g=）・招待を受ける画面に戻す（形は groups_is_return_path と同じ）。
// 掲示場のグループの記録（/boards/records.php、/boards/<自治体>/?r=）にも戻す（形は boards_is_return_path と同じ）。
if (in_array($returnPath, ['/login/', '/gikai-live/recordings/'], true)
    || preg_match('#^/canvass/(?:admin\.php)?(?:\?p=[a-z0-9][a-z0-9-]{0,40})?$#', $returnPath) === 1
    || preg_match('#^/groups/(?:join\.php|\?g=[a-z0-9]{10})?$#', $returnPath) === 1
    || preg_match('#^/boards/(?:records\.php|[a-z0-9_-]+/\?r=[a-z0-9]{10})$#', $returnPath) === 1) {
    header('Location: ' . $returnPath);
    exit;
}

// セッションから戻り先のスラッグを取得
$defaultSlug = get_default_slug();
$allowed = municipality_slugs();
$returnSlug = $_SESSION['login_return_slug'] ?? $defaultSlug;
if ($returnSlug === '' && !empty($allowed)) $returnSlug = $allowed[0];
unset($_SESSION['login_return_slug']);

// リダイレクト前にスラッグを検証
if (!preg_match('/^[a-z0-9_-]+$/', $returnSlug) || (!empty($allowed) && !in_array($returnSlug, $allowed))) {
    $returnSlug = !empty($allowed) ? $allowed[0] : '';
}

// ログイン直後はアカウント情報ページを表示し、そこからマップへ進んでもらう
$profileUrl = '/line/profile.php';
if ($returnSlug !== '') {
    $profileUrl .= '?slug=' . rawurlencode($returnSlug);
}

header('Location: ' . $profileUrl);
exit;
?>
