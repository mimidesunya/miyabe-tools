<?php
declare(strict_types=1);

// 署名マップの API。名簿のメンバー（承認された人）だけが使える。
//   GET  ?p=名簿&action=list            地図に出す全部の家と人、状態ごとの軒数
//   GET  ?p=名簿&action=detail&id=家    1 軒の詳しいことと履歴
//   GET  ?p=名簿&action=reverse&lat=&lon=  地図で置いた位置の住所（町名まで。「家を足す」の欄に入れる）
//   POST JSON {action: status|memo|move, id, ...}  ヘッダー X-CSRF-Token が要る
//   POST JSON {action: add, address, name, kana, lat?, lon?}  地図から家を足す（メンバーなら誰でも）
//   POST JSON {action: delete, id}  地図から足した家を消す（足した人と管理者）

require_once dirname(__DIR__) . '/php/canvass.php';

$gate = canvass_gate(false, '/canvass/');
$pdo = $gate['pdo'];
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

if ($method === 'GET') {
    $action = (string)($_GET['action'] ?? 'list');
    if ($action === 'list') {
        canvass_json([
            'households' => canvass_list($pdo, (string)($gate['user']['id'] ?? '')),
            'summary' => canvass_summary($pdo),
        ]);
    }
    if ($action === 'detail') {
        $detail = canvass_detail_for($pdo, (int)($_GET['id'] ?? 0), $gate);
        $detail === null ? canvass_json(['error' => '見つかりません'], 404) : canvass_json(['household' => $detail]);
    }
    if ($action === 'reverse') {
        $lat = is_numeric($_GET['lat'] ?? null) ? (float)$_GET['lat'] : NAN;
        $lon = is_numeric($_GET['lon'] ?? null) ? (float)$_GET['lon'] : NAN;
        try {
            canvass_check_position($lat, $lon);
        } catch (InvalidArgumentException $e) {
            canvass_json(['error' => $e->getMessage()], 400);
        }
        canvass_json(['address' => canvass_reverse_geocode($lat, $lon)]);
    }
    canvass_json(['error' => 'action が正しくありません'], 400);
}

if ($method !== 'POST') {
    canvass_json(['error' => 'GET または POST を使用してください'], 405);
}
if (!canvass_check_csrf($_SERVER['HTTP_X_CSRF_TOKEN'] ?? null)) {
    canvass_json(['error' => '画面の有効期限が切れました。ページを再読み込みしてください'], 403);
}
$data = json_decode((string)file_get_contents('php://input'), true);
if (!is_array($data)) {
    canvass_json(['error' => 'JSON で送ってください'], 400);
}
$id = (int)($data['id'] ?? 0);
$user = $gate['user'];
$action = (string)($data['action'] ?? '');
try {
    if ($action === 'add') {
        $position = is_numeric($data['lat'] ?? null) && is_numeric($data['lon'] ?? null) ? [(float)$data['lat'], (float)$data['lon']] : null;
        $added = canvass_add_household($pdo, (string)($data['address'] ?? ''), (string)($data['name'] ?? ''), (string)($data['kana'] ?? ''), $position, $user);
        canvass_json(['household' => canvass_detail_for($pdo, $added['id'], $gate), 'created' => $added['created'], 'person_added' => $added['person_added']]);
    }
    if ($action === 'delete') {
        canvass_delete_household($pdo, $id, $user, (bool)$gate['can_manage'])
            ? canvass_json(['deleted' => $id])
            : canvass_json(['error' => '見つかりません'], 404);
    }
    $ok = match ($action) {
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
canvass_json(['household' => canvass_detail_for($pdo, $id, $gate)]);
