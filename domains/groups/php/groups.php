<?php
declare(strict_types=1);

// グループ（/groups/）。団体ごとにメンバーを集め、そのメンバーだけで道具（署名マップの名簿など）を使うための共通の仕組み。
// 要件・仕様・状態遷移は doc/groups.md。この中の判定は、その 3 章の表に合わせてある（試験は tests/groups_test.php）。
//
// - LINE でログインした人なら誰でもグループを作れる（作った人が管理者。上限と利用規約への同意つき）。
// - メンバーになるのは招待リンクだけ（申請と承認はしない）。DB には鍵のハッシュだけを置く。
// - 道具（署名マップなど）は、自分のデータを items に登録する。グループは道具を知らない。
// - データは data/groups/groups.sqlite（MIYABE_GROUPS_DIR で置き場所を変えられる）。配備では同期しない。
// - ログインとサイト管理者の判定は掲示場の LINE ログイン（ADMIN_LINE_IDS）を使う。掲示場のユーザー DB には触らない。

require_once dirname(__DIR__, 2) . '/election_poster_boards/php/runtime.php';

const GROUPS_SLUG_PATTERN = '/^[a-z0-9]{10}$/';
const GROUPS_NAME_MAX = 60;
// 招待リンクの期限（時間 => 画面の言葉）と、使える人数。
const GROUPS_INVITE_TTLS = [24 => '24 時間', 168 => '7 日', 720 => '30 日'];
const GROUPS_INVITE_DEFAULT_TTL = 168;
const GROUPS_INVITE_USES = [1, 5, 20];
const GROUPS_INVITE_DEFAULT_USES = 5;
const GROUPS_ROLE_LABELS = ['leader' => '管理者', 'member' => 'ボランティア'];
// 1 人が作れる運用中のグループの数（サイト管理者は上限なし）。
const GROUPS_CREATE_LIMIT = 3;
// 利用規約の「グループと名簿」の版。規約のその節を変えたら上げる。
const GROUPS_TERMS_VERSION = '2026-12-13';

/**
 * 画面に出すデータの呼び名（道具ごと）。items.noun は作ったときの呼び名なので、呼び名を改めた道具は
 * groups_item_noun() で今の呼び名に置き換えて出す（2026-12-17「掲示場の記録」→「ポスター貼りの記録」）。
 */
const GROUPS_ITEM_NOUNS = ['boards' => 'ポスター貼りの記録', 'canvass' => '名簿'];

/** グループのデータ（items の行）の、今の呼び名。 */
function groups_item_noun(array $item): string
{
    return GROUPS_ITEM_NOUNS[(string)($item['tool'] ?? '')] ?? (string)($item['noun'] ?? '');
}
const GROUPS_TERMS_URL = '/terms/#groups';

/** 決まりに当たって断るとき（画面にそのまま出す言葉）。 */
final class GroupsDenied extends RuntimeException
{
}

// ---- 置き場所と DB ----

function groups_db_path(): string
{
    $override = getenv('MIYABE_GROUPS_DIR');
    $base = is_string($override) && $override !== '' ? $override : data_path('groups');
    return rtrim($base, '/\\') . DIRECTORY_SEPARATOR . 'groups.sqlite';
}

function groups_open(): PDO
{
    $path = groups_db_path();
    $dir = dirname($path);
    if (!is_dir($dir) && !mkdir($dir, 02770, true) && !is_dir($dir)) {
        throw new RuntimeException('グループの保存先を作成できません');
    }
    $pdo = new PDO('sqlite:' . $path, null, null, [
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
    ]);
    $pdo->exec('PRAGMA foreign_keys = ON');
    $pdo->exec('PRAGMA busy_timeout = 5000');
    groups_migrate($pdo);
    return $pdo;
}

function groups_migrate(PDO $pdo): void
{
    $pdo->exec("CREATE TABLE IF NOT EXISTS groups (
        id INTEGER PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed')),
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )");
    $pdo->exec("CREATE TABLE IF NOT EXISTS members (
        group_id INTEGER NOT NULL REFERENCES groups(id),
        line_user_id TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL CHECK (state IN ('member', 'leader', 'removed')),
        removed_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (group_id, line_user_id)
    )");
    $pdo->exec('CREATE INDEX IF NOT EXISTS idx_members_user ON members(line_user_id)');
    $pdo->exec("CREATE TABLE IF NOT EXISTS invites (
        id INTEGER PRIMARY KEY,
        group_id INTEGER NOT NULL REFERENCES groups(id),
        token_hash TEXT NOT NULL UNIQUE,
        role TEXT NOT NULL CHECK (role IN ('member', 'leader')),
        max_uses INTEGER NOT NULL CHECK (max_uses >= 1),
        uses INTEGER NOT NULL DEFAULT 0,
        expires_at TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        revoked_at TEXT,
        revoked_by TEXT NOT NULL DEFAULT ''
    )");
    $pdo->exec('CREATE INDEX IF NOT EXISTS idx_invites_group ON invites(group_id, id)');
    $pdo->exec("CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY,
        group_id INTEGER NOT NULL REFERENCES groups(id),
        actor_id TEXT NOT NULL DEFAULT '',
        actor_name TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL,
        target_id TEXT NOT NULL DEFAULT '',
        target_name TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )");
    $pdo->exec('CREATE INDEX IF NOT EXISTS idx_events_group ON events(group_id, id)');
    $pdo->exec("CREATE TABLE IF NOT EXISTS items (
        id INTEGER PRIMARY KEY,
        group_id INTEGER NOT NULL REFERENCES groups(id),
        tool TEXT NOT NULL,
        slug TEXT NOT NULL,
        noun TEXT NOT NULL,
        title TEXT NOT NULL,
        url TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        terms_version TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (tool, slug)
    )");
    $pdo->exec('CREATE INDEX IF NOT EXISTS idx_items_group ON items(group_id, id)');
    $pdo->exec("CREATE TABLE IF NOT EXISTS deleted_groups (
        slug TEXT PRIMARY KEY,
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT '',
        deleted_by TEXT NOT NULL DEFAULT '',
        deleted_at TEXT NOT NULL
    )");
    // 初めの版（2026-12-13 の朝）の groups には terms_version が無い。
    $columns = array_column($pdo->query('PRAGMA table_info(groups)')->fetchAll(), 'name');
    if (!in_array('terms_version', $columns, true)) {
        $pdo->exec("ALTER TABLE groups ADD COLUMN terms_version TEXT NOT NULL DEFAULT ''");
    }
}

