<?php
declare(strict_types=1);

// 署名マップの名簿の世話役の画面。仲間を招く（招待リンクと QR）、名簿の取り込み、位置の割り出し、設定、名簿を消す。
// 使えるのは名簿のグループの世話役とサイトの管理者だけ。世話役の招待・役割の変更・外すのはグループの画面（/groups/）でする。

require_once dirname(__DIR__) . '/php/canvass.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';
require_once dirname(__DIR__, 2) . '/groups/php/invite_share.php';

$gate = canvass_gate(true, '/canvass/admin.php');
$pdo = $gate['pdo'];
$project = $gate['project'];
$user = $gate['user'];
if (!$gate['can_manage']) {
    canvass_page_message('この画面はグループの世話役だけが開けます。', 403);
}
$group = $gate['group'];

$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$notice = '';
$error = '';
$createdInvite = null;

if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
    $action = (string)($_POST['action'] ?? '');
    if (!canvass_check_csrf($_POST['csrf'] ?? null)) {
        $action === 'geocode' ? canvass_json(['error' => '画面を開き直してください'], 403) : $error = '画面を開き直してください（合言葉が合いません）。';
        $action = '';
    }
    try {
        if ($action === 'geocode') {
            canvass_json(canvass_geocode_pending($pdo, 10));
        } elseif ($action === 'invite') {
            // 仲間の招待だけ（世話役の招待はグループの画面で）。doc/groups.md 2.4。
            $createdInvite = groups_create_invite($gate['groups'], $group, $user, 'member',
                (int)($_POST['ttl'] ?? GROUPS_INVITE_DEFAULT_TTL), (int)($_POST['uses'] ?? GROUPS_INVITE_DEFAULT_USES));
            $notice = '招待リンクを作りました。LINE などで送るか、QR コードを見せてください。';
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
            canvass_page_message('名簿「' . $rosterTitle . '」を消しました。名簿の中身と回った記録は、もう元に戻せません。', 200);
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
        }
    } catch (Throwable $e) {
        if ($action === 'geocode') {
            canvass_json(['error' => '位置を割り出せませんでした'], 500);
        }
        $shown = ($e instanceof RuntimeException || $e instanceof InvalidArgumentException) && !($e instanceof PDOException);
        $error = $shown ? $e->getMessage() : 'うまくいきませんでした。もう一度試してください。';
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
    <title>世話役の画面｜<?php echo $h($title); ?></title>
    <?php echo site_render_favicon_links(); ?>
    <link rel="stylesheet" href="/canvass/assets/canvass.css?v=<?php echo (int)@filemtime(dirname(__DIR__, 3) . '/app/canvass/assets/canvass.css'); ?>">
</head>
<body class="canvass-admin">
<main>
    <p><a href="/canvass/<?php echo $h($query); ?>">← 地図に戻る</a>　<a href="/canvass/">名簿の一覧</a></p>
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
            何度取り込んでも、回った記録は消えません。1 つの名簿に入れられるのは <?php echo number_format(CANVASS_PEOPLE_MAX); ?> 人までです（超えるときは名簿を分けてください）。</p>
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

    <section id="invite">
        <h2>仲間を招く</h2>
        <p>この名簿は「<?php echo $h($group['name']); ?>」の名簿です。グループの仲間なら誰でも地図を使えます。
            ここで仲間の招待リンクを作ると、リンクと QR コードが出ます。LINE で送るか、集まりで QR を見せてください（印刷もできます）。
            世話役の招待、仲間の一覧・外す・世話役にするのは、<a href="/groups/?g=<?php echo $h($group['slug']); ?>">グループの画面</a>でしてください。</p>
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
            <label>使える人数 <select name="uses">
                <?php foreach (GROUPS_INVITE_USES as $n): ?>
                    <option value="<?php echo $n; ?>"<?php echo $n === GROUPS_INVITE_DEFAULT_USES ? ' selected' : ''; ?>><?php echo $n; ?> 人</option>
                <?php endforeach; ?>
            </select></label>
            <button type="submit"<?php echo $group['status'] !== 'active' ? ' disabled' : ''; ?>>仲間の招待リンクを作る</button>
        </form>
    </section>

    <section>
        <h2>設定</h2>
        <form method="post" class="settings">
            <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
            <input type="hidden" name="action" value="settings">
            <label>名簿の名前 <input name="title" value="<?php echo $h($title); ?>" maxlength="<?php echo CANVASS_TITLE_MAX; ?>" required></label>
            <label>住所の頭（名簿の住所に市町村が無いときに付ける。例: 大阪府富田林市） <input name="prefix" value="<?php echo $h($prefix); ?>" maxlength="30"></label>
            <button type="submit">保存する</button>
        </form>
        <p><small>住所の頭は、取り込む前に決めてください（取り込んだあとに変えても、取り込み済みの住所は変わりません）。</small></p>
    </section>

    <section>
        <h2>名簿を消す</h2>
        <p>名簿の人と家、回った記録と覚えを全部消します。<strong>元に戻せません。</strong>訪問が終わったときなどに使ってください。</p>
        <form method="post" class="settings" data-confirm="名簿「<?php echo $h($title); ?>」を消します。元に戻せません。">
            <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
            <input type="hidden" name="action" value="delete">
            <label class="check"><input type="checkbox" name="confirm" value="1" required> 元に戻せないことを確かめました</label>
            <button type="submit" class="danger">名簿を消す</button>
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
