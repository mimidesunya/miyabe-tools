<?php
declare(strict_types=1);

// スマホでパソコンにログインする（2026-12-15、ユーザーの依頼。名簿の Excel がパソコンにあり、スマホからは取り込みにくいとの報告を受けて）。
//
// 1. パソコンの /login/ が、使い捨ての番号（token）を作り、その番号の入った URL を QR コードで出す。
//    番号はパソコンのセッションにも置く。パソコンは数秒おきに「スマホで押されたか」を問い合わせる。
// 2. スマホのカメラで QR を読むと /login/qr.php?t=番号 が開く。スマホでログインしていなければ、先に LINE でログインする。
//    スマホに「〇〇さんとして、パソコン（Windows・Chrome）でログインしますか」と出て、押すと番号に人を結び付ける。
// 3. パソコンは、自分のセッションにある番号が結び付いたのを見て、その人としてログインする（番号は 1 回きり）。
//
// 番号を知っただけでは、パソコンのログインは取れない（取るにはその番号を持つセッションが要る）。
// QR を人に送らせて押させる手口に備え、スマホにはパソコンの種類と注意を出し、番号は 10 分で使えなくする。
// DB には番号そのものは置かず、SHA-256 だけを置く。人の情報は、押してからパソコンが受け取るまでだけ置く。

const QR_LOGIN_TTL = 10 * 60;
// 記録は 1 時間で消す。
const QR_LOGIN_KEEP = 60 * 60;
// 10 分のあいだに作れる番号の数（全体）。ロボットに DB を膨らませられないように。
const QR_LOGIN_MAX_RECENT = 500;
const QR_LOGIN_TOKEN_PATTERN = '/^[A-Za-z0-9_-]{43}$/';

function qr_login_db_path(): string
{
    // 手元のプレビューとテストでは MIYABE_QR_LOGIN_DB で別の場所にする。
    $override = getenv('MIYABE_QR_LOGIN_DB');
    return is_string($override) && $override !== '' ? $override : data_path('login/qr_login.sqlite');
}

function qr_login_open(?string $path = null): PDO
{
    $path ??= qr_login_db_path();
    $dir = dirname($path);
    if (!is_dir($dir) && !@mkdir($dir, 02770, true) && !is_dir($dir)) {
        throw new RuntimeException('ログインの置き場所を作れません');
    }
    $pdo = new PDO('sqlite:' . $path, null, null, [
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
    ]);
    $pdo->exec('PRAGMA busy_timeout = 5000');
    $pdo->exec('CREATE TABLE IF NOT EXISTS qr_logins (
        id TEXT PRIMARY KEY,
        created_at INTEGER NOT NULL,
        device TEXT NOT NULL DEFAULT \'\',
        user_json TEXT,
        approved_at INTEGER,
        done_at INTEGER,
        result TEXT NOT NULL DEFAULT \'pending\'
    )');
    $pdo->exec('CREATE INDEX IF NOT EXISTS qr_logins_created ON qr_logins (created_at)');
    return $pdo;
}

function qr_login_token_valid(mixed $token): bool
{
    return is_string($token) && preg_match(QR_LOGIN_TOKEN_PATTERN, $token) === 1;
}

function qr_login_hash(string $token): string
{
    return hash('sha256', $token);
}

/** スマホ・タブレットか（LINE のアプリの中のブラウザも含める）。パソコンなら、ログインの入口で QR を選べるようにする。 */
function qr_login_is_mobile(string $userAgent): bool
{
    return preg_match('/Mobi|Android|iPhone|iPad|iPod|Line\//i', $userAgent) === 1;
}

/** パソコンの種類（スマホの確認の画面に出す）。例: 「Windows・Chrome」。 */
function qr_login_device(string $userAgent): string
{
    $os = match (true) {
        str_contains($userAgent, 'Windows') => 'Windows',
        str_contains($userAgent, 'CrOS') => 'Chromebook',
        str_contains($userAgent, 'Macintosh') => 'Mac',
        str_contains($userAgent, 'Android') => 'Android',
        (bool)preg_match('/iPhone|iPad|iPod/', $userAgent) => 'iPhone・iPad',
        str_contains($userAgent, 'Linux') => 'Linux',
        default => '',
    };
    $browser = match (true) {
        str_contains($userAgent, 'Edg/') => 'Edge',
        str_contains($userAgent, 'OPR/') => 'Opera',
        str_contains($userAgent, 'Firefox/') => 'Firefox',
        str_contains($userAgent, 'Chrome/') => 'Chrome',
        str_contains($userAgent, 'Safari/') => 'Safari',
        default => '',
    };
    $parts = array_values(array_filter([$os, $browser], static fn(string $v): bool => $v !== ''));
    return $parts === [] ? '種類の分からない機器' : implode('・', $parts);
}

