<?php
declare(strict_types=1);

// 戸別訪問マップの API。名簿の仲間（承認された人）だけが使える。
//   GET  ?p=名簿&action=list            地図に出す全部の家と人、状態ごとの軒数
//   GET  ?p=名簿&action=detail&id=家    1 軒の詳しいことと履歴
//   POST JSON {action: status|memo|move, id, ...}  ヘッダー X-CSRF-Token が要る

require_once dirname(__DIR__) . '/php/canvass.php';

$gate = canvass_gate(false, '/canvass/');
$pdo = $gate['pdo'];
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

if ($method === 'GET') {
    $action = (string)($_GET['action'] ?? 'list');
    if ($action === 'list') {
        canvass_json([
            'households' => canvass_list($pdo),
            'summary' => canvass_summary($pdo),
        ]);
    }
    if ($action === 'detail') {
        $detail = canvass_detail($pdo, (int)($_GET['id'] ?? 0));
        $detail === null ? canvass_json(['error' => '見つかりません'], 404) : canvass_json(['household' => $detail]);
    }
    canvass_json(['error' => 'action が正しくありません'], 400);
}

if ($method !== 'POST') {
    canvass_json(['error' => 'GET か POST だけです'], 405);
}
if (!canvass_check_csrf($_SERVER['HTTP_X_CSRF_TOKEN'] ?? null)) {
    canvass_json(['error' => '画面を開き直してください（合言葉が合いません）'], 403);
}
$data = json_decode((string)file_get_contents('php://input'), true);
if (!is_array($data)) {
    canvass_json(['error' => 'JSON で送ってください'], 400);
}
$id = (int)($data['id'] ?? 0);
$user = $gate['user'];
try {
    $ok = match ((string)($data['action'] ?? '')) {
        'status' => canvass_set_status($pdo, $id, (string)($data['status'] ?? ''), (string)($data['note'] ?? ''), $user),
        'memo' => canvass_set_memo($pdo, $id, (string)($data['memo'] ?? ''), $user),
        'move' => canvass_move($pdo, $id, (float)($data['lat'] ?? NAN), (float)($data['lon'] ?? NAN), $user),
        default => throw new InvalidArgumentException('action が正しくありません'),
    };
} catch (InvalidArgumentException $e) {
    canvass_json(['error' => $e->getMessage()], 400);
}
if (!$ok) {
    canvass_json(['error' => '見つかりません'], 404);
}
canvass_json(['household' => canvass_detail($pdo, $id)]);
