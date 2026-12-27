<?php
declare(strict_types=1);

// ポスター貼りツールの記録（グループごとの状態と履歴。2026-12-17 に「掲示場の記録」から名前を改めた）。仕様と状態遷移は doc/groups.md 2.8・3.5〜3.7。
//
// - 記録はグループのデータ（items、tool = boards）として登録する。中身は data/boards/records/<記録>/tasks.sqlite で、
//   表は共有の記録の tasks.sqlite と同じ（task_status・status_history）。meta に自治体を置く。
// - URL に ?r=<記録> があればグループの記録、無ければ共有の記録（今までどおり）。
// - 掲示場の一覧（位置など）はどの記録も同じ boards.sqlite を使う。

require_once __DIR__ . '/runtime.php';
require_once dirname(__DIR__, 2) . '/groups/php/groups.php';

const BOARDS_RECORD_LIMIT = 20;
const BOARDS_RECORD_NOTE_MAX = 40;

function boards_records_dir(): string
{
    $override = getenv('MIYABE_BOARDS_RECORDS_DIR');
    return rtrim(is_string($override) && $override !== '' ? $override : data_path('boards/records'), '/\\');
}

function boards_record_db_path(string $record): string
{
    return boards_records_dir() . DIRECTORY_SEPARATOR . $record . DIRECTORY_SEPARATOR . 'tasks.sqlite';
}

/** グループのデータとしての道具の決まり。url は自治体ごとに違うので、作るときに組む。 */
function boards_record_tool(string $municipalitySlug = ''): array
{
    $public = $municipalitySlug !== '' ? municipality_public_slug($municipalitySlug) : '';
    return ['key' => 'boards', 'noun' => GROUPS_ITEM_NOUNS['boards'], 'url' => '/boards/' . $public . '/?r=', 'limit' => BOARDS_RECORD_LIMIT, 'counter' => '件'];
}

/** URL の ?r=（POST の JSON では record）。形が違えば ''（共有の記録として扱わず、gate が断る）。 */
function boards_record_param(mixed $value): ?string
{
    if ($value === null || $value === '') {
        return null;
    }
    return is_string($value) && preg_match(GROUPS_SLUG_PATTERN, $value) === 1 ? $value : '';
}

/** 記録を作れる自治体（掲示場の一覧がある）。slug => 名前。 */
function boards_record_municipalities(): array
{
    $out = [];
    foreach (poster_boards_municipality_switcher_items() as $item) {
        if ($item['enabled']) {
            $out[$item['slug']] = $item['name'];
        }
    }
    return $out;
}

