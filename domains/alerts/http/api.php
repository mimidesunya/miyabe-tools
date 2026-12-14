<?php
declare(strict_types=1);

// 議会中継の新着通知の API（ログインなし・クッキーを使わない）。本文は JSON で、すべて POST。
//   {action: "subscribe", endpoint, municipality}  購読する（自治体を変えるのも同じ）
//   {action: "unsubscribe", endpoint}               止める
//   {action: "status", endpoint}                    購読している自治体（無ければ null）
//   {action: "latest", endpoint}                    通知に出す文（端末の台本 app/alerts/sw.js が使う）
// endpoint はブラウザがプッシュの窓口から受け取った宛先の URL。設計は doc/alerts.md。

require_once dirname(__DIR__) . '/php/alerts.php';

function alerts_json(array $data, int $status = 200): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    header('X-Robots-Tag: noindex, nofollow');
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {
    header('Allow: POST');
    alerts_json(['error' => 'POST で送ってください。'], 405);
}
$raw = file_get_contents('php://input', false, null, 0, 4097);
if (!is_string($raw) || strlen($raw) > 4096) {
    alerts_json(['error' => '送られた中身が大きすぎます。'], 413);
}
$input = json_decode($raw, true);
if (!is_array($input)) {
    alerts_json(['error' => 'JSON で送ってください。'], 400);
}
$action = is_string($input['action'] ?? null) ? $input['action'] : '';
$endpoint = is_string($input['endpoint'] ?? null) ? $input['endpoint'] : '';
$municipality = is_string($input['municipality'] ?? null) ? $input['municipality'] : '';

try {
    $pdo = alerts_pdo();
    switch ($action) {
        case 'subscribe':
            $municipalities = alerts_municipalities();
            alerts_subscribe($pdo, $endpoint, $municipality, $municipalities);
            alerts_json(['status' => 'ok', 'municipality' => $municipality, 'council' => $municipalities[$municipality]]);
        case 'unsubscribe':
            alerts_unsubscribe($pdo, $endpoint);
            alerts_json(['status' => 'ok']);
        case 'status':
            $code = alerts_subscription($pdo, $endpoint);
            $municipalities = $code === null ? [] : alerts_municipalities();
            alerts_json(['status' => 'ok', 'municipality' => $code, 'council' => $code === null ? null : ($municipalities[$code] ?? null)]);
        case 'latest':
            $code = alerts_subscription($pdo, $endpoint);
            $digest = $code === null ? null : alerts_latest_digest($code);
            alerts_json(['status' => 'ok', 'digest' => $digest ?? [
                'title' => '議会中継の新着',
                'body' => '要約がそろった議会中継があります。',
                'url' => '/gikai-live/?from=alert',
            ]]);
        default:
            alerts_json(['error' => 'action が正しくありません。'], 400);
    }
} catch (AlertsInvalid $error) {
    alerts_json(['error' => $error->getMessage()], 400);
} catch (Throwable $error) {
    error_log('[alerts/api] ' . $error->getMessage());
    alerts_json(['error' => 'うまくいきませんでした。時間をおいてもう一度試してください。'], 500);
}
