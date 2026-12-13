<?php
declare(strict_types=1);

// 戸別訪問マップの名簿の一覧（/canvass/）。自分のグループの名簿を出し、世話役には「名簿を作る」欄を出す。
// index.php から ?p= が無いときに読む。

require_once dirname(__DIR__) . '/php/canvass.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';

canvass_private_headers();
$user = canvass_require_login(true, '/canvass/');
$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
try {
    $registry = canvass_registry_open();
    $groupsPdo = groups_open();
} catch (Throwable $e) {
    error_log('canvass list failed: ' . $e->getMessage());
    canvass_page_message('名簿の一覧を開けませんでした。', 500);
}

$error = '';
if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
    if (!canvass_check_csrf($_POST['csrf'] ?? null)) {
        $error = '画面を開き直してください（合言葉が合いません）。';
    } else {
        try {
            $group = groups_find($groupsPdo, (string)($_POST['group'] ?? ''));
            if ($group === null) {
                throw new GroupsDenied('グループを選んでください。');
            }
            $slug = canvass_roster_create($registry, $groupsPdo, $group, $user, (string)($_POST['title'] ?? ''), (string)($_POST['prefix'] ?? ''));
            header('Location: /canvass/admin.php?p=' . $slug, true, 303);
            exit;
        } catch (GroupsDenied $e) {
            $error = $e->getMessage();
        }
    }
}

$rosters = canvass_rosters_for_user($registry, $groupsPdo, $user);
$manageable = array_values(array_filter(groups_for_user($groupsPdo, $user), static fn(array $g): bool => groups_can_manage($g, (string)$g['role'])));
$csrf = canvass_csrf_token();
?><!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="robots" content="noindex, nofollow">
    <title>戸別訪問マップ</title>
    <?php echo site_render_favicon_links(); ?>
    <link rel="stylesheet" href="/canvass/assets/canvass.css?v=<?php echo (int)@filemtime(dirname(__DIR__, 3) . '/app/canvass/assets/canvass.css'); ?>">
</head>
<body class="canvass-admin">
<script>if(/Line\//i.test(navigator.userAgent)&&!location.search.includes('openExternalBrowser=1')){var u=new URL(location.href);u.searchParams.set('openExternalBrowser','1');location.replace(u.toString());}</script>
<main>
    <h1>戸別訪問マップ</h1>
    <?php if ($error !== ''): ?><p class="error"><?php echo $h($error); ?></p><?php endif; ?>
    <section>
        <h2>名簿</h2>
        <?php if ($rosters === []): ?>
            <p>開ける名簿はまだありません。<?php echo $manageable === [] ? '名簿を使うには、名簿のグループの世話役から招待リンクをもらって開いてください。' : '下で名簿を作ってください。'; ?></p>
        <?php else: ?>
            <ul class="people">
                <?php foreach ($rosters as $r): ?>
                    <li><a href="/canvass/?p=<?php echo $h($r['slug']); ?>"><?php echo $h($r['title']); ?></a>
                        <small><?php echo $h($r['group_name']); ?><?php echo $r['group_status'] === 'closed' ? '（閉じています）' : ''; ?></small>
                        <?php if ($r['can_manage']): ?><a href="/canvass/admin.php?p=<?php echo $h($r['slug']); ?>">世話役の画面</a><?php endif; ?></li>
                <?php endforeach; ?>
            </ul>
        <?php endif; ?>
    </section>
    <?php if ($manageable !== []): ?>
        <section>
            <h2>名簿を作る</h2>
            <p>作ったら、世話役の画面で Excel を取り込みます。名簿はグループの仲間全員が使えます。</p>
            <form method="post" class="settings">
                <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
                <?php if (count($manageable) === 1): ?>
                    <input type="hidden" name="group" value="<?php echo $h($manageable[0]['slug']); ?>">
                    <p>グループ: <?php echo $h($manageable[0]['name']); ?></p>
                <?php else: ?>
                    <label>グループ <select name="group" required>
                        <?php foreach ($manageable as $g): ?><option value="<?php echo $h($g['slug']); ?>"><?php echo $h($g['name']); ?></option><?php endforeach; ?>
                    </select></label>
                <?php endif; ?>
                <label>名簿の名前（例: 富田林 直接請求の署名の訪問） <input name="title" maxlength="<?php echo CANVASS_TITLE_MAX; ?>" required></label>
                <label>住所の頭（名簿の住所に市町村が無いときに付ける。例: 大阪府富田林市） <input name="prefix" maxlength="30"></label>
                <button type="submit">作る</button>
            </form>
        </section>
    <?php endif; ?>
    <p><a href="/groups/">グループ</a>　<a href="/login/">ログインの画面</a></p>
</main>
</body>
</html>
