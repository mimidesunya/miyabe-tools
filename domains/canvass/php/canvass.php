<?php
declare(strict_types=1);

// 署名マップ（/canvass/）。署名集めなどで家を 1 軒ずつ回るための地図と記録。
//
// - 名簿（Excel）を取り込み、住所ごとに 1 軒としてまとめ、地図にピンを立てる。同じ人は 1 人にまとめる。
// - 回った結果（状態）とメモを、名簿のグループのメンバー（domains/groups、doc/groups.md）と共有する。
// - 名簿は私人の個人情報なので、グループのメンバーにしか見せない。公開の画面・API・検索・GA には出さない。
//   名簿の中身は data/canvass/<名簿>/canvass.sqlite、どのグループの名簿かはグループの DB の items（tool = canvass）。
//   配備では同期しない（サーバーにだけある）。
// 書き方の決まりと運用は doc/canvass.md。

require_once dirname(__DIR__, 2) . '/groups/php/groups.php';
require_once __DIR__ . '/xlsx.php';

const CANVASS_PROJECT_PATTERN = '/^[a-z0-9][a-z0-9-]{0,40}$/';
const CANVASS_TITLE_MAX = GROUPS_NAME_MAX;
// グループのデータとしての名簿（doc/groups.md 2.5・2.6）。1 グループ 5 つまで（サイト管理者は上限なし）。
const CANVASS_ROSTER_LIMIT = 5;
const CANVASS_TOOL = ['key' => 'canvass', 'noun' => '名簿', 'url' => '/canvass/?p=', 'limit' => CANVASS_ROSTER_LIMIT];
// 1 つの名簿に入れられる人（取り込んだあとに超えるなら、その取り込みを全部取り消す）。
const CANVASS_PEOPLE_MAX = 20000;

// 1 軒の訪問結果。順番は画面のボタンと凡例の並び。色と絵文字は地図の印に出す（掲示場の地図と同じく、色と絵文字の両方で見分ける）。
// 鍵（unvisited など）は DB に入っているので変えない。名前は 2026-12-14 に今の言葉へ改めた（断られた→お断り、また行く→再訪問、亡くなった→死去）。
const CANVASS_STATUSES = [
    'unvisited' => ['label' => '未訪問', 'emoji' => '', 'color' => '#8a94a0', 'hint' => 'まだ訪問していない'],
    'absent' => ['label' => '不在', 'emoji' => '🚪', 'color' => '#e0a100', 'hint' => '訪問したが会えなかった'],
    'signed' => ['label' => '署名済み', 'emoji' => '✅', 'color' => '#1f9d55', 'hint' => '署名をもらえた（すでに署名していた）'],
    'refused' => ['label' => 'お断り', 'emoji' => '❌', 'color' => '#d64545', 'hint' => '署名を断られた'],
    'revisit' => ['label' => '再訪問', 'emoji' => '🔁', 'color' => '#2f6fdb', 'hint' => 'もう一度訪問する（約束した・出直す）'],
    'moved' => ['label' => '転居・空き家', 'emoji' => '🏚️', 'color' => '#8a4fd1', 'hint' => 'もう住んでいない'],
    'hospital' => ['label' => '入院・施設', 'emoji' => '🏥', 'color' => '#c2588f', 'hint' => '入院中、または施設に入っている'],
    'deceased' => ['label' => '死去', 'emoji' => '', 'color' => '#2b2b2b', 'hint' => '亡くなっていた'],
];

const CANVASS_MEMO_MAX = 2000;
// 地図から家を追加するときの住所と名前の長さの上限。
const CANVASS_ADDRESS_MAX = 200;
const CANVASS_NAME_MAX = 100;

// ---- 名簿の置き場所と DB ----

/** URL の ?p= の名簿。無いか形が違えば null。 */
function canvass_project(?string $value = null): ?string
{
    $value ??= is_string($_GET['p'] ?? null) ? (string)$_GET['p'] : '';
    return preg_match(CANVASS_PROJECT_PATTERN, $value) === 1 ? $value : null;
}

function canvass_base_dir(): string
{
    $override = getenv('MIYABE_CANVASS_DIR');
    return rtrim(is_string($override) && $override !== '' ? $override : data_path('canvass'), '/\\');
}

function canvass_db_path(string $project): string
{
    return canvass_base_dir() . DIRECTORY_SEPARATOR . $project . DIRECTORY_SEPARATOR . 'canvass.sqlite';
}

function canvass_open(string $project): PDO
{
    $path = canvass_db_path($project);
    $dir = dirname($path);
    if (!is_dir($dir) && !mkdir($dir, 02770, true) && !is_dir($dir)) {
        throw new RuntimeException('名簿の置き場所を作れません');
    }
    $pdo = new PDO('sqlite:' . $path, null, null, [
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
    ]);
    $pdo->exec('PRAGMA foreign_keys = ON');
    $pdo->exec('PRAGMA busy_timeout = 5000');
    canvass_migrate($pdo);
    return $pdo;
}

function canvass_migrate(PDO $pdo): void
{
    $statuses = "'" . implode("','", array_keys(CANVASS_STATUSES)) . "'";
    // メンバーは名簿ごとでなくグループで持つ（doc/groups.md）。古い形の members・requests の表があっても使わない。
    $pdo->exec("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)");
    $pdo->exec("CREATE TABLE IF NOT EXISTS households (
        id INTEGER PRIMARY KEY,
        address_key TEXT NOT NULL UNIQUE,
        address TEXT NOT NULL,
        lat REAL,
        lon REAL,
        geo_status TEXT NOT NULL DEFAULT 'pending' CHECK (geo_status IN ('pending', 'found', 'approx', 'not_found', 'manual')),
        geo_title TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'unvisited' CHECK (status IN ({$statuses})),
        memo TEXT NOT NULL DEFAULT '',
        updated_by TEXT NOT NULL DEFAULT '',
        updated_at TEXT
    )");
    $pdo->exec("CREATE TABLE IF NOT EXISTS people (
        id INTEGER PRIMARY KEY,
        household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
        person_key TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        kana TEXT NOT NULL DEFAULT '',
        birth TEXT NOT NULL DEFAULT '',
        birth_raw TEXT NOT NULL DEFAULT '',
        sources TEXT NOT NULL DEFAULT ''
    )");
    $pdo->exec("CREATE INDEX IF NOT EXISTS idx_people_household ON people(household_id)");
    $pdo->exec("CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY,
        household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
        line_user_id TEXT NOT NULL DEFAULT '',
        user_name TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL,
        status TEXT,
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    )");
    $pdo->exec("CREATE INDEX IF NOT EXISTS idx_history_household ON history(household_id, id)");
    // 地図から手で足した家の、足した人と日時（名簿から取り込んだ家は空）。2026-12-14 に足した列なので、古い DB には足す。
    $columns = array_column($pdo->query('PRAGMA table_info(households)')->fetchAll(PDO::FETCH_ASSOC), 'name');
    foreach (['added_by' => "TEXT NOT NULL DEFAULT ''", 'added_by_id' => "TEXT NOT NULL DEFAULT ''", 'added_at' => 'TEXT'] as $column => $type) {
        if (in_array($column, $columns, true)) {
            continue;
        }
        try {
            $pdo->exec("ALTER TABLE households ADD COLUMN {$column} {$type}");
        } catch (PDOException $e) {
            // 同時に開いたほかの要求が先に足したときは、そのまま使う。
            if (!str_contains($e->getMessage(), 'duplicate column')) {
                throw $e;
            }
        }
    }
}

