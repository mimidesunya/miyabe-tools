<?php
/**
 * 掲示場タスクのステータス・コメント管理API
 *
 * メソッド:
 *   GET /boards/api/tasks.php?slug=...&code=BOARD_CODE
 *        -> { board_code, status, last_comment, updated_at, updated_by, updated_by_name, history: [...] }
 *   POST /boards/api/tasks.php  JSON: { action: 'set_status', slug, board_code, status, note? }
 *   POST /boards/api/tasks.php  JSON: { action: 'comment', slug, board_code, note }
 *
 * POSTはログイン必須、GETは公開（読み取り専用）
 *
 * ?r=<記録>（POST の JSON では record）があればグループの記録（doc/groups.md 2.8）。グループのメンバーだけが読み書きできる。
 * 誰でも読める共有の記録では、書いた人の LINE の ID や表示名を返さない（「自分が更新したか」の真偽だけ）。
 */

declare(strict_types=1);

require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'php' . DIRECTORY_SEPARATOR . 'records.php';
header('Content-Type: application/json; charset=UTF-8');

// 掲示場の座標を設定する
function set_board_coords(PDO $boardsPdo, string $code, float $lat, float $lon): array {
    // 基本的なバリデーション
    if (!is_finite($lat) || !is_finite($lon) || $lat < -90 || $lat > 90 || $lon < -180 || $lon > 180) {
        http_response_code(400);
        return ['error' => '位置の値が正しくありません'];
    }
    try {
        $stmt = $boardsPdo->prepare('UPDATE boards SET lat = :lat, lon = :lon WHERE code = :code');
        $stmt->execute([':lat' => $lat, ':lon' => $lon, ':code' => $code]);
        if ($stmt->rowCount() === 0) {
            http_response_code(404);
            return ['error' => '掲示場が見つかりません'];
        }
    } catch (Throwable $e) {
        http_response_code(500);
        return ['error' => '位置を保存できませんでした'];
    }
    // boardsテーブルのトリガーによってrtreeも更新される
    return ['ok' => true, 'board_code' => $code, 'lat' => $lat, 'lon' => $lon];
}

// 掲示場の基本情報を更新する
function update_board_info(PDO $boardsPdo, string $code, string $desc, string $addr): array {
    if (mb_strlen($desc) > 200 || mb_strlen($addr) > 200) {
        http_response_code(400);
        return ['error' => '文字数の上限を超えています'];
    }
    try {
        $stmt = $boardsPdo->prepare('UPDATE boards SET place = :place, address = :addr WHERE code = :code');
        $stmt->execute([':place' => $desc, ':addr' => $addr, ':code' => $code]);
        if ($stmt->rowCount() === 0) {
            // codeが存在しないか、値が変わっていない場合
            // code確認
            $check = $boardsPdo->prepare('SELECT 1 FROM boards WHERE code = :code');
            $check->execute([':code' => $code]);
            if (!$check->fetch()) {
                 http_response_code(404);
                 return ['error' => '掲示場が見つかりません'];
            }
        }
    } catch (Throwable $e) {
        http_response_code(500);
        return ['error' => '設置場所と住所を保存できませんでした'];
    }
    return ['ok' => true, 'board_code' => $code, 'place' => $desc, 'address' => $addr];
}

function json_input(): array {
    $ctype = $_SERVER['CONTENT_TYPE'] ?? '';
    if (stripos($ctype, 'application/json') !== false) {
        $raw = file_get_contents('php://input');
        $data = json_decode($raw, true);
        return is_array($data) ? $data : [];
    }
    // フォームエンコードへのフォールバック
    return $_POST;
}

