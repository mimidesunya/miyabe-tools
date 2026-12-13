<?php
declare(strict_types=1);

// グループ（domains/groups）。`php tests/groups_test.php` で走る。
// doc/groups.md の 3 章（状態遷移）の表を、1 マスずつ確かめる。見出しの番号は表の番号。

$root = dirname(__DIR__);
$tmp = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'groups_test_' . bin2hex(random_bytes(4));
mkdir($tmp);
putenv('MIYABE_GROUPS_DIR=' . $tmp);

require_once $root . '/domains/groups/php/groups.php';

$failures = 0;
function check(string $label, bool $ok): void
{
    global $failures;
    if (!$ok) {
        $failures++;
        fwrite(STDERR, "FAIL: {$label}\n");
        return;
    }
    echo "ok: {$label}\n";
}

/** 断られることと、その理由の言葉の一部を確かめる。 */
function denied(callable $fn, string $needle = ''): bool
{
    try {
        $fn();
    } catch (GroupsDenied $e) {
        return $needle === '' || str_contains($e->getMessage(), $needle);
    }
    return false;
}

function state(PDO $pdo, array $g, array $u): string
{
    return groups_member_state($pdo, (int)$g['id'], $u['id']);
}

function invite_row(PDO $pdo, int $id): array
{
    $stmt = $pdo->prepare('SELECT * FROM invites WHERE id = ?');
    $stmt->execute([$id]);
    return $stmt->fetch();
}

function events_of(PDO $pdo, array $g, string $kind): int
{
    $stmt = $pdo->prepare('SELECT COUNT(*) FROM events WHERE group_id = ? AND kind = ?');
    $stmt->execute([(int)$g['id'], $kind]);
    return (int)$stmt->fetchColumn();
}

function regroup(PDO $pdo, array $g): array
{
    return groups_find_by_id($pdo, (int)$g['id']);
}

$adminIds = load_config()['ADMIN_LINE_IDS'] ?? [];
$admin = ['id' => (string)($adminIds[0] ?? ''), 'name' => '管理者'];
if ($admin['id'] === '') {
    fwrite(STDERR, "FAIL: 試験には data/config.json か data/config.example.json の ADMIN_LINE_IDS が要ります\n");
    exit(1);
}
$l1 = ['id' => 'U-leader-1', 'name' => '中山'];
$m1 = ['id' => 'U-member-1', 'name' => '田中'];
$m2 = ['id' => 'U-member-2', 'name' => '鈴木'];
$m3 = ['id' => 'U-member-3', 'name' => '佐藤'];
$x = ['id' => 'U-outsider', 'name' => '関係ない人'];
$t = 1797000000; // 試験の「いま」

$pdo = groups_open();
check('DB は MIYABE_GROUPS_DIR の下', is_file($tmp . DIRECTORY_SEPARATOR . 'groups.sqlite'));

// ---- 3.4 グループ ----
check('グループを作れるのは管理者だけ', denied(fn() => groups_create($pdo, '南河内オンブズマン', $l1, $t), '管理者'));
check('名前は空にできない', denied(fn() => groups_create($pdo, '  ', $admin, $t), '名前'));
check('名前は 60 字まで', denied(fn() => groups_create($pdo, str_repeat('あ', 61), $admin, $t), '60'));
$g = groups_create($pdo, '  南河内　オンブズマン ', $admin, $t);
check('作った直後は運用中・世話役 0 人・ID は 10 字', $g['status'] === 'active' && groups_leader_count($pdo, (int)$g['id']) === 0
    && preg_match(GROUPS_SLUG_PATTERN, $g['slug']) === 1 && $g['name'] === '南河内 オンブズマン');