function canvass_meta(PDO $pdo, string $key, string $default = ''): string
{
    $stmt = $pdo->prepare('SELECT value FROM meta WHERE key = ?');
    $stmt->execute([$key]);
    $value = $stmt->fetchColumn();
    return is_string($value) ? $value : $default;
}

function canvass_set_meta(PDO $pdo, string $key, string $value): void
{
    $pdo->prepare('INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value')->execute([$key, $value]);
}

// ---- 名簿の登録（グループのデータとして、グループの DB の items に置く） ----

function canvass_roster_find(PDO $groupsPdo, string $slug): ?array
{
    return groups_item_find($groupsPdo, CANVASS_TOOL['key'], $slug);
}

/**
 * 名簿を作る（グループの管理者かサイト管理者。利用規約への同意が要る）。名簿の ID（URL の ?p=）を返す。
 * 住所の前に付ける市区町村（例: 神奈川県川崎市）は取り込みの前に決めておく。
 */
function canvass_roster_create(PDO $groupsPdo, array $group, array $actor, string $title, string $prefix, bool $agreed): string
{
    return groups_item_create($groupsPdo, $group, $actor, CANVASS_TOOL, $title, $agreed, static function (string $slug) use ($prefix): void {
        // 置き場所が残っていたら（消し損ねた古い名簿）、その中身を新しい名簿に混ぜない。
        if (is_dir(dirname(canvass_db_path($slug)))) {
            throw new RuntimeException('名簿を作れませんでした。もう一度試してください。');
        }
        $pdo = canvass_open($slug);
        canvass_set_meta($pdo, 'prefix', mb_substr(canvass_norm($prefix), 0, 30));
    });
}

function canvass_roster_set_title(PDO $groupsPdo, array $group, array $actor, string $slug, string $title): void
{
    groups_item_rename($groupsPdo, $group, $actor, CANVASS_TOOL, $slug, $title);
}

/**
 * 名簿を消す（管理者かサイト管理者）。登録と置き場所（フォルダごと）を消す。元に戻せない。
 * 開いている名簿の DB の接続は、呼ぶ前に閉じておく（Windows では開いたファイルを消せない）。
 */
function canvass_roster_delete(PDO $groupsPdo, array $group, array $actor, string $slug, bool $confirmed): void
{
    groups_item_delete($groupsPdo, $group, $actor, CANVASS_TOOL, $slug, $confirmed, static function (string $slug): void {
        canvass_remove_dir(dirname(canvass_db_path($slug)));
    });
}

function canvass_remove_dir(string $dir): void
{
    if (!is_dir($dir)) {
        return;
    }
    foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($dir, FilesystemIterator::SKIP_DOTS), RecursiveIteratorIterator::CHILD_FIRST) as $f) {
        if (!($f->isDir() ? rmdir($f->getPathname()) : unlink($f->getPathname()))) {
            throw new RuntimeException('名簿のファイルを消せませんでした。');
        }
    }
    if (!rmdir($dir)) {
        throw new RuntimeException('名簿のフォルダを消せませんでした。');
    }
}

/**
 * この人が開ける名簿（グループの名前と役割付き）。サイト管理者は全部。グループごとに並べる。
 * @return list<array{slug: string, title: string, group_slug: string, group_name: string, group_status: string, role: string, can_manage: bool}>
 */
function canvass_rosters_for_user(PDO $groupsPdo, ?array $user): array
{
    return groups_items_for_user($groupsPdo, $user, CANVASS_TOOL['key']);
}

/** 画面の操作（POST）に付ける合言葉。セッションごとに 1 つ。 */
function canvass_csrf_token(): string
{
    if (!is_string($_SESSION['canvass_csrf'] ?? null) || strlen((string)$_SESSION['canvass_csrf']) < 32) {
        $_SESSION['canvass_csrf'] = bin2hex(random_bytes(16));
    }
    return (string)$_SESSION['canvass_csrf'];
}

function canvass_check_csrf(?string $token): bool
{
    $expected = $_SESSION['canvass_csrf'] ?? null;
    return is_string($expected) && is_string($token) && $token !== '' && hash_equals($expected, $token);
}

/** 名簿の画面と API の共通のヘッダー。個人情報なので、保存させず、検索にも載せない。 */
function canvass_private_headers(): void
{
    header('Cache-Control: private, no-store');
    header('X-Robots-Tag: noindex, nofollow, noarchive');
    header('Referrer-Policy: same-origin');
    header('X-Content-Type-Options: nosniff');
}

/** ログインしていなければ（画面なら）LINE のログインへ送り、済んだら $returnPath へ戻す。 */
function canvass_require_login(bool $page, string $returnPath): array
{
    $user = poster_boards_current_user();
    if ($user) {
        return $user;
    }
    if ($page) {
        $_SESSION['login_return_path'] = $returnPath;
        header('Location: /line/login.php');
        exit;
    }
    canvass_json(['error' => 'ログインしてください'], 401);
}

/**
 * 名簿の画面と API の入口の確かめ（doc/groups.md 3.5）。名簿は ?p= で選ぶ。
 * 名簿のグループのメンバー（運用中）とサイト管理者だけが通る。設定ができるかは can_manage。
 * @return array{pdo: PDO, groups: PDO, project: string, roster: array, group: array, user: array, role: string, can_manage: bool}
 */
