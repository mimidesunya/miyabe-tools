<?php
declare(strict_types=1);

// 署名マップの「名簿の管理」（グループの管理者の画面）。メンバーの招待（招待リンクと QR）、名簿の取り込み、住所から位置を調べる、設定、名簿の削除。
// 使えるのは名簿のグループの管理者とサイト管理者だけ。管理者の招待・役割の変更・外すのはグループの画面（/groups/）でする。

require_once dirname(__DIR__) . '/php/canvass.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';
require_once dirname(__DIR__, 2) . '/groups/php/invite_share.php';

$gate = canvass_gate(true, '/canvass/admin.php');
$pdo = $gate['pdo'];
$project = $gate['project'];
$user = $gate['user'];
if (!$gate['can_manage']) {
    canvass_page_message('この画面はグループの管理者のみ利用できます。', 403);
}
$group = $gate['group'];

$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$notice = '';
$error = '';
$createdInvite = null;

if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
    $action = (string)($_POST['action'] ?? '');
    if (!canvass_check_csrf($_POST['csrf'] ?? null)) {
        $action === 'geocode' ? canvass_json(['error' => '画面の有効期限が切れました。ページを再読み込みしてください'], 403) : $error = '画面の有効期限が切れました。ページを再読み込みしてください。';
        $action = '';
    }
    try {
        if ($action === 'geocode') {
            canvass_json(canvass_geocode_pending($pdo, 10));
        } elseif ($action === 'invite') {
            // メンバーの招待だけ（管理者の招待はグループの画面で）。doc/groups.md 2.4。
            $createdInvite = groups_create_invite($gate['groups'], $group, $user, 'member',
                (int)($_POST['ttl'] ?? GROUPS_INVITE_DEFAULT_TTL), (int)($_POST['uses'] ?? GROUPS_INVITE_DEFAULT_USES));
            $notice = '招待リンクを作成しました。LINE などで送るか、QR コードを見せてください。';
        } elseif ($action === 'settings') {
            canvass_roster_set_title($gate['groups'], $group, $user, $project, (string)($_POST['title'] ?? ''));
            canvass_set_meta($pdo, 'prefix', mb_substr(canvass_norm((string)($_POST['prefix'] ?? '')), 0, 30));
            $gate['roster'] = canvass_roster_find($gate['groups'], $project);
            $notice = '設定を保存しました。';
        } elseif ($action === 'delete') {
            $rosterTitle = (string)$gate['roster']['title'];
            // 開いている名簿の DB を閉じてから消す（Windows では開いたファイルを消せない）。
            $gate['pdo'] = null;
            $pdo = null;
            try {
                canvass_roster_delete($gate['groups'], $group, $user, $project, ($_POST['confirm'] ?? '') === '1');
            } catch (Throwable $e) {
                $pdo = canvass_open($project);
                throw $e;
            }
            canvass_page_message('名簿「' . $rosterTitle . '」を削除しました。名簿の内容と訪問の履歴は復元できません。', 200);
        } elseif ($action === 'import') {
            $file = $_FILES['roster'] ?? null;
            if (!is_array($file) || ($file['error'] ?? UPLOAD_ERR_NO_FILE) !== UPLOAD_ERR_OK || !is_uploaded_file((string)$file['tmp_name'])) {
                throw new RuntimeException('ファイルを選択してください（容量が大きすぎる場合は送信できません）。');
            }
            $bytes = (string)file_get_contents((string)$file['tmp_name']);
            @unlink((string)$file['tmp_name']);
            $result = canvass_import($pdo, canvass_xlsx_read($bytes), canvass_meta($pdo, 'prefix'), (string)$user['id'], (string)($user['name'] ?? ''));
            $lines = [];
            foreach ($result['sheets'] as $sheet) {
                $lines[] = '「' . $sheet['name'] . '」' . ($sheet['skipped'] !== '' ? $sheet['skipped'] : $sheet['used'] . ' 行を取り込みました');
            }
            $notice = implode('。', $lines) . '。新しく登録した人 ' . $result['people_new'] . ' 人、登録済みの人と同じだった ' . $result['people_merged'] . ' 人、新しく登録した家 ' . $result['households_new'] . ' 軒。';
        }
    } catch (Throwable $e) {
        if ($action === 'geocode') {
            canvass_json(['error' => '位置を取得できませんでした'], 500);
        }
        $shown = ($e instanceof RuntimeException || $e instanceof InvalidArgumentException) && !($e instanceof PDOException);
        $error = $shown ? $e->getMessage() : '処理できませんでした。もう一度お試しください。';
        $pdo ??= canvass_open($project);
        if (!$shown) {
            error_log('canvass admin failed: ' . $e->getMessage());
        }
    }
}

