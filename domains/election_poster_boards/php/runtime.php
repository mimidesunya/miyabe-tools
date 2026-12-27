<?php
declare(strict_types=1);

$posterBoardsSharedLib = dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'lib';
require_once $posterBoardsSharedLib . DIRECTORY_SEPARATOR . 'municipalities.php';
unset($posterBoardsSharedLib);
require_once __DIR__ . DIRECTORY_SEPARATOR . 'municipality_feature.php';

// ログインは、最後に使ってから 30 日保つ。PHP の既定のままだと、24 分使わないと消え、ブラウザを閉じても消えていた。
// セッションのファイルはコンテナの /tmp ではなく data/sessions に置き、コンテナを作り直しても消えないようにする。
const POSTER_BOARDS_SESSION_LIFETIME = 30 * 24 * 60 * 60;
// ログインしていない人（検索ロボットを含む）の空のセッションは、1 時間で消す。
const POSTER_BOARDS_EMPTY_SESSION_LIFETIME = 60 * 60;

function poster_boards_session_dir(): ?string
{
    $dir = dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'data' . DIRECTORY_SEPARATOR . 'sessions';
    if (!is_dir($dir) && !@mkdir($dir, 0700, true) && !is_dir($dir)) {
        return null;
    }
    return is_writable($dir) ? $dir : null;
}

function poster_boards_request_is_https(): bool
{
    $https = strtolower((string)($_SERVER['HTTPS'] ?? ''));
    if ($https !== '' && $https !== 'off') {
        return true;
    }
    return strtolower((string)($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '')) === 'https';
}

// 使われなくなったセッションのファイルを消す。PHP の掃除は日数しか見ないので、自分で消す（100 回に 1 回）。
function poster_boards_clean_sessions(string $dir, int $now): void
{
    foreach (glob($dir . DIRECTORY_SEPARATOR . 'sess_*') ?: [] as $file) {
        $stat = @stat($file);
        if ($stat === false) {
            continue;
        }
        $age = $now - (int)$stat['mtime'];
        if ($age > POSTER_BOARDS_SESSION_LIFETIME || ((int)$stat['size'] === 0 && $age > POSTER_BOARDS_EMPTY_SESSION_LIFETIME)) {
            @unlink($file);
        }
    }
}

function poster_boards_start_session(): void
{
    if (session_status() === PHP_SESSION_ACTIVE) {
        return;
    }
    if (PHP_SAPI === 'cli') {
        session_start();
        return;
    }
    $dir = poster_boards_session_dir();
    if ($dir !== null) {
        session_save_path($dir);
        ini_set('session.gc_probability', '0');
        if (random_int(1, 100) === 1) {
            poster_boards_clean_sessions($dir, time());
        }
    }
    ini_set('session.gc_maxlifetime', (string)POSTER_BOARDS_SESSION_LIFETIME);
    // 知らない番号のセッションは受け付けず、新しい番号を出す（消したセッションの番号を使い回させない）。
    ini_set('session.use_strict_mode', '1');
    session_set_cookie_params([
        'lifetime' => POSTER_BOARDS_SESSION_LIFETIME,
        'path' => '/',
        'secure' => poster_boards_request_is_https(),
        'httponly' => true,
        'samesite' => 'Lax',
    ]);
    session_start();
    poster_boards_refresh_session_cookie();
}

// PHP はセッションの Cookie を作ったときにしか送らないので、ログインしている人には 1 日に 1 回送り直し、
// 使っている間は 30 日の期限を先へ延ばす。
function poster_boards_refresh_session_cookie(): void
{
    if (!isset($_SESSION['user']) || headers_sent()) {
        return;
    }
    $now = time();
    if ($now - (int)($_SESSION['cookie_refreshed_at'] ?? 0) < 24 * 60 * 60) {
        return;
    }
    $_SESSION['cookie_refreshed_at'] = $now;
    $params = session_get_cookie_params();
    setcookie(session_name(), (string)session_id(), [
        'expires' => $now + POSTER_BOARDS_SESSION_LIFETIME,
        'path' => $params['path'],
        'domain' => $params['domain'],
        'secure' => $params['secure'],
        'httponly' => $params['httponly'],
        'samesite' => $params['samesite'],
    ]);
}

// ログインした直後に呼ぶ。セッションの番号を新しくし（前もって番号を仕込まれても乗っ取られないように）、期限を 30 日にする。
function poster_boards_begin_login_session(): void
{
    session_regenerate_id(true);
    $_SESSION['cookie_refreshed_at'] = time();
}

