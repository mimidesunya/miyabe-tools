<?php
// 掲示場の一覧。状態・自分が記録したもの・区（川崎市など）で絞れる。

declare(strict_types=1);
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'php' . DIRECTORY_SEPARATOR . 'records.php';
require_once dirname(__DIR__, 4) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';

function h(?string $s): string {
    return htmlspecialchars($s ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

// スラッグを取得し、DBを初期化（boards + attached tasks/users）
redirect_to_canonical_query_slug_if_needed();
$slug = get_slug();
$requestSlug = municipality_public_slug($slug);
$municipality = poster_boards_municipality_entry($slug);
$municipalityName = (string)($municipality['name'] ?? $slug);
// &r=<記録> があればグループの記録の一覧（doc/groups.md 2.8）。メンバーでなければここで断る。
$record = boards_record_gate($_GET['r'] ?? null, $slug, true, '/boards/records.php');
$recordQuery = $record !== null ? '&r=' . rawurlencode($record['record']) : '';
$switcherItems = $record === null ? poster_boards_municipality_switcher_items() : [];
$boardsPdo = poster_boards_open_boards_with_tasks_pdo($slug, $record['tasks_path'] ?? null);
// 川崎市のように区で分けられるときは、市全体か区かを選べる（市長の選挙は市全体、市議会の選挙は区ごと）。
$wards = poster_boards_wards($boardsPdo);
$ward = poster_boards_selected_ward($wards, $_GET['ku'] ?? null);

// 初期値
$boards = [];
$message = $_GET['msg'] ?? null;
$me = poster_boards_current_user();
// ステータス絞り込み（不正な値は無視）
$selectedStatus = $_GET['status'] ?? '';
$allowedStatuses = ['pending', 'in_progress', 'done', 'issue'];
if (!in_array($selectedStatus, $allowedStatuses, true)) {
    $selectedStatus = '';
}
// 自分が更新したものだけ表示するか
$onlyMine = isset($_GET['mine']) && $_GET['mine'] === '1';

try {
    if ($boardsPdo) {
        // boards と tasks.task_status を LEFT JOIN して、ステータスと更新日時を取得
        // tasks.sqlite が無い場合や task_status に行が無い場合は NULL になる
        $whereParts = [];
        $params = [];

        if ($selectedStatus !== '') {
            if ($selectedStatus === 'pending') {
                $whereParts[] = '(ts.status = :status OR ts.status IS NULL)';
            } else {
                $whereParts[] = 'ts.status = :status';
            }
            $params[':status'] = $selectedStatus;
        }

        // "自分が手を付けたもの" = task_status.updated_by が現在ログイン中ユーザー
        if ($onlyMine && $me) {
            // users.sqlite は open_boards_pdo 内で users という名前で ATTACH 済み想定
            // LINE の user id から users.users.id を取得
            $lineId = (string)($me['id'] ?? '');
            if ($lineId !== '') {
                $uStmt = $boardsPdo->prepare('SELECT id FROM users.users WHERE line_user_id = :lid');
                $uStmt->execute([':lid' => $lineId]);
                $userRow = $uStmt->fetch();
                if ($userRow && isset($userRow['id'])) {
                    $whereParts[] = 'ts.updated_by = :uid';
                    $params[':uid'] = (int)$userRow['id'];
                }
            }
        }

        [$wardSql, $wardParams] = poster_boards_ward_condition($ward);
        if ($wardSql !== null) {
            $whereParts[] = $wardSql;
            $params += $wardParams;
        }

        $whereSql = '';
        if (!empty($whereParts)) {
            $whereSql = 'WHERE ' . implode(' AND ', $whereParts);
        }

        $sql = "SELECT b.code,
                       b.address,
                       b.place,
                       COALESCE(ts.status, 'pending') AS status,
                       ts.updated_at
                  FROM boards b
             LEFT JOIN tasks.task_status ts
                    ON ts.board_code = b.code
                  {$whereSql}
              ORDER BY " . poster_boards_code_order_sql('b.code');

        $stmt = $boardsPdo->prepare($sql);
        $stmt->execute($params);
        $boards = $stmt->fetchAll();
    }
} catch (Throwable $e) {
    error_log('boards list failed: ' . $e->getMessage());
    $message = '掲示場を読み込めませんでした。';
    $boards = [];
}

$statusLabels = [
    'pending' => '未着手',
    'in_progress' => '⏳ 着手',
    'done' => '✅ 掲示',
    'issue' => '⚠️ 異常'
];
$pageTitle = '掲示場の一覧 - ' . ($record !== null ? (string)$record['item']['title'] : $municipalityName) . ($ward !== null ? '　' . $ward : '');
?><!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title><?php echo h($pageTitle); ?></title>
    <?php if ($record !== null): ?><meta name="robots" content="noindex, nofollow"><?php else: echo poster_boards_page_meta($pageTitle, 'list', $slug, $municipalityName, $ward, $boardsPdo) . "\n"; endif; ?>
    <?php echo site_render_favicon_links(); ?>
    <style>
        * { box-sizing: border-box; }
        body {
            margin: 0;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Noto Sans JP', sans-serif;
            background: #f6f8fb;
            color: #222;
        }

        .header {
            background: #fff;
            padding: 12px 20px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            display: flex;
            align-items: center;
            justify-content: space-between;
        }

        .header h1 { margin: 0; font-size: 20px; }
        .header-meta { color: #64748b; font-size: 12px; }
        .header-links a {
            margin-left: 12px;
            color: #275ea3;
            text-decoration: none;
        }
        .header-links select {
            margin-left: 12px;
            padding: 6px 10px;
            border: 1px solid #d5dbe3;
            border-radius: 999px;
            font-size: 13px;
            background: #fff;
        }

        .container {
            max-width: 1200px;
            margin: 20px auto;
            padding: 0 20px;
        }

        .list-notice {
            margin: 0 0 16px;
            padding: 10px 14px;
            border-radius: 6px;
            background: #fff4d6;
            line-height: 1.6;
        }

        .message {
            background: #d4edda;
            border: 1px solid #c3e6cb;
            color: #155724;
            padding: 10px 15px;
            border-radius: 6px;
            margin-bottom: 20px;
        }

        .controls {
            background: #fff;
            padding: 15px;
            border-radius: 8px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.05);
            margin-bottom: 20px;
        }

        .batch-controls {
            display: flex;
            gap: 10px;
            align-items: center;
            flex-wrap: wrap;
        }

        select {
            padding: 6px 10px;
            border: 1px solid #ddd;
            border-radius: 4px;
            font-size: 14px;
        }

        .table-container {
            background: #fff;
            border-radius: 8px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.05);
            overflow: auto;
        }

        table {
            width: 100%;
            border-collapse: collapse;
        }

        th, td {
            padding: 12px 15px;
            text-align: left;
            border-bottom: 1px solid #eee;
        }

        th {
            background: #f8f9fa;
            font-weight: 600;
            color: #495057;
            position: sticky;
            top: 0;
            z-index: 10;
        }

        tbody tr:hover {
            background: #f8f9fa;
        }

        .status {
            display: inline-block;
            padding: 4px 8px;
            border-radius: 4px;
            font-size: 12px;
            font-weight: 500;
        }

        .status-pending { background: #e9eefc; color: #4c6ef5; }
        .status-in_progress { background: #fff3cd; color: #856404; }
        .status-done { background: #d4edda; color: #155724; }
        .status-issue { background: #f8d7da; color: #721c24; }

        @media (max-width: 768px) {
            .container { padding: 0 10px; }
            table { font-size: 14px; }
            th, td { padding: 8px 10px; }
            .header { flex-wrap: wrap; gap: 8px 16px; padding: 12px 14px; }
            .header-links { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; line-height: 1.8; }
            .header-links a, .header-links select { margin-left: 0; }
        }

        .status { white-space: nowrap; }
        .board-count { margin-right: 15px; color: #666; }

        /* スマホでは列に分けず、掲示場を 1 か所ずつ「番号・状態」「住所」「設置場所」「記録日時」の順に積む */
        @media (max-width: 600px) {
            .board-count { margin-right: 0; }
            select { min-height: 40px; font-size: 16px; }
            .header-links select { font-size: 16px; }
            .batch-controls label { margin-left: 0 !important; }
            table, tbody { display: block; font-size: 15px; }
            thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
            tbody tr { display: grid; grid-template-columns: 1fr auto; gap: 2px 12px; padding: 10px 14px; border-bottom: 1px solid #e5e9ee; }
            td { padding: 0; border-bottom: 0; line-height: 1.6; }
            td.board-code { grid-area: 1 / 1; font-weight: 700; }
            td.board-status { grid-area: 1 / 2; }
            td.board-address, td.board-place, td.board-updated, td[colspan] { grid-column: 1 / -1; }
            td.board-address { color: #55606c; font-size: 14px; }
            td.board-updated { color: #64748b; font-size: 13px; }
            td.board-updated::before { content: "記録 "; }
            td.board-updated.is-none { display: none; }
        }
    </style>
</head>
<body>
    <script>if(/Line\//i.test(navigator.userAgent)&&!location.search.includes('openExternalBrowser=1')){var u=new URL(location.href);u.searchParams.set('openExternalBrowser','1');location.replace(u.toString());}</script>
    <div class="header">
        <div>
            <h1>掲示場の一覧</h1>
            <div class="header-meta"><?php echo h($municipalityName . ($ward !== null ? '　' . $ward : '')); ?><?php if ($record !== null): ?>・<?php echo h((string)$record['item']['title']); ?>（グループ「<?php echo h((string)$record['group']['name']); ?>」の記録。グループの参加者のみ閲覧可）<?php endif; ?></div>
        </div>
        <div class="header-links">
            <span class="board-count"><?php echo count($boards); ?> 件</span>
            <a href="/">トップ</a>
            <?php $mapQuery = ltrim(($record !== null ? '&r=' . rawurlencode($record['record']) : '') . poster_boards_ward_query($ward), '&'); ?>
            <a href="/boards/<?php echo h($requestSlug); ?>/<?php echo $mapQuery !== '' ? '?' . h($mapQuery) : ''; ?>">地図で表示</a>
            <?php if ($record !== null): ?><a href="/boards/records.php">記録の一覧</a><?php endif; ?>
            <?php if ($me): ?>
                <span><?php echo h($me['name'] ?? ''); ?> さんでログイン中</span>
                <?php if (poster_boards_is_admin($me) && $record === null): ?>
                    <a href="/boards/users.php?slug=<?php echo h($requestSlug); ?>">記録者の一覧</a>
                <?php endif; ?>
                <a href="/line/logout.php">ログアウト</a>
            <?php else: ?>
                <a href="/line/login.php?slug=<?php echo h($requestSlug); ?>">LINEでログイン</a>
            <?php endif; ?>
            <?php if ($record === null): ?>
            <select aria-label="自治体を選ぶ" onchange="if (this.value) { window.location.href = this.value; }">
                <?php foreach ($switcherItems as $item): ?>
                    <?php $switchMunicipality = poster_boards_municipality_entry((string)$item['slug']); ?>
                    <?php $switchUrl = (string)($switchMunicipality['boards']['list_url'] ?? ''); ?>
                    <?php if (!$item['enabled']): ?>
                        <option value="" disabled><?php echo h($item['name']); ?> (準備中)</option>
                    <?php else: ?>
                        <option value="<?php echo h($switchUrl); ?>" <?php echo $item['slug'] === $slug ? 'selected' : ''; ?>>
                            <?php echo h($item['name']); ?>
                        </option>
                    <?php endif; ?>
                <?php endforeach; ?>
            </select>
            <?php endif; ?>
        </div>
    </div>

    <div class="container">
        <?php if (($listNotice = poster_boards_list_notice($slug)) !== null): ?><p class="list-notice"><?php echo h($listNotice['text']); ?><?php if (isset($listNotice['source'], $listNotice['source_url'])): ?><br>出典: <a href="<?php echo h($listNotice['source_url']); ?>" rel="noopener"><?php echo h($listNotice['source']); ?></a><?php endif; ?></p><?php endif; ?>
        <?php if ($message): ?>
            <div class="message"><?php echo h($message); ?></div>
        <?php endif; ?>

        <div class="controls">
            <form method="get">
                <input type="hidden" name="slug" value="<?php echo h($requestSlug); ?>">
                <?php if ($record !== null): ?><input type="hidden" name="r" value="<?php echo h($record['record']); ?>"><?php endif; ?>
                <div class="batch-controls">
                    <?php if ($wards !== []): ?>
                    <label for="ku">区:</label>
                    <select name="ku" id="ku" onchange="this.form.submit()">
                        <option value="">市全体</option>
                        <?php foreach ($wards as $wardName): ?>
                        <option value="<?php echo h($wardName); ?>" <?php echo $wardName === $ward ? 'selected' : ''; ?>><?php echo h($wardName); ?></option>
                        <?php endforeach; ?>
                    </select>
                    <?php endif; ?>
                    <label for="status"<?php echo $wards !== [] ? ' style="margin-left: 15px;"' : ''; ?>>状態:</label>
                    <select name="status" id="status" onchange="this.form.submit()">
                        <option value="">すべて</option>
                        <option value="pending" <?php echo $selectedStatus === 'pending' ? 'selected' : ''; ?>>未着手</option>
                        <option value="in_progress" <?php echo $selectedStatus === 'in_progress' ? 'selected' : ''; ?>>⏳ 着手</option>
                        <option value="done" <?php echo $selectedStatus === 'done' ? 'selected' : ''; ?>>✅ 掲示</option>
                        <option value="issue" <?php echo $selectedStatus === 'issue' ? 'selected' : ''; ?>>⚠️ 異常</option>
                    </select>

                    <?php if ($me): ?>
                        <label style="margin-left: 15px;">
                            <input type="checkbox" name="mine" value="1" onchange="this.form.submit()" <?php echo $onlyMine ? 'checked' : ''; ?>>
                            自分の記録のみ
                        </label>
                    <?php endif; ?>
                </div>
            </form>
        </div>

        <div class="table-container">
            <table>
                <thead>
                    <tr>
                        <th>番号</th>
                        <th>住所</th>
                        <th>設置場所</th>
                        <th>状態</th>
                        <th>記録日時</th>
                    </tr>
                </thead>
                <tbody>
                    <?php if (empty($boards)): ?>
                        <tr>
                            <td colspan="5" style="text-align: center; padding: 40px 20px; color: #999;">
                                該当する掲示場はありません
                            </td>
                        </tr>
                    <?php else: ?>
                        <?php foreach ($boards as $board): ?>
                            <tr>
                                <td class="board-code"><?php echo h($board['code']); ?></td>
                                <td class="board-address"><?php echo h($board['address']); ?></td>
                                <td class="board-place"><?php echo h($board['place']); ?></td>
                                <td class="board-status">
                                    <?php if (!empty($board['status'])): ?>
                                        <span class="status status-<?php echo h($board['status']); ?>">
                                            <?php echo h($statusLabels[$board['status']] ?? $board['status']); ?>
                                        </span>
                                    <?php else: ?>
                                        -
                                    <?php endif; ?>
                                </td>
                                <td class="board-updated<?php echo empty($board['updated_at']) ? ' is-none' : ''; ?>"><?php echo h(!empty($board['updated_at']) ? app_format_tokyo_datetime((string)$board['updated_at']) : '-'); ?></td>
                            </tr>
                        <?php endforeach; ?>
                    <?php endif; ?>
                </tbody>
            </table>
        </div>
    </div>
</body>
</html>