function canvass_gate(bool $page, string $returnPath): array
{
    canvass_private_headers();
    $project = canvass_project();
    $user = canvass_require_login($page, $returnPath . ($project !== null ? '?p=' . $project : ''));
    $fail = static function (string $message, int $status) use ($page): never {
        $page ? canvass_page_message($message, $status) : canvass_json(['error' => $message], $status);
    };
    if ($project === null) {
        $fail('名簿が選ばれていません。', 404);
    }
    try {
        $groupsPdo = groups_open();
        $roster = canvass_roster_find($groupsPdo, $project);
        $group = $roster !== null ? groups_find_by_id($groupsPdo, (int)$roster['group_id']) : null;
    } catch (Throwable $e) {
        error_log('canvass gate failed: ' . $e->getMessage());
        $fail('名簿を開けませんでした。', 500);
    }
    if ($roster === null || $group === null) {
        $fail('名簿が見つかりません。', 404);
    }
    $role = groups_role($groupsPdo, $group, $user);
    if (!groups_can_use($group, $role)) {
        $fail('この名簿は、名簿のグループに入っている人だけが使えます。グループに入るには、管理者に招待リンクをもらってください。', 403);
    }
    try {
        $pdo = canvass_open($project);
    } catch (Throwable $e) {
        error_log('canvass open failed: ' . $e->getMessage());
        $fail('名簿を開けませんでした。', 500);
    }
    return [
        'pdo' => $pdo, 'groups' => $groupsPdo, 'project' => $project, 'roster' => $roster,
        'group' => $group, 'user' => $user, 'role' => $role, 'can_manage' => groups_can_manage($group, $role),
    ];
}

/** ログインのあとに戻ってよい道（callback.php が使う）。決まった形だけにする。 */
function canvass_is_return_path(string $path): bool
{
    return preg_match('#^/canvass/(?:admin\.php)?(?:\?p=[a-z0-9][a-z0-9-]{0,40})?$#', $path) === 1;
}

function canvass_json(array $data, int $status = 200): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=UTF-8');
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