// ログアウト。サーバーのセッションを消し、ブラウザの Cookie も消す。
function poster_boards_end_session(): void
{
    $_SESSION = [];
    if (!headers_sent()) {
        $params = session_get_cookie_params();
        setcookie(session_name(), '', [
            'expires' => time() - 3600,
            'path' => $params['path'],
            'domain' => $params['domain'],
            'secure' => $params['secure'],
            'httponly' => $params['httponly'],
            'samesite' => $params['samesite'],
        ]);
    }
    session_destroy();
}

poster_boards_start_session();

// ログインが済んだあとに送る先。LINE のログイン（line/callback.php）とスマホでのログイン（/login/qr.php）で同じにする。
// ログインのポータル（/login/）やサイト管理者だけの画面（議会中継の録音）から来たときは、そこへ戻す。戻り先は決まった道だけにする。
// 署名マップ（/canvass/）は名簿（?p=）付きでも戻す（形は domains/canvass の canvass_is_return_path と同じ）。
// グループ（/groups/）は一覧・グループの画面（?g=）・招待を受ける画面に戻す（形は groups_is_return_path と同じ）。
// 掲示場のグループの記録（/boards/records.php、/boards/<自治体>/?r=）にも戻す（形は boards_is_return_path と同じ）。
// スマホでパソコンにログインする確認の画面（/login/qr.php?t=）にも戻す（スマホでまだログインしていなかったとき）。
function poster_boards_after_login_location(): string
{
    $returnPath = (string)($_SESSION['login_return_path'] ?? '');
    unset($_SESSION['login_return_path']);
    if (in_array($returnPath, ['/login/', '/login/usage.php', '/gikai-live/recordings/'], true)
        || preg_match('#^/canvass/(?:admin\.php)?(?:\?p=[a-z0-9][a-z0-9-]{0,40})?$#', $returnPath) === 1
        || preg_match('#^/groups/(?:join\.php|\?g=[a-z0-9]{10})?$#', $returnPath) === 1
        || preg_match('#^/boards/(?:records\.php|[a-z0-9_-]+/\?r=[a-z0-9]{10})$#', $returnPath) === 1
        || preg_match('#^/login/qr\.php\?t=[A-Za-z0-9_-]{43}$#', $returnPath) === 1) {
        unset($_SESSION['login_return_slug']);
        return $returnPath;
    }

    // セッションから戻り先のスラッグを取得
    $defaultSlug = get_default_slug();
    $allowed = municipality_slugs();
    $returnSlug = $_SESSION['login_return_slug'] ?? $defaultSlug;
    if ($returnSlug === '' && !empty($allowed)) $returnSlug = $allowed[0];
    unset($_SESSION['login_return_slug']);

    // リダイレクト前にスラッグを検証
    if (!is_string($returnSlug) || !preg_match('/^[a-z0-9_-]+$/', $returnSlug) || (!empty($allowed) && !in_array($returnSlug, $allowed))) {
        $returnSlug = !empty($allowed) ? $allowed[0] : '';
    }

    // ログイン直後はアカウント情報ページを表示し、そこからマップへ進んでもらう
    return '/line/profile.php' . ($returnSlug !== '' ? '?slug=' . rawurlencode($returnSlug) : '');
}

function poster_boards_current_user(): ?array
{
    return $_SESSION['user'] ?? null;
}

function poster_boards_require_login(): void
{
    if (!poster_boards_current_user()) {
        header('Location: /line/login.php');
        exit;
    }
}

function poster_boards_is_admin(?array $user = null): bool
{
    $user ??= poster_boards_current_user();
    if (!$user || !isset($user['id'])) {
        return false;
    }

    $config = load_config();
    $admins = $config['ADMIN_LINE_IDS'] ?? [];
    return is_array($admins) && in_array((string)$user['id'], $admins, true);
}

function poster_boards_open_pdo(string $path): PDO
{
    if (!is_file($path)) {
        header('Content-Type: application/json; charset=UTF-8');
        http_response_code(500);
        echo json_encode(['error' => basename($path) . ' が見つかりません'], JSON_UNESCAPED_UNICODE);
        exit;
    }

    try {
        $pdo = new PDO('sqlite:' . $path, null, null, [
            PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
            PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
            PDO::ATTR_PERSISTENT => false,
        ]);
        $pdo->exec('PRAGMA foreign_keys = ON;');
        return $pdo;
    } catch (Throwable $exception) {
        error_log('Election poster boards database open failed: ' . $exception->getMessage());
        header('Content-Type: application/json; charset=UTF-8');
        http_response_code(500);
        echo json_encode(['error' => 'データベースのオープンに失敗しました: ' . basename($path)], JSON_UNESCAPED_UNICODE);
        exit;
    }
}

function poster_boards_users_db_path(): string
{
    // 手元のプレビューでは MIYABE_BOARDS_USERS_DB で別の場所にする（本番の data/boards は配備で同期しない）。
    $override = getenv('MIYABE_BOARDS_USERS_DB');
    return is_string($override) && $override !== '' ? $override : data_path('boards/users.sqlite');
}

