<?php
declare(strict_types=1);

// 戸別訪問マップの世話役の画面。名簿の取り込み、位置の割り出し、仲間の承認。
// 使えるのは名簿の世話役（leader）とサイトの管理者だけ。

require_once dirname(__DIR__) . '/php/canvass.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';

$gate = canvass_gate(true, '/canvass/admin.php');
$pdo = $gate['pdo'];
$project = $gate['project'];
$user = $gate['user'];
if (!canvass_can_manage($gate['role'])) {
    canvass_page_message('この画面は名簿の世話役だけが開けます。', 403);
}

$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$notice = '';
$error = '';

if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
    $action = (string)($_POST['action'] ?? '');
    if (!canvass_check_csrf($_POST['csrf'] ?? null)) {
        $action === 'geocode' ? canvass_json(['error' => '画面を開き直してください'], 403) : $error = '画面を開き直してください（合言葉が合いません）。';
        $action = '';
    }
    try {
        if ($action === 'geocode') {
            canvass_json(canvass_geocode_pending($pdo, 10));
        } elseif ($action === 'settings') {
            canvass_set_meta($pdo, 'title', mb_substr(trim((string)($_POST['title'] ?? '')), 0, 60));
            canvass_set_meta($pdo, 'prefix', mb_substr(canvass_norm((string)($_POST['prefix'] ?? '')), 0, 30));
            $notice = '設定を保存しました。';
        } elseif ($action === 'import') {
            $file = $_FILES['roster'] ?? null;
            if (!is_array($file) || ($file['error'] ?? UPLOAD_ERR_NO_FILE) !== UPLOAD_ERR_OK || !is_uploaded_file((string)$file['tmp_name'])) {
                throw new RuntimeException('ファイルを選んでください（大きすぎる場合も送れません）。');
            }
            $bytes = (string)file_get_contents((string)$file['tmp_name']);
            @unlink((string)$file['tmp_name']);
            $result = canvass_import($pdo, canvass_xlsx_read($bytes), canvass_meta($pdo, 'prefix'), (string)$user['id'], (string)($user['name'] ?? ''));
            $lines = [];
            foreach ($result['sheets'] as $sheet) {
                $lines[] = '「' . $sheet['name'] . '」' . ($sheet['skipped'] !== '' ? $sheet['skipped'] : $sheet['used'] . ' 行を取り込み');
            }
            $notice = implode('。', $lines) . '。新しい人 ' . $result['people_new'] . ' 人、すでにいた人と重なった ' . $result['people_merged'] . ' 人、新しい家 ' . $result['households_new'] . ' 軒。';
        } elseif ($action === 'approve') {
            $id = (string)($_POST['line_user_id'] ?? '');
            $stmt = $pdo->prepare('SELECT name FROM requests WHERE line_user_id = ?');
            $stmt->execute([$id]);
            $name = $stmt->fetchColumn();
            if ($name === false) {
                throw new RuntimeException('申請が見つかりません。');
            }
            canvass_add_member($pdo, $id, (string)$name, (string)($_POST['role'] ?? 'member'), (string)$user['id']);
            $notice = $name . ' さんを仲間に加えました。';
        } elseif ($action === 'dismiss') {
            $pdo->prepare('DELETE FROM requests WHERE line_user_id = ?')->execute([(string)($_POST['line_user_id'] ?? '')]);
            $notice = '申請を取り下げました。';
        } elseif ($action === 'role') {
            $id = (string)($_POST['line_user_id'] ?? '');
            if ($id === (string)$user['id']) {
                throw new RuntimeException('自分の役割は変えられません。');
            }
            $role = (string)($_POST['role'] ?? '');
            if ($role === 'remove') {
                $pdo->prepare('DELETE FROM members WHERE line_user_id = ?')->execute([$id]);
                $notice = '仲間から外しました。';
            } else {
                canvass_add_member($pdo, $id, '', $role, (string)$user['id']);
                $notice = '役割を変えました。';
            }
        }
    } catch (Throwable $e) {
        if ($action === 'geocode') {
            canvass_json(['error' => '位置の割り出しに失敗しました'], 500);
        }
        $error = $e instanceof RuntimeException || $e instanceof InvalidArgumentException ? $e->getMessage() : '処理に失敗しました。';
        if (!($e instanceof RuntimeException || $e instanceof InvalidArgumentException)) {
            error_log('canvass admin failed: ' . $e->getMessage());
        }
    }
}