check('ID で引ける・形の違う ID は引かない', groups_find($pdo, $g['slug'])['id'] === $g['id'] && groups_find($pdo, '../x') === null);
check('作った記録が残る', events_of($pdo, $g, 'group_created') === 1);
groups_rename($pdo, $g, $admin, '南河内オンブズマン', $t);
$g = regroup($pdo, $g);
check('名前を変える（管理者）', $g['name'] === '南河内オンブズマン' && events_of($pdo, $g, 'group_renamed') === 1);
check('名前を変えるのは管理者だけ', denied(fn() => groups_rename($pdo, $g, $l1, 'x', $t), '管理者'));

// ---- 2.3 招待リンクを作る ----
check('仲間でない人はリンクを作れない', denied(fn() => groups_create_invite($pdo, $g, $x, 'member', 168, 5, $t), '世話役'));
check('期限は決まった中から', denied(fn() => groups_create_invite($pdo, $g, $admin, 'member', 5, 5, $t), '期限'));
check('人数は決まった中から', denied(fn() => groups_create_invite($pdo, $g, $admin, 'member', 168, 3, $t), '人数'));
check('役割は仲間か世話役', denied(fn() => groups_create_invite($pdo, $g, $admin, 'owner', 168, 5, $t), '役割'));
$leaderInvite = groups_create_invite($pdo, $g, $admin, 'leader', 168, 20, $t);
check('世話役の招待は 1 人に固定', $leaderInvite['max_uses'] === 1 && invite_row($pdo, $leaderInvite['id'])['max_uses'] === 1);
check('鍵は 43 字で、DB には置かない（ハッシュだけ）', groups_token_valid($leaderInvite['token'])
    && !str_contains((string)file_get_contents(groups_db_path()), $leaderInvite['token'])
    && invite_row($pdo, $leaderInvite['id'])['token_hash'] === hash('sha256', $leaderInvite['token']));
check('期限は 7 日後', $leaderInvite['expires_at'] === gmdate('Y-m-d H:i:s', $t + 168 * 3600));

// ---- 3.1 なし → 世話役（世話役の招待で入る） ----
$check = groups_check_invite($pdo, $leaderInvite['token'], $l1, $t);
check('入る前の確かめ: 新しく世話役として入る', $check['outcome'] === 'join' && $check['current'] === 'none' && $check['group']['id'] === $g['id']);
check('確かめただけでは入らない', state($pdo, $g, $l1) === 'none' && (int)invite_row($pdo, $leaderInvite['id'])['uses'] === 0);
$r = groups_accept_invite($pdo, $leaderInvite['token'], $l1, $t + 10);
check('なし → 世話役（数える）', $r['outcome'] === 'join' && state($pdo, $g, $l1) === 'leader'
    && (int)invite_row($pdo, $leaderInvite['id'])['uses'] === 1 && events_of($pdo, $g, 'joined') === 1);
check('3.2 使える → 使い切った', groups_invite_state(invite_row($pdo, $leaderInvite['id']), $t + 10) === 'used_up');
check('使い切ったリンクでは新しく入れない', denied(fn() => groups_accept_invite($pdo, $leaderInvite['token'], $x, $t + 20), '決まった人数'));
check('使い切ったリンクを入った本人が開く → すでに入っている（数えない）', groups_accept_invite($pdo, $leaderInvite['token'], $l1, $t + 20)['outcome'] === 'already'
    && (int)invite_row($pdo, $leaderInvite['id'])['uses'] === 1);

// ---- 3.1 なし → 仲間、仲間・世話役 × 仲間の招待 ----
$memberInvite = groups_create_invite($pdo, $g, $l1, 'member', 24, 5, $t + 100);
check('世話役はリンクを作れる', $memberInvite['max_uses'] === 5 && events_of($pdo, $g, 'invite_created') === 2);
$r = groups_accept_invite($pdo, $memberInvite['token'], $m1, $t + 200);
check('なし → 仲間（数える）', $r['outcome'] === 'join' && state($pdo, $g, $m1) === 'member' && (int)invite_row($pdo, $memberInvite['id'])['uses'] === 1);
$eventsBefore = count(groups_events($pdo, (int)$g['id']));
$r = groups_accept_invite($pdo, $memberInvite['token'], $m1, $t + 210);
check('仲間 × 仲間の招待 → そのまま（数えない・記録しない）', $r['outcome'] === 'already' && (int)invite_row($pdo, $memberInvite['id'])['uses'] === 1
    && count(groups_events($pdo, (int)$g['id'])) === $eventsBefore);