/** DB に置く時刻（UTC）。試験では $now（UNIX 時刻）を渡す。 */
function groups_time(?int $now = null, int $plusSeconds = 0): string
{
    return gmdate('Y-m-d H:i:s', ($now ?? time()) + $plusSeconds);
}

/** DB の時刻を日本時間の「2026-12-13 12:29」にする。 */
function groups_jst(?string $utc): string
{
    if ($utc === null || $utc === '') {
        return '';
    }
    try {
        return (new DateTimeImmutable($utc, new DateTimeZone('UTC')))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format('Y-m-d H:i');
    } catch (Exception) {
        return $utc;
    }
}

/** URL に使う ID（英小文字と数字 10 字）。 */
function groups_random_slug(): string
{
    $chars = 'abcdefghijklmnopqrstuvwxyz0123456789';
    $slug = '';
    for ($i = 0; $i < 10; $i++) {
        $slug .= $chars[random_int(0, strlen($chars) - 1)];
    }
    return $slug;
}

function groups_user_id(?array $user): string
{
    return (string)($user['id'] ?? '');
}

function groups_user_name(?array $user): string
{
    return mb_substr(trim((string)($user['name'] ?? '')), 0, 100);
}

function groups_log(PDO $pdo, int $groupId, ?array $actor, string $kind, string $targetId = '', string $targetName = '', string $detail = '', ?int $now = null): void
{
    $pdo->prepare('INSERT INTO events(group_id, actor_id, actor_name, kind, target_id, target_name, detail, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)')
        ->execute([$groupId, groups_user_id($actor), groups_user_name($actor), $kind, $targetId, mb_substr($targetName, 0, 100), mb_substr($detail, 0, 200), groups_time($now)]);
}

/** 書き換えを 1 つのトランザクションにまとめる（BEGIN IMMEDIATE で、確かめてから書くまでに割り込ませない）。 */
function groups_transaction(PDO $pdo, callable $fn): mixed
{
    $pdo->exec('BEGIN IMMEDIATE');
    try {
        $result = $fn();
        $pdo->exec('COMMIT');
        return $result;
    } catch (Throwable $e) {
        $pdo->exec('ROLLBACK');
        throw $e;
    }
}

// ---- グループ ----

function groups_find(PDO $pdo, string $slug): ?array
{
    if (preg_match(GROUPS_SLUG_PATTERN, $slug) !== 1) {
        return null;
    }
    $stmt = $pdo->prepare('SELECT * FROM groups WHERE slug = ?');
    $stmt->execute([$slug]);
    $row = $stmt->fetch();
    return is_array($row) ? $row : null;
}

function groups_find_by_id(PDO $pdo, int $id): ?array
{
    $stmt = $pdo->prepare('SELECT * FROM groups WHERE id = ?');
    $stmt->execute([$id]);
    $row = $stmt->fetch();
    return is_array($row) ? $row : null;
}

function groups_clean_name(string $name): string
{
    $name = trim(preg_replace('/\s+/u', ' ', $name) ?? '');
    if ($name === '') {
        throw new GroupsDenied('グループの名前を入力してください。');
    }
    if (mb_strlen($name) > GROUPS_NAME_MAX) {
        throw new GroupsDenied('グループの名前は ' . GROUPS_NAME_MAX . ' 文字以内で入力してください。');
    }
    return $name;
}

function groups_require_admin(?array $actor): void
{
    if (!$actor || !poster_boards_is_admin($actor)) {
        throw new GroupsDenied('サイト管理者のみ操作できます。');
    }
}

function groups_require_terms(bool $agreed): void
{
    if (!$agreed) {
        throw new GroupsDenied('利用規約の「グループと名簿」への同意が必要です。');
    }
}

/** この人が作った運用中のグループの数（R11 の上限に使う）。 */
function groups_created_count(PDO $pdo, ?array $user): int
{
    $stmt = $pdo->prepare("SELECT COUNT(*) FROM groups WHERE created_by = ? AND status = 'active'");
    $stmt->execute([groups_user_id($user)]);
    return (int)$stmt->fetchColumn();
}

/** 新しいグループの ID。消したグループの ID も使い回さない。 */
function groups_new_slug(PDO $pdo): string
{
    $taken = $pdo->prepare('SELECT 1 FROM groups WHERE slug = ? UNION ALL SELECT 1 FROM deleted_groups WHERE slug = ?');
    do {
        $slug = groups_random_slug();
        $taken->execute([$slug, $slug]);
        $used = $taken->fetchColumn() !== false;
        $taken->closeCursor();
    } while ($used);
    return $slug;
}

/**
 * グループを作る（LINE でログインした人なら誰でも。doc/groups.md 3.4）。作った人が最初の管理者になる。
 * 利用規約に同意していること。サイト管理者でなければ、作った運用中のグループは GROUPS_CREATE_LIMIT まで。
 */
