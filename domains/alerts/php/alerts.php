<?php
declare(strict_types=1);

// 議会中継の新着通知（プッシュ通知）。設計は doc/alerts.md。
//
// - 利用者は /alerts/ で自治体を選んで購読する。預かるのはプッシュの窓口の URL・自治体・日時だけ。
// - 夕方に cron（domains/alerts/cli/send_daily.php）が、その日に要約がそろった議会中継のある自治体の購読者へ、
//   中身の無いプッシュを送る。受けた端末の台本（app/alerts/sw.js）が、ここの alerts_digest() の見出しを取って出す。
// - 中身を送らないので暗号化は要らず、VAPID の署名（ES256）だけを openssl で作る。

require_once dirname(__DIR__, 3) . '/lib/gikai_live.php';
require_once dirname(__DIR__, 3) . '/lib/gikai_live_public.php';

const ALERTS_SUBJECT = 'https://tools.miya.be/alerts/';
const ALERTS_TTL = 43200;              // 窓口が端末に届けるのを待つ秒数（12 時間）
const ALERTS_ENDPOINT_MAX = 1000;
const ALERTS_SUBSCRIPTION_LIMIT = 100000;
const ALERTS_TIMEZONE = 'Asia/Tokyo';
// 送ってよい窓口。ほかの宛先へは送らない（サーバーから任意の URL を叩かせないため）。
const ALERTS_PUSH_HOSTS = ['fcm.googleapis.com', 'updates.push.services.mozilla.com', 'web.push.apple.com'];
const ALERTS_PUSH_HOST_SUFFIXES = ['.notify.windows.com'];

final class AlertsInvalid extends RuntimeException
{
}

function alerts_dir(): string
{
    $override = getenv('MIYABE_ALERTS_DIR');
    if (is_string($override) && $override !== '') {
        return rtrim($override, '/\\');
    }
    return dirname(__DIR__, 3) . '/data/alerts';
}