function get_status(PDO $pdo, string $code, bool $isGroup): array {
    $stmt = $pdo->prepare('SELECT ts.board_code, ts.status, ts.last_comment, ts.updated_at, ts.updated_by, u.name AS updated_by_name
                           FROM task_status ts
                           LEFT JOIN users.users u ON u.id = ts.updated_by
                           WHERE ts.board_code = :code');
    $stmt->execute([':code' => $code]);
    $row = $stmt->fetch();
    $me = boards_current_user_db_id($pdo);
    $status = [
        'board_code' => $code,
        'status' => $row ? (string)$row['status'] : 'pending',
        'last_comment' => $row ? $row['last_comment'] : null,
        'updated_at' => $row ? $row['updated_at'] : null,
        'updated_by_me' => $row && $me !== null && (int)$row['updated_by'] === $me,
    ];
    if ($isGroup) {
        // グループの記録はメンバーどうしなので、書いた人の表示名を返す。
        $status['updated_by_name'] = $row ? $row['updated_by_name'] : null;
    }

    $h = $pdo->prepare('SELECT sh.id, sh.user_id, u.name AS user_name, sh.old_status, sh.new_status, sh.note, sh.created_at
                        FROM status_history sh
                        LEFT JOIN users.users u ON u.id = sh.user_id
                        WHERE sh.board_code = :code
                        ORDER BY sh.created_at DESC, sh.id DESC
                        LIMIT 50');
    $h->execute([':code' => $code]);
    $history = [];
    foreach ($h->fetchAll() as $item) {
        $entry = [
            'id' => (int)$item['id'],
            'old_status' => $item['old_status'],
            'new_status' => $item['new_status'],
            'note' => $item['note'],
            'created_at' => $item['created_at'],
            'by_me' => $me !== null && (int)$item['user_id'] === $me,
        ];
        if ($isGroup) {
            $entry['user_name'] = $item['user_name'];
        }
        $history[] = $entry;
    }
    return ['status' => $status, 'history' => $history];
}

function set_status(PDO $pdo, int $userId, string $code, string $status, ?string $note, bool $isGroup): array {
    $valid = ['pending','in_progress','done','issue'];
    if (!in_array($status, $valid, true)) {
        http_response_code(400);
        return ['error' => '状態の値が正しくありません'];
    }
    $pdo->beginTransaction();
    try {
        // task_status を更新または挿入
        $stmt = $pdo->prepare('INSERT INTO task_status(board_code, status, updated_by, last_comment)
                               VALUES(:code, :status, :uid, :note)
                               ON CONFLICT(board_code) DO UPDATE SET
                                 status = excluded.status,
                                 updated_by = excluded.updated_by,
                                 last_comment = excluded.last_comment,
                                 updated_at = CURRENT_TIMESTAMP');
        $stmt->execute([':code' => $code, ':status' => $status, ':uid' => $userId, ':note' => $note]);
        $pdo->commit();
    } catch (Throwable $e) {
        if ($pdo->inTransaction()) $pdo->rollBack();
        http_response_code(500);
        return ['error' => '状態を保存できませんでした'];
    }
    return get_status($pdo, $code, $isGroup);
}

function add_comment(PDO $pdo, int $userId, string $code, string $note, bool $isGroup): array {
    $pdo->beginTransaction();
    try {
        // 現在のステータスを取得
        $stmt = $pdo->prepare('SELECT status FROM task_status WHERE board_code = :code');
        $stmt->execute([':code' => $code]);
        $row = $stmt->fetch();
        $cur = $row ? (string)$row['status'] : 'pending';

        // 履歴レコードを挿入（コメントのみ）
        $ins = $pdo->prepare('INSERT INTO status_history(board_code, user_id, old_status, new_status, note) VALUES(:code, :uid, :old, :new, :note)');
        $ins->execute([':code' => $code, ':uid' => $userId, ':old' => $cur, ':new' => $cur, ':note' => $note]);

        // last_comment を更新し、updated_at/by を更新
        $up = $pdo->prepare('INSERT INTO task_status(board_code, status, updated_by, last_comment)
                             VALUES(:code, :status, :uid, :note)
                             ON CONFLICT(board_code) DO UPDATE SET
                               last_comment = excluded.last_comment,
                               updated_by = excluded.updated_by,
                               updated_at = CURRENT_TIMESTAMP');
        $up->execute([':code' => $code, ':status' => $cur, ':uid' => $userId, ':note' => $note]);

        $pdo->commit();
    } catch (Throwable $e) {
        if ($pdo->inTransaction()) $pdo->rollBack();
        http_response_code(500);
        return ['error' => 'コメントを保存できませんでした'];
    }
    return get_status($pdo, $code, $isGroup);
}

// ルーター
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

if ($method === 'GET') {
    $slug = get_slug();
    $code = isset($_GET['code']) ? trim((string)$_GET['code']) : '';
    if ($code === '') {
        http_response_code(400);
        echo json_encode(['error' => '掲示場の番号が指定されていません'], JSON_UNESCAPED_UNICODE);
        exit;
    }
    $gate = boards_record_gate($_GET['r'] ?? null, $slug, false);
    $pdo = poster_boards_open_tasks_pdo($slug, $gate['tasks_path'] ?? null);
    echo json_encode(get_status($pdo, $code, $gate !== null), JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

// POSTはログイン必須
if ($method === 'POST') {
    $data = json_input();
    $slug = get_slug($data['slug'] ?? null);
    // グループの記録は、ログイン・メンバーかどうか・自治体を確かめる（だめなら JSON で断る）。
    $gate = boards_record_gate($data['record'] ?? null, $slug, false);
    $user = poster_boards_current_user();
    if (!$user) { poster_boards_require_login(); /* リダイレクトされる */ }

    $action = isset($data['action']) ? (string)$data['action'] : '';
    $code = isset($data['board_code']) ? trim((string)$data['board_code']) : '';
    if ($code === '') {
        http_response_code(400);
        echo json_encode(['error' => '掲示場の番号が指定されていません'], JSON_UNESCAPED_UNICODE);
        exit;
    }
    $pdo = poster_boards_open_tasks_pdo($slug, $gate['tasks_path'] ?? null);
    $isGroup = $gate !== null;
    try {
        $uid = poster_boards_upsert_user($pdo, $user);
    } catch (Throwable $e) {
        http_response_code(500);
        echo json_encode(['error' => '利用者情報を保存できませんでした'], JSON_UNESCAPED_UNICODE);
        exit;
    }

    if ($action === 'set_status') {
        $status = isset($data['status']) ? (string)$data['status'] : '';
        $note = isset($data['note']) ? trim((string)$data['note']) : null;
        echo json_encode(set_status($pdo, $uid, $code, $status, $note, $isGroup), JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
        exit;
    } elseif ($action === 'comment') {
        // 空のノートを許可してコメントをクリアできるようにする
        $note = isset($data['note']) ? trim((string)$data['note']) : '';
        echo json_encode(add_comment($pdo, (int)$uid, $code, $note, $isGroup), JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
        exit;
    } elseif ($action === 'move' || $action === 'set_coords' || $action === 'update_info') {
        // 権限チェック: 位置調整はサイト管理者のみ許可
        $allowOffset = poster_boards_is_admin(poster_boards_current_user());
        if (!$allowOffset) {
            http_response_code(403);
            echo json_encode(['error' => '位置を修正できるのはサイト管理者のみです'], JSON_UNESCAPED_UNICODE);
            exit;
        }

        if ($action === 'update_info') {
            $desc = isset($data['desc']) ? trim((string)$data['desc']) : '';
            $addr = isset($data['addr']) ? trim((string)$data['addr']) : '';
            $boardsPdo = poster_boards_open_boards_pdo($slug);
            echo json_encode(update_board_info($boardsPdo, $code, $desc, $addr), JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
            exit;
        }

        $lat = isset($data['lat']) && is_numeric($data['lat']) ? (float)$data['lat'] : null;
        $lon = isset($data['lon']) && is_numeric($data['lon']) ? (float)$data['lon'] : null;
        if ($lat === null || $lon === null) {
            http_response_code(400);
            echo json_encode(['error' => '位置が指定されていません'], JSON_UNESCAPED_UNICODE);
            exit;
        }
        $boardsPdo = poster_boards_open_boards_pdo($slug);
        echo json_encode(set_board_coords($boardsPdo, $code, $lat, $lon), JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
        exit;
    }

    http_response_code(400);
    echo json_encode(['error' => '対応していない操作です'], JSON_UNESCAPED_UNICODE);
    exit;
}

http_response_code(405);
echo json_encode(['error' => '対応していないリクエスト方式です'], JSON_UNESCAPED_UNICODE);
exit;
?>