$r = groups_accept_invite($pdo, $memberInvite['token'], $l1, $t + 220);
check('世話役 × 仲間の招待 → そのまま（下げない）', $r['outcome'] === 'already' && state($pdo, $g, $l1) === 'leader' && (int)invite_row($pdo, $memberInvite['id'])['uses'] === 1);
check('名前は LINE の表示名で残る', groups_member_row($pdo, (int)$g['id'], $m1['id'])['name'] === '田中');

// ---- 3.1 仲間 × 世話役の招待 → 世話役（上がる） ----
$promoteInvite = groups_create_invite($pdo, $g, $l1, 'leader', 24, 1, $t + 300);
$r = groups_accept_invite($pdo, $promoteInvite['token'], $m1, $t + 310);
check('仲間 × 世話役の招待 → 世話役（数える）', $r['outcome'] === 'promote' && state($pdo, $g, $m1) === 'leader'
    && (int)invite_row($pdo, $promoteInvite['id'])['uses'] === 1 && events_of($pdo, $g, 'promoted') === 1);
check('世話役 × 世話役の招待 → そのまま', groups_accept_invite($pdo, $promoteInvite['token'], $l1, $t + 320)['outcome'] === 'already');

// ---- 3.1 上げる・下げる ----
check('世話役は自分の役割を変えられない', denied(fn() => groups_set_role($pdo, $g, $l1, $l1['id'], 'member', $t + 400), '自分'));
check('世話役 → 仲間（世話役が 2 人いる）', groups_set_role($pdo, $g, $l1, $m1['id'], 'member', $t + 400) === true && state($pdo, $g, $m1) === 'member'
    && events_of($pdo, $g, 'role_changed') === 1);
check('仲間 → 仲間はそのまま（記録しない）', groups_set_role($pdo, $g, $l1, $m1['id'], 'member', $t + 401) === false && events_of($pdo, $g, 'role_changed') === 1);
check('仲間は役割を変えられない', denied(fn() => groups_set_role($pdo, $g, $m1, $l1['id'], 'member', $t + 402), '世話役'));
check('仲間は外せない', denied(fn() => groups_remove_member($pdo, $g, $m1, $l1['id'], $t + 402), '世話役'));
check('仲間はリンクを作れない', denied(fn() => groups_create_invite($pdo, $g, $m1, 'member', 24, 5, $t + 402), '世話役'));
check('※1 最後の世話役は仲間に下げられない（管理者でも）', denied(fn() => groups_set_role($pdo, $g, $admin, $l1['id'], 'member', $t + 403), '最後の世話役'));
check('※1 最後の世話役は外せない（管理者でも）', denied(fn() => groups_remove_member($pdo, $g, $admin, $l1['id'], $t + 403), '最後の世話役'));
check('※1 最後の世話役は抜けられない', denied(fn() => groups_leave($pdo, $g, $l1, $t + 403), '最後の世話役'));
check('なしの人の役割は変えられない', denied(fn() => groups_set_role($pdo, $g, $l1, $x['id'], 'leader', $t + 404), '仲間ではありません'));
check('なしの人は外せない', denied(fn() => groups_remove_member($pdo, $g, $l1, $x['id'], $t + 404), '仲間ではありません'));
check('仲間 → 世話役（上げる）', groups_set_role($pdo, $g, $admin, $m1['id'], 'leader', $t + 405) === true && state($pdo, $g, $m1) === 'leader');