$summary = canvass_summary($pdo);
$title = (string)$gate['roster']['title'];
$prefix = canvass_meta($pdo, 'prefix');
$csrf = canvass_csrf_token();
$query = '?p=' . rawurlencode($project);
$pending = (int)($summary['geo']['pending'] ?? 0);
?><!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="robots" content="noindex, nofollow">
    <title>名簿の管理｜<?php echo $h($title); ?></title>
    <?php echo site_render_favicon_links(); ?>
    <link rel="stylesheet" href="<?php echo htmlspecialchars(site_asset_url('canvass/assets/canvass.css'), ENT_QUOTES, 'UTF-8'); ?>">
</head>
<body class="canvass-admin">
<main>
    <p><a href="/canvass/<?php echo $h($query); ?>">← 地図に戻る</a>　<a href="/canvass/">名簿の一覧</a></p>
    <h1><?php echo $h($title); ?>：名簿の管理</h1>
    <?php if ($notice !== ''): ?><p class="notice"><?php echo $h($notice); ?></p><?php endif; ?>
    <?php if ($error !== ''): ?><p class="error"><?php echo $h($error); ?></p><?php endif; ?>

    <section>
        <h2>名簿の状況</h2>
        <p><?php echo number_format($summary['households']); ?> 軒・<?php echo number_format($summary['people']); ?> 人。
            位置: 番地まで特定 <?php echo number_format(($summary['geo']['found'] ?? 0)); ?>、
            おおよそ <?php echo number_format(($summary['geo']['approx'] ?? 0)); ?>、
            地図で修正 <?php echo number_format(($summary['geo']['manual'] ?? 0)); ?>、
            位置不明 <?php echo number_format(($summary['geo']['not_found'] ?? 0)); ?>、
            未調査 <?php echo number_format($pending); ?>。</p>
        <ul class="counts">
            <?php foreach (CANVASS_STATUSES as $key => $status): ?>
                <li><span class="sw" style="background:<?php echo $h($status['color']); ?>" aria-hidden="true"><?php echo $h($status['emoji']); ?></span><?php echo $h($status['label']); ?> <?php echo number_format($summary['status'][$key] ?? 0); ?></li>
            <?php endforeach; ?>
        </ul>
    </section>

    <section>
        <h2>名簿を取り込む</h2>
        <p>Excel（.xlsx）を選択してください。シートごとに、1 行目の見出しから「氏名」「フリガナ」「住所１」「住所２」「生年月日」の列を読み取ります（「氏名②」がある場合は同じ家の人として登録します）。
            シート名を「署名の種類」として記録します。同じ人（名前と生年月日が同じ）は 1 人にまとめ、同じ住所の人は 1 軒にまとめます。
            何度取り込んでも、訪問の履歴は消えません。1 つの名簿に登録できるのは <?php echo number_format(CANVASS_PEOPLE_MAX); ?> 人までです（超える場合は名簿を分けてください）。</p>
        <p class="note">Excel がパソコンにある場合は、パソコンでこの画面を開いてください。表示される QR コードをスマホのカメラで読み取れば、LINE のパスワードを入力せずにログインできます。</p>
        <form method="post" enctype="multipart/form-data">
            <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
            <input type="hidden" name="action" value="import">
            <input type="file" name="roster" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" required>
            <button type="submit">取り込む</button>
        </form>
    </section>

    <section>
        <h2>住所から位置を調べる</h2>
        <p>取り込んだ家の住所から、地図上の位置を調べます（国土地理院の住所検索を利用。送信するのは住所のみで、名前は送信しません）。1,000 軒で約 5 分かかります。完了するまでこの画面を開いたままにしてください。
            番地まで特定できない場合は、町名などの代表地点に配置し、「おおよそ」と表示します。地図の「位置を修正」で変更できます。</p>
        <p><button type="button" id="geocode" <?php echo $pending === 0 ? 'disabled' : ''; ?>>位置を調べる</button>
            残り <span id="geocode-remaining"><?php echo number_format($pending); ?></span> 軒
            <span id="geocode-status" role="status"></span></p>
    </section>

    <section id="invite">
        <h2>ボランティアの招待</h2>
        <p>この名簿は「<?php echo $h($group['name']); ?>」の名簿です。グループの参加者は誰でも地図を利用できます。
            ボランティアの招待リンクを作成すると、リンクと QR コードが表示されます。LINE で送るか、集会などで QR コードを見せてください（印刷も可能です）。
            管理者の招待、参加者の一覧・削除・管理者への変更は、<a href="/groups/?g=<?php echo $h($group['slug']); ?>">グループの画面</a>で行ってください。</p>
        <?php if ($createdInvite !== null): ?>
            <?php echo groups_invite_share_html($group, $createdInvite); ?>
        <?php endif; ?>
        <form method="post" class="invite-form" action="<?php echo $h($query); ?>#invite">
            <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
            <input type="hidden" name="action" value="invite">
            <label>期限 <select name="ttl">
                <?php foreach (GROUPS_INVITE_TTLS as $hours => $label): ?>
                    <option value="<?php echo $hours; ?>"<?php echo $hours === GROUPS_INVITE_DEFAULT_TTL ? ' selected' : ''; ?>><?php echo $h($label); ?></option>
                <?php endforeach; ?>
            </select></label>
            <label>利用できる人数 <select name="uses">
                <?php foreach (GROUPS_INVITE_USES as $n): ?>
                    <option value="<?php echo $n; ?>"<?php echo $n === GROUPS_INVITE_DEFAULT_USES ? ' selected' : ''; ?>><?php echo $n; ?> 人</option>
                <?php endforeach; ?>
            </select></label>
            <button type="submit"<?php echo $group['status'] !== 'active' ? ' disabled' : ''; ?>>ボランティアの招待リンクを作成</button>
        </form>
    </section>

    <section>
        <h2>設定</h2>
        <form method="post" class="settings">
            <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
            <input type="hidden" name="action" value="settings">
            <label>名簿の名前 <input name="title" value="<?php echo $h($title); ?>" maxlength="<?php echo CANVASS_TITLE_MAX; ?>" required></label>
            <label>住所の前に付ける市区町村（名簿の住所に市区町村がない場合。例: 神奈川県川崎市） <input name="prefix" value="<?php echo $h($prefix); ?>" maxlength="30"></label>
            <button type="submit">保存</button>
        </form>
        <p><small>住所の前に付ける市区町村は、取り込み前に設定してください（取り込み後に変更しても、取り込み済みの住所には反映されません）。</small></p>
    </section>

    <section>
        <h2>名簿を削除する</h2>
        <p>名簿の人と家、訪問の履歴とメモをすべて削除します。<strong>元に戻せません。</strong>訪問の終了後などに利用してください。</p>
        <form method="post" class="settings" data-confirm="名簿「<?php echo $h($title); ?>」を削除します。元に戻せません。">
            <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
            <input type="hidden" name="action" value="delete">
            <label class="check"><input type="checkbox" name="confirm" value="1" required> 元に戻せないことを確認しました</label>
            <button type="submit" class="danger">名簿を削除する</button>
        </form>
    </section>
