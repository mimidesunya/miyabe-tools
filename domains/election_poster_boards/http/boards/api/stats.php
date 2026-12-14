<?php
// 掲示場の状態ごとの数（地図の凡例に出す）。ku=<区> があればその区の掲示場だけ数える。
// レスポンス JSON:
// { totals: { in_progress, done, issue }, mine: { in_progress, done, issue }, loggedIn: bool }

declare(strict_types=1);

require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'php' . DIRECTORY_SEPARATOR . 'records.php';

header('Content-Type: application/json; charset=UTF-8');
header('Cache-Control: no-store, no-cache, must-revalidate, max-age=0');
header('Pragma: no-cache');

$slug = get_slug();
// r=<記録> があればグループの記録の数（doc/groups.md 2.8）。
$gate = boards_record_gate($_GET['r'] ?? null, $slug, false);
$pdo = poster_boards_open_boards_with_tasks_pdo($slug, $gate['tasks_path'] ?? null);
[$wardSql, $wardParams] = poster_boards_ward_condition(poster_boards_selected_ward(poster_boards_wards($pdo), $_GET['ku'] ?? null));
// 区で絞るときは掲示場の住所と突き合わせる。
$wardJoin = $wardSql !== null ? "JOIN boards b ON b.code = ts.board_code AND {$wardSql}" : '';

// 合計を取得
try {
    $stmt = $pdo->prepare("SELECT ts.status, COUNT(*) AS cnt FROM tasks.task_status ts {$wardJoin} GROUP BY ts.status");
    $stmt->execute($wardParams);
    $rows = $stmt->fetchAll();
} catch (Throwable $e) {
    http_response_code(500);
    echo json_encode(['error' => 'task_status のクエリに失敗しました'], JSON_UNESCAPED_UNICODE);
    exit;
}

$totals = ['in_progress' => 0, 'done' => 0, 'issue' => 0];
foreach ($rows as $r) {
    $st = (string)$r['status'];
    $c = (int)$r['cnt'];
    if ($st === 'in_progress') $totals['in_progress'] = $c;
    elseif ($st === 'done') $totals['done'] = $c;
    elseif ($st === 'issue') $totals['issue'] = $c;
}

// 自分のカウントを取得
$mine = ['in_progress' => 0, 'done' => 0, 'issue' => 0];
$me = poster_boards_current_user();
$loggedIn = ($me !== null);
if ($me) {
    $lineId = (string)($me['id'] ?? '');
    if ($lineId !== '') {
        try {
            $stmt = $pdo->prepare("
                SELECT ts.status, COUNT(*) AS cnt
                FROM tasks.task_status ts
                JOIN users.users u ON u.id = ts.updated_by
                {$wardJoin}
                WHERE u.line_user_id = :lid
                GROUP BY ts.status
            ");
            $stmt->execute([':lid' => $lineId] + $wardParams);
            $mineRows = $stmt->fetchAll();
            foreach ($mineRows as $r) {
                $st = (string)$r['status'];
                $c = (int)$r['cnt'];
                if ($st === 'in_progress') $mine['in_progress'] = $c;
                elseif ($st === 'done') $mine['done'] = $c;
                elseif ($st === 'issue') $mine['issue'] = $c;
            }
        } catch (Throwable $e) {
            // エラーは無視して0を返す
        }
    }
}

echo json_encode([
    'loggedIn' => $loggedIn,
    'totals' => $totals,
    'mine' => $mine,
], JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
?>