// ---- 2.3 の 5: 作った人が世話役でなくなったリンク ----
$l1Invite = groups_create_invite($pdo, $g, $l1, 'member', 168, 20, $t + 500);
groups_set_role($pdo, $g, $m1, $l1['id'], 'member', $t + 510);
check('作った人が仲間に下がったら、そのリンクは使えない', denied(fn() => groups_check_invite($pdo, $l1Invite['token'], $m2, $t + 520), '作った人が世話役でなくなった'));
check('保存の状態は「使える」のまま（受けるときに判定）', groups_invite_state(invite_row($pdo, $l1Invite['id']), $t + 520) === 'active');
groups_set_role($pdo, $g, $m1, $l1['id'], 'leader', $t + 530);
check('世話役に戻れば、また使える', groups_check_invite($pdo, $l1Invite['token'], $m2, $t + 540)['outcome'] === 'join');
check('管理者が作ったリンクは、管理者のあいだ使える（世話役の判定は要らない）', groups_check_invite($pdo, $leaderInvite['token'], $l1, $t + 540)['outcome'] === 'already');

// ---- 3.1 外された（R8） ----
$oldInvite = groups_create_invite($pdo, $g, $l1, 'member', 168, 20, $t + 600);
groups_accept_invite($pdo, $oldInvite['token'], $m2, $t + 610);
check('鈴木さんが仲間に入った', state($pdo, $g, $m2) === 'member');
groups_remove_member($pdo, $g, $l1, $m2['id'], $t + 700);
check('仲間 → 外された（行は残り、時刻が付く）', state($pdo, $g, $m2) === 'removed'
    && groups_member_row($pdo, (int)$g['id'], $m2['id'])['removed_at'] === gmdate('Y-m-d H:i:s', $t + 700) && events_of($pdo, $g, 'removed') === 1);
check('外された人は役割の上では「なし」', groups_role($pdo, $g, $m2) === 'none' && !groups_can_use($g, groups_role($pdo, $g, $m2)));
check('外された人は仲間の一覧に出ない', !in_array($m2['id'], array_column(groups_members($pdo, (int)$g['id']), 'line_user_id'), true));
check('外された × 外す前のリンク → ×', denied(fn() => groups_accept_invite($pdo, $oldInvite['token'], $m2, $t + 710), 'このリンクでは入れません'));
check('外された × 外す前のリンク（同じ秒に作ったもの）も ×', denied(function () use ($pdo, $g, $l1, $m2, $t): void {
    $same = groups_create_invite($pdo, $g, $l1, 'member', 168, 5, $t + 700);
    groups_accept_invite($pdo, $same['token'], $m2, $t + 720);
}, 'このリンクでは入れません'));
check('外された人の役割は変えられない', denied(fn() => groups_set_role($pdo, $g, $l1, $m2['id'], 'leader', $t + 720), '仲間ではありません'));
$newInvite = groups_create_invite($pdo, $g, $l1, 'member', 168, 5, $t + 800);
$r = groups_accept_invite($pdo, $newInvite['token'], $m2, $t + 810);
check('外された × 外したあとのリンク → 仲間（時刻は消える）', $r['outcome'] === 'join' && $r['current'] === 'removed' && state($pdo, $g, $m2) === 'member'
    && groups_member_row($pdo, (int)$g['id'], $m2['id'])['removed_at'] === null);
groups_remove_member($pdo, $g, $l1, $m2['id'], $t + 900);
$newLeader = groups_create_invite($pdo, $g, $l1, 'leader', 168, 1, $t + 950);
check('外された × 外したあとの世話役の招待 → 世話役', groups_accept_invite($pdo, $newLeader['token'], $m2, $t + 960)['outcome'] === 'join' && state($pdo, $g, $m2) === 'leader');
groups_set_role($pdo, $g, $l1, $m2['id'], 'member', $t + 970);

