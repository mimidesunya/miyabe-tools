<?php
declare(strict_types=1);

// 招待を受ける画面（/groups/join.php?t=鍵）。流れは doc/groups.md の 3.3。
// 1. 鍵をセッションに覚えて、鍵の無い URL へ移る（アドレス欄や履歴に鍵を残さない）。
// 2. ログインしていなければ LINE のログインへ。戻ったら 3 へ。
// 3. リンクを確かめ、使えれば「入りますか」と聞く。使えなければ理由を出して鍵を忘れる。
// 4. 「入る」（POST）で、もう一度確かめて入る。

require_once __DIR__ . '/layout.php';

groups_private_headers();
groups_redirect_out_of_line_app();

if (is_string($_GET['t'] ?? null)) {
    $_SESSION['groups_join_token'] = substr((string)$_GET['t'], 0, 100);
    header('Location: /groups/join.php', true, 303);
    exit;
}

$user = poster_boards_current_user();
if (!$user) {
    $_SESSION['login_return_path'] = '/groups/join.php';
    header('Location: /line/login.php');
    exit;
}
$token = is_string($_SESSION['groups_join_token'] ?? null) ? (string)$_SESSION['groups_join_token'] : '';
if ($token === '') {
    groups_render_message('招待', '招待リンクを、もう一度開いてください。', 400);
}
try {
    $pdo = groups_open();
} catch (Throwable $e) {
    error_log('groups open failed: ' . $e->getMessage());
    groups_render_message('招待', 'グループを開けませんでした。少しあとで、もう一度開いてください。', 500);
}

$entry = static function (array $group): string {
    return '<p class="groups-actions"><a class="button" href="/canvass/">署名マップへ</a> '
        . '<a class="button-quiet" href="/groups/?g=' . groups_h($group['slug']) . '">グループの画面へ</a></p>';
};

if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
    if (!groups_check_csrf($_POST['csrf'] ?? null)) {
        groups_render_message('招待', '画面を開き直してください（合言葉が合いません）。', 403, '<p><a href="/groups/join.php">開き直す</a></p>');
    }
    try {
        $result = groups_accept_invite($pdo, $token, $user);
    } catch (GroupsDenied $e) {
        unset($_SESSION['groups_join_token']);
        groups_render_message('招待', $e->getMessage(), 409);
    }
    unset($_SESSION['groups_join_token']);
    $role = GROUPS_ROLE_LABELS[$result['outcome'] === 'already' ? $result['current'] : $result['invite']['role']];
    $message = match ($result['outcome']) {
        'join' => '「' . $result['group']['name'] . '」に' . $role . 'として入りました。',
        'promote' => '「' . $result['group']['name'] . '」の管理者になりました。',
        default => 'すでに「' . $result['group']['name'] . '」の' . $role . 'です。',
    };
    groups_render_message('招待', $message, 200, $entry($result['group']));
}

try {
    $check = groups_check_invite($pdo, $token, $user);
} catch (GroupsDenied $e) {
    unset($_SESSION['groups_join_token']);
    groups_render_message('招待', $e->getMessage(), 409);
}
$group = $check['group'];
if ($check['outcome'] === 'already') {
    unset($_SESSION['groups_join_token']);
    groups_render_message('招待', 'すでに「' . $group['name'] . '」の' . GROUPS_ROLE_LABELS[$check['current']] . 'です。', 200, $entry($group));
}
$role = GROUPS_ROLE_LABELS[$check['invite']['role']];
$question = $check['outcome'] === 'promote'
    ? '「' . $group['name'] . '」の管理者になりますか（いまはボランティアです）。'
    : '「' . $group['name'] . '」に' . $role . 'として入りますか。';
$name = groups_user_name($user);
ob_start();
?>
<header class="docs-hero">
    <h1>グループへの招待</h1>
</header>
<section class="docs-section">
    <p class="groups-question"><?php echo groups_h($question); ?></p>
    <ul>
        <li>入ると、このグループに入っている人の名前と、署名マップの名簿やポスター貼りツールの記録が見られるようになります。</li>
        <li>あなたの LINE の表示名（<?php echo groups_h($name !== '' ? $name : '名前なし'); ?>）が、グループに入っている人に見えます。</li>
        <?php if ($check['invite']['role'] === 'leader'): ?>
            <li>管理者は、ボランティアを招いたり外したりでき、名簿の取り込みと設定もします。</li>
        <?php endif; ?>
        <li>名簿は、グループの目的（訪問など）のためだけに使い、グループの外の人に渡さないでください。</li>
        <li>あとから自分で抜けられます。</li>
    </ul>
    <p>「入る」を押すと、<a href="<?php echo groups_h(GROUPS_TERMS_URL); ?>" target="_blank" rel="noopener">利用規約の「グループと名簿」</a>に同意したことになります。</p>
    <form method="post" class="groups-actions">
        <input type="hidden" name="csrf" value="<?php echo groups_h(groups_csrf_token()); ?>">
        <button class="button" type="submit">入る</button>
        <a class="button-quiet" href="/login/">入らない</a>
    </form>
    <p class="note">知らない人から届いたリンクなら、入らないでください。</p>
</section>
<?php
groups_render('グループへの招待', (string)ob_get_clean());