/** 新しい番号を作る。作れないとき（作られすぎ）は null。 */
function qr_login_start(PDO $pdo, string $userAgent, int $now): ?string
{
    $pdo->prepare('DELETE FROM qr_logins WHERE created_at < ?')->execute([$now - QR_LOGIN_KEEP]);
    $recent = $pdo->prepare('SELECT COUNT(*) FROM qr_logins WHERE created_at >= ?');
    $recent->execute([$now - QR_LOGIN_TTL]);
    if ((int)$recent->fetchColumn() >= QR_LOGIN_MAX_RECENT) {
        return null;
    }
    $token = rtrim(strtr(base64_encode(random_bytes(32)), '+/', '-_'), '=');
    $pdo->prepare('INSERT INTO qr_logins (id, created_at, device) VALUES (?, ?, ?)')
        ->execute([qr_login_hash($token), $now, qr_login_device($userAgent)]);
    return $token;
}

/**
 * 番号の今の状態。無い・形が違うときは null。
 * state: pending（スマホで押すのを待つ）・approved（押された。パソコンが受け取るのを待つ）・done（済んだ）・denied（スマホでやめた）・expired（10 分を過ぎた）
 * @return array{state: string, device: string, created_at: int}|null
 */
function qr_login_status(PDO $pdo, string $token, int $now): ?array
{
    if (!qr_login_token_valid($token)) {
        return null;
    }
    $stmt = $pdo->prepare('SELECT created_at, device, approved_at, result FROM qr_logins WHERE id = ?');
    $stmt->execute([qr_login_hash($token)]);
    $row = $stmt->fetch();
    if (!$row) {
        return null;
    }
    $state = (string)$row['result'];
    if ($state === 'pending' && (int)$row['created_at'] < $now - QR_LOGIN_TTL) {
        $state = 'expired';
    }
    if ($state === 'approved' && (int)$row['approved_at'] < $now - QR_LOGIN_TTL) {
        $state = 'expired';
    }
    return ['state' => $state, 'device' => (string)$row['device'], 'created_at' => (int)$row['created_at']];
}

/** スマホで「パソコンでログインする」を押した。待っている番号にだけ、人を結び付ける。 */
function qr_login_approve(PDO $pdo, string $token, array $user, int $now): bool
{
    if (!qr_login_token_valid($token) || trim((string)($user['id'] ?? '')) === '') {
        return false;
    }
    $data = [
        'provider' => (string)($user['provider'] ?? 'line'),
        'id' => (string)$user['id'],
        'name' => (string)($user['name'] ?? ''),
        'avatar' => (string)($user['avatar'] ?? ''),
    ];
    $stmt = $pdo->prepare("UPDATE qr_logins SET result = 'approved', approved_at = ?, user_json = ?
        WHERE id = ? AND result = 'pending' AND created_at >= ?");
    $stmt->execute([$now, json_encode($data, JSON_UNESCAPED_UNICODE), qr_login_hash($token), $now - QR_LOGIN_TTL]);
    return $stmt->rowCount() === 1;
}

/** スマホで「やめる」を押した。 */
function qr_login_deny(PDO $pdo, string $token, int $now): bool
{
    if (!qr_login_token_valid($token)) {
        return false;
    }
    $stmt = $pdo->prepare("UPDATE qr_logins SET result = 'denied', done_at = ?, user_json = NULL WHERE id = ? AND result = 'pending'");
    $stmt->execute([$now, qr_login_hash($token)]);
    return $stmt->rowCount() === 1;
}

/** パソコンが、結び付いた人を受け取る（1 回きり。受け取ったら人の情報は消す）。まだなら null。 */
function qr_login_claim(PDO $pdo, string $token, int $now): ?array
{
    if (!qr_login_token_valid($token)) {
        return null;
    }
    $id = qr_login_hash($token);
    $pdo->exec('BEGIN IMMEDIATE');
    try {
        $stmt = $pdo->prepare("SELECT user_json FROM qr_logins WHERE id = ? AND result = 'approved' AND approved_at >= ?");
        $stmt->execute([$id, $now - QR_LOGIN_TTL]);
        $json = $stmt->fetchColumn();
        if (!is_string($json)) {
            $pdo->exec('COMMIT');
            return null;
        }
        $pdo->prepare("UPDATE qr_logins SET result = 'done', done_at = ?, user_json = NULL WHERE id = ?")->execute([$now, $id]);
        $pdo->exec('COMMIT');
    } catch (Throwable $e) {
        $pdo->exec('ROLLBACK');
        throw $e;
    }
    $user = json_decode($json, true);
    return is_array($user) && ($user['id'] ?? '') !== '' ? $user : null;
}

/** /login/qr.php の画面と問い合わせの CSRF の札（セッションごと）。 */
function qr_login_csrf(): string
{
    if (!is_string($_SESSION['qr_login_csrf'] ?? null)) {
        $_SESSION['qr_login_csrf'] = bin2hex(random_bytes(16));
    }
    return $_SESSION['qr_login_csrf'];
}

function qr_login_check_csrf(mixed $given): bool
{
    return is_string($given) && is_string($_SESSION['qr_login_csrf'] ?? null) && hash_equals($_SESSION['qr_login_csrf'], $given);
}