// ---- 3.1 自分で抜ける ----
groups_leave($pdo, $g, $m2, $t + 1000);
check('仲間 → なし（行を消す）', state($pdo, $g, $m2) === 'none' && groups_member_row($pdo, (int)$g['id'], $m2['id']) === null && events_of($pdo, $g, 'left') === 1);
check('なしの人は抜けられない', denied(fn() => groups_leave($pdo, $g, $m2, $t + 1001), '仲間ではありません'));
check('抜けた人は、使えるリンクならまた入れる（外されたのとは違う）', groups_accept_invite($pdo, $oldInvite['token'], $m2, $t + 1010)['outcome'] === 'join');
groups_leave($pdo, $g, $m1, $t + 1020);
check('世話役 → なし（世話役がほかにいる）', state($pdo, $g, $m1) === 'none' && groups_leader_count($pdo, (int)$g['id']) === 1);

// ---- 3.2 期限切れ・取り消し ----
$shortInvite = groups_create_invite($pdo, $g, $l1, 'member', 24, 5, $t + 2000);
check('期限の直前は使える', groups_invite_state(invite_row($pdo, $shortInvite['id']), $t + 2000 + 24 * 3600 - 1) === 'active');
check('3.2 使える → 期限切れ（期限ちょうどから）', groups_invite_state(invite_row($pdo, $shortInvite['id']), $t + 2000 + 24 * 3600) === 'expired');
check('期限切れのリンクでは新しく入れない', denied(fn() => groups_accept_invite($pdo, $shortInvite['token'], $m3, $t + 2000 + 24 * 3600), '期限'));
check('期限切れのリンクを仲間が開く → すでに入っている', groups_accept_invite($pdo, $shortInvite['token'], $m2, $t + 2000 + 24 * 3600)['outcome'] === 'already');
check('仲間は取り消せない', denied(fn() => groups_revoke_invite($pdo, $g, $m2, $shortInvite['id'], $t + 2001), '世話役'));
check('よそのグループのリンクは取り消せない', denied(fn() => groups_revoke_invite($pdo, $g, $l1, 999999, $t + 2001), '見つかりません'));
$check = groups_check_invite($pdo, $memberInvite['token'], $m3, $t + 2001);
groups_revoke_invite($pdo, $g, $l1, $memberInvite['id'], $t + 2002);
check('3.2 使える → 取り消した', groups_invite_state(invite_row($pdo, $memberInvite['id']), $t + 2002) === 'revoked' && events_of($pdo, $g, 'invite_revoked') === 1);
check('確かめたあとで取り消されたら、入るときに ×', $check['outcome'] === 'join' && denied(fn() => groups_accept_invite($pdo, $memberInvite['token'], $m3, $t + 2003), '取り消され'));
groups_revoke_invite($pdo, $g, $l1, $memberInvite['id'], $t + 2004);
check('取り消したリンクの取り消しはそのまま（記録しない）', events_of($pdo, $g, 'invite_revoked') === 1);
groups_revoke_invite($pdo, $g, $l1, $shortInvite['id'], $t + 3000 + 24 * 3600);
check('期限切れ → 取り消した', groups_invite_state(invite_row($pdo, $shortInvite['id']), $t + 3000 + 24 * 3600) === 'revoked');
check('重なったら 取り消し＞期限切れ＞使い切り', groups_invite_state(['revoked_at' => 'x', 'expires_at' => '2000-01-01 00:00:00', 'uses' => 9, 'max_uses' => 1], $t) === 'revoked'
    && groups_invite_state(['revoked_at' => null, 'expires_at' => '2000-01-01 00:00:00', 'uses' => 9, 'max_uses' => 1], $t) === 'expired');

// ---- 3.3 同時に使う ----
$oneInvite = groups_create_invite($pdo, $g, $l1, 'member', 24, 1, $t + 4000);
$a = groups_check_invite($pdo, $oneInvite['token'], $m3, $t + 4001);
$b = groups_check_invite($pdo, $oneInvite['token'], $x, $t + 4001);
groups_accept_invite($pdo, $oneInvite['token'], $m3, $t + 4002);
check('1 人だけのリンクを 2 人が確かめても、入れるのは先の 1 人', $a['outcome'] === 'join' && $b['outcome'] === 'join'
    && state($pdo, $g, $m3) === 'member' && denied(fn() => groups_accept_invite($pdo, $oneInvite['token'], $x, $t + 4003), '決まった人数')
    && state($pdo, $g, $x) === 'none');