$summary = canvass_summary($pdo);
$members = $pdo->query('SELECT line_user_id, name, role, created_at FROM members ORDER BY created_at')->fetchAll();
$requests = $pdo->query('SELECT line_user_id, name, requested_at FROM requests ORDER BY requested_at DESC')->fetchAll();
$title = canvass_meta($pdo, 'title', '戸別訪問マップ');
$prefix = canvass_meta($pdo, 'prefix');
$csrf = canvass_csrf_token();
$query = $project !== CANVASS_DEFAULT_PROJECT ? '?p=' . rawurlencode($project) : '';
$pending = (int)($summary['geo']['pending'] ?? 0);
?><!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="robots" content="noindex, nofollow">
    <title>世話役の画面｜<?php echo $h($title); ?></title>
    <?php echo site_render_favicon_links(); ?>
    <link rel="stylesheet" href="/canvass/assets/canvass.css?v=<?php echo (int)@filemtime(dirname(__DIR__, 3) . '/app/canvass/assets/canvass.css'); ?>">
</head>
<body class="canvass-admin">
<main>
    <p><a href="/canvass/<?php echo $h($query); ?>">← 地図に戻る</a></p>
    <h1><?php echo $h($title); ?>：世話役の画面</h1>
    <?php if ($notice !== ''): ?><p class="notice"><?php echo $h($notice); ?></p><?php endif; ?>
    <?php if ($error !== ''): ?><p class="error"><?php echo $h($error); ?></p><?php endif; ?>

    <section>
        <h2>いまの名簿</h2>
        <p><?php echo number_format($summary['households']); ?> 軒・<?php echo number_format($summary['people']); ?> 人。
            位置: 見つかった <?php echo number_format(($summary['geo']['found'] ?? 0)); ?>、
            おおよそ <?php echo number_format(($summary['geo']['approx'] ?? 0)); ?>、
            手で直した <?php echo number_format(($summary['geo']['manual'] ?? 0)); ?>、
            見つからない <?php echo number_format(($summary['geo']['not_found'] ?? 0)); ?>、
            まだ <?php echo number_format($pending); ?>。</p>
        <ul class="counts">
            <?php foreach (CANVASS_STATUSES as $key => $status): ?>
                <li><span class="dot" style="background:<?php echo $h($status['color']); ?>"></span><?php echo $h($status['label']); ?> <?php echo number_format($summary['status'][$key] ?? 0); ?></li>
            <?php endforeach; ?>
        </ul>
    </section>

    <section>
        <h2>名簿を取り込む</h2>
        <p>Excel（.xlsx）を選んでください。シートごとに、1 行目の見出しから「氏名」「フリガナ」「住所１」「住所２」「生年月日」の列を探します（「氏名②」があれば同じ家の人として足します）。
            シートの名前を「どの署名の人か」として記録します。同じ人（名前と生年月日が同じ）は 1 人にまとめ、同じ住所の人は 1 軒にまとめます。
            何度取り込んでも、回った記録は消えません。</p>
        <form method="post" enctype="multipart/form-data">
            <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
            <input type="hidden" name="action" value="import">
            <input type="file" name="roster" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" required>
            <button type="submit">取り込む</button>
        </form>
    </section>

    <section>
        <h2>地図に置く</h2>
        <p>住所から位置を割り出します（国土地理院の住所検索。送るのは住所だけで、名前は送りません）。1,000 軒で 5 分ほどかかります。この画面を開いたままにしてください。
            番地まで見つからないときは、町名などの近くに置き「おおよそ」にします。地図でピンを動かして直せます。</p>
        <p><button type="button" id="geocode" <?php echo $pending === 0 ? 'disabled' : ''; ?>>位置を割り出す</button>
            残り <span id="geocode-remaining"><?php echo number_format($pending); ?></span> 軒
            <span id="geocode-status" role="status"></span></p>
    </section>

    <section>
        <h2>仲間</h2>
        <p>仲間になってもらう人に、この地図の URL を LINE などで送ってください。その人が LINE でログインして開くと、下の「申請」に出ます。
            世話役は、名簿の取り込みと仲間の承認ができます。</p>
        <?php if ($requests !== []): ?>
            <h3>申請</h3>
            <ul class="people">
                <?php foreach ($requests as $r): ?>
                    <li><?php echo $h($r['name'] !== '' ? $r['name'] : '（名前なし）'); ?> <small><?php echo $h(canvass_jst($r['requested_at'])); ?></small>
                        <form method="post"><input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>"><input type="hidden" name="action" value="approve"><input type="hidden" name="line_user_id" value="<?php echo $h($r['line_user_id']); ?>">
                            <button name="role" value="member">仲間にする</button> <button name="role" value="leader">世話役にする</button></form>
                        <form method="post"><input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>"><input type="hidden" name="action" value="dismiss"><input type="hidden" name="line_user_id" value="<?php echo $h($r['line_user_id']); ?>">
                            <button>取り下げる</button></form>
                    </li>
                <?php endforeach; ?>
            </ul>
        <?php endif; ?>
        <h3>いまの仲間</h3>
        <?php if ($members === []): ?><p>まだいません。</p><?php else: ?>
            <ul class="people">
                <?php foreach ($members as $m): ?>
                    <li><?php echo $h($m['name'] !== '' ? $m['name'] : '（名前なし）'); ?>（<?php echo $m['role'] === 'leader' ? '世話役' : '仲間'; ?>）
                        <?php if ($m['line_user_id'] !== (string)$user['id']): ?>
                            <form method="post"><input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>"><input type="hidden" name="action" value="role"><input type="hidden" name="line_user_id" value="<?php echo $h($m['line_user_id']); ?>">
                                <?php if ($m['role'] === 'leader'): ?><button name="role" value="member">仲間にする</button><?php else: ?><button name="role" value="leader">世話役にする</button><?php endif; ?>
                                <button name="role" value="remove">外す</button></form>
                        <?php endif; ?>
                    </li>
                <?php endforeach; ?>
            </ul>
        <?php endif; ?>
    </section>

    <section>
        <h2>設定</h2>
        <form method="post" class="settings">
            <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
            <input type="hidden" name="action" value="settings">
            <label>地図の名前 <input name="title" value="<?php echo $h($title); ?>" maxlength="60"></label>
            <label>住所の頭（名簿の住所に市町村が無いときに付ける。例: 大阪府富田林市） <input name="prefix" value="<?php echo $h($prefix); ?>" maxlength="30"></label>
            <button type="submit">保存する</button>
        </form>
        <p><small>住所の頭は、取り込む前に決めてください（取り込んだあとに変えても、取り込み済みの住所は変わりません）。</small></p>
    </section>
</main>
<script>
(function () {
    var button = document.getElementById('geocode');
    var status = document.getElementById('geocode-status');
    var remaining = document.getElementById('geocode-remaining');
    var csrf = <?php echo json_encode($csrf); ?>;
    var running = false;
    button && button.addEventListener('click', function () {
        if (running) { running = false; button.textContent = '続きから割り出す'; return; }
        running = true;
        button.textContent = '止める';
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
                    status.textContent = '見つからない ' + notFound + ' 軒';
                    if (j.remaining > 0 && j.done > 0) { step(); return; }
                    running = false;
                    button.disabled = true;
                    status.textContent = '終わりました（見つからない ' + notFound + ' 軒）。';
                })
                .catch(function (e) { running = false; button.textContent = '続きから割り出す'; status.textContent = e.message; });
        };
        step();
    });
})();
</script>
</body>
</html>