</main>
<script>
document.querySelectorAll('form[data-confirm]').forEach(function (f) {
    f.addEventListener('submit', function (e) { if (!window.confirm(f.getAttribute('data-confirm'))) e.preventDefault(); });
});
(function () {
    var button = document.getElementById('geocode');
    var status = document.getElementById('geocode-status');
    var remaining = document.getElementById('geocode-remaining');
    var csrf = <?php echo json_encode($csrf); ?>;
    var running = false;
    button && button.addEventListener('click', function () {
        if (running) { running = false; button.textContent = '再開'; return; }
        running = true;
        button.textContent = '停止';
        var notFound = 0;
        var step = function () {
            if (!running) return;
            var body = new URLSearchParams({ action: 'geocode', csrf: csrf });
            fetch(location.pathname + location.search, { method: 'POST', body: body, credentials: 'same-origin' })
                .then(function (r) { return r.json(); })
                .then(function (j) {
                    if (j.error) throw new Error(j.error);
                    notFound += j.not_found;
                    remaining.textContent = j.remaining.toLocaleString();
                    status.textContent = '位置不明の家 ' + notFound + ' 軒';
                    if (j.remaining > 0 && j.done > 0) { step(); return; }
                    running = false;
                    button.disabled = true;
                    status.textContent = '完了しました（位置不明の家 ' + notFound + ' 軒）。';
                })
                .catch(function (e) { running = false; button.textContent = '再開'; status.textContent = e.message; });
        };
        step();
    });
})();
</script>
</body>
</html>
