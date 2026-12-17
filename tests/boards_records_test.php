<?php
declare(strict_types=1);

// 掲示場のグループの記録（domains/election_poster_boards/php/records.php）と、招待の QR（lib/qr.php）と、
// 「党派を問わず使う」ための案内・配備の決まり。`php tests/boards_records_test.php` で走る。
// doc/groups.md の 2.8・3.5・3.6・3.7 の表を確かめる。QR が読めるかは tests/test_qr.py（OpenCV）で確かめる。

$root = dirname(__DIR__);
$tmp = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'boards_records_test_' . bin2hex(random_bytes(4));
mkdir($tmp);
putenv('MIYABE_GROUPS_DIR=' . $tmp . DIRECTORY_SEPARATOR . 'groups');
putenv('MIYABE_BOARDS_RECORDS_DIR=' . $tmp . DIRECTORY_SEPARATOR . 'records');
putenv('MIYABE_CANVASS_DIR=' . $tmp . DIRECTORY_SEPARATOR . 'canvass');

require_once $root . '/domains/election_poster_boards/php/records.php';
require_once $root . '/domains/canvass/php/canvass.php';
require_once $root . '/domains/groups/php/invite_share.php';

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
function denied(callable $fn, string $needle = ''): bool
{
    try {
        $fn();
    } catch (GroupsDenied $e) {
        return $needle === '' || str_contains($e->getMessage(), $needle);
    }
    return false;
}
/** 記録を開けないこと（HTTP の番号と、文の一部）。 */
function refused(callable $fn, int $status, string $needle = ''): bool
{
    try {
        $fn();
    } catch (BoardsRecordDenied $e) {
        return $e->status === $status && ($needle === '' || str_contains($e->getMessage(), $needle));
    }
    return false;
}

$adminIds = load_config()['ADMIN_LINE_IDS'] ?? [];
$admin = ['id' => (string)($adminIds[0] ?? ''), 'name' => 'サイト管理者'];
if ($admin['id'] === '') {
    fwrite(STDERR, "FAIL: 試験には data/config.json か data/config.example.json の ADMIN_LINE_IDS が要ります\n");
    exit(1);
}
$leader = ['id' => 'U-leader', 'name' => '管理者'];
$member = ['id' => 'U-member', 'name' => 'メンバー'];
$outsider = ['id' => 'U-outsider', 'name' => '関係ない人'];
$kawasaki = '14130-kawasaki-shi';
$choices = [$kawasaki => '川崎市', '13212-hino-shi' => '日野市'];

$pdo = groups_open();
$g = groups_create($pdo, '掲示の会', $leader, true);
$inv = groups_create_invite($pdo, $g, $leader, 'member', 168, 5);
groups_accept_invite($pdo, $inv['token'], $member);
$g = groups_find_by_id($pdo, (int)$g['id']);