$pdo2 = groups_open();
$race = groups_create_invite($pdo, $g, $l1, 'member', 24, 1, $t + 4100);
$pdo2->exec('BEGIN IMMEDIATE');
$blocked = false;
$pdo->setAttribute(PDO::ATTR_TIMEOUT, 1);
$pdo->exec('PRAGMA busy_timeout = 200');
try {
    groups_accept_invite($pdo, $race['token'], $x, $t + 4101);
} catch (PDOException) {
    $blocked = true;
}
$pdo2->exec('ROLLBACK');
$pdo->exec('PRAGMA busy_timeout = 5000');
check('ほかの接続が書いている間は、入る処理は待つ（割り込まない）', $blocked && state($pdo, $g, $x) === 'none' && (int)invite_row($pdo, $race['id'])['uses'] === 0);

// ---- 鍵の形 ----
check('形の違う鍵は ×', denied(fn() => groups_check_invite($pdo, 'abc', $x, $t), '使えません'));
check('1 字違う鍵は ×', denied(fn() => groups_check_invite($pdo, substr($race['token'], 0, -1) . (substr($race['token'], -1) === 'A' ? 'B' : 'A'), $x, $t), '使えません'));
check('ログインしていなければ入れない', denied(fn() => groups_accept_invite($pdo, $race['token'], [], $t + 4200), 'ログイン'));

// ---- 3.5 道具を開けるか ----
$roles = ['admin', 'leader', 'member', 'none', 'guest'];
$active = ['status' => 'active'];
$closed = ['status' => 'closed'];
check('運用中: 管理者・世話役・仲間は使える、なし・未ログインは使えない',
    array_map(fn($r) => groups_can_use($active, $r), $roles) === [true, true, true, false, false]);
check('運用中: 設定できるのは管理者と世話役',
    array_map(fn($r) => groups_can_manage($active, $r), $roles) === [true, true, false, false, false]);
check('閉じた: 使えるのも設定できるのも管理者だけ',
    array_map(fn($r) => groups_can_use($closed, $r), $roles) === [true, false, false, false, false]
    && array_map(fn($r) => groups_can_manage($closed, $r), $roles) === [true, false, false, false, false]);
check('役割: 管理者は仲間入りしていなくても admin、未ログインは guest', groups_role($pdo, $g, $admin) === 'admin' && groups_role($pdo, $g, null) === 'guest'
    && groups_role($pdo, $g, $l1) === 'leader' && groups_role($pdo, $g, $m3) === 'member' && groups_role($pdo, $g, $x) === 'none');

// ---- 一覧と名前 ----
$g2 = groups_create($pdo, '別の会', $admin, $t + 5000);
check('自分のグループだけが一覧に出る', array_column(groups_for_user($pdo, $m3), 'slug') === [$g['slug']] && groups_for_user($pdo, $x) === []
    && groups_for_user($pdo, $m3)[0]['role'] === 'member');
check('管理者は全部のグループ', count(groups_for_user($pdo, $admin)) === 2);
groups_touch_name($pdo, $g, ['id' => $m3['id'], 'name' => '佐藤（新しい名前）'], $t + 5001);
check('表示名を今の名前に合わせる', groups_member_row($pdo, (int)$g['id'], $m3['id'])['name'] === '佐藤（新しい名前）');
check('仲間の一覧は世話役が先', groups_members($pdo, (int)$g['id'])[0]['state'] === 'leader');

