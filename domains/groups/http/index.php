<?php
declare(strict_types=1);

// グループの画面（/groups/）。自分のグループの一覧と、1 つのグループの画面（?g=ID）。
// 仕様と状態遷移は doc/groups.md。ここは画面だけで、判定は domains/groups/php/groups.php にある。

require_once __DIR__ . '/layout.php';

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
    groups_render_message('グループ', 'グループを開けませんでした。', 500);
}
$isPost = ($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST';
$action = $isPost ? (string)($_POST['action'] ?? '') : '';
$notice = '';
$error = '';
if ($isPost && !groups_check_csrf($_POST['csrf'] ?? null)) {
    $error = '画面を開き直してください（合言葉が合いません）。';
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
        <p>団体ごとの仲間の集まりです。仲間だけで、戸別訪問マップの名簿などを使います。仲間に入るには、グループの世話役から招待リンクをもらって開いてください。
            自分でグループを作ることもできます（作った人が世話役になります）。</p>
    </header>
    <?php if ($error !== ''): ?><p class="groups-error"><?php echo groups_h($error); ?></p><?php endif; ?>
    <section class="docs-section">
        <h2>入っているグループ</h2>
        <?php if ($groups === []): ?>
            <p>まだどのグループにも入っていません。</p>
        <?php else: ?>
            <ul class="groups-list">
                <?php foreach ($groups as $g): ?>
                    <li><a href="/groups/?g=<?php echo groups_h($g['slug']); ?>"><?php echo groups_h($g['name']); ?></a>
                        <span class="note"><?php echo groups_h(GROUPS_ROLE_LABELS[$g['role']] ?? '管理者'); ?><?php echo $g['status'] === 'closed' ? '・閉じています' : ''; ?></span></li>
                <?php endforeach; ?>
            </ul>
            <p><a href="/canvass/">戸別訪問マップ</a></p>
        <?php endif; ?>
    </section>
    <section class="docs-section">
        <h2>グループを作る</h2>
        <p>作った人がグループの世話役になります。作ったら、グループの画面で招待リンクを作り、仲間に LINE などで送ってください。
            グループは 1 人 <?php echo GROUPS_CREATE_LIMIT; ?> つまで作れます（いま <?php echo $createdCount; ?> つ<?php echo $isAdmin ? '。管理者は上限なし' : ''; ?>）。</p>
        <?php if ($canCreate): ?>
            <form method="post" class="groups-form">
                <?php echo groups_form_fields('create'); ?>
                <label class="field"><span>グループの名前（団体の名前など）</span><input type="text" name="name" maxlength="<?php echo GROUPS_NAME_MAX; ?>" required></label>
                <p class="note">グループで扱う名簿は、手に入れることと、その目的で使うことが法令で許されているものだけにしてください。規約に反する使い方や権利侵害の申し出があったときは、運営者がグループを閉じることがあります。</p>
                <label class="groups-check"><input type="checkbox" name="agree" value="1" required> <span><a href="<?php echo groups_h(GROUPS_TERMS_URL); ?>" target="_blank" rel="noopener">利用規約の「グループと名簿」</a>を読んで、同意します</span></label>
                <button class="button" type="submit">作る</button>
            </form>
        <?php else: ?>
            <p>いまは作れません。使わないグループを、そのグループの画面で消してから作ってください。</p>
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
    groups_render_message('グループ', 'このグループの仲間だけが開けます。仲間に入るには、世話役に招待リンクをもらってください。', 403);
}
groups_touch_name($pdo, $group, $user);

$createdInvite = null;
if ($action !== '') {
    try {
        switch ($action) {
            case 'invite':
                $createdInvite = groups_create_invite($pdo, $group, $user, (string)($_POST['role'] ?? 'member'),
                    (int)($_POST['ttl'] ?? GROUPS_INVITE_DEFAULT_TTL), (int)($_POST['uses'] ?? GROUPS_INVITE_DEFAULT_USES));
                $notice = '招待リンクを作りました。下のリンクを、入ってもらう人に LINE などで送ってください。';
                break;
            case 'revoke':
                groups_revoke_invite($pdo, $group, $user, (int)($_POST['invite_id'] ?? 0));
                $notice = '招待リンクを取り消しました。';
                break;
            case 'role':
                $changed = groups_set_role($pdo, $group, $user, (string)($_POST['target'] ?? ''), (string)($_POST['role'] ?? ''));
                $notice = $changed ? '役割を変えました。' : '役割はそのままです。';
                break;
            case 'remove':
                groups_remove_member($pdo, $group, $user, (string)($_POST['target'] ?? ''));
                $notice = '仲間から外しました。その人に送っていたリンクは、もう使えません。';
                break;
            case 'leave':
                groups_leave($pdo, $group, $user);
                groups_render_message('グループ', '「' . $group['name'] . '」から抜けました。');
            case 'rename':
                groups_rename($pdo, $group, $user, (string)($_POST['name'] ?? ''));
                $notice = '名前を変えました。';
                break;
            case 'delete':
                groups_delete($pdo, $group, $user, ($_POST['confirm'] ?? '') === '1');
                groups_render_message('グループ', '「' . $group['name'] . '」を消しました。仲間・招待リンク・記録も消え、元に戻せません。');
            case 'close':
                groups_close($pdo, $group, $user);
                $notice = 'グループを閉じました。仲間はグループの画面も道具も開けなくなり、使えるリンクは全部取り消しました。';
                break;
            case 'reopen':
                groups_reopen($pdo, $group, $user);
                $notice = 'グループを開き直しました。以前の招待リンクは使えないので、要るなら作り直してください。';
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
    <p class="note">あなたは<?php echo groups_h($isAdmin ? 'サイトの管理者' : GROUPS_ROLE_LABELS[$role]); ?>です。<?php echo $group['status'] === 'closed' ? 'このグループは閉じています（管理者だけが見られます）。' : ''; ?></p>
</header>
<?php if ($notice !== ''): ?><p class="groups-notice" role="status"><?php echo groups_h($notice); ?></p><?php endif; ?>
<?php if ($error !== ''): ?><p class="groups-error" role="alert"><?php echo groups_h($error); ?></p><?php endif; ?>

<?php if ($createdInvite !== null):
    $url = site_base_url() . '/groups/join.php?t=' . $createdInvite['token'];
    $line = 'https://line.me/R/share?text=' . rawurlencode('「' . $group['name'] . '」への招待です。開いて LINE でログインすると、' . GROUPS_ROLE_LABELS[$createdInvite['role']] . 'として入れます。' . "\n" . $url);
    ?>
    <section class="docs-section groups-invite-created">
        <h2>作った招待リンク</h2>
        <p><?php echo groups_h(GROUPS_ROLE_LABELS[$createdInvite['role']]); ?>として <?php echo (int)$createdInvite['max_uses']; ?> 人まで、<?php echo groups_h(groups_jst($createdInvite['expires_at'])); ?> まで使えます。
            <strong>このリンクは今だけ表示します</strong>（あとから見ることはできません。なくしたら作り直してください）。</p>
        <p><input type="text" id="invite-url" value="<?php echo groups_h($url); ?>" readonly aria-label="招待リンク"></p>
        <p class="groups-actions"><button class="button" type="button" id="invite-copy">リンクを写す</button>
            <a class="button-quiet" href="<?php echo groups_h($line); ?>" target="_blank" rel="noopener">LINE で送る</a></p>
    </section>
<?php endif; ?>

<section class="docs-section">
    <h2>このグループの道具</h2>
    <ul class="groups-list">
        <li><a href="/canvass/">戸別訪問マップ</a> <span class="note">名簿の家を地図に出し、回った結果を仲間と共有します。<?php echo $canManage ? '名簿は世話役が戸別訪問マップで作ります。' : ''; ?></span></li>
    </ul>
    <?php if ($items !== []): ?>
        <h3>このグループのデータ</h3>
        <ul class="groups-list">
            <?php foreach ($items as $item): ?>
                <li><?php echo groups_h($item['noun']); ?> <a href="<?php echo groups_h($item['url']); ?>"><?php echo groups_h($item['title']); ?></a>
                    <span class="note"><?php echo groups_h(groups_jst($item['created_at'])); ?> に作った</span></li>
            <?php endforeach; ?>
        </ul>
    <?php endif; ?>
</section>

<section class="docs-section">
    <h2>仲間（<?php echo count($members); ?> 人）</h2>
    <?php if ($members === []): ?>
        <p>まだ誰もいません。<?php echo $canManage ? '下で招待リンクを作って送ってください。' : ''; ?></p>
    <?php else: ?>
        <ul class="groups-members">
            <?php foreach ($members as $m): ?>
                <li>
                    <span class="groups-member-name"><?php echo groups_h($m['name'] !== '' ? $m['name'] : '（名前なし）'); ?><?php echo $m['line_user_id'] === $meId ? '（あなた）' : ''; ?></span>
                    <span class="groups-role groups-role-<?php echo groups_h($m['state']); ?>"><?php echo groups_h(GROUPS_ROLE_LABELS[$m['state']]); ?></span>
                    <span class="note"><?php echo groups_h(groups_jst($m['created_at'])); ?> から</span>
                    <?php if ($canManage && $m['line_user_id'] !== $meId && $m['state'] === 'leader' && $leaderCount <= 1): ?>
                        <span class="note">最後の世話役なので、下げたり外したりできません。</span>
                    <?php elseif ($canManage && $m['line_user_id'] !== $meId): ?>
                        <form method="post" class="groups-inline">
                            <?php echo groups_form_fields('role'); ?>
                            <input type="hidden" name="target" value="<?php echo groups_h($m['line_user_id']); ?>">
                            <?php if ($m['state'] === 'leader'): ?>
                                <button class="button-quiet" name="role" value="member">仲間にする</button>
                            <?php else: ?>
                                <button class="button-quiet" name="role" value="leader">世話役にする</button>
                            <?php endif; ?>
                        </form>
                        <form method="post" class="groups-inline" data-confirm="<?php echo groups_h(($m['name'] !== '' ? $m['name'] : 'この人') . ' さんを外します。外す前に作ったリンクでは戻れなくなります。'); ?>">
                            <?php echo groups_form_fields('remove'); ?>
                            <input type="hidden" name="target" value="<?php echo groups_h($m['line_user_id']); ?>">
                            <button class="button-quiet">外す</button>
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
        <p>リンクを開いて LINE でログインした人が、確かめてから入ります。世話役の招待は 1 人だけに使えます。外した人は、外す前に作ったリンクでは戻れません。</p>
        <form method="post" class="groups-form">
            <?php echo groups_form_fields('invite'); ?>
            <fieldset class="groups-choice">
                <legend>入ってもらう役割</legend>
                <label><input type="radio" name="role" value="member" checked> 仲間（地図を使う）</label>
                <label><input type="radio" name="role" value="leader"> 世話役（仲間の出入りと、名簿の取り込み・設定もする。1 人だけ）</label>
            </fieldset>
            <div class="groups-row">
                <label class="field"><span>期限</span><select name="ttl">
                    <?php foreach (GROUPS_INVITE_TTLS as $hours => $label): ?>
                        <option value="<?php echo $hours; ?>"<?php echo $hours === GROUPS_INVITE_DEFAULT_TTL ? ' selected' : ''; ?>><?php echo groups_h($label); ?></option>
                    <?php endforeach; ?>
                </select></label>
                <label class="field"><span>使える人数（仲間のとき）</span><select name="uses">
                    <?php foreach (GROUPS_INVITE_USES as $n): ?>
                        <option value="<?php echo $n; ?>"<?php echo $n === GROUPS_INVITE_DEFAULT_USES ? ' selected' : ''; ?>><?php echo $n; ?> 人</option>
                    <?php endforeach; ?>
                </select></label>
            </div>
            <button class="button" type="submit"<?php echo $group['status'] !== 'active' ? ' disabled' : ''; ?>>招待リンクを作る</button>
        </form>
        <?php if ($invites !== []): ?>
            <h3>作ったリンク</h3>
            <table class="groups-table">
                <thead><tr><th>役割</th><th>使った人数</th><th>期限</th><th>状態</th><th>作った人</th><th></th></tr></thead>
                <tbody>
                <?php foreach ($invites as $inv): ?>
                    <tr>
                        <td><?php echo groups_h(GROUPS_ROLE_LABELS[$inv['role']]); ?></td>
                        <td><?php echo (int)$inv['uses']; ?> / <?php echo (int)$inv['max_uses']; ?></td>
                        <td><?php echo groups_h(groups_jst($inv['expires_at'])); ?></td>
                        <td><?php echo groups_h(GROUPS_INVITE_STATE_LABELS[$inv['state']]); ?></td>
                        <td><?php echo groups_h($names[$inv['created_by']] ?? (poster_boards_is_admin(['id' => $inv['created_by']]) ? '管理者' : '（いまはいない人）')); ?></td>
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
        <h2>記録</h2>
        <?php if ($events === []): ?><p>まだありません。</p><?php else: ?>
            <table class="groups-table">
                <thead><tr><th>日時</th><th>した人</th><th>したこと</th><th>相手・中身</th></tr></thead>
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
        <h2>抜ける</h2>
        <p class="note">抜けると、このグループの道具は使えなくなります。また入るには招待リンクが要ります。<?php echo $memberState === 'leader' ? '最後の世話役は抜けられません。' : ''; ?></p>
        <form method="post" data-confirm="「<?php echo groups_h($group['name']); ?>」から抜けます。">
            <?php echo groups_form_fields('leave'); ?>
            <button class="button-quiet">このグループから抜ける</button>
        </form>
    </section>
<?php endif; ?>

<?php if ($canManage): ?>
    <section class="docs-section">
        <h2>グループの設定</h2>
        <form method="post" class="groups-form">
            <?php echo groups_form_fields('rename'); ?>
            <label class="field"><span>グループの名前</span><input type="text" name="name" value="<?php echo groups_h($group['name']); ?>" maxlength="<?php echo GROUPS_NAME_MAX; ?>" required></label>
            <button class="button-quiet" type="submit">名前を変える</button>
        </form>
        <h3>グループを消す</h3>
        <?php if ($items !== []): ?>
            <p>このグループには <?php echo groups_h(implode('、', array_map(static fn(array $i): string => $i['noun'] . '「' . $i['title'] . '」', $items))); ?> が残っています。
                消すには、先にこれらを消してください（名簿は戸別訪問マップの名簿の世話役の画面で消します）。</p>
        <?php else: ?>
            <p>仲間・招待リンク・記録を全部消します。<strong>元に戻せません。</strong></p>
            <form method="post" class="groups-form" data-confirm="「<?php echo groups_h($group['name']); ?>」を消します。元に戻せません。">
                <?php echo groups_form_fields('delete'); ?>
                <label class="groups-check"><input type="checkbox" name="confirm" value="1" required> <span>元に戻せないことを確かめました</span></label>
                <button class="button-danger" type="submit">グループを消す</button>
            </form>
        <?php endif; ?>
    </section>
<?php endif; ?>

<?php if ($isAdmin): ?>
    <section class="docs-section">
        <h2>管理者</h2>
        <p class="note">規約に反する使い方や権利侵害の申し出があったときに閉じます。閉じると世話役も仲間も使えなくなります（消すこともできません）。</p>
        <?php if ($group['status'] === 'active'): ?>
            <form method="post" data-confirm="「<?php echo groups_h($group['name']); ?>」を閉じます。仲間は使えなくなり、使えるリンクは全部取り消します。記録は消えません。">
                <?php echo groups_form_fields('close'); ?>
                <p><button class="button-quiet">グループを閉じる</button> <span class="note">記録は消えません。開き直せます。</span></p>
            </form>
        <?php else: ?>
            <form method="post"><?php echo groups_form_fields('reopen'); ?><p><button class="button">グループを開き直す</button></p></form>
        <?php endif; ?>
    </section>
<?php endif; ?>
<script>
document.querySelectorAll('form[data-confirm]').forEach(function (f) {
    f.addEventListener('submit', function (e) { if (!window.confirm(f.getAttribute('data-confirm'))) e.preventDefault(); });
});
var copy = document.getElementById('invite-copy');
if (copy) copy.addEventListener('click', function () {
    var input = document.getElementById('invite-url');
    input.select();
    (navigator.clipboard ? navigator.clipboard.writeText(input.value) : Promise.reject()).then(function () { copy.textContent = '写しました'; }, function () { document.execCommand('copy'); copy.textContent = '写しました'; });
});
</script>
<?php
groups_render($group['name'], (string)ob_get_clean());
