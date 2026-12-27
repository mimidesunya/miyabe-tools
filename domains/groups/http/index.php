<?php
declare(strict_types=1);

// グループの画面（/groups/）。自分のグループの一覧と、1 つのグループの画面（?g=ID）。
// 仕様と状態遷移は doc/groups.md。ここは画面だけで、判定は domains/groups/php/groups.php にある。

require_once __DIR__ . '/layout.php';
require_once dirname(__DIR__) . '/php/invite_share.php';

groups_private_headers();
groups_redirect_out_of_line_app();

$slug = is_string($_GET['g'] ?? null) ? (string)$_GET['g'] : '';
$user = poster_boards_current_user();
if (!$user) {
    $_SESSION['login_return_path'] = '/groups/' . (preg_match(GROUPS_SLUG_PATTERN, $slug) === 1 ? '?g=' . $slug : '');
    header('Location: /line/login.php');
    exit;
}
try {
    $pdo = groups_open();
} catch (Throwable $e) {
    error_log('groups open failed: ' . $e->getMessage());
    groups_render_message('グループ', 'グループを読み込めませんでした。', 500);
}
$isPost = ($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST';
$action = $isPost ? (string)($_POST['action'] ?? '') : '';
$notice = '';
$error = '';
if ($isPost && !groups_check_csrf($_POST['csrf'] ?? null)) {
    $error = '画面の有効期限が切れました。ページを再読み込みしてください。';
    $action = '';
}

// ---- 一覧 ----
if ($slug === '') {
    if ($action === 'create') {
        try {
            $created = groups_create($pdo, (string)($_POST['name'] ?? ''), $user, ($_POST['agree'] ?? '') === '1');
            header('Location: /groups/?g=' . $created['slug'], true, 303);
            exit;
        } catch (GroupsDenied $e) {
            $error = $e->getMessage();
        }
    }
    $isAdmin = poster_boards_is_admin($user);
    $groups = groups_for_user($pdo, $user);
    $createdCount = groups_created_count($pdo, $user);
    $canCreate = $isAdmin || $createdCount < GROUPS_CREATE_LIMIT;
    ob_start();
    ?>
    <header class="docs-hero">
        <h1>グループ</h1>
        <p>団体や陣営ごとに、署名マップの名簿などを参加者だけで共有するための機能です。参加するには、グループの管理者から招待リンクを受け取ってください。
            ご自身でグループを作成することもできます（作成した人が管理者になります）。</p>
    </header>
    <?php if ($error !== ''): ?><p class="groups-error"><?php echo groups_h($error); ?></p><?php endif; ?>
    <section class="docs-section">
        <h2>参加中のグループ</h2>
        <?php if ($groups === []): ?>
            <p>参加中のグループはありません。</p>
        <?php else: ?>
            <ul class="groups-list">
                <?php foreach ($groups as $g): ?>
                    <li><a href="/groups/?g=<?php echo groups_h($g['slug']); ?>"><?php echo groups_h($g['name']); ?></a>
                        <span class="note"><?php echo groups_h(GROUPS_ROLE_LABELS[$g['role']] ?? 'サイト管理者'); ?><?php echo $g['status'] === 'closed' ? '・閉鎖中' : ''; ?></span></li>
                <?php endforeach; ?>
            </ul>
            <p><a href="/canvass/">署名マップ</a></p>
        <?php endif; ?>
    </section>
    <section class="docs-section">
        <h2>グループの作成</h2>
        <p>作成した人がグループの管理者になります。作成後、グループの画面で招待リンクを作成し、ボランティアに LINE などで送ってください。
            グループは 1 人 <?php echo GROUPS_CREATE_LIMIT; ?> つまで作成できます（現在 <?php echo $createdCount; ?> つ<?php echo $isAdmin ? '。サイト管理者は上限なし' : ''; ?>）。</p>
        <?php if ($canCreate): ?>
            <form method="post" class="groups-form">
                <?php echo groups_form_fields('create'); ?>
                <label class="field"><span>グループの名前（団体の名前など）</span><input type="text" name="name" maxlength="<?php echo GROUPS_NAME_MAX; ?>" required></label>
                <p class="note">グループで扱えるのは、入手とその目的での利用が法令で認められている名簿に限ります。規約に反する利用や権利侵害の申し出があった場合、運営者がグループを閉鎖することがあります。</p>
                <label class="groups-check"><input type="checkbox" name="agree" value="1" required> <span><a href="<?php echo groups_h(GROUPS_TERMS_URL); ?>" target="_blank" rel="noopener">利用規約の「グループと名簿」</a>に同意します</span></label>
                <button class="button" type="submit">作成</button>
            </form>
        <?php else: ?>
            <p>上限に達しているため作成できません。使用していないグループを削除してから作成してください。</p>
        <?php endif; ?>
    </section>
    <?php
    groups_render('グループ', (string)ob_get_clean());
}

// ---- 1 つのグループ ----
$group = groups_find($pdo, $slug);
if ($group === null) {
    groups_render_message('グループ', 'グループが見つかりません。', 404);
}
$role = groups_role($pdo, $group, $user);
if (!groups_can_use($group, $role)) {
    groups_render_message('グループ', 'このグループを閲覧できるのは参加者のみです。参加するには、管理者から招待リンクを受け取ってください。', 403);
}
groups_touch_name($pdo, $group, $user);

$createdInvite = null;
if ($action !== '') {
    try {
        switch ($action) {
            case 'invite':
                $createdInvite = groups_create_invite($pdo, $group, $user, (string)($_POST['role'] ?? 'member'),
                    (int)($_POST['ttl'] ?? GROUPS_INVITE_DEFAULT_TTL), (int)($_POST['uses'] ?? GROUPS_INVITE_DEFAULT_USES));
                $notice = '招待リンクを作成しました。下のリンクを LINE などで送るか、QR コードを見せてください。';
                break;
            case 'revoke':
                groups_revoke_invite($pdo, $group, $user, (int)($_POST['invite_id'] ?? 0));
                $notice = '招待リンクを取り消しました。';
                break;
            case 'role':
                $changed = groups_set_role($pdo, $group, $user, (string)($_POST['target'] ?? ''), (string)($_POST['role'] ?? ''));
                $notice = $changed ? '役割を変更しました。' : '役割に変更はありません。';
                break;
            case 'remove':
                groups_remove_member($pdo, $group, $user, (string)($_POST['target'] ?? ''));
                $notice = 'グループから削除しました。その人に送った招待リンクは無効になりました。';
                break;
            case 'leave':
                groups_leave($pdo, $group, $user);
                groups_render_message('グループ', '「' . $group['name'] . '」から退出しました。');
            case 'rename':
                groups_rename($pdo, $group, $user, (string)($_POST['name'] ?? ''));
                $notice = '名前を変更しました。';
                break;
            case 'delete':
                groups_delete($pdo, $group, $user, ($_POST['confirm'] ?? '') === '1');
                groups_render_message('グループ', '「' . $group['name'] . '」を削除しました。参加者の登録・招待リンク・記録も削除されました。');
            case 'close':
                groups_close($pdo, $group, $user);
                $notice = 'グループを閉鎖しました。参加者は、グループの画面、署名マップの名簿、ポスター貼りツールの記録を利用できなくなり、有効な招待リンクはすべて取り消されました。';
                break;
            case 'reopen':
                groups_reopen($pdo, $group, $user);
                $notice = 'グループを再開しました。以前の招待リンクは無効のため、必要に応じて新しく作成してください。';
                break;
        }
    } catch (GroupsDenied $e) {
        $error = $e->getMessage();
    }
    $group = groups_find_by_id($pdo, (int)$group['id']);
    $role = groups_role($pdo, $group, $user);
}

$canManage = groups_can_manage($group, $role);
$isAdmin = $role === 'admin';
$meId = groups_user_id($user);
$members = groups_members($pdo, (int)$group['id']);
$names = array_column($members, 'name', 'line_user_id');
$leaderCount = count(array_filter($members, static fn(array $m): bool => $m['state'] === 'leader'));
$invites = $canManage ? groups_invites($pdo, (int)$group['id']) : [];
$items = groups_items($pdo, (int)$group['id']);
$events = $canManage ? groups_events($pdo, (int)$group['id']) : [];
$memberState = groups_member_state($pdo, (int)$group['id'], $meId);
$self = '/groups/?g=' . $group['slug'];
ob_start();
?>
<p><a href="/groups/">← グループの一覧</a></p>
<header class="docs-hero">
    <h1><?php echo groups_h($group['name']); ?></h1>
    <p class="note">あなたは<?php echo groups_h($isAdmin ? 'サイト管理者' : GROUPS_ROLE_LABELS[$role]); ?>です。<?php echo $group['status'] === 'closed' ? 'このグループは閉鎖中です（サイト管理者のみ閲覧可）。' : ''; ?></p>
</header>
<?php if ($notice !== ''): ?><p class="groups-notice" role="status"><?php echo groups_h($notice); ?></p><?php endif; ?>
<?php if ($error !== ''): ?><p class="groups-error" role="alert"><?php echo groups_h($error); ?></p><?php endif; ?>

<?php if ($createdInvite !== null): ?>
    <?php echo groups_invite_share_html($group, $createdInvite); ?>
<?php endif; ?>

<section class="docs-section">
    <h2>利用できるツール</h2>
    <ul class="groups-list">
        <li><a href="/canvass/">署名マップ</a> <span class="note">名簿の家を地図に表示し、訪問結果を参加者と共有します。<?php echo $canManage ? '名簿は管理者が署名マップで作成します。' : ''; ?></span></li>
        <li><a href="/boards/records.php">ポスター貼りツール</a> <span class="note">選挙ポスターを分担して貼るための地図です。進捗をグループ内だけで共有します。<?php echo $canManage ? '記録は管理者がポスター貼りツールの画面で作成します。' : ''; ?></span></li>
    </ul>
    <?php if ($items !== []): ?>
        <h3>このグループのデータ</h3>
        <ul class="groups-list">
            <?php foreach ($items as $item): ?>
                <li><?php echo groups_h(groups_item_noun($item)); ?> <a href="<?php echo groups_h($item['url']); ?>"><?php echo groups_h($item['title']); ?></a>
                    <span class="note"><?php echo groups_h(groups_jst($item['created_at'])); ?> に作成</span></li>
            <?php endforeach; ?>
        </ul>
    <?php endif; ?>
</section>

<section class="docs-section">
    <h2>参加者（<?php echo count($members); ?> 人）</h2>
    <?php if ($members === []): ?>
        <p>参加者はまだいません。<?php echo $canManage ? '下のフォームから招待リンクを作成して送ってください。' : ''; ?></p>
    <?php else: ?>
        <ul class="groups-members">
            <?php foreach ($members as $m): ?>
                <li>
                    <span class="groups-member-name"><?php echo groups_h($m['name'] !== '' ? $m['name'] : '（名前なし）'); ?><?php echo $m['line_user_id'] === $meId ? '（あなた）' : ''; ?></span>
                    <span class="groups-role groups-role-<?php echo groups_h($m['state']); ?>"><?php echo groups_h(GROUPS_ROLE_LABELS[$m['state']]); ?></span>
                    <span class="note"><?php echo groups_h(groups_jst($m['created_at'])); ?> に参加</span>
                    <?php if ($canManage && $m['line_user_id'] !== $meId && $m['state'] === 'leader' && $leaderCount <= 1): ?>
                        <span class="note">最後の管理者のため、役割の変更や削除はできません。</span>
                    <?php elseif ($canManage && $m['line_user_id'] !== $meId): ?>
                        <form method="post" class="groups-inline">
                            <?php echo groups_form_fields('role'); ?>
                            <input type="hidden" name="target" value="<?php echo groups_h($m['line_user_id']); ?>">
                            <?php if ($m['state'] === 'leader'): ?>
                                <button class="button-quiet" name="role" value="member">ボランティアに変更</button>
                            <?php else: ?>
                                <button class="button-quiet" name="role" value="leader">管理者に変更</button>
                            <?php endif; ?>
                        </form>
                        <form method="post" class="groups-inline" data-confirm="<?php echo groups_h(($m['name'] !== '' ? $m['name'] : 'この人') . ' さんを削除します。削除前に作成した招待リンクでは再参加できません。'); ?>">
                            <?php echo groups_form_fields('remove'); ?>
                            <input type="hidden" name="target" value="<?php echo groups_h($m['line_user_id']); ?>">
                            <button class="button-quiet">削除</button>
                        </form>
                    <?php endif; ?>
                </li>
            <?php endforeach; ?>
        </ul>
    <?php endif; ?>
</section>

<?php if ($canManage): ?>
    <section class="docs-section">
        <h2>招待リンク</h2>
        <p>招待を受けた人は、リンクを開いて LINE でログインし、内容を確認して参加します。作成したリンクは LINE で送るか、集会などで QR コードを見せてください（印刷も可能です）。管理者用のリンクで参加できるのは 1 人だけです。削除した人は、削除前に作成したリンクでは再参加できません。</p>
        <form method="post" class="groups-form">
            <?php echo groups_form_fields('invite'); ?>
            <fieldset class="groups-choice">
                <legend>招待する役割</legend>
                <label><input type="radio" name="role" value="member" checked> ボランティア（地図の利用）</label>
                <label><input type="radio" name="role" value="leader"> 管理者（参加者の管理、名簿の取り込み・設定。1 人のみ）</label>
            </fieldset>
            <div class="groups-row">
                <label class="field"><span>期限</span><select name="ttl">
                    <?php foreach (GROUPS_INVITE_TTLS as $hours => $label): ?>
                        <option value="<?php echo $hours; ?>"<?php echo $hours === GROUPS_INVITE_DEFAULT_TTL ? ' selected' : ''; ?>><?php echo groups_h($label); ?></option>
                    <?php endforeach; ?>
                </select></label>
                <label class="field"><span>利用できる人数（ボランティアの場合）</span><select name="uses">
                    <?php foreach (GROUPS_INVITE_USES as $n): ?>
                        <option value="<?php echo $n; ?>"<?php echo $n === GROUPS_INVITE_DEFAULT_USES ? ' selected' : ''; ?>><?php echo $n; ?> 人</option>
                    <?php endforeach; ?>
                </select></label>
            </div>
            <button class="button" type="submit"<?php echo $group['status'] !== 'active' ? ' disabled' : ''; ?>>招待リンクを作成</button>
        </form>
        <?php if ($invites !== []): ?>
            <h3>作成済みのリンク</h3>
            <table class="groups-table">
                <thead><tr><th>役割</th><th>利用人数</th><th>期限</th><th>状態</th><th>作成者</th><th></th></tr></thead>
                <tbody>
                <?php foreach ($invites as $inv): ?>
                    <tr>
                        <td><?php echo groups_h(GROUPS_ROLE_LABELS[$inv['role']]); ?></td>
                        <td><?php echo (int)$inv['uses']; ?> / <?php echo (int)$inv['max_uses']; ?></td>
                        <td><?php echo groups_h(groups_jst($inv['expires_at'])); ?></td>
                        <td><?php echo groups_h(GROUPS_INVITE_STATE_LABELS[$inv['state']]); ?></td>
                        <td><?php echo groups_h($names[$inv['created_by']] ?? (poster_boards_is_admin(['id' => $inv['created_by']]) ? 'サイト管理者' : '（退出した人）')); ?></td>
                        <td><?php if ($inv['state'] === 'active'): ?>
                            <form method="post" class="groups-inline"><?php echo groups_form_fields('revoke'); ?><input type="hidden" name="invite_id" value="<?php echo (int)$inv['id']; ?>"><button class="button-quiet">取り消す</button></form>
                        <?php endif; ?></td>
                    </tr>
                <?php endforeach; ?>
                </tbody>
            </table>
        <?php endif; ?>
    </section>

    <section class="docs-section">
        <h2>操作履歴</h2>
        <?php if ($events === []): ?><p>履歴はまだありません。</p><?php else: ?>
            <table class="groups-table">
                <thead><tr><th>日時</th><th>操作者</th><th>操作</th><th>対象・内容</th></tr></thead>
                <tbody>
                <?php foreach ($events as $ev): ?>
                    <tr>
                        <td><?php echo groups_h(groups_jst($ev['created_at'])); ?></td>
                        <td><?php echo groups_h($ev['actor_name']); ?></td>
                        <td><?php echo groups_h(GROUPS_EVENT_LABELS[$ev['kind']] ?? $ev['kind']); ?></td>
                        <td><?php echo groups_h(trim($ev['target_name'] . ' ' . $ev['detail'])); ?></td>
                    </tr>
                <?php endforeach; ?>
                </tbody>
            </table>
        <?php endif; ?>
    </section>
<?php endif; ?>

<?php if (in_array($memberState, ['member', 'leader'], true) && $group['status'] === 'active'): ?>
    <section class="docs-section">
        <h2>グループからの退出</h2>
        <p class="note">退出すると、このグループの名簿と記録を利用できなくなります。再び参加するには招待リンクが必要です。<?php echo $memberState === 'leader' ? '最後の管理者は退出できません。' : ''; ?></p>
        <form method="post" data-confirm="「<?php echo groups_h($group['name']); ?>」から退出します。">
            <?php echo groups_form_fields('leave'); ?>
            <button class="button-quiet">このグループから退出</button>
        </form>
    </section>
<?php endif; ?>

<?php if ($canManage): ?>
    <section class="docs-section">
        <h2>グループの設定</h2>
        <form method="post" class="groups-form">
            <?php echo groups_form_fields('rename'); ?>
            <label class="field"><span>グループの名前</span><input type="text" name="name" value="<?php echo groups_h($group['name']); ?>" maxlength="<?php echo GROUPS_NAME_MAX; ?>" required></label>
            <button class="button-quiet" type="submit">名前を変更</button>
        </form>
        <h3>グループの削除</h3>
        <?php if ($items !== []): ?>
            <p>このグループには <?php echo groups_h(implode('、', array_map(static fn(array $i): string => groups_item_noun($i) . '「' . $i['title'] . '」', $items))); ?> が残っています。
                グループを削除するには、先にこれらを削除してください（名簿は署名マップの「名簿の管理」、ポスター貼りツールの記録は<a href="/boards/records.php">ポスター貼りツールの画面</a>で削除できます）。</p>
        <?php else: ?>
            <p>参加者の登録・招待リンク・記録をすべて削除します。<strong>元に戻せません。</strong></p>
            <form method="post" class="groups-form" data-confirm="「<?php echo groups_h($group['name']); ?>」を削除します。元に戻せません。">
                <?php echo groups_form_fields('delete'); ?>
                <label class="groups-check"><input type="checkbox" name="confirm" value="1" required> <span>元に戻せないことを確認しました</span></label>
                <button class="button-danger" type="submit">グループを削除</button>
            </form>
        <?php endif; ?>
    </section>
<?php endif; ?>

<?php if ($isAdmin): ?>
    <section class="docs-section">
        <h2>サイト管理者</h2>
        <p class="note">規約に反する利用や権利侵害の申し出があった場合に閉鎖します。閉鎖中は、管理者もボランティアも利用できません（削除もできません）。</p>
        <?php if ($group['status'] === 'active'): ?>
            <form method="post" data-confirm="「<?php echo groups_h($group['name']); ?>」を閉鎖します。参加者は利用できなくなり、有効な招待リンクはすべて取り消されます。記録は削除されません。">
                <?php echo groups_form_fields('close'); ?>
                <p><button class="button-quiet">グループを閉鎖</button> <span class="note">記録は削除されません。再開できます。</span></p>
            </form>
        <?php else: ?>
            <form method="post"><?php echo groups_form_fields('reopen'); ?><p><button class="button">グループを再開</button></p></form>
        <?php endif; ?>
    </section>
<?php endif; ?>
<script>
document.querySelectorAll('form[data-confirm]').forEach(function (f) {
    f.addEventListener('submit', function (e) { if (!window.confirm(f.getAttribute('data-confirm'))) e.preventDefault(); });
});
</script>
<?php
groups_render($group['name'], (string)ob_get_clean());
