<?php
declare(strict_types=1);

// 利用状況（/login/usage.php、lib/site_usage.php）。`php tests/usage_test.php` で走る。doc/groups.md 2.9 を確かめる。
// 数が合うことと、名簿の中身・状態の内訳・人の名前や ID が画面に出ないこと、サイト管理者でなければ開けないことを見る。

$root = dirname(__DIR__);
$tmp = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'usage_test_' . bin2hex(random_bytes(4));
mkdir($tmp);
foreach (['MIYABE_GROUPS_DIR' => 'groups', 'MIYABE_BOARDS_RECORDS_DIR' => 'records', 'MIYABE_CANVASS_DIR' => 'canvass', 'MIYABE_BOARDS_USERS_DB' => 'users.sqlite'] as $name => $part) {
    putenv($name . '=' . $tmp . DIRECTORY_SEPARATOR . $part);
}
require_once $root . '/lib/site_usage.php';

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
$now = time();
$ago = static fn(int $days): string => gmdate('Y-m-d H:i:s', $now - $days * 86400);

$users = new PDO('sqlite:' . $tmp . DIRECTORY_SEPARATOR . 'users.sqlite', null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$users->exec((string)file_get_contents($root . '/domains/election_poster_boards/tools/schema/users.sql'));
$users->prepare('INSERT INTO users(line_user_id, name, created_at) VALUES(?, ?, ?), (?, ?, ?)')->execute(['U-leader', '秘密の管理者', $ago(100), 'U-member', '秘密のボランティア', $ago(2)]);
$users = null;

$pdo = groups_open();
$leader = ['id' => 'U-leader', 'name' => '秘密の管理者'];
$member = ['id' => 'U-member', 'name' => '秘密のボランティア'];
$used = groups_create($pdo, '使っている会', $leader, true, $now - 50 * 86400);
$invite = groups_create_invite($pdo, $used, $leader, 'member', 168, 5);
groups_accept_invite($pdo, $invite['token'], $member);
$idle = groups_create($pdo, '作っただけの会 <b>', $leader, true, $now - 86400);

// 名簿: 3 軒。きょう 1 軒（2 回）、20 日前に 1 軒（別の人）、残りの 1 軒はまだ。
$roster = canvass_roster_create($pdo, $used, $leader, 'テストの名簿', '', true);
$canvass = canvass_open($roster);
foreach ([1, 2, 3] as $i) {
    $canvass->prepare('INSERT INTO households(id, address_key, address, status, memo) VALUES(?, ?, ?, ?, ?)')->execute([$i, "k{$i}", "秘密町{$i}番地", 'signed', '秘密のメモ']);
}
$history = $canvass->prepare('INSERT INTO history(household_id, line_user_id, user_name, kind, status, note, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)');
$history->execute([1, 'U-leader', '秘密の管理者', 'status', 'signed', '', $ago(0)]);
$history->execute([1, 'U-leader', '秘密の管理者', 'memo', null, '秘密のメモ', $ago(0)]);
$history->execute([2, 'U-member', '秘密のボランティア', 'status', 'refused', '', $ago(20)]);
$history = $canvass = null;
$usage = canvass_usage($roster, $ago(7), $ago(30));
check('名簿: 家の数と、記録した家の数（同じ家は 1 と数える）', $usage['total'] === 3 && $usage['touched'] === 2 && $usage['week'] === 1 && $usage['month'] === 2);
check('名簿: 記録した人と最後の記録', count($usage['people']) === 2 && $usage['last'] === $ago(0));

// 貼りの記録: 初めて付けた状態は履歴に残らない。それでも数える。
$record = boards_record_create($pdo, $used, $leader, '14130-kawasaki-shi', '', ['14130-kawasaki-shi' => '川崎市']);
$tasks = new PDO('sqlite:' . boards_record_db_path($record), null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$put = $tasks->prepare("INSERT INTO task_status(board_code, status, updated_by, updated_at) VALUES(?, 'done', ?, ?)");
$put->execute(['1-1', 1, $ago(3)]);
$put->execute(['1-2', 2, $ago(40)]);
check('貼りの記録: 履歴に残らない初めの状態も数える', (int)$tasks->query('SELECT COUNT(*) FROM status_history')->fetchColumn() === 0);
$usage = boards_record_usage('14130-kawasaki-shi', boards_record_db_path($record), $ago(7), $ago(30));
check('貼りの記録: 掲示場の数・期間・人', $usage['touched'] === 2 && $usage['week'] === 1 && $usage['month'] === 1 && $usage['people'] === ['1'] && $usage['last'] === $ago(3));
$put = $tasks = null;

// 共有の記録: 川崎市は使われている。日野市はファイルがあるだけ、佐倉市はファイルも無い。
$shared = [];
foreach (['14130-kawasaki-shi' => 1, '13212-hino-shi' => 0] as $slug => $rows) {
    $shared[$slug] = $tmp . DIRECTORY_SEPARATOR . $slug . '.sqlite';
    boards_record_init_db($shared[$slug], $slug);
    if ($rows > 0) {
        $db = new PDO('sqlite:' . $shared[$slug]);
        $db->prepare("INSERT INTO task_status(board_code, status, updated_by, updated_at) VALUES('9-9', 'issue', 1, ?)")->execute([$ago(1)]);
        $db = null;
    }
}
$shared['12212-sakura-shi'] = $tmp . DIRECTORY_SEPARATOR . 'none.sqlite';
$report = site_usage_report($pdo, $now, $shared);
check('最後の記録が新しいグループが先。作っただけのグループも出る', array_column($report['groups'], 'name') === ['使っている会', '作っただけの会 <b>'] && $report['groups'][1]['items'] === []);
check('グループの人数', $report['groups'][0]['leaders'] === 1 && $report['groups'][0]['members'] === 1 && $report['people'] === 2);
check('道具ごとの合計', $report['tools']['canvass']['items'] === 1 && $report['tools']['canvass']['groups'] === 1 && $report['tools']['canvass']['people'] === 2 && $report['tools']['boards']['touched'] === 2);
check('共有の記録は使われている自治体だけ。ほかは名前を並べる', array_column($report['shared'], 'slug') === ['14130-kawasaki-shi'] && $report['tools']['shared']['items'] === 1 && count($report['unused']) === 2);
check('LINE でログインした人', $report['login'] === ['total' => 2, 'new' => 1]);
check('報告に人の ID と名簿の中身が入らない', !preg_match('/U-leader|U-member|秘密/u', (string)json_encode($report, JSON_UNESCAPED_UNICODE)));

// 数えるときに DB を書き換えない・無い DB を作らない。
$before = md5_file(canvass_db_path($roster));
canvass_usage($roster, $ago(7), $ago(30));
check('数えても名簿の DB は変わらない', md5_file(canvass_db_path($roster)) === $before);
try {
    canvass_usage('nothere', $ago(7), $ago(30));
    $threw = false;
} catch (RuntimeException) {
    $threw = true;
}
check('無い名簿は作らずに断る', $threw && !is_dir(dirname(canvass_db_path('nothere'))));
unlink(boards_record_db_path($record));
$broken = site_usage_report($pdo, $now, $shared);
check('1 つ読めなくても、ほかは出す', $broken['groups'][0]['items'][1]['usage'] === null && $broken['tools']['canvass']['touched'] === 2);

// 画面。別の PHP で、その人としてログインした形で開く。
$page = static function (?array $user) use ($root): string {
    $code = 'require ' . var_export($root . '/domains/election_poster_boards/php/runtime.php', true) . '; $_SESSION["user"] = json_decode(' . var_export((string)json_encode($user), true) . ', true);'
        . 'register_shutdown_function(function () { echo "\n[status ", http_response_code(), "][return ", $_SESSION["login_return_path"] ?? "", "]"; }); require ' . var_export($root . '/app/login/usage.php', true) . ';';
    $file = tempnam(sys_get_temp_dir(), 'usage');
    file_put_contents($file, '<?php ' . $code);
    $out = (string)shell_exec(escapeshellarg(PHP_BINARY) . ' ' . escapeshellarg($file) . ' 2>&1');
    unlink($file);
    return $out;
};
$adminId = (string)((load_config()['ADMIN_LINE_IDS'] ?? [])[0] ?? '');
$html = $page(['id' => $adminId, 'name' => 'サイト管理者']);
check('サイト管理者には出る。名前はエスケープする', str_contains($html, '<h1>利用状況</h1>') && str_contains($html, '使っている会') && str_contains($html, '作っただけの会 &lt;b&gt;') && str_contains($html, 'noindex'));
check('読めない記録はそう出す', str_contains($html, '読み込めませんでした'));
check('画面に名簿の中身・人の名前・ID が出ない', !preg_match('/U-leader|U-member|秘密|署名済み|お断り/u', $html));
$html = $page($leader);
check('グループの管理者には出さない', str_contains($html, '[status 403]') && str_contains($html, 'サイト管理者のみ閲覧できます') && !str_contains($html, '使っている会'));
$html = $page(null);
check('ログインしていなければログインへ送り、済んだら戻す', str_contains($html, '[return /login/usage.php]') && !str_contains($html, '使っている会'));
$_SESSION['login_return_path'] = '/login/usage.php';
check('ログインのあとの戻り先にある', poster_boards_after_login_location() === '/login/usage.php');
$portal = (string)file_get_contents($root . '/app/login/index.php');
check('入口はサイト管理者の画面の欄にだけある', substr_count($portal, '/login/usage.php') === 1 && strpos($portal, '/login/usage.php') > strpos($portal, 'サイト管理者の画面</h2>'));
$privacy = (string)file_get_contents($root . '/app/privacy/index.php');
check('プライバシーポリシーに、サイト管理者が見る数を書いてある', str_contains($privacy, '利用状況として') && str_contains($privacy, '2026年12月25日（'));

// 片付け
$pdo = null;
$it = new RecursiveIteratorIterator(new RecursiveDirectoryIterator($tmp, FilesystemIterator::SKIP_DOTS), RecursiveIteratorIterator::CHILD_FIRST);
foreach ($it as $f) {
    $f->isDir() ? @rmdir($f->getPathname()) : @unlink($f->getPathname());
}
@rmdir($tmp);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件失敗\n");
    exit(1);
}
echo "すべて OK\n";