function groups_create(PDO $pdo, string $name, array $actor, bool $agreed, ?int $now = null): array
{
    if (groups_user_id($actor) === '') {
        throw new GroupsDenied('ログインしてください。');
    }
    $name = groups_clean_name($name);
    groups_require_terms($agreed);
    return groups_transaction($pdo, static function () use ($pdo, $name, $actor, $now): array {
        if (!poster_boards_is_admin($actor) && groups_created_count($pdo, $actor) >= GROUPS_CREATE_LIMIT) {
            throw new GroupsDenied('作成できるグループは 1 人 ' . GROUPS_CREATE_LIMIT . ' つまでです（運用中のもの）。使用していないグループを削除してから作成してください。');
        }
        $slug = groups_new_slug($pdo);
        $time = groups_time($now);
        $pdo->prepare("INSERT INTO groups(slug, name, status, created_by, terms_version, created_at, updated_at) VALUES(?, ?, 'active', ?, ?, ?, ?)")
            ->execute([$slug, $name, groups_user_id($actor), GROUPS_TERMS_VERSION, $time, $time]);
        $id = (int)$pdo->lastInsertId();
        $pdo->prepare("INSERT INTO members(group_id, line_user_id, name, state, removed_at, created_at, updated_at) VALUES(?, ?, ?, 'leader', NULL, ?, ?)")
            ->execute([$id, groups_user_id($actor), groups_user_name($actor), $time, $time]);
        groups_log($pdo, $id, $actor, 'group_created', '', '', $name, $now);
        return groups_find_by_id($pdo, $id);
    });
}

/** 名前を変える（管理者かサイト管理者。閉じたグループはサイト管理者だけ）。 */
function groups_rename(PDO $pdo, array $group, array $actor, string $name, ?int $now = null): void
{
    groups_require_manage($pdo, $group, $actor);
    $name = groups_clean_name($name);
    if ($name === $group['name']) {
        return;
    }
    $pdo->prepare('UPDATE groups SET name = ?, updated_at = ? WHERE id = ?')->execute([$name, groups_time($now), (int)$group['id']]);
    groups_log($pdo, (int)$group['id'], $actor, 'group_renamed', '', '', $group['name'] . ' → ' . $name, $now);
}

/**
 * グループを消す（運用中なら管理者かサイト管理者、閉じていればサイト管理者だけ。doc/groups.md 3.4）。元に戻せない。
 * グループのデータ（items）が残っていれば断る。参加・リンク・記録の行を消し、deleted_groups に ID と時刻だけを残す。
 */
function groups_delete(PDO $pdo, array $group, array $actor, bool $confirmed, ?int $now = null): void
{
    if (!$confirmed) {
        throw new GroupsDenied('「元に戻せないことを確認しました」にチェックを入れてください。');
    }
    groups_transaction($pdo, static function () use ($pdo, $group, $actor, $now): void {
        $current = groups_find_by_id($pdo, (int)$group['id']);
        if ($current === null) {
            throw new GroupsDenied('グループが見つかりません（削除済みです）。');
        }
        groups_require_manage($pdo, $current, $actor);
        $items = groups_items($pdo, (int)$current['id']);
        if ($items !== []) {
            $names = array_map(static fn(array $i): string => groups_item_noun($i) . '「' . $i['title'] . '」', $items);
            throw new GroupsDenied('このグループには ' . implode('、', $names) . ' が残っています。先に削除してください。');
        }
        $id = (int)$current['id'];
        foreach (['events', 'invites', 'members'] as $table) {
            $pdo->prepare("DELETE FROM {$table} WHERE group_id = ?")->execute([$id]);
        }
        $pdo->prepare('DELETE FROM groups WHERE id = ?')->execute([$id]);
        $pdo->prepare('INSERT INTO deleted_groups(slug, created_by, created_at, deleted_by, deleted_at) VALUES(?, ?, ?, ?, ?)')
            ->execute([(string)$current['slug'], (string)$current['created_by'], (string)$current['created_at'], groups_user_id($actor), groups_time($now)]);
    });
}

/** 閉じる（サイト管理者だけ）。使えるリンクは全部取り消す（開き直しても戻らない）。 */
function groups_close(PDO $pdo, array $group, array $actor, ?int $now = null): void
{
    groups_require_admin($actor);
    $group = groups_find_by_id($pdo, (int)$group['id']) ?? throw new GroupsDenied('グループが見つかりません。');
    if ($group['status'] === 'closed') {
        return;
    }
    groups_transaction($pdo, static function () use ($pdo, $group, $actor, $now): void {
        $time = groups_time($now);
        $pdo->prepare("UPDATE groups SET status = 'closed', updated_at = ? WHERE id = ?")->execute([$time, (int)$group['id']]);
        $pdo->prepare('UPDATE invites SET revoked_at = ?, revoked_by = ? WHERE group_id = ? AND revoked_at IS NULL AND expires_at > ? AND uses < max_uses')
            ->execute([$time, groups_user_id($actor), (int)$group['id'], $time]);
        groups_log($pdo, (int)$group['id'], $actor, 'group_closed', '', '', '', $now);
    });
}

function groups_reopen(PDO $pdo, array $group, array $actor, ?int $now = null): void
{
    groups_require_admin($actor);
    $group = groups_find_by_id($pdo, (int)$group['id']) ?? throw new GroupsDenied('グループが見つかりません。');
    if ($group['status'] === 'active') {
        return;
    }
    $pdo->prepare("UPDATE groups SET status = 'active', updated_at = ? WHERE id = ?")->execute([groups_time($now), (int)$group['id']]);
    groups_log($pdo, (int)$group['id'], $actor, 'group_reopened', '', '', '', $now);
}

// ---- 役割 ----

function groups_member_row(PDO $pdo, int $groupId, string $lineUserId): ?array
{
    $stmt = $pdo->prepare('SELECT * FROM members WHERE group_id = ? AND line_user_id = ?');
    $stmt->execute([$groupId, $lineUserId]);
    $row = $stmt->fetch();
    return is_array($row) ? $row : null;
}

/** 参加の状態（doc/groups.md 3.1）: 'none'・'member'・'leader'・'removed'。 */
function groups_member_state(PDO $pdo, int $groupId, string $lineUserId): string
{
    $row = $lineUserId === '' ? null : groups_member_row($pdo, $groupId, $lineUserId);
    return $row === null ? 'none' : (string)$row['state'];
}