// ---- 3.6 記録を作る ----
check('メンバーは記録を作れない', denied(fn() => boards_record_create($pdo, $g, $member, $kawasaki, '', $choices), '管理者'));
check('グループの外の人は作れない', denied(fn() => boards_record_create($pdo, $g, $outsider, $kawasaki, '', $choices)));
check('掲示場の一覧が無い自治体は選べない', denied(fn() => boards_record_create($pdo, $g, $leader, '27214-tondabayashi-shi', '', $choices), '自治体'));
check('添え書きは 40 字まで', denied(fn() => boards_record_create($pdo, $g, $leader, $kawasaki, str_repeat('あ', 41), $choices), '40'));
$r1 = boards_record_create($pdo, $g, $leader, $kawasaki, ' 2027年4月　市議選 ', $choices);
$item = groups_item_find($pdo, 'boards', $r1);
check('管理者が作れる（規約の同意はあらためて求めない）', $item !== null && preg_match(GROUPS_SLUG_PATTERN, $r1) === 1);
check('題名は自治体の名前と添え書き（空白はまとめる）', $item['title'] === '川崎市 2027年4月 市議選');
check('開く URL は自治体の地図に ?r=', $item['url'] === '/boards/' . $kawasaki . '/?r=' . $r1 && $item['noun'] === 'ポスター貼りの記録' && groups_item_noun(['tool' => 'boards', 'noun' => '掲示場の記録']) === 'ポスター貼りの記録');
check('記録の DB を MIYABE_BOARDS_RECORDS_DIR の下に作る', is_file($tmp . DIRECTORY_SEPARATOR . 'records' . DIRECTORY_SEPARATOR . $r1 . DIRECTORY_SEPARATOR . 'tasks.sqlite'));
check('記録の DB に自治体を置く', boards_record_municipality($r1) === $kawasaki);
$db = new PDO('sqlite:' . boards_record_db_path($r1), null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$schemaOf = static function (PDO $pdo): array {
    return $pdo->query("SELECT type, name, sql FROM sqlite_master WHERE name NOT IN ('meta', 'sqlite_sequence') AND name NOT LIKE 'sqlite_autoindex%' ORDER BY type, name")->fetchAll(PDO::FETCH_NUM);
};
$shared = new PDO('sqlite::memory:', null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$shared->exec((string)file_get_contents($root . '/domains/election_poster_boards/tools/schema/tasks.sql'));
check('表・索引・トリガーは共有の記録（tasks.sql）と同じ', $schemaOf($db) === $schemaOf($shared) && count($schemaOf($db)) === 8);
$db->exec("INSERT INTO task_status(board_code, status, updated_by) VALUES('A-1', 'in_progress', 1)");
$db->exec("UPDATE task_status SET status = 'done', updated_by = 2, last_comment = '貼った' WHERE board_code = 'A-1'");
$hist = $db->query('SELECT board_code, user_id, old_status, new_status, note FROM status_history')->fetchAll(PDO::FETCH_NUM);
check('状態を変えると履歴が残る（トリガー）', $hist === [['A-1', 2, 'in_progress', 'done', '貼った']]);
$db = null;
$shared = null;
$events = groups_events($pdo, (int)$g['id']);
check('作ったことをグループの記録に残す', ($events[0]['kind'] ?? '') === 'item_created' && str_contains((string)$events[0]['detail'], 'ポスター貼りの記録「川崎市 2027年4月 市議選」'));
$r2 = boards_record_create($pdo, $g, $leader, '13212-hino-shi', '', $choices);
check('添え書きが無ければ自治体の名前だけ', groups_item_find($pdo, 'boards', $r2)['title'] === '日野市');

// 上限（1 グループ 20 件。サイト管理者は上限なし）
for ($i = 3; $i <= BOARDS_RECORD_LIMIT; $i++) {
    boards_record_create($pdo, $g, $leader, $kawasaki, '予備 ' . $i, $choices);
}
check('管理者は 20 件まで作れる', count(groups_items($pdo, (int)$g['id'], 'boards')) === BOARDS_RECORD_LIMIT);
check('21 件目は作れない（言葉は「件」）', denied(fn() => boards_record_create($pdo, $g, $leader, $kawasaki, '', $choices), '20 件まで'));
$rAdmin = boards_record_create($pdo, $g, $admin, $kawasaki, 'サイト管理者の分', $choices);
check('サイト管理者は上限を超えて作れる', count(groups_items($pdo, (int)$g['id'], 'boards')) === BOARDS_RECORD_LIMIT + 1);
check('名簿の上限と記録の上限は別に数える', canvass_roster_create($pdo, $g, $leader, '名簿', '', true) !== '');
check('一覧: メンバーにも見える', count(boards_records_for_user($pdo, $member)) === BOARDS_RECORD_LIMIT + 1);
check('一覧: 外の人には見えない', boards_records_for_user($pdo, $outsider) === []);
check('一覧: 管理者は消せる・メンバーは消せない', boards_records_for_user($pdo, $leader)[0]['can_manage'] === true && boards_records_for_user($pdo, $member)[0]['can_manage'] === false);

// ---- 3.5 記録を開けるか ----
check('管理者は開ける', boards_record_resolve($pdo, $r1, $kawasaki, $leader)['role'] === 'leader');
$ctx = boards_record_resolve($pdo, $r1, $kawasaki, $member);
check('メンバーは開ける（書く DB は記録の DB）', $ctx['role'] === 'member' && $ctx['tasks_path'] === boards_record_db_path($r1) && $ctx['can_manage'] === false);
check('サイト管理者は開ける', boards_record_resolve($pdo, $r1, $kawasaki, $admin)['can_manage'] === true);
check('ログインしていなければ 401', refused(fn() => boards_record_resolve($pdo, $r1, $kawasaki, null), 401));
check('外の人は 403', refused(fn() => boards_record_resolve($pdo, $r1, $kawasaki, $outsider), 403, 'グループに入っている人だけ'));
check('形の違う ID は 404', refused(fn() => boards_record_resolve($pdo, '../etc', $kawasaki, $leader), 404));
check('無い記録は 404', refused(fn() => boards_record_resolve($pdo, 'zzzzzzzzzz', $kawasaki, $leader), 404, '見つかりません'));
check('URL の自治体を書き換えても開けない（3.7）', refused(fn() => boards_record_resolve($pdo, $r1, '13212-hino-shi', $leader), 404, '自治体が違います'));
check('名簿の ID を記録として開けない（道具が違う）', refused(fn() => boards_record_resolve($pdo, groups_items($pdo, (int)$g['id'], 'canvass')[0]['slug'], $kawasaki, $leader), 404));
check('r の読み取り: 無ければ共有の記録（null）・形が違えば \'\'', boards_record_param(null) === null && boards_record_param('') === null && boards_record_param('abc') === '' && boards_record_param(['x']) === '' && boards_record_param($r1) === $r1);

// 閉じたグループ
groups_close($pdo, $g, $admin);
$g = groups_find_by_id($pdo, (int)$g['id']);
check('閉じたグループ: メンバーは開けない', refused(fn() => boards_record_resolve($pdo, $r1, $kawasaki, $member), 403, '閉じています'));
check('閉じたグループ: 管理者も開けない', refused(fn() => boards_record_resolve($pdo, $r1, $kawasaki, $leader), 403));
check('閉じたグループ: サイト管理者は開ける', boards_record_resolve($pdo, $r1, $kawasaki, $admin)['role'] === 'admin');
check('閉じたグループ: 管理者は記録を作れない', denied(fn() => boards_record_create($pdo, $g, $leader, $kawasaki, '', $choices)));
check('閉じたグループ: 管理者は記録を消せない', denied(fn() => boards_record_delete($pdo, $g, $leader, $r2, true)));
groups_reopen($pdo, $g, $admin);
$g = groups_find_by_id($pdo, (int)$g['id']);

// 外された人
groups_remove_member($pdo, $g, $leader, $member['id']);
check('外された人は開けない（3.7）', refused(fn() => boards_record_resolve($pdo, $r1, $kawasaki, $member), 403));

// ---- 3.6 記録を消す ----
check('グループを消すのは記録が残っていると断る', denied(fn() => groups_delete($pdo, $g, $leader, true), 'ポスター貼りの記録'));
check('消すには確かめが要る', denied(fn() => boards_record_delete($pdo, $g, $leader, $r1, false), '元に戻せない'));
check('外された人は消せない', denied(fn() => boards_record_delete($pdo, $g, $member, $r1, true)));
boards_record_delete($pdo, $g, $leader, $r1, true);
check('消すと登録が消える', groups_item_find($pdo, 'boards', $r1) === null);
check('消すと置き場所（フォルダごと）が消える', !is_dir(dirname(boards_record_db_path($r1))));
check('消した記録は開けない（3.7）', refused(fn() => boards_record_resolve($pdo, $r1, $kawasaki, $leader), 404));
check('消したことをグループの記録に残す', groups_events($pdo, (int)$g['id'])[0]['kind'] === 'item_deleted');
check('同じ記録を二度消すと断る', denied(fn() => boards_record_delete($pdo, $g, $leader, $r1, true)));

// 記録を作るのとグループを消すのが同時（3.7）: 先にグループを消したら、古い配列で作ろうとしても断る。
$g2 = groups_create($pdo, '別の会', $leader, true);
groups_delete($pdo, $g2, $leader, true);
check('消したグループには記録を作れない（古い配列でも）', denied(fn() => boards_record_create($pdo, $g2, $leader, $kawasaki, '', $choices), '見つかりません'));

// ---- ログインのあとに戻る道 ----
check('戻ってよい道: 記録の一覧と記録の地図', boards_is_return_path('/boards/records.php') && boards_is_return_path('/boards/' . $kawasaki . '/?r=' . $r2));
check('戻ってよくない道', !boards_is_return_path('/boards/records.php?x=1') && !boards_is_return_path('https://evil.example/') && !boards_is_return_path('/boards/' . $kawasaki . '/?r=' . $r2 . '&x=1'));
$_SESSION['login_return_path'] = '/boards/records.php';
$back1 = poster_boards_after_login_location();
$_SESSION['login_return_path'] = '/boards/14130-kawasaki-shi/?r=abcdefghij';
$back2 = poster_boards_after_login_location();
check('LINE のログインのあとも同じ形で戻す（poster_boards_after_login_location）', $back1 === '/boards/records.php' && $back2 === '/boards/14130-kawasaki-shi/?r=abcdefghij');

// ---- 招待の QR（R15） ----
$m = qr_matrix('a');
check('QR: 短いものは型番 1（21 升）', count($m) === 21 && count($m[0]) === 21);
check('QR: 位置検出の模様（左上の角は黒、7 升目の隣は白）', $m[0][0] === true && $m[0][6] === true && $m[0][7] === false);
$long = qr_matrix(str_repeat('x', 213));
check('QR: 213 バイトまで（型番 10・57 升）', count($long) === 57);
$tooLong = false;
try {
    qr_matrix(str_repeat('x', 214));
} catch (InvalidArgumentException) {
    $tooLong = true;
}
check('QR: 長すぎれば止める', $tooLong);
$svg = qr_svg('https://tools.miya.be/groups/join.php?t=abc', '<招待>');
check('QR: SVG は外のものを読まず、名前はエスケープする', str_starts_with($svg, '<svg ') && !str_contains($svg, 'href') && str_contains($svg, 'aria-label="&lt;招待&gt;"'));
$html = groups_invite_share_html(['name' => '<会>', 'slug' => 'aaaaaaaaaa'], ['token' => 'TOKEN-123', 'role' => 'member', 'max_uses' => 5, 'expires_at' => '2026-12-20 00:00:00']);
check('招待の欄: リンク・LINE・QR・印刷を出す', str_contains($html, '/groups/join.php?t=TOKEN-123') && str_contains($html, 'line.me/R/share') && str_contains($html, '<svg ') && str_contains($html, 'invite-print'));
check('招待の欄: グループの名前はエスケープする', str_contains($html, '「&lt;会&gt;」への招待') && !str_contains($html, '<会>'));

// ---- 誰でも読める API に LINE の ID を出さない（1.3） ----
foreach (['api/query.php', 'api/tasks.php', 'api/stats.php', 'api/kml.php'] as $f) {
    $src = (string)file_get_contents($root . '/domains/election_poster_boards/http/boards/' . $f);
    check("{$f} は updated_by_line_id を返さない", !str_contains($src, 'updated_by_line_id'));
}
check('地図の JS も LINE の ID を比べない', !str_contains((string)file_get_contents($root . '/app/boards/assets/js/main.js'), 'updated_by_line_id'));

// ---- 配備（記録はサーバーにだけある。同期の --delete で消さない） ----
$deploy = (string)file_get_contents($root . '/deploy/deploy.py');
check('配備は data/boards/records を同期しない（消さない）', str_contains($deploy, '"exclude:/records/"'));
check('配備は記録の置き場所をほかの人に読ませない（2770）', str_contains($deploy, 'for d in canvass groups boards/records alerts login; do') && str_contains($deploy, '-path {dest_dir}/data/boards/records -prune'));

// ---- 案内の頁（R16）の数は、道具の上限と同じ ----
$team = (string)file_get_contents($root . '/app/team/index.php');
check('案内の頁の上限の数が道具と同じ', str_contains($team, 'グループは ' . GROUPS_CREATE_LIMIT . ' つまで')
    && str_contains($team, '名簿は 1 グループ ' . CANVASS_ROSTER_LIMIT . ' つまで')
    && str_contains($team, number_format(CANVASS_PEOPLE_MAX) . ' 人まで')
    && str_contains($team, 'ポスター貼りツールの記録は 1 グループ ' . BOARDS_RECORD_LIMIT . ' 件まで'));
check('案内の頁は道具のコードを読み込まない（セッションを始めない）', !str_contains($team, 'records.php\'') && !str_contains($team, 'canvass.php\''));
$terms = (string)file_get_contents($root . '/app/terms/index.php');
check('規約: 公職選挙法などで禁じられた使い方をしない', str_contains($terms, '選挙運動のための戸別訪問など、公職選挙法その他の法令で禁じられた使い方はしないでください。'));
check('規約: 党派や立場で使える人を分けない', str_contains($terms, '運営者は、党派や立場によって、グループを作れる人や使える人を分けません。'));
check('規約: 記録の上限', str_contains($terms, 'ポスター貼りツールの記録は1グループ' . BOARDS_RECORD_LIMIT . '件まで'));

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