function canvass_page_message(string $message, int $status): never
{
    http_response_code($status);
    header('Content-Type: text/html; charset=UTF-8');
    $h = htmlspecialchars($message, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    echo '<!DOCTYPE html><html lang="ja"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        . '<meta name="robots" content="noindex"><title>署名マップ</title>'
        . '<style>body{font-family:system-ui,sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem;line-height:1.7;color:#1f2933}</style></head>'
        . '<body><h1 style="font-size:1.2rem">署名マップ</h1><p>' . $h . '</p><p><a href="/canvass/">名簿の一覧</a>　<a href="/groups/">グループ</a>　<a href="/line/logout.php">ログアウト</a></p></body></html>';
    exit;
}

// ---- 文字の正規化 ----

/** 全角の英数字と記号を半角に、半角カナを全角にし、空白をまとめる。 */
function canvass_norm(string $value): string
{
    $value = mb_convert_kana($value, 'asKV', 'UTF-8');
    $value = preg_replace('/\s+/u', ' ', $value) ?? $value;
    return trim($value);
}

/** 人をまとめる鍵に使う名前。空白を全部取る。旧字体などはそのまま（別人と見る）。 */
function canvass_name_key(string $name): string
{
    return preg_replace('/\s+/u', '', canvass_norm($name)) ?? '';
}

/** 漢数字（一〜九十九）を数字にする。丁目の前だけで使う。 */
function canvass_kanji_number(string $value): string
{
    $digits = ['〇' => 0, '一' => 1, '二' => 2, '三' => 3, '四' => 4, '五' => 5, '六' => 6, '七' => 7, '八' => 8, '九' => 9];
    if (preg_match('/^(?:([一二三四五六七八九])?十)?([一二三四五六七八九])?$/u', $value, $m) === 1 && $value !== '') {
        $tens = str_contains($value, '十') ? (($m[1] ?? '') !== '' ? $digits[$m[1]] : 1) : 0;
        $ones = ($m[2] ?? '') !== '' ? $digits[$m[2]] : 0;
        return (string)($tens * 10 + $ones);
    }
    return $value;
}

/**
 * 住所を、同じ家をまとめるための鍵にする。「1丁目2番3号」「一丁目2-3」「１－２－３」は同じになる。
 * 建物名や部屋番号は残す（集合住宅は部屋ごとに別の家と見る）。
 */
function canvass_address_key(string $address): string
{
    $s = canvass_norm($address);
    $s = preg_replace('/\s+/u', '', $s) ?? $s;
    $s = preg_replace_callback('/([〇一二三四五六七八九十]+)丁目/u', static fn(array $m): string => canvass_kanji_number($m[1]) . '丁目', $s) ?? $s;
    // 数字のあとの長音記号やダッシュ類はハイフンにそろえる（「コーポ」の長音は残す）。
    $s = preg_replace('/(?<=[0-9])[‐‑‒–—―−ーｰ－-](?=[0-9])/u', '-', $s) ?? $s;
    $s = preg_replace('/([0-9]+)丁目/u', '$1-', $s) ?? $s;
    $s = preg_replace('/([0-9]+)番地?/u', '$1-', $s) ?? $s;
    $s = preg_replace('/([0-9]+)号/u', '$1', $s) ?? $s;
    $s = preg_replace('/(?<=[0-9])-?の(?=[0-9])/u', '-', $s) ?? $s; // 「10番地の5」

    $s = preg_replace('/-{2,}/', '-', $s) ?? $s;
    $s = preg_replace('/-(?=[^0-9]|$)/u', '', $s) ?? $s;
    return $s;
}

/**
 * 同じ家をまとめる鍵。住所の鍵から都道府県を外す（住所の頭の設定を後から直して取り込み直しても、同じ家が二重にならない）。
 */
function canvass_household_key(string $address): string
{
    return preg_replace('/^(?:東京都|北海道|(?:京都|大阪)府|.{2,3}県)/u', '', canvass_address_key($address)) ?? '';
}

/**
 * 名簿の住所に都道府県と市が無ければ、名簿の決まりの頭（例: 大阪府富田林市）を付ける。
 * 「富田林市…」なら都道府県だけ、「喜志町…」のように市の無い書き方なら全部を付ける。
 */
function canvass_full_address(string $address, string $prefix): string
{
    $address = canvass_norm($address);
    $prefix = canvass_norm($prefix);
    if ($address === '' || $prefix === '' || str_starts_with($address, $prefix)) {
        return $address;
    }
    if (preg_match('/^(東京都|北海道|(?:京都|大阪)府|.{2,3}県)/u', $address) === 1) {
        return $address;
    }
    $pref = preg_match('/^(東京都|北海道|(?:京都|大阪)府|.{2,3}県)/u', $prefix, $m) === 1 ? $m[1] : '';
    $city = mb_substr($prefix, mb_strlen($pref));
    if ($city !== '' && str_starts_with($address, $city)) {
        return $pref . $address;
    }
    // 頭の 6 文字までに「市」か「郡」があれば、別の市町村の住所と見て都道府県だけ付ける。
    if (preg_match('/^.{1,5}(市|郡)/u', $address) === 1) {
        return $pref . $address;
    }
    return $prefix . $address;
}

/**
 * 生年月日を YYYY-MM-DD にする。Excel の日付の通し番号、「1935/4/1」、「S10.4.1」「昭和10年4月1日」を読む。
 * 読めなければ birth は空で、元の文字を raw に残す。
 * @return array{birth: string, raw: string}
 */
function canvass_parse_birth(mixed $value): array
{
    if ($value === null || $value === '') {
        return ['birth' => '', 'raw' => ''];
    }
    if (is_int($value) || is_float($value) || (is_string($value) && preg_match('/^[0-9]{4,5}(\.[0-9]+)?$/', canvass_norm($value)) === 1)) {
        $serial = (int)floor((float)(is_string($value) ? canvass_norm($value) : $value));
        if ($serial >= 1 && $serial <= 80000) {
            $date = (new DateTimeImmutable('1899-12-30', new DateTimeZone('UTC')))->modify('+' . $serial . ' days');
            return ['birth' => $date->format('Y-m-d'), 'raw' => (string)$value];
        }
        return ['birth' => '', 'raw' => (string)$value];
    }
    $raw = trim((string)$value);
    $s = preg_replace('/\s+/u', '', canvass_norm($raw)) ?? '';
    if (preg_match('/^([0-9]{4})[\/.\-年]([0-9]{1,2})[\/.\-月]([0-9]{1,2})日?/u', $s, $m) === 1) {
        return ['birth' => canvass_ymd((int)$m[1], (int)$m[2], (int)$m[3]), 'raw' => $raw];
    }
    $eras = ['明治' => 1867, 'M' => 1867, '大正' => 1911, 'T' => 1911, '昭和' => 1925, 'S' => 1925, '平成' => 1988, 'H' => 1988, '令和' => 2018, 'R' => 2018];
    if (preg_match('/^(明治|大正|昭和|平成|令和|[MTSHR])([0-9]{1,2}|元)[\/.\-年]([0-9]{1,2})[\/.\-月]([0-9]{1,2})日?/iu', $s, $m) === 1) {
        $era = $eras[strtoupper($m[1])] ?? $eras[$m[1]];
        $year = $era + ($m[2] === '元' ? 1 : (int)$m[2]);
        return ['birth' => canvass_ymd($year, (int)$m[3], (int)$m[4]), 'raw' => $raw];
    }
    return ['birth' => '', 'raw' => $raw];
}

function canvass_ymd(int $y, int $m, int $d): string
{
    return checkdate($m, $d, $y) && $y >= 1868 && $y <= 2100 ? sprintf('%04d-%02d-%02d', $y, $m, $d) : '';
}

// ---- 取り込み ----

/**
 * 1 行目（見出し）から、使う列の位置を探す。
 * @param list<mixed> $header
 * @return array{name: ?int, name2: ?int, kana: ?int, addr1: ?int, addr2: ?int, birth: ?int}
 */
function canvass_map_header(array $header): array
{
    $map = ['name' => null, 'name2' => null, 'kana' => null, 'addr1' => null, 'addr2' => null, 'birth' => null];
    foreach ($header as $i => $cell) {
        $h = preg_replace('/\s+/u', '', canvass_norm((string)$cell)) ?? '';
        $h = str_replace(['①', '②', '③'], ['1', '2', '3'], $h);
        if ($h === '') {
            continue;
        }
        if (in_array($h, ['氏名', '名前', 'お名前', '署名者', '氏名1'], true) && $map['name'] === null) {
            $map['name'] = $i;
        } elseif (in_array($h, ['氏名2', '名前2'], true) && $map['name2'] === null) {
            $map['name2'] = $i;
        } elseif (preg_match('/フリガナ|ふりがな|カナ|よみ|ヨミ/u', $h) === 1 && $map['kana'] === null) {
            $map['kana'] = $i;
        } elseif (in_array($h, ['住所1', '住所'], true) && $map['addr1'] === null) {
            $map['addr1'] = $i;
        } elseif (in_array($h, ['住所2', '番地', '住所(番地)'], true) && $map['addr2'] === null) {
            $map['addr2'] = $i;
        } elseif (preg_match('/生年月日|誕生日/u', $h) === 1 && $map['birth'] === null) {
            $map['birth'] = $i;
        }
    }
    return $map;
}

/**
 * 読んだシートを名簿に入れる。シートの名前を「どの署名か」（出どころ）として人に付ける。
 * 同じ人（名前と生年月日、生年月日が無ければ名前と住所が同じ）は 1 人にまとめ、出どころを足す。
 * 同じ住所の人は 1 軒にまとめる。回った記録（状態・メモ・履歴）は消さない。
 * @param list<array{name: string, rows: list<list<mixed>>}> $sheets
 * @return array{sheets: list<array{name: string, rows: int, used: int, skipped: string}>, people_new: int, people_merged: int, households_new: int}
 */
function canvass_import(PDO $pdo, array $sheets, string $prefix, string $byLineUserId = '', string $byName = '', int $maxPeople = CANVASS_PEOPLE_MAX): array
{
    $result = ['sheets' => [], 'people_new' => 0, 'people_merged' => 0, 'households_new' => 0];
    $findHousehold = $pdo->prepare('SELECT id FROM households WHERE address_key = ?');
    $insHousehold = $pdo->prepare('INSERT INTO households(address_key, address) VALUES(?, ?)');
    $findPerson = $pdo->prepare('SELECT id, kana, birth, birth_raw, sources FROM people WHERE person_key = ?');
    $insPerson = $pdo->prepare('INSERT INTO people(household_id, person_key, name, kana, birth, birth_raw, sources) VALUES(?, ?, ?, ?, ?, ?, ?)');
    $updPerson = $pdo->prepare('UPDATE people SET kana = ?, birth = ?, birth_raw = ?, sources = ? WHERE id = ?');

    $pdo->beginTransaction();
    try {
        foreach ($sheets as $sheet) {
            $rows = $sheet['rows'];
            $source = canvass_norm($sheet['name']) ?: '名簿';
            $info = ['name' => $source, 'rows' => max(0, count($rows) - 1), 'used' => 0, 'skipped' => ''];
            $map = canvass_map_header($rows[0] ?? []);
            if ($map['name'] === null || $map['addr1'] === null) {
                $info['skipped'] = '見出しに「氏名」と「住所」の列が見つからないので取り込まなかった';
                $result['sheets'][] = $info;
                continue;
            }
            foreach (array_slice($rows, 1) as $row) {
                $cell = static fn(?int $i): string => $i === null ? '' : trim((string)($row[$i] ?? ''));
                $name = canvass_norm($cell($map['name']));
                $address = trim(canvass_norm($cell($map['addr1'])) . canvass_norm($cell($map['addr2'])));
                if ($name === '' || $address === '') {
                    continue;
                }
                $full = canvass_full_address($address, $prefix);
                $addressKey = canvass_household_key($full);
                $findHousehold->execute([$addressKey]);
                $householdId = $findHousehold->fetchColumn();
                if ($householdId === false) {
                    $insHousehold->execute([$addressKey, $full]);
                    $householdId = (int)$pdo->lastInsertId();
                    $result['households_new']++;
                }
                $birth = canvass_parse_birth($map['birth'] === null ? null : ($row[$map['birth']] ?? null));
                $people = [['name' => $name, 'kana' => canvass_norm($cell($map['kana'])), 'birth' => $birth]];
                $second = canvass_norm($cell($map['name2']));
                if ($second !== '' && canvass_name_key($second) !== canvass_name_key($name)) {
                    $people[] = ['name' => $second, 'kana' => '', 'birth' => ['birth' => '', 'raw' => '']];
                }
                foreach ($people as $person) {
                    $key = canvass_name_key($person['name']) . '|' . ($person['birth']['birth'] !== '' ? $person['birth']['birth'] : 'addr:' . $addressKey);
                    $findPerson->execute([$key]);
                    $found = $findPerson->fetch();
                    if ($found === false) {
                        $insPerson->execute([(int)$householdId, $key, $person['name'], $person['kana'], $person['birth']['birth'], $person['birth']['raw'], $source]);
                        $result['people_new']++;
                    } else {
                        $sources = array_values(array_unique(array_filter(array_merge(explode("\t", (string)$found['sources']), [$source]))));
                        $updPerson->execute([
                            $found['kana'] !== '' ? $found['kana'] : $person['kana'],
                            $found['birth'] !== '' ? $found['birth'] : $person['birth']['birth'],
                            $found['birth_raw'] !== '' ? $found['birth_raw'] : $person['birth']['raw'],
                            implode("\t", $sources),
                            (int)$found['id'],
                        ]);
                        $result['people_merged']++;
                    }
                }
                $info['used']++;
            }
            $result['sheets'][] = $info;
        }
        $people = (int)$pdo->query('SELECT COUNT(*) FROM people')->fetchColumn();
        if ($people > $maxPeople) {
            throw new RuntimeException('1 つの名簿に入れられるのは ' . number_format($maxPeople) . ' 人までです（取り込むと ' . number_format($people)
                . ' 人になります）。名簿を分けてください。今回の取り込みはしていません。');
        }
        canvass_set_meta($pdo, 'last_import', gmdate('c') . "\t" . $byName);
        $pdo->commit();
    } catch (Throwable $e) {
        if ($pdo->inTransaction()) {
            $pdo->rollBack();
        }
        throw $e;
    }
    return $result;
}

// ---- 位置（国土地理院の住所検索） ----

/**
 * 住所の位置を国土地理院の住所検索で探す。送るのは住所だけ（名前は送らない）。
 * 見つからなければ番地を後ろから 1 つずつ削って探し直し、その場合は approx（おおよそ）にする。
 * @param callable(string): ?string|null $fetch 試験用。URL を受け取り、応答の本文を返す
 * @return array{status: string, lat: ?float, lon: ?float, title: string}
 */
function canvass_geocode(string $address, ?callable $fetch = null): array
{
    $fetch ??= 'canvass_http_get';
    foreach (canvass_geocode_candidates($address) as $try => $query) {
        $body = $fetch('https://msearch.gsi.go.jp/address-search/AddressSearch?q=' . rawurlencode($query));
        $items = is_string($body) ? json_decode($body, true) : null;
        if (is_array($items) && isset($items[0]['geometry']['coordinates'][1])) {
            [$lon, $lat] = $items[0]['geometry']['coordinates'];
            $title = (string)($items[0]['properties']['title'] ?? '');
            return [
                'status' => canvass_geocode_is_close($address, $title) ? 'found' : 'approx',
                'lat' => (float)$lat,
                'lon' => (float)$lon,
                'title' => mb_substr($title, 0, 200),
            ];
        }
    }
    return ['status' => 'not_found', 'lat' => null, 'lon' => null, 'title' => ''];
}

/**
 * 国土地理院が返した地名が、家を探せるくらい細かいか。地理院は町名までしか分からなくても何か返すので、
 * 返った地名の番号を名簿の住所と突き合わせる。同じ町で、丁目と番（番号が 1 つの住所はその 1 つ）まで合えば found。
 * 地理院の住所検索は街区（番）までなので、号までは見ない。
 */
function canvass_geocode_is_close(string $address, string $title): bool
{
    $split = static function (string $s): array {
        $key = canvass_address_key(preg_replace('/\s+/u', '', canvass_norm($s)) ?? '');
        if (preg_match('/^(.*?)([0-9][0-9-]*)/u', $key, $m) !== 1) {
            return [$key, []];
        }
        return [$m[1], array_values(array_filter(explode('-', $m[2]), static fn(string $n): bool => $n !== ''))];
    };
    [$town, $nums] = $split($address);
    [$titleTown, $titleNums] = $split($title);
    if ($nums === [] || $titleTown === '' || !str_ends_with($town, $titleTown) && !str_ends_with($titleTown, $town)) {
        return $nums === [] && $titleTown !== '' && (str_ends_with($town, $titleTown) || str_ends_with($titleTown, $town));
    }
    $need = min(2, count($nums));
    return count($titleNums) >= $need && array_slice($titleNums, 0, $need) === array_slice($nums, 0, $need);
}

/**
 * 位置を探す住所の候補。そのままの住所から、建物名を落とし、番地を後ろから 1 つずつ削り、最後は町名だけ。
 * 「寺池台2丁目5-1 コーポ」→「寺池台2丁目5-1」→「寺池台2丁目5」→「寺池台2丁目」→「寺池台」。
 * @return list<string>
 */
function canvass_geocode_candidates(string $address): array
{
    $full = preg_replace('/\s+/u', '', canvass_norm($address)) ?? '';
    $candidates = [$full];
    if (preg_match('/^(.*?)([0-9][0-9-]*)(.*)$/u', canvass_address_key($full), $m) === 1) {
        $town = $m[1];
        $nums = array_values(array_filter(explode('-', $m[2]), static fn(string $n): bool => $n !== ''));
        $chome = preg_match('/[0-9〇一二三四五六七八九十]+丁目/u', $full) === 1;
        for ($k = count($nums); $k >= 1; $k--) {
            $part = array_slice($nums, 0, $k);
            $candidates[] = $chome
                ? $town . $part[0] . '丁目' . implode('-', array_slice($part, 1))
                : $town . implode('-', $part);
        }
        $candidates[] = $town;
    }
    return array_values(array_unique(array_filter($candidates, static fn(string $c): bool => $c !== '')));
}

function canvass_http_get(string $url): ?string
{
    $context = stream_context_create(['http' => [
        'timeout' => 10,
        'header' => "User-Agent: miyabe-tools-canvass/1.0\r\n",
        'ignore_errors' => true,
    ]]);
    $body = @file_get_contents($url, false, $context);
    return is_string($body) ? $body : null;
}

/**
 * 位置がまだの家を $limit 軒だけ探す。戻り値は探した数と残りの数。
 * @return array{done: int, remaining: int, not_found: int}
 */
function canvass_geocode_pending(PDO $pdo, int $limit, ?callable $fetch = null, int $sleepMs = 200): array
{
    $rows = $pdo->query("SELECT id, address FROM households WHERE geo_status = 'pending' ORDER BY id LIMIT " . max(1, min(50, $limit)))->fetchAll();
    $update = $pdo->prepare('UPDATE households SET lat = ?, lon = ?, geo_status = ?, geo_title = ? WHERE id = ?');
    $notFound = 0;
    foreach ($rows as $i => $row) {
        if ($i > 0 && $sleepMs > 0) {
            usleep($sleepMs * 1000);
        }
        $geo = canvass_geocode((string)$row['address'], $fetch);
        if ($geo['status'] === 'not_found') {
            $notFound++;
        }
        $update->execute([$geo['lat'], $geo['lon'], $geo['status'], $geo['title'], (int)$row['id']]);
    }
    $remaining = (int)$pdo->query("SELECT COUNT(*) FROM households WHERE geo_status = 'pending'")->fetchColumn();
    return ['done' => count($rows), 'remaining' => $remaining, 'not_found' => $notFound];
}

// ---- 地図と記録 ----

/** 地図に出す全部の家（人つき）。名簿のメンバーにだけ返す。 */
function canvass_list(PDO $pdo, string $meId = ''): array
{
    // 最後に訪問結果を付けたのが自分の家（地図の印に 👤 を付ける）。
    $mine = [];
    if ($meId !== '') {
        $stmt = $pdo->prepare("SELECT household_id FROM history WHERE id IN (SELECT MAX(id) FROM history WHERE kind = 'status' GROUP BY household_id) AND line_user_id = ?");
        $stmt->execute([$meId]);
        $mine = array_fill_keys(array_map('intval', $stmt->fetchAll(PDO::FETCH_COLUMN)), true);
    }
    $households = [];
    foreach ($pdo->query('SELECT id, address, lat, lon, geo_status, status, memo, updated_at, added_at FROM households ORDER BY id') as $h) {
        $households[(int)$h['id']] = [
            'id' => (int)$h['id'],
            'a' => (string)$h['address'],
            'lat' => $h['lat'] === null ? null : round((float)$h['lat'], 6),
            'lon' => $h['lon'] === null ? null : round((float)$h['lon'], 6),
            'g' => (string)$h['geo_status'],
            's' => (string)$h['status'],
            'm' => mb_substr((string)$h['memo'], 0, 80),
            'u' => (string)($h['updated_at'] ?? ''),
            'ad' => $h['added_at'] !== null,
            'w' => isset($mine[(int)$h['id']]),
            'p' => [],
        ];
    }
    foreach ($pdo->query('SELECT household_id, name, kana, birth, birth_raw, sources FROM people ORDER BY id') as $p) {
        $id = (int)$p['household_id'];
        if (!isset($households[$id])) {
            continue;
        }
        $households[$id]['p'][] = [
            'n' => (string)$p['name'],
            'k' => (string)$p['kana'],
            'b' => (string)$p['birth'],
            'br' => $p['birth'] === '' ? (string)$p['birth_raw'] : '',
            'src' => $p['sources'] === '' ? [] : explode("\t", (string)$p['sources']),
        ];
    }
    return array_values($households);
}

/** 1 軒の詳しいこと（履歴つき）。 */
function canvass_detail(PDO $pdo, int $id): ?array
{
    $stmt = $pdo->prepare('SELECT id, address, lat, lon, geo_status, geo_title, status, memo, updated_by, updated_at, added_by, added_at FROM households WHERE id = ?');
    $stmt->execute([$id]);
    $h = $stmt->fetch();
    if ($h === false) {
        return null;
    }
    $history = $pdo->prepare('SELECT user_name, kind, status, note, created_at FROM history WHERE household_id = ? ORDER BY id DESC LIMIT 50');
    $history->execute([$id]);
    $h['history'] = $history->fetchAll();
    return $h;
}

/** 画面に返す 1 軒の詳しいこと。見ている人がこの家を消せるか（can_delete）を添える。 */
function canvass_detail_for(PDO $pdo, int $id, array $gate): ?array
{
    $detail = canvass_detail($pdo, $id);
    if ($detail !== null) {
        $detail['can_delete'] = canvass_can_delete($pdo, $id, $gate['user'], (bool)$gate['can_manage']);
    }
    return $detail;
}

/** 状態を変える（メモを添えられる）。履歴に残す。 */
function canvass_set_status(PDO $pdo, int $id, string $status, string $note, array $user): bool
{
    if (!isset(CANVASS_STATUSES[$status])) {
        throw new InvalidArgumentException('訪問結果が正しくありません');
    }
    $note = mb_substr(trim($note), 0, CANVASS_MEMO_MAX);
    $pdo->beginTransaction();
    try {
        $stmt = $pdo->prepare("UPDATE households SET status = ?, updated_by = ?, updated_at = datetime('now') WHERE id = ?");
        $stmt->execute([$status, (string)($user['name'] ?? ''), $id]);
        if ($stmt->rowCount() === 0) {
            $pdo->rollBack();
            return false;
        }
        canvass_add_history($pdo, $id, $user, 'status', $status, $note);
        $pdo->commit();
        return true;
    } catch (Throwable $e) {
        if ($pdo->inTransaction()) {
            $pdo->rollBack();
        }
        throw $e;
    }
}

/** 家のメモ（いつでも読み返す覚え）を書き換える。履歴に残す。 */
function canvass_set_memo(PDO $pdo, int $id, string $memo, array $user): bool
{
    $memo = mb_substr(trim($memo), 0, CANVASS_MEMO_MAX);
    $stmt = $pdo->prepare("UPDATE households SET memo = ?, updated_by = ?, updated_at = datetime('now') WHERE id = ?");
    $stmt->execute([$memo, (string)($user['name'] ?? ''), $id]);
    if ($stmt->rowCount() === 0) {
        return false;
    }
    canvass_add_history($pdo, $id, $user, 'memo', null, $memo);
    return true;
}

/** ピンの位置を手で直す。 */
function canvass_move(PDO $pdo, int $id, float $lat, float $lon, array $user): bool
{
    canvass_check_position($lat, $lon);
    $stmt = $pdo->prepare("UPDATE households SET lat = ?, lon = ?, geo_status = 'manual', updated_by = ?, updated_at = datetime('now') WHERE id = ?");
    $stmt->execute([$lat, $lon, (string)($user['name'] ?? ''), $id]);
    if ($stmt->rowCount() === 0) {
        return false;
    }
    canvass_add_history($pdo, $id, $user, 'move', null, sprintf('%.6f,%.6f', $lat, $lon));
    return true;
}

function canvass_check_position(float $lat, float $lon): void
{
    if (!is_finite($lat) || !is_finite($lon) || $lat < 20 || $lat > 46 || $lon < 122 || $lon > 154) {
        throw new InvalidArgumentException('位置が日本の中ではありません');
    }
}

/**
 * 地図から家を 1 軒足す（名簿に無い家を、回っている人が見つけたとき）。住所には名簿の住所の頭を付けてそろえる。
 * 同じ住所の家がもうあれば足さずにその家を返し、名前があればその家の人として足す。
 * 位置は、地図で置いた位置（$position = [緯度, 経度]）があればそれ、無ければ住所から国土地理院で探す。
 * @param callable(string): ?string|null $fetch 試験用（canvass_geocode と同じ）
 * @return array{id: int, created: bool, person_added: bool}
 */
function canvass_add_household(PDO $pdo, string $address, string $name, string $kana, ?array $position, array $user, ?callable $fetch = null, int $maxPeople = CANVASS_PEOPLE_MAX): array
{
    $address = canvass_norm($address);
    $name = canvass_norm($name);
    $kana = canvass_norm($kana);
    if ($address === '') {
        throw new InvalidArgumentException('住所を書いてください');
    }
    if (mb_strlen($address) > CANVASS_ADDRESS_MAX) {
        throw new InvalidArgumentException('住所が長すぎます（' . CANVASS_ADDRESS_MAX . ' 字まで）');
    }
    if (mb_strlen($name) > CANVASS_NAME_MAX || mb_strlen($kana) > CANVASS_NAME_MAX) {
        throw new InvalidArgumentException('名前が長すぎます（' . CANVASS_NAME_MAX . ' 字まで）');
    }
    if ($position !== null) {
        canvass_check_position((float)$position[0], (float)$position[1]);
    }
    $full = canvass_full_address($address, canvass_meta($pdo, 'prefix'));
    $key = canvass_household_key($full);
    // 番地の無い住所（町名や丁目だけ）で地図に置いた家は、同じ町のほかの家とまとめないよう、位置を鍵に足す。
    if ($position !== null && !canvass_address_is_specific($full)) {
        $key .= sprintf('@%.5f,%.5f', (float)$position[0], (float)$position[1]);
    }
    $find = $pdo->prepare('SELECT id FROM households WHERE address_key = ?');
    $find->execute([$key]);
    // 位置は DB を握る前に探す（国土地理院を待つ間、ほかの人の記録を止めない）。
    $geo = ['status' => 'pending', 'lat' => null, 'lon' => null, 'title' => ''];
    if ($find->fetchColumn() === false) {
        $geo = $position !== null
            ? ['status' => 'manual', 'lat' => (float)$position[0], 'lon' => (float)$position[1], 'title' => '']
            : canvass_geocode($full, $fetch);
    }

    $pdo->beginTransaction();
    try {
        $find->execute([$key]);
        $id = $find->fetchColumn();
        $created = $id === false;
        if ($created) {
            $pdo->prepare("INSERT INTO households(address_key, address, lat, lon, geo_status, geo_title, added_by, added_by_id, added_at, updated_by, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), ?, datetime('now'))")
                ->execute([$key, $full, $geo['lat'], $geo['lon'], $geo['status'], $geo['title'],
                    mb_substr((string)($user['name'] ?? ''), 0, 100), (string)($user['id'] ?? ''), mb_substr((string)($user['name'] ?? ''), 0, 100)]);
            $id = (int)$pdo->lastInsertId();
            canvass_add_history($pdo, $id, $user, 'add', null, '');
        }
        $id = (int)$id;
        $personAdded = false;
        if ($name !== '') {
            // 同じ家に同じ名前の人がいれば足さない（取り込んだ人の鍵は生年月日なので、名前で見る）。
            $names = $pdo->prepare('SELECT name FROM people WHERE household_id = ?');
            $names->execute([$id]);
            $already = in_array(canvass_name_key($name), array_map('canvass_name_key', $names->fetchAll(PDO::FETCH_COLUMN)), true);
            if (!$already) {
                if ((int)$pdo->query('SELECT COUNT(*) FROM people')->fetchColumn() >= $maxPeople) {
                    throw new InvalidArgumentException('1 つの名簿に入れられるのは ' . number_format($maxPeople) . ' 人までです');
                }
                $pdo->prepare('INSERT OR IGNORE INTO people(household_id, person_key, name, kana) VALUES(?, ?, ?, ?)')
                    ->execute([$id, canvass_name_key($name) . '|addr:' . $key, $name, $kana]);
                if ($pdo->query('SELECT changes()')->fetchColumn() > 0) {
                    canvass_add_history($pdo, $id, $user, 'person', null, $name);
                    $personAdded = true;
                }
            }
        }
        $pdo->commit();
    } catch (Throwable $e) {
        if ($pdo->inTransaction()) {
            $pdo->rollBack();
        }
        throw $e;
    }
    return ['id' => $id, 'created' => $created, 'person_added' => $personAdded];
}

/** 住所が 1 軒を指すくらい細かいか。丁目のある住所は丁目のあとの番まで、無い住所は番地まであれば細かいと見る。 */
function canvass_address_is_specific(string $address): bool
{
    if (preg_match('/^(.*?)([0-9][0-9-]*)/u', canvass_address_key($address), $m) !== 1) {
        return false;
    }
    $nums = array_values(array_filter(explode('-', $m[2]), static fn(string $n): bool => $n !== ''));
    $chome = preg_match('/[0-9〇一二三四五六七八九十]+丁目/u', canvass_norm($address)) === 1;
    return count($nums) >= ($chome ? 2 : 1);
}

/**
 * 地図で置いた位置の住所（市区町村と町名まで）を国土地理院で調べる。送るのは位置だけ。
 * 「家を足す」の住所の欄に初めから入れ、番地は回る人が書き足す。分からなければ空。
 * @param callable(string): ?string|null $fetch 試験用（canvass_geocode と同じ）
 */
function canvass_reverse_geocode(float $lat, float $lon, ?callable $fetch = null): string
{
    $fetch ??= 'canvass_http_get';
    $body = $fetch(sprintf('https://mreversegeocoder.gsi.go.jp/reverse-geocoder/LonLatToAddress?lat=%.6f&lon=%.6f', $lat, $lon));
    $data = is_string($body) ? json_decode($body, true) : null;
    $code = is_array($data) ? (string)($data['results']['muniCd'] ?? '') : '';
    $town = is_array($data) ? canvass_norm((string)($data['results']['lv01Nm'] ?? '')) : '';
    if (preg_match('/^[0-9]{4,5}$/', $code) !== 1) {
        return '';
    }
    $code = str_pad($code, 5, '0', STR_PAD_LEFT);
    $index = load_municipality_master_index();
    // 政令市の区（川崎市川崎区は 14131）は、市の番号（14130）で市の名前にする。区の名前は回る人が書き足す。
    $entry = $index[$code] ?? $index[substr($code, 0, 4) . '0'] ?? null;
    $city = $entry !== null ? (preg_replace('/\s+/u', '', (string)$entry['full_name']) ?? '') : '';
    if ($city === '') {
        return '';
    }
    return $city . (in_array($town, ['', '-', '－'], true) ? '' : $town);
}

/** 地図から足した家を消せる人か。足した人と、名簿の管理者。名簿から取り込んだ家は誰も消せない（名簿ごと消す）。 */
function canvass_can_delete(PDO $pdo, int $id, array $user, bool $canManage): bool
{
    $stmt = $pdo->prepare('SELECT added_at, added_by_id FROM households WHERE id = ?');
    $stmt->execute([$id]);
    $row = $stmt->fetch();
    if ($row === false || $row['added_at'] === null) {
        return false;
    }
    return $canManage || ((string)$row['added_by_id'] !== '' && (string)$row['added_by_id'] === (string)($user['id'] ?? ''));
}

/** 地図から足した家を消す（住所の書き間違いなど）。その家の人と記録も消える。 */
function canvass_delete_household(PDO $pdo, int $id, array $user, bool $canManage): bool
{
    $exists = $pdo->prepare('SELECT 1 FROM households WHERE id = ?');
    $exists->execute([$id]);
    if ($exists->fetchColumn() === false) {
        return false;
    }
    if (!canvass_can_delete($pdo, $id, $user, $canManage)) {
        throw new InvalidArgumentException('削除できるのは、地図から追加した家だけです（追加した人と管理者が削除できます）');
    }
    $pdo->prepare('DELETE FROM households WHERE id = ?')->execute([$id]);
    return true;
}

function canvass_add_history(PDO $pdo, int $id, array $user, string $kind, ?string $status, string $note): void
{
    $pdo->prepare('INSERT INTO history(household_id, line_user_id, user_name, kind, status, note) VALUES(?, ?, ?, ?, ?, ?)')
        ->execute([$id, (string)($user['id'] ?? ''), mb_substr((string)($user['name'] ?? ''), 0, 100), $kind, $status, $note]);
}

/** 状態ごとの軒数と、位置の探し具合。 */
function canvass_summary(PDO $pdo): array
{
    $status = array_fill_keys(array_keys(CANVASS_STATUSES), 0);
    foreach ($pdo->query('SELECT status, COUNT(*) AS n FROM households GROUP BY status') as $row) {
        $status[(string)$row['status']] = (int)$row['n'];
    }
    $geo = [];
    foreach ($pdo->query('SELECT geo_status, COUNT(*) AS n FROM households GROUP BY geo_status') as $row) {
        $geo[(string)$row['geo_status']] = (int)$row['n'];
    }
    return [
        'households' => array_sum($status),
        'people' => (int)$pdo->query('SELECT COUNT(*) FROM people')->fetchColumn(),
        'status' => $status,
        'geo' => $geo,
    ];
}

/**
 * 名簿の使われ方（サイト管理者の利用状況。doc/groups.md 2.9）。数と日時だけを返す。
 * 運営者は名簿の中身を見ない約束（/terms/#groups）なので、氏名・住所・メモと、署名をもらえたかなどの内訳は読まない。
 * people は記録した人を名簿をまたいで数えるための LINE の ID で、画面には出さない。
 * @return array{total: int, touched: int, week: int, month: int, people: list<string>, last: ?string}
 */
function canvass_usage(string $project, string $weekAgo, string $monthAgo): array
{
    $pdo = groups_open_readonly(canvass_db_path($project));
    $count = $pdo->prepare('SELECT COUNT(DISTINCT household_id) FROM history WHERE created_at >= ?');
    $since = static function (string $time) use ($count): int {
        $count->execute([$time]);
        return (int)$count->fetchColumn();
    };
    $people = $pdo->prepare("SELECT DISTINCT line_user_id FROM history WHERE created_at >= ? AND line_user_id <> ''");
    $people->execute([$monthAgo]);
    $last = $pdo->query('SELECT MAX(created_at) FROM history')->fetchColumn();
    return [
        'total' => (int)$pdo->query('SELECT COUNT(*) FROM households')->fetchColumn(),
        'touched' => $since(''), 'week' => $since($weekAgo), 'month' => $since($monthAgo),
        'people' => array_map('strval', $people->fetchAll(PDO::FETCH_COLUMN)),
        'last' => is_string($last) && $last !== '' ? $last : null,
    ];
}

/** DB の時刻（UTC の "YYYY-MM-DD HH:MM:SS"）を日本時間の「2026-12-13 12:29」にする。 */
function canvass_jst(string $utc): string
{
    try {
        return (new DateTimeImmutable($utc, new DateTimeZone('UTC')))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format('Y-m-d H:i');
    } catch (Exception) {
        return $utc;
    }
}