// ---- 3.4 閉じる・開き直す ----
$openInvite = groups_create_invite($pdo, $g, $l1, 'member', 168, 20, $t + 6000);
check('閉じるのは管理者だけ', denied(fn() => groups_close($pdo, $g, $l1, $t + 6001), '管理者'));
groups_close($pdo, $g, $admin, $t + 6002);
$g = regroup($pdo, $g);
check('運用中 → 閉じた（使えるリンクは全部取り消す）', $g['status'] === 'closed' && events_of($pdo, $g, 'group_closed') === 1
    && groups_invite_state(invite_row($pdo, $openInvite['id']), $t + 6002) === 'revoked');
check('期限切れ・使い切りのリンクは取り消しにしない（そのまま）', groups_invite_state(invite_row($pdo, $oneInvite['id']), $t + 6002) === 'used_up');
check('閉じたグループは仲間の一覧から消える', groups_for_user($pdo, $m3) === []);
check('閉じたグループのリンクでは入れない', denied(fn() => groups_accept_invite($pdo, $openInvite['token'], $m1, $t + 6003), '閉じて'));
check('閉じたグループのリンクを仲間が開いても、閉じていると出す', denied(fn() => groups_check_invite($pdo, $openInvite['token'], $m3, $t + 6003), '閉じて'));
check('閉じたグループでは世話役もリンクを作れない', denied(fn() => groups_create_invite($pdo, $g, $l1, 'member', 24, 5, $t + 6003), '閉じて'));
check('閉じたグループでは管理者もリンクを作れない', denied(fn() => groups_create_invite($pdo, $g, $admin, 'member', 24, 5, $t + 6003), '閉じて'));
check('閉じたグループでは抜けられない', denied(fn() => groups_leave($pdo, $g, $m3, $t + 6003), '閉じて'));
check('閉じたグループでは世話役は外せない', denied(fn() => groups_remove_member($pdo, $g, $l1, $m3['id'], $t + 6003), '閉じて'));
groups_close($pdo, $g, $admin, $t + 6004);
check('閉じた → 閉じるはそのまま（記録しない）', events_of($pdo, $g, 'group_closed') === 1);
groups_reopen($pdo, $g, $admin, $t + 6005);
$g = regroup($pdo, $g);
check('閉じた → 運用中（以前のリンクは戻らない）', $g['status'] === 'active' && events_of($pdo, $g, 'group_reopened') === 1
    && denied(fn() => groups_accept_invite($pdo, $openInvite['token'], $m1, $t + 6006), '取り消され'));
check('開き直すのは管理者だけ', denied(fn() => groups_reopen($pdo, $g2, $l1, $t + 6007), '管理者'));
check('仲間入りは閉じても消えない', state($pdo, $g, $m3) === 'member' && state($pdo, $g, $l1) === 'leader');

// ---- 記録 ----
$kinds = array_column(groups_events($pdo, (int)$g['id'], 500), 'kind');
check('記録の種類は決まったものだけ', array_diff($kinds, array_keys(GROUPS_EVENT_LABELS)) === []);
check('記録は新しい順で、誰がしたかが残る', groups_events($pdo, (int)$g['id'])[0]['kind'] === 'group_reopened' && groups_events($pdo, (int)$g['id'])[0]['actor_name'] === '管理者');

// ---- 画面の共通 ----
check('ログイン後に戻ってよい道', groups_is_return_path('/groups/') && groups_is_return_path('/groups/join.php') && groups_is_return_path('/groups/?g=' . $g['slug'])
    && !groups_is_return_path('/groups/join.php?t=x') && !groups_is_return_path('/groups/?g=../x') && !groups_is_return_path('//evil.example/groups/'));
check('時刻を日本時間で出す', groups_jst('2026-12-13 03:27:25') === '2026-12-13 12:27' && groups_jst(null) === '');

// 後片付け
$pdo = null;
$pdo2 = null;
foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($tmp, FilesystemIterator::SKIP_DOTS), RecursiveIteratorIterator::CHILD_FIRST) as $f) {
    $f->isDir() ? @rmdir($f->getPathname()) : @unlink($f->getPathname());
}
@rmdir($tmp);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} failed\n");
    exit(1);
}