/** 記録の DB を作る（表は共有の tasks.sqlite と同じ）。 */
function boards_record_init_db(string $path, string $municipalitySlug): void
{
    // 表・索引・履歴のトリガーは共有の記録と同じ定義（tools/schema/tasks.sql）から作る。ずれると履歴が残らない。
    $schema = file_get_contents(dirname(__DIR__) . '/tools/schema/tasks.sql');
    if ($schema === false) {
        throw new RuntimeException('ポスター貼りツールの記録の定義を読めませんでした。');
    }
    $pdo = new PDO('sqlite:' . $path, null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $pdo->exec($schema);
    $pdo->exec('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)');
    $pdo->prepare('INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)')->execute(['municipality', $municipalitySlug]);
    $pdo = null;
    @chmod($path, 0660);
}

/** 記録の自治体（meta）。読めなければ ''。 */
function boards_record_municipality(string $record): string
{
    $path = boards_record_db_path($record);
    if (!is_file($path)) {
        return '';
    }
    $pdo = new PDO('sqlite:' . $path, null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $value = $pdo->query("SELECT value FROM meta WHERE key = 'municipality'")->fetchColumn();
    $pdo = null;
    return is_string($value) ? $value : '';
}

/**
 * 記録を作る（管理者・サイト管理者。グループが運用中、サイト管理者でなければ 1 グループ 20 まで）。
 * 規約への同意はあらためて求めない（doc/groups.md 3.6。個人情報が入らないため）。
 */
function boards_record_create(PDO $groupsPdo, array $group, array $actor, string $municipalitySlug, string $note, ?array $choices = null): string
{
    $slug = resolve_municipality_slug($municipalitySlug);
    $choices ??= boards_record_municipalities(); // 試験では選べる自治体を渡す（掲示場の一覧は git に無い）
    if ($slug === '' || !isset($choices[$slug])) {
        throw new GroupsDenied('掲示場の一覧がある自治体を選択してください。');
    }
    $note = trim(preg_replace('/\s+/u', ' ', $note) ?? '');
    if (mb_strlen($note) > BOARDS_RECORD_NOTE_MAX) {
        throw new GroupsDenied('備考は ' . BOARDS_RECORD_NOTE_MAX . ' 文字以内で入力してください。');
    }
    $title = $choices[$slug] . ($note !== '' ? ' ' . $note : '');
    return groups_item_create($groupsPdo, $group, $actor, boards_record_tool($slug), $title, true, static function (string $record) use ($slug): void {
        $dir = dirname(boards_record_db_path($record));
        if (is_dir($dir)) {
            throw new RuntimeException('記録の保存先がすでにあります。');
        }
        if (!@mkdir($dir, 02770, true) && !is_dir($dir)) {
            throw new RuntimeException('記録の保存先を作成できませんでした。');
        }
        boards_record_init_db(boards_record_db_path($record), $slug);
    });
}

/** 記録を消す（管理者・サイト管理者。登録と置き場所を消す。置き場所を消せなければ登録も残す）。 */
function boards_record_delete(PDO $groupsPdo, array $group, array $actor, string $record, bool $confirmed): void
{
    groups_item_delete($groupsPdo, $group, $actor, boards_record_tool(), $record, $confirmed, static function () use ($record): void {
        $dir = dirname(boards_record_db_path($record));
        if (!is_dir($dir)) {
            return;
        }
        foreach (scandir($dir) ?: [] as $name) {
            if ($name !== '.' && $name !== '..' && !@unlink($dir . DIRECTORY_SEPARATOR . $name)) {
                throw new RuntimeException('記録のファイルを削除できませんでした。');
            }
        }
        if (!@rmdir($dir)) {
            throw new RuntimeException('記録の保存場所を削除できませんでした。');
        }
    });
}

/** 自分が使える記録（グループの名前・役割・管理者か付き）。 */
function boards_records_for_user(PDO $groupsPdo, ?array $user): array
{
    return groups_items_for_user($groupsPdo, $user, 'boards');
}

final class BoardsRecordDenied extends RuntimeException
{
    public function __construct(string $message, public readonly int $status)
    {
        parent::__construct($message);
    }
}

/**
 * 記録を開いてよいか（doc/groups.md 3.5）。だめなら BoardsRecordDenied（文と HTTP の番号）。
 * @return array{record: string, item: array, group: array, role: string, user: array, can_manage: bool, tasks_path: string, municipality: string}
 */
function boards_record_resolve(PDO $groupsPdo, string $record, string $municipalitySlug, ?array $user): array
{
    if (preg_match(GROUPS_SLUG_PATTERN, $record) !== 1) {
        throw new BoardsRecordDenied('記録が見つかりません。', 404);
    }
    if (!$user || groups_user_id($user) === '') {
        throw new BoardsRecordDenied('ログインしてください。', 401);
    }
    $item = groups_item_find($groupsPdo, 'boards', $record);
    $group = $item !== null ? groups_find_by_id($groupsPdo, (int)$item['group_id']) : null;
    if ($item === null || $group === null) {
        throw new BoardsRecordDenied('記録が見つかりません（削除された可能性があります）。', 404);
    }
    $role = groups_role($groupsPdo, $group, $user);
    if (!groups_can_use($group, $role)) {
        throw new BoardsRecordDenied($group['status'] === 'closed' && in_array($role, ['leader', 'member'], true)
            ? 'この記録のグループは閉鎖中です。'
            : 'この記録を利用できるのは、グループの参加者のみです。参加するには、管理者から招待リンクを受け取ってください。', 403);
    }
    $municipality = boards_record_municipality($record);
    if ($municipality === '' || $municipality !== resolve_municipality_slug($municipalitySlug)) {
        throw new BoardsRecordDenied('記録が見つかりません（自治体の指定が異なります）。', 404);
    }
    return [
        'record' => $record, 'item' => $item, 'group' => $group, 'role' => $role, 'user' => $user,
        'can_manage' => groups_can_manage($group, $role), 'tasks_path' => boards_record_db_path($record), 'municipality' => $municipality,
    ];
}

/**
 * ?r= があるときの入口（画面と API）。r が無ければ null（共有の記録）。
 * $page なら画面（ログインしていなければログインへ回して戻す・文で断る）、そうでなければ API（JSON で断る）。
 * @return null|array{record: string, item: array, group: array, role: string, user: array, can_manage: bool, tasks_path: string, municipality: string}
 */
function boards_record_gate(mixed $recordParam, string $municipalitySlug, bool $page, string $returnPath = ''): ?array
{
    $record = boards_record_param($recordParam);
    if ($record === null) {
        return null;
    }
    boards_private_headers();
    $user = poster_boards_current_user();
    try {
        if ($page && !$user && $record !== '') {
            $_SESSION['login_return_path'] = $returnPath;
            header('Location: /line/login.php');
            exit;
        }
        return boards_record_resolve(groups_open(), $record, $municipalitySlug, $user);
    } catch (BoardsRecordDenied $e) {
        $message = $e->getMessage();
        $status = $e->status;
    } catch (Throwable $e) {
        error_log('boards record gate failed: ' . $e->getMessage());
        $message = '記録を読み込めませんでした。';
        $status = 500;
    }
    http_response_code($status);
    if ($page) {
        header('Content-Type: text/html; charset=UTF-8');
        echo '<!DOCTYPE html><html lang="ja"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow"><title>ポスター貼りツール</title></head>'
            . '<body style="font-family:sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem;line-height:1.7"><p>'
            . htmlspecialchars($message, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8')
            . '</p><p><a href="/boards/records.php">ポスター貼りツールの記録の一覧</a>　<a href="/groups/">グループ</a></p></body></html>';
    } else {
        header('Content-Type: application/json; charset=UTF-8');
        echo json_encode(['error' => $message], JSON_UNESCAPED_UNICODE);
    }
    exit;
}

function boards_private_headers(): void
{
    if (headers_sent()) {
        return;
    }
    header('Cache-Control: private, no-store');
    header('X-Robots-Tag: noindex, nofollow, noarchive');
    header('Referrer-Policy: same-origin');
}

/** ログインのあとに戻ってよい道（callback.php と同じ形）。 */
function boards_is_return_path(string $path): bool
{
    return preg_match('#^/boards/(?:records\.php|[a-z0-9_-]+/\?r=[a-z0-9]{10})$#', $path) === 1;
}

/** 今の人の掲示場のユーザー id（users.sqlite）。ログインしていない・まだ居なければ null。 */
function boards_current_user_db_id(PDO $pdoWithUsers): ?int
{
    $user = poster_boards_current_user();
    $lineId = (string)($user['id'] ?? '');
    if ($lineId === '') {
        return null;
    }
    try {
        $stmt = $pdoWithUsers->prepare('SELECT id FROM users.users WHERE line_user_id = ?');
        $stmt->execute([$lineId]);
        $id = $stmt->fetchColumn();
    } catch (Throwable) {
        return null;
    }
    return $id === false ? null : (int)$id;
}

/**
 * ポスター貼りの記録（グループの記録か共有の記録）の使われ方（サイト管理者の利用状況。doc/groups.md 2.9）。
 * 数と日時だけを返す。どこに貼ったか・状態の内訳は返さない（陣営の動きが分かるため）。
 * 掲示場に初めて付けた状態は履歴に残らないので、回数でなく「記録した掲示場の数」を task_status の更新日時で数える。
 * people は記録した人を記録をまたいで数えるための番号（users.sqlite の id）で、画面には出さない。
 * @return array{total: int, touched: int, week: int, month: int, people: list<string>, last: ?string}
 */
function boards_record_usage(string $municipalitySlug, string $tasksPath, string $weekAgo, string $monthAgo): array
{
    $pdo = groups_open_readonly($tasksPath);
    $count = $pdo->prepare('SELECT COUNT(*) FROM task_status WHERE updated_at >= ?');
    $since = static function (string $time) use ($count): int {
        $count->execute([$time]);
        return (int)$count->fetchColumn();
    };
    $people = $pdo->prepare('SELECT updated_by FROM task_status WHERE updated_at >= ? UNION SELECT user_id FROM status_history WHERE created_at >= ?');
    $people->execute([$monthAgo, $monthAgo]);
    $last = $pdo->query('SELECT MAX(t) FROM (SELECT MAX(updated_at) AS t FROM task_status UNION ALL SELECT MAX(created_at) FROM status_history)')->fetchColumn();
    return [
        'total' => boards_usage_total($municipalitySlug),
        'touched' => $since(''), 'week' => $since($weekAgo), 'month' => $since($monthAgo),
        'people' => array_map('strval', $people->fetchAll(PDO::FETCH_COLUMN)),
        'last' => is_string($last) && $last !== '' ? $last : null,
    ];
}

/** 自治体の掲示場の数。一覧が無ければ 0。 */
function boards_usage_total(string $municipalitySlug): int
{
    $path = (string)(poster_boards_municipality_feature($municipalitySlug)['db_path'] ?? '');
    return $path !== '' && is_file($path) ? (int)groups_open_readonly($path)->query('SELECT COUNT(*) FROM boards')->fetchColumn() : 0;
}

/** LINE でログインしたことのある人の数と、$since からあとに初めてログインした人の数。 */
function boards_login_usage(string $since): array
{
    $pdo = groups_open_readonly(poster_boards_users_db_path());
    $new = $pdo->prepare('SELECT COUNT(*) FROM users WHERE created_at >= ?');
    $new->execute([$since]);
    return ['total' => (int)$pdo->query('SELECT COUNT(*) FROM users')->fetchColumn(), 'new' => (int)$new->fetchColumn()];
}