/**
 * そのグループでのこの人の役割。'admin'（サイト管理者）・'leader'・'member'・'none'（メンバーでない・外された）。
 * ログインしていなければ 'guest'。グループが閉じているかは見ない（groups_can_use などで見る）。
 */
function groups_role(PDO $pdo, array $group, ?array $user): string
{
    if (!$user || groups_user_id($user) === '') {
        return 'guest';
    }
    if (poster_boards_is_admin($user)) {
        return 'admin';
    }
    $state = groups_member_state($pdo, (int)$group['id'], groups_user_id($user));
    return in_array($state, ['member', 'leader'], true) ? $state : 'none';
}

/** グループの画面と道具を使えるか（doc/groups.md 3.5）。閉じたグループはサイト管理者だけ。 */
function groups_can_use(array $group, string $role): bool
{
    return $role === 'admin' || (in_array($role, ['leader', 'member'], true) && $group['status'] === 'active');
}

/** メンバーの出入りと道具の設定ができるか。 */
function groups_can_manage(array $group, string $role): bool
{
    return $role === 'admin' || ($role === 'leader' && $group['status'] === 'active');
}

function groups_require_manage(PDO $pdo, array $group, ?array $actor): string
{
    $role = groups_role($pdo, $group, $actor);
    if (!groups_can_manage($group, $role)) {
        throw new GroupsDenied($group['status'] === 'closed' && $role !== 'admin' ? 'このグループは閉鎖中です。' : 'グループの管理者のみ操作できます。');
    }
    return $role;
}

function groups_leader_count(PDO $pdo, int $groupId): int
{
    $stmt = $pdo->prepare("SELECT COUNT(*) FROM members WHERE group_id = ? AND state = 'leader'");
    $stmt->execute([$groupId]);
    return (int)$stmt->fetchColumn();
}