function alerts_pdo(): PDO
{
    $dir = alerts_dir();
    if (!is_dir($dir) && !@mkdir($dir, 0770, true) && !is_dir($dir)) {
        throw new RuntimeException('通知の保存先を作成できません。');
    }
    $pdo = new PDO('sqlite:' . $dir . '/alerts.sqlite', null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $pdo->exec('PRAGMA busy_timeout = 5000');
    $pdo->exec('CREATE TABLE IF NOT EXISTS subscriptions (
        endpoint TEXT PRIMARY KEY,
        municipality TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_sent_on TEXT
    )');
    $pdo->exec('CREATE INDEX IF NOT EXISTS subscriptions_municipality ON subscriptions(municipality)');
    return $pdo;
}

function alerts_now(): DateTimeImmutable
{
    return new DateTimeImmutable('now', new DateTimeZone(ALERTS_TIMEZONE));
}

/** プッシュの窓口の URL として受け付けてよいか。https・既知の窓口・ポートや利用者名なし。 */
function alerts_valid_endpoint(string $endpoint): bool
{
    if ($endpoint === '' || strlen($endpoint) > ALERTS_ENDPOINT_MAX || preg_match('/[\s\x00-\x1f\x7f]/', $endpoint)) {
        return false;
    }
    $parts = parse_url($endpoint);
    if (!is_array($parts) || ($parts['scheme'] ?? '') !== 'https' || isset($parts['user']) || isset($parts['pass'])
        || isset($parts['port']) || ($parts['path'] ?? '') === '' || isset($parts['fragment'])) {
        return false;
    }
    $host = strtolower((string)($parts['host'] ?? ''));
    if (in_array($host, ALERTS_PUSH_HOSTS, true)) {
        return true;
    }
    foreach (ALERTS_PUSH_HOST_SUFFIXES as $suffix) {
        if (str_ends_with($host, $suffix) && strlen($host) > strlen($suffix)) {
            return true;
        }
    }
    return false;
}

/**
 * 通知を選べる自治体（議会中継を録っている団体）。団体コード => 議会の名前。
 *
 * @return array<string, string>
 */
function alerts_municipalities(?string $root = null): array
{
    $found = [];
    foreach (gikai_live_sessions($root) as $meta) {
        $code = explode('/', (string)$meta['id'])[0];
        $council = gikai_live_public_text($meta['council'] ?? null);
        if (preg_match('/^[0-9]{5,6}$/', $code) === 1 && $council !== '' && !isset($found[$code])) {
            $found[$code] = $council;
        }
    }
    ksort($found);
    return $found;
}

/** @param array<string, string> $municipalities */
function alerts_subscribe(PDO $pdo, string $endpoint, string $municipality, array $municipalities): void
{
    if (!alerts_valid_endpoint($endpoint)) {
        throw new AlertsInvalid('このブラウザの通知の宛先を受け付けられません。');
    }
    if (!isset($municipalities[$municipality])) {
        throw new AlertsInvalid('通知に対応していない自治体です。');
    }
    $now = alerts_now()->format(DATE_ATOM);
    $exists = $pdo->prepare('SELECT 1 FROM subscriptions WHERE endpoint = ?');
    $exists->execute([$endpoint]);
    if ($exists->fetchColumn() === false
        && (int)$pdo->query('SELECT COUNT(*) FROM subscriptions')->fetchColumn() >= ALERTS_SUBSCRIPTION_LIMIT) {
        throw new AlertsInvalid('現在、新規の登録を受け付けていません。');
    }
    // 自治体を変えたときは、その日にもう送ったかを忘れる（新しい自治体の分を送れるように）。
    $pdo->prepare('INSERT INTO subscriptions (endpoint, municipality, created_at, updated_at, last_sent_on)
        VALUES (:e, :m, :now, :now, NULL)
        ON CONFLICT(endpoint) DO UPDATE SET
            last_sent_on = CASE WHEN municipality = excluded.municipality THEN last_sent_on ELSE NULL END,
            municipality = excluded.municipality,
            updated_at = excluded.updated_at')
        ->execute([':e' => $endpoint, ':m' => $municipality, ':now' => $now]);
}

function alerts_unsubscribe(PDO $pdo, string $endpoint): bool
{
    $stmt = $pdo->prepare('DELETE FROM subscriptions WHERE endpoint = ?');
    $stmt->execute([$endpoint]);
    return $stmt->rowCount() > 0;
}

/** 購読している自治体（無ければ null）。 */
function alerts_subscription(PDO $pdo, string $endpoint): ?string
{
    $stmt = $pdo->prepare('SELECT municipality FROM subscriptions WHERE endpoint = ?');
    $stmt->execute([$endpoint]);
    $value = $stmt->fetchColumn();
    return is_string($value) ? $value : null;
}

/**
 * ある自治体の、ある日の議会中継のうち要約までそろった物。
 *
 * @return list<array<string, mixed>>
 */
function alerts_day_sessions(string $municipality, string $day, ?string $root = null): array
{
    $items = [];
    // 書き起こしを読むのはその日の会議だけ（一覧の meta.json で先に絞る）。
    foreach (gikai_live_sessions($root) as $meta) {
        if (!str_starts_with((string)$meta['id'], $municipality . '/' . $day . '/')) {
            continue;
        }
        $session = gikai_live_public_session((string)$meta['id'], $root, $meta);
        if ($session !== null && !$session['updating']) {
            unset($session['transcript']);
            $items[] = $session;
        }
    }
    usort($items, static fn(array $a, array $b): int => strcmp($a['started_at'], $b['started_at']));
    return $items;
}

/**
 * 通知に出す文。議会の事実（会議の名前と要約の見出し）だけにする（doc/alerts.md「公職選挙法との関係」）。
 * $day を省くと、要約のそろった最も新しい日（3 日前まで）を使う。届くのが遅れて日をまたいでも、何かを出せるように。
 *
 * @return array{title: string, body: string, url: string, day: string}|null
 */
function alerts_digest(string $municipality, ?string $day = null, ?string $root = null): ?array
{
    $days = [];
    if ($day !== null) {
        $days[] = $day;
    } else {
        $today = alerts_now();
        for ($i = 0; $i <= 3; $i++) {
            $days[] = $today->modify("-{$i} day")->format('Y-m-d');
        }
    }
    foreach ($days as $candidate) {
        $sessions = alerts_day_sessions($municipality, $candidate, $root);
        if ($sessions === []) {
            continue;
        }
        $rooms = [];
        foreach ($sessions as $session) {
            $label = $session['room_label'] !== '' ? $session['room_label'] : $session['title'];
            if ($label !== '' && !in_array($label, $rooms, true)) {
                $rooms[] = $label;
            }
        }
        $date = DateTimeImmutable::createFromFormat('!Y-m-d', $candidate, new DateTimeZone(ALERTS_TIMEZONE));
        $headline = $sessions[0]['summary']['headline'] ?? '';
        $body = implode('・', $rooms);
        if ($headline !== '') {
            $body .= ($body !== '' ? "\n" : '') . $headline;
        }
        return [
            'title' => sprintf('%s %s の中継 %d 件', $sessions[0]['council'], $date ? $date->format('n月j日') : $candidate, count($sessions)),
            'body' => mb_substr($body, 0, 200, 'UTF-8'),
            'url' => '/gikai-live/?from=alert',
            'day' => $candidate,
        ];
    }
    return null;
}

/** 書き置いたまとめの置き場。 */
function alerts_digest_path(string $municipality): string
{
    return alerts_dir() . '/digest-' . $municipality . '.json';
}

function alerts_store_digest(string $municipality, array $digest): void
{
    $path = alerts_digest_path($municipality);
    $tmp = $path . '.' . bin2hex(random_bytes(4)) . '.tmp';
    file_put_contents($tmp, (string)json_encode($digest, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES));
    @chmod($tmp, 0660);
    rename($tmp, $path);
}

/**
 * 端末の台本が通知を受けたときに出す文。送る台本が送る直前に書き置いた物を返す（通知は必ずそれと対になる。
 * 夕方に一斉に来ても書き起こしを読まない）。書き置きが無いときだけ、3 日前までの分から作る。
 *
 * @return array{title: string, body: string, url: string, day: string}|null
 */
function alerts_latest_digest(string $municipality, ?string $root = null): ?array
{
    if (preg_match('/^[0-9]{5,6}$/', $municipality) !== 1) {
        return null;
    }
    $stored = json_decode((string)@file_get_contents(alerts_digest_path($municipality)), true);
    if (is_array($stored) && is_string($stored['day'] ?? null)
        && is_string($stored['title'] ?? null) && is_string($stored['body'] ?? null) && is_string($stored['url'] ?? null)) {
        return $stored;
    }
    $digest = alerts_digest($municipality, null, $root);
    if ($digest !== null) {
        alerts_store_digest($municipality, $digest);
    }
    return $digest;
}

// ---- VAPID（窓口に「このサイトから送った」と示す署名） ----

function alerts_b64url(string $bytes): string
{
    return rtrim(strtr(base64_encode($bytes), '+/', '-_'), '=');
}

/**
 * 鍵の組。初めて使うときに置き場へ作る（600）。リポジトリには入れない。
 *
 * @return array{private_pem: string, public: string}
 */
function alerts_vapid_keys(): array
{
    $path = alerts_dir() . '/vapid.json';
    $read = static function () use ($path): ?array {
        $data = json_decode((string)@file_get_contents($path), true);
        return is_array($data) && is_string($data['private_pem'] ?? null) && is_string($data['public'] ?? null) ? $data : null;
    };
    $keys = $read();
    if ($keys !== null) {
        return $keys;
    }
    $dir = alerts_dir();
    if (!is_dir($dir) && !@mkdir($dir, 0770, true) && !is_dir($dir)) {
        throw new RuntimeException('通知の保存先を作成できません。');
    }
    $options = ['curve_name' => 'prime256v1', 'private_key_type' => OPENSSL_KEYTYPE_EC];
    // 手元の Windows の PHP は openssl の設定ファイルの場所を知らないので、PHP に付いている物を渡す（本番の Linux では要らない）。
    $windowsConf = dirname(PHP_BINARY) . '/extras/ssl/openssl.cnf';
    if (PHP_OS_FAMILY === 'Windows' && getenv('OPENSSL_CONF') === false && is_file($windowsConf)) {
        $options['config'] = $windowsConf;
    }
    $key = openssl_pkey_new($options);
    if ($key === false || !openssl_pkey_export($key, $pem, null, $options)) {
        throw new RuntimeException('鍵を作れません。');
    }
    $ec = openssl_pkey_get_details($key)['ec'];
    $public = "\x04" . str_pad($ec['x'], 32, "\0", STR_PAD_LEFT) . str_pad($ec['y'], 32, "\0", STR_PAD_LEFT);
    $json = json_encode(['private_pem' => $pem, 'public' => alerts_b64url($public)], JSON_UNESCAPED_SLASHES);
    // 同時に作ろうとしたときは先に書けた方を使う（x は、もうあれば失敗する）。
    $handle = @fopen($path, 'x');
    if ($handle !== false) {
        fwrite($handle, (string)$json);
        fclose($handle);
        @chmod($path, 0600);
    }
    $keys = $read();
    if ($keys === null) {
        throw new RuntimeException('鍵を読めません。');
    }
    return $keys;
}

/** openssl の ES256 の署名（DER）を、JWT の形（r と s を 32 バイトずつ並べた物）にする。 */
function alerts_der_to_raw(string $der): string
{
    $offset = 2 + (ord($der[1]) & 0x80 ? ord($der[1]) & 0x7f : 0);
    $parts = [];
    for ($i = 0; $i < 2; $i++) {
        $length = ord($der[$offset + 1]);
        $value = ltrim(substr($der, $offset + 2, $length), "\0");
        $parts[] = str_pad($value, 32, "\0", STR_PAD_LEFT);
        $offset += 2 + $length;
    }
    return $parts[0] . $parts[1];
}

function alerts_vapid_jwt(string $endpoint, array $keys, int $now): string
{
    $parts = parse_url($endpoint);
    $claims = ['aud' => $parts['scheme'] . '://' . $parts['host'], 'exp' => $now + 12 * 3600, 'sub' => ALERTS_SUBJECT];
    $input = alerts_b64url((string)json_encode(['typ' => 'JWT', 'alg' => 'ES256']))
        . '.' . alerts_b64url((string)json_encode($claims, JSON_UNESCAPED_SLASHES));
    if (!openssl_sign($input, $der, $keys['private_pem'], OPENSSL_ALGO_SHA256)) {
        throw new RuntimeException('署名できません。');
    }
    return $input . '.' . alerts_b64url(alerts_der_to_raw($der));
}

/** 中身の無いプッシュを 1 つ送り、窓口の応答の番号を返す（届かなければ 0）。 */
function alerts_push(string $endpoint, array $keys): int
{
    if (!alerts_valid_endpoint($endpoint)) {
        return 410;
    }
    $headers = [
        'Authorization: vapid t=' . alerts_vapid_jwt($endpoint, $keys, time()) . ', k=' . $keys['public'],
        'TTL: ' . ALERTS_TTL,
        'Urgency: normal',
        'Content-Length: 0',
    ];
    $context = stream_context_create(['http' => [
        'method' => 'POST', 'header' => implode("\r\n", $headers), 'content' => '',
        'timeout' => 10, 'ignore_errors' => true, 'follow_location' => 0,
    ]]);
    $http_response_header = [];
    @file_get_contents($endpoint, false, $context);
    if (preg_match('#^HTTP/\S+\s+(\d{3})#', (string)($http_response_header[0] ?? ''), $m) === 1) {
        return (int)$m[1];
    }
    return 0;
}

/**
 * その日の分を送る（cron から夕方に流す）。同じ日に同じ購読へ二度は送らない。
 * 窓口が 404・410 を返した購読は消す（ブラウザの側で止めた・消えた）。ほかの失敗は残し、次に流したときにもう一度送る。
 *
 * @param callable(string): int $push 宛先を受け取り、窓口の応答の番号を返す
 * @return array{day: string, municipalities: int, sent: int, removed: int, failed: int}
 */
function alerts_send_daily(PDO $pdo, string $day, callable $push, ?string $root = null): array
{
    $stats = ['day' => $day, 'municipalities' => 0, 'sent' => 0, 'removed' => 0, 'failed' => 0];
    $codes = $pdo->query('SELECT DISTINCT municipality FROM subscriptions ORDER BY municipality')->fetchAll(PDO::FETCH_COLUMN);
    $select = $pdo->prepare('SELECT endpoint FROM subscriptions WHERE municipality = ? AND (last_sent_on IS NULL OR last_sent_on <> ?)');
    $mark = $pdo->prepare('UPDATE subscriptions SET last_sent_on = ? WHERE endpoint = ?');
    foreach ($codes as $code) {
        $digest = alerts_digest((string)$code, $day, $root);
        if ($digest === null) {
            continue;
        }
        alerts_store_digest((string)$code, $digest);
        $stats['municipalities']++;
        $select->execute([$code, $day]);
        foreach ($select->fetchAll(PDO::FETCH_COLUMN) as $endpoint) {
            $status = $push((string)$endpoint);
            if ($status >= 200 && $status < 300) {
                $mark->execute([$day, $endpoint]);
                $stats['sent']++;
            } elseif ($status === 404 || $status === 410) {
                alerts_unsubscribe($pdo, (string)$endpoint);
                $stats['removed']++;
            } else {
                $stats['failed']++;
            }
        }
    }
    return $stats;
}
