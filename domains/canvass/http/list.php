<?php
declare(strict_types=1);

// 署名マップの名簿の一覧（/canvass/）。自分のグループの名簿を出し、管理者には「名簿を作る」欄を出す。
// index.php から ?p= が無いときに読む。

require_once dirname(__DIR__) . '/php/canvass.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';

canvass_private_headers();
$user = canvass_require_login(true, '/canvass/');
$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
try {
    $groupsPdo = groups_open();
} catch (Throwable $e) {
    error_log('canvass list failed: ' . $e->getMessage());
    canvass_page_message('名簿の一覧を開けませんでした。', 500);
}

$error = '';
if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
    if (!canvass_check_csrf($_POST['csrf'] ?? null)) {
        $error = '画面の有効期限が切れました。ページを再読み込みしてください。';
    } else {
        try {
            $group = groups_find($groupsPdo, (string)($_POST['group'] ?? ''));
            if ($group === null) {
                throw new GroupsDenied('グループを選択してください。');
            }
            $slug = canvass_roster_create($groupsPdo, $group, $user, (string)($_POST['title'] ?? ''), (string)($_POST['prefix'] ?? ''), ($_POST['agree'] ?? '') === '1');
            header('Location: /canvass/admin.php?p=' . $slug, true, 303);
            exit;
        } catch (GroupsDenied $e) {
            $error = $e->getMessage();
        } catch (Throwable $e) {
            error_log('canvass roster create failed: ' . $e->getMessage());
            $error = '名簿を作成できませんでした。もう一度お試しください。';
        }
    }
}

$rosters = canvass_rosters_for_user($groupsPdo, $user);
$myGroups = groups_for_user($groupsPdo, $user);
$isAdmin = poster_boards_is_admin($user);
// 名簿を作れるグループ（運用中で、自分が管理者。サイト管理者は全部の運用中のグループ）と、いまの名簿の数。
$manageable = [];
foreach ($myGroups as $g) {
    if ($g['status'] === 'active' && groups_can_manage($g, (string)$g['role'])) {
        $g['roster_count'] = count(groups_items($groupsPdo, (int)$g['id'], CANVASS_TOOL['key']));
        $manageable[] = $g;
    }
}
$csrf = canvass_csrf_token();
?><!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="robots" content="noindex, nofollow">
    <title>署名マップ</title>
    <?php echo site_render_favicon_links(); ?>
    <link rel="stylesheet" href="<?php echo htmlspecialchars(site_asset_url('canvass/assets/canvass.css'), ENT_QUOTES, 'UTF-8'); ?>">
</head>
<body class="canvass-admin">
<script>if(/Line\//i.test(navigator.userAgent)&&!location.search.includes('openExternalBrowser=1')){var u=new URL(location.href);u.searchParams.set('openExternalBrowser','1');location.replace(u.toString());}</script>
<main>
    <h1>署名マップ</h1>
    <?php if ($error !== ''): ?><p class="error"><?php echo $h($error); ?></p><?php endif; ?>
    <section>
        <h2>名簿の一覧</h2>
        <?php if ($rosters === []): ?>
            <p>利用できる名簿はまだありません。<?php echo $manageable !== [] ? '下のフォームから名簿を作成してください。' : ($myGroups === []
                ? '名簿を利用するには、グループの管理者から招待リンクを受け取るか、ご自身で<a href="/groups/">グループを作成</a>してください（作成した人が管理者になり、名簿を作成できます）。'
                : '名簿はグループの管理者が作成します。'); ?></p>
        <?php else: ?>
            <ul class="people">
                <?php foreach ($rosters as $r): ?>
                    <li><a href="/canvass/?p=<?php echo $h($r['slug']); ?>"><?php echo $h($r['title']); ?></a>
                        <small><?php echo $h($r['group_name']); ?><?php echo $r['group_status'] === 'closed' ? '（閉鎖中）' : ''; ?></small>
                        <?php if ($r['can_manage']): ?><a href="/canvass/admin.php?p=<?php echo $h($r['slug']); ?>">名簿の管理</a><?php endif; ?></li>
                <?php endforeach; ?>
            </ul>
        <?php endif; ?>
    </section>
    <?php if ($manageable !== []): ?>
        <section>
            <h2>名簿の作成</h2>
            <p>作成後、「名簿の管理」で Excel を取り込みます。名簿はグループの参加者全員が利用できます。
                名簿は 1 グループ <?php echo CANVASS_ROSTER_LIMIT; ?> つまで<?php echo $isAdmin ? '（サイト管理者は上限なし）' : ''; ?>、1 つの名簿に <?php echo number_format(CANVASS_PEOPLE_MAX); ?> 人までです。</p>
            <form method="post" class="settings">
                <input type="hidden" name="csrf" value="<?php echo $h($csrf); ?>">
                <?php if (count($manageable) === 1): ?>
                    <input type="hidden" name="group" value="<?php echo $h($manageable[0]['slug']); ?>">
                    <p>グループ: <?php echo $h($manageable[0]['name']); ?>（現在の名簿 <?php echo (int)$manageable[0]['roster_count']; ?> つ）</p>
                <?php else: ?>
                    <label>グループ <select name="group" required>
                        <?php foreach ($manageable as $g): ?><option value="<?php echo $h($g['slug']); ?>"><?php echo $h($g['name']); ?>（現在の名簿 <?php echo (int)$g['roster_count']; ?> つ）</option><?php endforeach; ?>
                    </select></label>
                <?php endif; ?>
                <label>名簿の名前（例: 川崎市 直接請求の署名の訪問） <input name="title" maxlength="<?php echo CANVASS_TITLE_MAX; ?>" required></label>
                <label>住所の前に付ける市区町村（名簿の住所に市区町村がない場合。例: 神奈川県川崎市） <input name="prefix" maxlength="30"></label>
                <p class="note">利用できるのは、入手と訪問などの目的での利用が法令で認められている名簿に限ります。名簿はグループの目的のためだけに利用し、第三者に提供しないでください。</p>
                <label class="check"><input type="checkbox" name="agree" value="1" required> <span><a href="<?php echo $h(GROUPS_TERMS_URL); ?>" target="_blank" rel="noopener">利用規約の「グループと名簿」</a>に同意します</span></label>
                <button type="submit">名簿を作成</button>
            </form>
        </section>
    <?php endif; ?>
    <p><a href="/groups/">グループ</a>　<a href="/login/">ログイン</a></p>
</main>
</body>
</html>