/** この人のグループの一覧（役割付き）。サイト管理者は全部のグループ。メンバーは運用中のグループだけ。 */
function groups_for_user(PDO $pdo, ?array $user): array
{
    if (!$user || groups_user_id($user) === '') {
        return [];
    }
    if (poster_boards_is_admin($user)) {
        $rows = $pdo->query("SELECT g.*, 'admin' AS role FROM groups g ORDER BY g.status, g.name, g.id")->fetchAll();
    } else {
        $stmt = $pdo->prepare("SELECT g.*, m.state AS role FROM groups g JOIN members m ON m.group_id = g.id
            WHERE m.line_user_id = ? AND m.state IN ('member', 'leader') AND g.status = 'active' ORDER BY g.name, g.id");
        $stmt->execute([groups_user_id($user)]);
        $rows = $stmt->fetchAll();
    }
    return $rows;
}

/** メンバーの一覧（管理者が先）。外された人は出さない。 */
function groups_members(PDO $pdo, int $groupId): array
{
    $stmt = $pdo->prepare("SELECT line_user_id, name, state, created_at FROM members WHERE group_id = ? AND state IN ('leader', 'member')
        ORDER BY CASE state WHEN 'leader' THEN 0 ELSE 1 END, created_at, line_user_id");
    $stmt->execute([$groupId]);
    return $stmt->fetchAll();
}

/** 表示名を今の LINE の表示名に合わせる（グループの画面を開いたとき）。 */
function groups_touch_name(PDO $pdo, array $group, array $user, ?int $now = null): void
{
    $name = groups_user_name($user);
    if ($name === '') {
        return;
    }
    $pdo->prepare("UPDATE members SET name = ?, updated_at = ? WHERE group_id = ? AND line_user_id = ? AND state IN ('member', 'leader') AND name <> ?")
        ->execute([$name, groups_time($now), (int)$group['id'], groups_user_id($user), $name]);
}

// ---- メンバーの出入り（doc/groups.md 3.1） ----

/** 役割を変える（メンバー ⇔ 管理者）。変わったら true。 */
function groups_set_role(PDO $pdo, array $group, array $actor, string $targetId, string $role, ?int $now = null): bool
{
    if (!in_array($role, ['member', 'leader'], true)) {
        throw new GroupsDenied('役割が正しくありません。');
    }
    groups_require_manage($pdo, $group, $actor);
    if ($targetId === groups_user_id($actor)) {
        throw new GroupsDenied('自分の役割は変更できません（参加をやめる場合は「退出」を利用してください）。');
    }
    return groups_transaction($pdo, static function () use ($pdo, $group, $actor, $targetId, $role, $now): bool {
        $row = groups_member_row($pdo, (int)$group['id'], $targetId);
        if ($row === null || !in_array($row['state'], ['member', 'leader'], true)) {
            throw new GroupsDenied('対象の人はこのグループに参加していません。');
        }
        if ($row['state'] === $role) {
            return false;
        }
        if ($row['state'] === 'leader' && groups_leader_count($pdo, (int)$group['id']) <= 1) {
            throw new GroupsDenied('最後の管理者はボランティアに変更できません。先に他の人を管理者にしてください。');
        }
        $pdo->prepare('UPDATE members SET state = ?, updated_at = ? WHERE group_id = ? AND line_user_id = ?')
            ->execute([$role, groups_time($now), (int)$group['id'], $targetId]);
        groups_log($pdo, (int)$group['id'], $actor, 'role_changed', $targetId, (string)$row['name'],
            GROUPS_ROLE_LABELS[$row['state']] . ' → ' . GROUPS_ROLE_LABELS[$role], $now);
        return true;
    });
}

/** 外す。行は消さずに「外された」にし、時刻を残す（外す前に作られたリンクでは戻れない）。 */
function groups_remove_member(PDO $pdo, array $group, array $actor, string $targetId, ?int $now = null): void
{
    groups_require_manage($pdo, $group, $actor);
    if ($targetId === groups_user_id($actor)) {
        throw new GroupsDenied('自分は削除できません（参加をやめる場合は「退出」を利用してください）。');
    }
    groups_transaction($pdo, static function () use ($pdo, $group, $actor, $targetId, $now): void {
        $row = groups_member_row($pdo, (int)$group['id'], $targetId);
        if ($row === null || !in_array($row['state'], ['member', 'leader'], true)) {
            throw new GroupsDenied('対象の人はこのグループに参加していません。');
        }
        if ($row['state'] === 'leader' && groups_leader_count($pdo, (int)$group['id']) <= 1) {
            throw new GroupsDenied('最後の管理者は削除できません。先に他の人を管理者にしてください。');
        }
        $time = groups_time($now);
        $pdo->prepare("UPDATE members SET state = 'removed', removed_at = ?, updated_at = ? WHERE group_id = ? AND line_user_id = ?")
            ->execute([$time, $time, (int)$group['id'], $targetId]);
        groups_log($pdo, (int)$group['id'], $actor, 'removed', $targetId, (string)$row['name'], GROUPS_ROLE_LABELS[$row['state']], $now);
    });
}

/** 自分で抜ける。行を消す（状態「なし」に戻り、使えるリンクがあればまた入れる）。 */
function groups_leave(PDO $pdo, array $group, array $user, ?int $now = null): void
{
    if ($group['status'] !== 'active') {
        throw new GroupsDenied('このグループは閉鎖中です。');
    }
    groups_transaction($pdo, static function () use ($pdo, $group, $user, $now): void {
        $row = groups_member_row($pdo, (int)$group['id'], groups_user_id($user));
        if ($row === null || !in_array($row['state'], ['member', 'leader'], true)) {
            throw new GroupsDenied('このグループに参加していません。');
        }
        if ($row['state'] === 'leader' && groups_leader_count($pdo, (int)$group['id']) <= 1) {
            throw new GroupsDenied('最後の管理者は退出できません。先に他の人を管理者にしてください。');
        }
        $pdo->prepare('DELETE FROM members WHERE group_id = ? AND line_user_id = ?')->execute([(int)$group['id'], groups_user_id($user)]);
        groups_log($pdo, (int)$group['id'], $user, 'left', groups_user_id($user), groups_user_name($user), GROUPS_ROLE_LABELS[$row['state']], $now);
    });
}

// ---- 招待リンク（doc/groups.md 2.3・3.2・3.3） ----

function groups_token_hash(string $token): string
{
    return hash('sha256', $token);
}

function groups_token_valid(string $token): bool
{
    return preg_match('/^[A-Za-z0-9_-]{43}$/', $token) === 1;
}

/**
 * 招待リンクを作る（管理者かサイト管理者）。鍵（リンクの t=）を返す。鍵は DB に置かないので、ここでしか分からない。
 * 管理者の招待は 1 人だけに固定する。
 * @return array{id: int, token: string, role: string, max_uses: int, expires_at: string}
 */
function groups_create_invite(PDO $pdo, array $group, array $actor, string $role, int $ttlHours = GROUPS_INVITE_DEFAULT_TTL, int $maxUses = GROUPS_INVITE_DEFAULT_USES, ?int $now = null): array
{
    if (!in_array($role, ['member', 'leader'], true)) {
        throw new GroupsDenied('役割が正しくありません。');
    }
    if (!array_key_exists($ttlHours, GROUPS_INVITE_TTLS)) {
        throw new GroupsDenied('期限が正しくありません。');
    }
    if (!in_array($maxUses, GROUPS_INVITE_USES, true)) {
        throw new GroupsDenied('利用できる人数が正しくありません。');
    }
    groups_require_manage($pdo, $group, $actor);
    if ($group['status'] !== 'active') {
        throw new GroupsDenied('このグループは閉鎖中です。');
    }
    if ($role === 'leader') {
        $maxUses = 1;
    }
    $token = rtrim(strtr(base64_encode(random_bytes(32)), '+/', '-_'), '=');
    $expires = groups_time($now, $ttlHours * 3600);
    $pdo->prepare('INSERT INTO invites(group_id, token_hash, role, max_uses, uses, expires_at, created_by, created_at) VALUES(?, ?, ?, ?, 0, ?, ?, ?)')
        ->execute([(int)$group['id'], groups_token_hash($token), $role, $maxUses, $expires, groups_user_id($actor), groups_time($now)]);
    $id = (int)$pdo->lastInsertId();
    groups_log($pdo, (int)$group['id'], $actor, 'invite_created', (string)$id, '',
        GROUPS_ROLE_LABELS[$role] . '・' . $maxUses . ' 人・' . GROUPS_INVITE_TTLS[$ttlHours], $now);
    return ['id' => $id, 'token' => $token, 'role' => $role, 'max_uses' => $maxUses, 'expires_at' => $expires];
}

/** 招待リンクの状態（doc/groups.md 3.2）: 'active'・'used_up'・'expired'・'revoked'。重なったら 取り消し＞期限切れ＞使い切り。 */
function groups_invite_state(array $invite, ?int $now = null): string
{
    if (($invite['revoked_at'] ?? null) !== null && $invite['revoked_at'] !== '') {
        return 'revoked';
    }
    if ((string)$invite['expires_at'] <= groups_time($now)) {
        return 'expired';
    }
    if ((int)$invite['uses'] >= (int)$invite['max_uses']) {
        return 'used_up';
    }
    return 'active';
}

const GROUPS_INVITE_STATE_LABELS = ['active' => '有効', 'used_up' => '人数の上限に到達', 'expired' => '期限切れ', 'revoked' => '取り消し済み'];

/** グループの招待リンクの一覧（新しい順、状態付き）。 */
function groups_invites(PDO $pdo, int $groupId, ?int $now = null, int $limit = 50): array
{
    $stmt = $pdo->prepare('SELECT id, role, max_uses, uses, expires_at, created_by, created_at, revoked_at FROM invites WHERE group_id = ? ORDER BY id DESC LIMIT ' . max(1, $limit));
    $stmt->execute([$groupId]);
    $rows = $stmt->fetchAll();
    foreach ($rows as &$row) {
        $row['state'] = groups_invite_state($row, $now);
    }
    return $rows;
}

function groups_revoke_invite(PDO $pdo, array $group, array $actor, int $inviteId, ?int $now = null): void
{
    groups_require_manage($pdo, $group, $actor);
    $stmt = $pdo->prepare('SELECT * FROM invites WHERE id = ? AND group_id = ?');
    $stmt->execute([$inviteId, (int)$group['id']]);
    $invite = $stmt->fetch();
    if (!is_array($invite)) {
        throw new GroupsDenied('該当するリンクがありません。');
    }
    if (groups_invite_state($invite, $now) === 'revoked') {
        return;
    }
    $pdo->prepare('UPDATE invites SET revoked_at = ?, revoked_by = ? WHERE id = ?')->execute([groups_time($now), groups_user_id($actor), $inviteId]);
    groups_log($pdo, (int)$group['id'], $actor, 'invite_revoked', (string)$inviteId, '', '', $now);
}

/**
 * 招待リンクで入れるかを確かめる（doc/groups.md 2.3 の 1〜5 と 3.1 の表）。入れないときは理由付きで GroupsDenied。
 * outcome は 'join'（新しく入る）・'promote'（管理者に上がる）・'already'（何も変わらない）。
 * @return array{invite: array, group: array, current: string, outcome: string}
 */
function groups_check_invite(PDO $pdo, string $token, array $user, ?int $now = null): array
{
    $notFound = 'このリンクは無効です（一部が欠けているか、再作成されたか、グループが削除されています）。管理者から新しいリンクを受け取ってください。';
    if (!groups_token_valid($token)) {
        throw new GroupsDenied($notFound);
    }
    $stmt = $pdo->prepare('SELECT * FROM invites WHERE token_hash = ?');
    $stmt->execute([groups_token_hash($token)]);
    $invite = $stmt->fetch();
    if (!is_array($invite)) {
        throw new GroupsDenied($notFound);
    }
    $group = groups_find_by_id($pdo, (int)$invite['group_id']);
    if ($group === null) {
        throw new GroupsDenied($notFound);
    }
    if ($group['status'] !== 'active') {
        throw new GroupsDenied('「' . $group['name'] . '」は閉鎖中です。');
    }
    $current = groups_member_state($pdo, (int)$group['id'], groups_user_id($user));
    $outcome = match (true) {
        $current === 'leader', $current === 'member' && $invite['role'] === 'member' => 'already',
        $current === 'member' => 'promote',
        default => 'join',
    };
    if ($outcome === 'already') {
        // 何も変わらないので、リンクの状態は問わない（古いリンクを開いたメンバーにも「すでに入っています」と出す）。
        return ['invite' => $invite, 'group' => $group, 'current' => $current, 'outcome' => $outcome];
    }
    $state = groups_invite_state($invite, $now);
    if ($state === 'revoked') {
        throw new GroupsDenied('このリンクは取り消されました。管理者から新しいリンクを受け取ってください。');
    }
    if ($state === 'expired') {
        throw new GroupsDenied('このリンクは期限が切れました。管理者から新しいリンクを受け取ってください。');
    }
    if ($state === 'used_up') {
        throw new GroupsDenied('このリンクは利用人数の上限に達しました。管理者から新しいリンクを受け取ってください。');
    }
    $creator = ['id' => (string)$invite['created_by']];
    if (!poster_boards_is_admin($creator) && groups_member_state($pdo, (int)$group['id'], (string)$invite['created_by']) !== 'leader') {
        throw new GroupsDenied('このリンクの作成者が管理者ではなくなったため、利用できません。管理者から新しいリンクを受け取ってください。');
    }
    if ($current === 'removed') {
        $row = groups_member_row($pdo, (int)$group['id'], groups_user_id($user));
        if ($row !== null && (string)$invite['created_at'] <= (string)$row['removed_at']) {
            throw new GroupsDenied('このリンクでは参加できません。管理者から新しいリンクを受け取ってください。');
        }
    }
    return ['invite' => $invite, 'group' => $group, 'current' => $current, 'outcome' => $outcome];
}

/**
 * 招待リンクで入る。確かめ直しと書き込みを 1 つのトランザクションでする（1 人だけのリンクを 2 人が同時に使っても 1 人だけ）。
 * @return array{invite: array, group: array, current: string, outcome: string}
 */
function groups_accept_invite(PDO $pdo, string $token, array $user, ?int $now = null): array
{
    if (groups_user_id($user) === '') {
        throw new GroupsDenied('ログインしてください。');
    }
    return groups_transaction($pdo, static function () use ($pdo, $token, $user, $now): array {
        $check = groups_check_invite($pdo, $token, $user, $now);
        if ($check['outcome'] === 'already') {
            return $check;
        }
        $groupId = (int)$check['group']['id'];
        $role = (string)$check['invite']['role'];
        $time = groups_time($now);
        $pdo->prepare("INSERT INTO members(group_id, line_user_id, name, state, removed_at, created_at, updated_at) VALUES(?, ?, ?, ?, NULL, ?, ?)
            ON CONFLICT(group_id, line_user_id) DO UPDATE SET state = excluded.state, removed_at = NULL,
                name = CASE WHEN excluded.name <> '' THEN excluded.name ELSE members.name END, updated_at = excluded.updated_at")
            ->execute([$groupId, groups_user_id($user), groups_user_name($user), $role, $time, $time]);
        $pdo->prepare('UPDATE invites SET uses = uses + 1 WHERE id = ?')->execute([(int)$check['invite']['id']]);
        groups_log($pdo, $groupId, $user, $check['outcome'] === 'promote' ? 'promoted' : 'joined', groups_user_id($user), groups_user_name($user),
            GROUPS_ROLE_LABELS[$role] . '（リンク ' . (int)$check['invite']['id'] . '）', $now);
        return $check;
    });
}

// ---- グループのデータ（道具が登録する。doc/groups.md 2.5・3.6） ----

/**
 * 道具の決まり。key は道具の名前（items.tool）、noun は画面の言葉、url は開く URL の頭（後ろに ID を付ける）、
 * limit は 1 グループに作れる数（サイト管理者は上限なし）。
 * @param array{key: string, noun: string, url: string, limit: int} $tool
 */
function groups_item_title(string $title, array $tool): string
{
    $title = trim(preg_replace('/\s+/u', ' ', $title) ?? '');
    if ($title === '' || mb_strlen($title) > GROUPS_NAME_MAX) {
        throw new GroupsDenied($tool['noun'] . 'の名前を ' . GROUPS_NAME_MAX . ' 文字以内で入力してください。');
    }
    return $title;
}

/** グループのデータの一覧（作った順）。$tool を渡せばその道具のものだけ。 */
function groups_items(PDO $pdo, int $groupId, ?string $tool = null): array
{
    $sql = 'SELECT * FROM items WHERE group_id = ?' . ($tool !== null ? ' AND tool = ?' : '') . ' ORDER BY created_at, id';
    $stmt = $pdo->prepare($sql);
    $stmt->execute($tool !== null ? [$groupId, $tool] : [$groupId]);
    return $stmt->fetchAll();
}

function groups_item_find(PDO $pdo, string $tool, string $slug): ?array
{
    $stmt = $pdo->prepare('SELECT * FROM items WHERE tool = ? AND slug = ?');
    $stmt->execute([$tool, $slug]);
    $row = $stmt->fetch();
    return is_array($row) ? $row : null;
}

/**
 * グループのデータを作る（管理者かサイト管理者。グループが運用中、利用規約に同意、サイト管理者でなければ $tool['limit'] まで）。
 * $init（ID を受け取る）で道具の側の置き場所を作る。$init が失敗したら登録もしない。ID を返す。
 * 確かめから登録までをグループの DB のトランザクションの中でする（グループを消すのと同時でも、どちらか一方だけが通る）。
 */
function groups_item_create(PDO $pdo, array $group, array $actor, array $tool, string $title, bool $agreed, callable $init, ?int $now = null): string
{
    $title = groups_item_title($title, $tool);
    groups_require_terms($agreed);
    return groups_transaction($pdo, static function () use ($pdo, $group, $actor, $tool, $title, $init, $now): string {
        $current = groups_find_by_id($pdo, (int)$group['id']);
        if ($current === null) {
            throw new GroupsDenied('グループが見つかりません（削除された可能性があります）。');
        }
        $role = groups_require_manage($pdo, $current, $actor);
        if ($current['status'] !== 'active') {
            throw new GroupsDenied('このグループは閉鎖中です。');
        }
        if ($role !== 'admin' && count(groups_items($pdo, (int)$current['id'], $tool['key'])) >= $tool['limit']) {
            throw new GroupsDenied($tool['noun'] . 'は 1 グループ ' . $tool['limit'] . ' ' . ($tool['counter'] ?? 'つ') . 'までです。使用していない' . $tool['noun'] . 'を削除してから作成してください。');
        }
        $taken = $pdo->prepare('SELECT 1 FROM items WHERE tool = ? AND slug = ?');
        do {
            $slug = groups_random_slug();
            $taken->execute([$tool['key'], $slug]);
            $used = $taken->fetchColumn() !== false;
            $taken->closeCursor();
        } while ($used);
        $time = groups_time($now);
        $pdo->prepare('INSERT INTO items(group_id, tool, slug, noun, title, url, created_by, terms_version, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)')
            ->execute([(int)$current['id'], $tool['key'], $slug, $tool['noun'], $title, $tool['url'] . $slug, groups_user_id($actor), GROUPS_TERMS_VERSION, $time, $time]);
        groups_log($pdo, (int)$current['id'], $actor, 'item_created', $slug, '', $tool['noun'] . '「' . $title . '」', $now);
        $init($slug);
        return $slug;
    });
}

/** グループのデータの名前を変える（管理者かサイト管理者）。 */
function groups_item_rename(PDO $pdo, array $group, array $actor, array $tool, string $slug, string $title, ?int $now = null): void
{
    groups_require_manage($pdo, $group, $actor);
    $title = groups_item_title($title, $tool);
    $item = groups_item_find($pdo, $tool['key'], $slug);
    if ($item === null || (int)$item['group_id'] !== (int)$group['id']) {
        throw new GroupsDenied($tool['noun'] . 'が見つかりません。');
    }
    if ($item['title'] === $title) {
        return;
    }
    $pdo->prepare('UPDATE items SET title = ?, updated_at = ? WHERE id = ?')->execute([$title, groups_time($now), (int)$item['id']]);
    groups_log($pdo, (int)$group['id'], $actor, 'item_renamed', $slug, '', $tool['noun'] . '「' . $item['title'] . '」→「' . $title . '」', $now);
}

/**
 * グループのデータを消す（管理者かサイト管理者）。元に戻せない。$cleanup（ID を受け取る）で道具の側の中身を消す。
 * $cleanup が失敗したら登録も消さない（トランザクションを戻す）。
 */
function groups_item_delete(PDO $pdo, array $group, array $actor, array $tool, string $slug, bool $confirmed, callable $cleanup, ?int $now = null): void
{
    if (!$confirmed) {
        throw new GroupsDenied('「元に戻せないことを確認しました」にチェックを入れてください。');
    }
    groups_transaction($pdo, static function () use ($pdo, $group, $actor, $tool, $slug, $cleanup, $now): void {
        $current = groups_find_by_id($pdo, (int)$group['id']);
        if ($current === null) {
            throw new GroupsDenied('グループが見つかりません。');
        }
        groups_require_manage($pdo, $current, $actor);
        $item = groups_item_find($pdo, $tool['key'], $slug);
        if ($item === null || (int)$item['group_id'] !== (int)$current['id']) {
            throw new GroupsDenied($tool['noun'] . 'が見つかりません（削除済みです）。');
        }
        $pdo->prepare('DELETE FROM items WHERE id = ?')->execute([(int)$item['id']]);
        groups_log($pdo, (int)$current['id'], $actor, 'item_deleted', $slug, '', $tool['noun'] . '「' . $item['title'] . '」', $now);
        $cleanup($slug);
    });
}

/**
 * この人が開けるデータ（グループの名前と役割付き）。サイト管理者は全部。グループごとに並べる。
 * @return list<array>
 */
function groups_items_for_user(PDO $pdo, ?array $user, string $tool): array
{
    $list = [];
    foreach (groups_for_user($pdo, $user) as $g) {
        foreach (groups_items($pdo, (int)$g['id'], $tool) as $item) {
            $list[] = $item + [
                'group_slug' => (string)$g['slug'],
                'group_name' => (string)$g['name'],
                'group_status' => (string)$g['status'],
                'role' => (string)$g['role'],
                'can_manage' => groups_can_manage($g, (string)$g['role']),
            ];
        }
    }
    return $list;
}

// ---- 記録 ----

/**
 * 道具の DB を読むだけで開く（利用状況の数え上げ用。表を作ったり直したりしない）。
 */
function groups_open_readonly(string $path): PDO
{
    if (!is_file($path)) {
        throw new RuntimeException('データのファイルがありません');
    }
    $pdo = new PDO('sqlite:' . $path, null, null, [
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
        PDO::SQLITE_ATTR_OPEN_FLAGS => PDO::SQLITE_OPEN_READONLY,
    ]);
    $pdo->exec('PRAGMA busy_timeout = 2000');
    return $pdo;
}

/**
 * グループごとの人数とデータの登録（サイト管理者の利用状況。doc/groups.md 2.9）。入っている人の名前や ID は返さない。
 * @return array{people: int, groups: list<array<string, mixed>>}
 */
function groups_usage(PDO $pdo): array
{
    $groups = [];
    foreach ($pdo->query("SELECT g.id, g.slug, g.name, g.status, g.created_at,
            (SELECT COUNT(*) FROM members m WHERE m.group_id = g.id AND m.state = 'leader') AS leaders,
            (SELECT COUNT(*) FROM members m WHERE m.group_id = g.id AND m.state = 'member') AS members
        FROM groups g ORDER BY g.id") as $row) {
        $groups[(int)$row['id']] = ['slug' => (string)$row['slug'], 'name' => (string)$row['name'], 'status' => (string)$row['status'],
            'created_at' => (string)$row['created_at'], 'leaders' => (int)$row['leaders'], 'members' => (int)$row['members'], 'items' => []];
    }
    foreach ($pdo->query('SELECT group_id, tool, slug, title FROM items ORDER BY id') as $row) {
        if (isset($groups[(int)$row['group_id']])) {
            $groups[(int)$row['group_id']]['items'][] = ['tool' => (string)$row['tool'], 'slug' => (string)$row['slug'], 'title' => (string)$row['title']];
        }
    }
    return [
        'people' => (int)$pdo->query("SELECT COUNT(DISTINCT line_user_id) FROM members WHERE state IN ('leader', 'member')")->fetchColumn(),
        'groups' => array_values($groups),
    ];
}

const GROUPS_EVENT_LABELS = [
    'group_created' => 'グループを作成',
    'group_renamed' => '名前を変更',
    'group_closed' => 'グループを閉鎖',
    'group_reopened' => 'グループを再開',
    'invite_created' => '招待リンクを作成',
    'invite_revoked' => '招待リンクを取り消し',
    'joined' => '参加',
    'promoted' => '管理者に変更',
    'role_changed' => '役割を変更',
    'removed' => '参加者を削除',
    'left' => '退出',
    'item_created' => '作成',
    'item_renamed' => '名前を変更',
    'item_deleted' => '削除',
];

function groups_events(PDO $pdo, int $groupId, int $limit = 100): array
{
    $stmt = $pdo->prepare('SELECT * FROM events WHERE group_id = ? ORDER BY id DESC LIMIT ' . max(1, $limit));
    $stmt->execute([$groupId]);
    return $stmt->fetchAll();
}

// ---- 画面の共通 ----

/** 画面の操作（POST）に付ける合言葉。セッションごとに 1 つ。 */
function groups_csrf_token(): string
{
    if (!is_string($_SESSION['groups_csrf'] ?? null) || strlen((string)$_SESSION['groups_csrf']) < 32) {
        $_SESSION['groups_csrf'] = bin2hex(random_bytes(16));
    }
    return (string)$_SESSION['groups_csrf'];
}

function groups_check_csrf(mixed $token): bool
{
    $expected = $_SESSION['groups_csrf'] ?? null;
    return is_string($expected) && is_string($token) && $token !== '' && hash_equals($expected, $token);
}

/** メンバーの名前と招待リンクを扱うので、保存させず、検索に載せず、リンクを外のサイトへ渡さない。 */
function groups_private_headers(): void
{
    header('Cache-Control: private, no-store');
    header('X-Robots-Tag: noindex, nofollow, noarchive');
    header('Referrer-Policy: same-origin');
    header('X-Content-Type-Options: nosniff');
}

/** ログインのあとに戻ってよい道（callback.php が使う）。 */
function groups_is_return_path(string $path): bool
{
    return preg_match('#^/groups/(?:join\.php|\?g=[a-z0-9]{10})?$#', $path) === 1;
}

/** LINE のアプリの中のブラウザなら、外のブラウザで開き直させる（クッキーが別になるので、ログインの前にする）。 */
function groups_redirect_out_of_line_app(): void
{
    $ua = (string)($_SERVER['HTTP_USER_AGENT'] ?? '');
    if (preg_match('#\bLine/#i', $ua) !== 1 || ($_GET['openExternalBrowser'] ?? '') === '1') {
        return;
    }
    $uri = (string)($_SERVER['REQUEST_URI'] ?? '/');
    header('Location: ' . $uri . (str_contains($uri, '?') ? '&' : '?') . 'openExternalBrowser=1', true, 302);
    exit;
}