function poster_boards_open_users_pdo(): PDO
{
    return poster_boards_open_pdo(poster_boards_users_db_path());
}

function poster_boards_open_boards_pdo(string $slug): PDO
{
    $slug = get_slug($slug);
    $feature = poster_boards_municipality_feature($slug) ?? [];
    $path = trim((string)($feature['db_path'] ?? ''));
    if ($path === '') {
        $path = data_path("boards/{$slug}/boards.sqlite");
    }
    return poster_boards_open_pdo($path);
}

/**
 * 状態の DB を開く。$tasksPath を渡せばそれ（グループの記録。domains/election_poster_boards/php/records.php）、
 * 渡さなければ自治体の共有の記録。
 */
function poster_boards_open_tasks_pdo(string $slug, ?string $tasksPath = null): PDO
{
    $slug = get_slug($slug);
    $feature = poster_boards_municipality_feature($slug) ?? [];
    $tasksPath ??= trim((string)($feature['tasks_db_path'] ?? ''));
    if ($tasksPath === '') {
        $tasksPath = data_path("boards/{$slug}/tasks.sqlite");
    }
    $pdo = poster_boards_open_pdo($tasksPath);
    $usersPath = poster_boards_users_db_path();
    if (is_file($usersPath)) {
        $quoted = $pdo->quote($usersPath);
        $pdo->exec("ATTACH DATABASE {$quoted} AS users");
    }
    return $pdo;
}

function poster_boards_open_boards_with_tasks_pdo(string $slug, ?string $tasksPath = null): PDO
{
    $slug = get_slug($slug);
    $pdo = poster_boards_open_boards_pdo($slug);

    $feature = poster_boards_municipality_feature($slug) ?? [];
    $tasksPath ??= trim((string)($feature['tasks_db_path'] ?? ''));
    if ($tasksPath === '') {
        $tasksPath = data_path("boards/{$slug}/tasks.sqlite");
    }
    $quoted = $pdo->quote($tasksPath);
    $pdo->exec("ATTACH DATABASE {$quoted} AS tasks");
    $pdo->exec("CREATE TABLE IF NOT EXISTS tasks.task_status (
        board_code TEXT PRIMARY KEY,
        status TEXT NOT NULL DEFAULT 'pending',
        updated_by INTEGER NOT NULL,
        last_comment TEXT,
        updated_at TEXT DEFAULT (datetime('now')),
        CHECK (status IN ('pending', 'in_progress', 'done', 'issue'))
    )");
    $pdo->exec("CREATE TABLE IF NOT EXISTS tasks.status_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        board_code TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        old_status TEXT,
        new_status TEXT,
        note TEXT,
        created_at TEXT DEFAULT (datetime('now'))
    )");
    $pdo->exec("CREATE TRIGGER IF NOT EXISTS tasks.trg_task_status_hist
        AFTER UPDATE ON task_status
        WHEN OLD.status IS NOT NEW.status
        BEGIN
            INSERT INTO status_history (board_code, user_id, old_status, new_status, note)
            VALUES (NEW.board_code, NEW.updated_by, OLD.status, NEW.status, NEW.last_comment);
        END");

    $usersPath = poster_boards_users_db_path();
    if (is_file($usersPath)) {
        $quoted = $pdo->quote($usersPath);
        $pdo->exec("ATTACH DATABASE {$quoted} AS users");
    }

    return $pdo;
}

function poster_boards_upsert_user(PDO $pdo, array $sessionUser, bool $isAttached = true): int
{
    $lineId = (string)($sessionUser['id'] ?? '');
    if ($lineId === '') {
        throw new RuntimeException('無効なセッションユーザーです');
    }
    $name = (string)($sessionUser['name'] ?? '');
    $avatar = (string)($sessionUser['avatar'] ?? '');
    $table = $isAttached ? 'users.users' : 'users';

    $pdo->beginTransaction();
    try {
        $stmt = $pdo->prepare("UPDATE {$table} SET name = COALESCE(:name, name), avatar = COALESCE(:avatar, avatar), updated_at = CURRENT_TIMESTAMP WHERE line_user_id = :lid");
        $stmt->execute([':name' => $name !== '' ? $name : null, ':avatar' => $avatar !== '' ? $avatar : null, ':lid' => $lineId]);

        $stmt = $pdo->prepare("INSERT OR IGNORE INTO {$table}(line_user_id, name, avatar) VALUES(:lid, :name, :avatar)");
        $stmt->execute([':lid' => $lineId, ':name' => $name, ':avatar' => $avatar]);

        $stmt = $pdo->prepare("SELECT id FROM {$table} WHERE line_user_id = :lid");
        $stmt->execute([':lid' => $lineId]);
        $row = $stmt->fetch();
        $pdo->commit();
        if (!$row) {
            throw new RuntimeException('ユーザーの登録/更新に失敗しました');
        }
        return (int)$row['id'];
    } catch (Throwable $exception) {
        if ($pdo->inTransaction()) {
            $pdo->rollBack();
        }
        throw $exception;
    }
}

/**
 * 掲示場を区で分けられるときの区の一覧（掲示場の番号の順）。分けられなければ空。
 *
 * 政令市（今は川崎市）では、市長の選挙は市全体が、市議会の選挙は区ごとが選挙区になる。
 * そこで、住所が「中原区 …」のように区の名前で始まり、区が 2 つ以上あるときは、地図・一覧・数を区で絞れるようにする。
 * 京都市のように区ごとに別の自治体として持っているところは、区が 1 つなので分けない。
 */
function poster_boards_wards(PDO $boardsPdo): array
{
    $wards = [];
    try {
        foreach ($boardsPdo->query('SELECT address FROM boards ORDER BY code') as $row) {
            if (preg_match('/^(\S{1,8}?区) /u', (string)$row['address'], $m) === 1 && !in_array($m[1], $wards, true)) {
                $wards[] = $m[1];
            }
        }
    } catch (Throwable $exception) {
        return [];
    }
    return count($wards) >= 2 ? $wards : [];
}

/** ?ku= の区。区の一覧に無い値なら null（市全体）。 */
function poster_boards_selected_ward(array $wards, mixed $input): ?string
{
    return is_string($input) && in_array($input, $wards, true) ? $input : null;
}

/**
 * 掲示場を番号の順に並べる ORDER BY の中身。文字の順だと 1, 10, 100, 2 になる。
 * 「9」「9-9」は数の大きさで、「S-01」のように字で始まる番号はその後ろに文字の順で並べる。
 */
function poster_boards_code_order_sql(string $column = 'b.code'): string
{
    $isNumber = "{$column} GLOB '[0-9]*'";
    return "NOT ({$isNumber}), "
        . "CASE WHEN {$isNumber} THEN CAST({$column} AS INTEGER) END, "
        . "CASE WHEN {$isNumber} THEN CAST(substr({$column}, instr({$column}, '-') + 1) AS INTEGER) END, "
        . $column;
}

/**
 * 区で絞る条件（SQL の一部と値）。区が無ければ [null, []]。
 * $column は掲示場の住所の列（例 'b.address'）。区の名前に % や _ は入らない（poster_boards_wards の形）。
 */
function poster_boards_ward_condition(?string $ward, string $column = 'b.address'): array
{
    if ($ward === null) {
        return [null, []];
    }
    return ["{$column} LIKE :ward_prefix", [':ward_prefix' => $ward . ' %']];
}

/**
 * 公開の地図と一覧の description / OGP（X などに貼ったときの見本）。グループの記録（?r=）の画面では呼ばない。
 * 見本を作る取得は app/robots.txt で /boards/ を開けるようにしてある。
 */
function poster_boards_page_meta(string $title, string $page, string $slug, string $municipalityName, ?string $ward, ?PDO $boardsPdo): string
{
    $count = 0;
    if ($boardsPdo !== null) {
        try {
            [$where, $params] = poster_boards_ward_condition($ward, 'address');
            $stmt = $boardsPdo->prepare('SELECT COUNT(*) FROM boards' . ($where !== null ? " WHERE {$where}" : ''));
            $stmt->execute($params);
            $count = (int)$stmt->fetchColumn();
        } catch (Throwable $exception) {
            $count = 0;
        }
    }
    $notice = poster_boards_list_notice($slug);
    $description = $municipalityName . ($ward ?? '') . 'の選挙ポスター掲示場' . ($count > 0 ? number_format($count) . 'か所' : '')
        . ($page === 'list' ? 'の一覧' : 'の地図') . ($notice !== null ? '（' . $notice['label'] . '）' : '') . 'です。'
        . '番号・住所・設置場所を確認でき、LINEでログインすると、ポスター貼りの進捗を記録できます。';
    $publicSlug = municipality_public_slug($slug);
    $path = $page === 'list'
        ? '/boards/list.php?slug=' . rawurlencode($publicSlug) . poster_boards_ward_query($ward)
        : '/boards/' . rawurlencode($publicSlug) . '/' . ($ward !== null ? '?ku=' . rawurlencode($ward) : '');
    return site_render_page_meta($title, $description, $path);
}

/** 区を URL に足す（&ku=…）。区が無ければ空。 */
function poster_boards_ward_query(?string $ward): string
{
    return $ward !== null ? '&ku=' . rawurlencode($ward) : '';
}
