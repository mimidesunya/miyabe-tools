<?php
declare(strict_types=1);

// 戸別訪問マップ（domains/canvass）。`php tests/canvass_test.php` で走る。名簿はダミーだけを使う。

$root = dirname(__DIR__);
$tmp = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'canvass_test_' . bin2hex(random_bytes(4));
mkdir($tmp);
putenv('MIYABE_CANVASS_DIR=' . $tmp);
putenv('MIYABE_GROUPS_DIR=' . $tmp . DIRECTORY_SEPARATOR . 'groups');

require_once $root . '/domains/canvass/php/canvass.php';
require_once $root . '/domains/canvass/tools/make_dummy.php';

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

// ---- xlsx ----
$sheets = [['name' => '一', 'rows' => [['氏名', '生年月日'], ['A&B <x>', 12345], [null, 1.5]]]];
foreach ([false => '無圧縮・インライン文字列', true => 'deflate・共有文字列（Excel と同じ形）'] as $excel => $label) {
    $read = canvass_xlsx_read(canvass_xlsx_build($sheets, (bool)$excel));
    check('xlsx を読む: ' . $label, $read === [['name' => '一', 'rows' => [['氏名', '生年月日'], ['A&B <x>', 12345], [null, 1.5]]]]);
}
$threw = false;
try {
    canvass_xlsx_read('not a zip');
} catch (RuntimeException) {
    $threw = true;
}
check('xlsx でないファイルは分かる言葉で止める', $threw);

// ---- 正規化 ----
$keys = array_map('canvass_address_key', ['大阪府富田林市若松町１丁目２番３号', '大阪府富田林市若松町一丁目2-3', '大阪府富田林市若松町1－2－3', '大阪府富田林市若松町 1ー2ー3']);
check('住所の書き方の違いを同じ家にする', count(array_unique($keys)) === 1 && $keys[0] === '大阪府富田林市若松町1-2-3');
check('建物名と部屋は残し、カタカナの長音は消さない', canvass_address_key('若松町1-2-3 コーポ富田101') === '若松町1-2-3コーポ富田101');
check('家の鍵は都道府県の有無で変わらない', canvass_household_key('大阪府富田林市若松町1-2-3') === canvass_household_key('富田林市若松町1丁目2番3号') && canvass_household_key('大阪府富田林市若松町1-2-3') === '富田林市若松町1-2-3');
check('「10番地の5」', canvass_address_key('喜志町10番地の5') === '喜志町10-5');
check('住所の頭: 市が無ければ全部', canvass_full_address('喜志町5', '大阪府富田林市') === '大阪府富田林市喜志町5');
check('住所の頭: 市からなら都道府県だけ', canvass_full_address('富田林市若松町1', '大阪府富田林市') === '大阪府富田林市若松町1');
check('住所の頭: 別の市はその市のまま', canvass_full_address('河内長野市本町1', '大阪府富田林市') === '大阪府河内長野市本町1');
check('住所の頭: 都道府県からならそのまま', canvass_full_address('奈良県奈良市1', '大阪府富田林市') === '奈良県奈良市1');
check('生年月日: Excel の通し番号', canvass_parse_birth(12345)['birth'] === '1933-10-18' && canvass_parse_birth(12345.0)['birth'] === '1933-10-18');
check('生年月日: 和暦の略号と漢字', canvass_parse_birth('S10.4.1')['birth'] === '1935-04-01' && canvass_parse_birth('昭和10年4月1日')['birth'] === '1935-04-01' && canvass_parse_birth('Ｈ元．１．８')['birth'] === '1989-01-08');
check('生年月日: 西暦', canvass_parse_birth('1935/4/1')['birth'] === '1935-04-01');
check('生年月日: 読めないものは元の文字を残す', canvass_parse_birth('不明') === ['birth' => '', 'raw' => '不明'] && canvass_parse_birth('S10.2.30')['birth'] === '');
check('見出しの列を探す（届いた署名簿の形）', canvass_map_header(['氏名', '氏名②', 'フリガナ', '郵便番号', '住所１', '住所２', '生年月日']) === ['name' => 0, 'name2' => 1, 'kana' => 2, 'addr1' => 4, 'addr2' => 5, 'birth' => 6]);

// ---- 取り込み ----
$pdo = canvass_open('test');
check('名簿の DB は MIYABE_CANVASS_DIR の下', is_file($tmp . DIRECTORY_SEPARATOR . 'test' . DIRECTORY_SEPARATOR . 'canvass.sqlite'));
$roster = [
    ['name' => '政活費', 'rows' => [
        ['番号', '氏名', 'フリガナ', '姓', '名', '郵便番号', '住所１', '住所２', '生年月日'],
        [1, '山田　太郎', 'ヤマダ タロウ', null, null, null, '富田林市若松町', '1丁目2-3', 12345],
        [2, '山田　花子', 'ヤマダ ハナコ', null, null, null, '富田林市若松町', '一丁目２番３号', 'S12.5.6'],
        [3, '田中 一郎', 'タナカ イチロウ', null, null, null, '富田林市喜志町', '10番地', 15000],
        [null, null, null, null, null, null, null, null, null],
    ]],
    ['name' => '政活費冨病退職金', 'rows' => [
        ['氏名', '氏名②', 'フリガナ', '郵便番号', '住所１', '住所２', '生年月日'],
        ['山田太郎', '山田　正', 'ヤマダ タロウ', null, '富田林市若松町', '1-2-3', 12345.0],
        ['森 節子', null, '', null, '富田林市寺池台', '2丁目5-1', null],
    ]],
    ['name' => '見出しなし', 'rows' => [['a', 'b'], ['c', 'd']]],
];
$r = canvass_import($pdo, $roster, '大阪府富田林市');
check('同じ人（名前と生年月日）は 1 人にまとめ、同じ住所は 1 軒に', $r['people_new'] === 5 && $r['people_merged'] === 1 && $r['households_new'] === 3);
check('見出しの無いシートは理由を返して飛ばす', $r['sheets'][2]['skipped'] !== '' && $r['sheets'][0]['used'] === 3);
$taro = $pdo->query("SELECT * FROM people WHERE name = '山田 太郎'")->fetch();
check('両方の署名の人は出どころが 2 つ', $taro !== false && $taro['sources'] === "政活費\t政活費冨病退職金" && $taro['birth'] === '1933-10-18');
check('氏名②は同じ家の人として足す', (int)$pdo->query("SELECT COUNT(*) FROM people WHERE name = '山田 正' AND household_id = " . (int)$taro['household_id'])->fetchColumn() === 1);
check('住所に頭を付けて保存する', (string)$pdo->query('SELECT address FROM households WHERE id = ' . (int)$taro['household_id'])->fetchColumn() === '大阪府富田林市若松町1丁目2-3');

$user = ['id' => 'U-test-1', 'name' => '回る人'];
canvass_set_status($pdo, (int)$taro['household_id'], 'signed', '夕方に会えた', $user);
$again = canvass_import($pdo, $roster, '大阪府富田林市');
check('同じ名簿をもう一度取り込んでも増えず、記録は残る', $again['people_new'] === 0 && $again['households_new'] === 0
    && (int)$pdo->query('SELECT COUNT(*) FROM people')->fetchColumn() === 5
    && (string)$pdo->query('SELECT status FROM households WHERE id = ' . (int)$taro['household_id'])->fetchColumn() === 'signed');

// ---- 記録 ----
$hid = (int)$taro['household_id'];
$threw = false;
try {
    canvass_set_status($pdo, $hid, 'nope', '', $user);
} catch (InvalidArgumentException) {
    $threw = true;
}
check('決まっていない状態は受け付けない', $threw);
check('無い家は false', canvass_set_status($pdo, 99999, 'absent', '', $user) === false);
canvass_set_memo($pdo, $hid, '犬がいる', $user);
canvass_move($pdo, $hid, 34.5001, 135.6002, $user);
$detail = canvass_detail($pdo, $hid);
check('覚え・位置・履歴', $detail['memo'] === '犬がいる' && $detail['geo_status'] === 'manual' && count($detail['history']) === 3
    && $detail['history'][2]['note'] === '夕方に会えた' && $detail['history'][2]['user_name'] === '回る人');
$threw = false;
try {
    canvass_move($pdo, $hid, 0.0, 0.0, $user);
} catch (InvalidArgumentException) {
    $threw = true;
}
check('日本の外の位置は受け付けない', $threw);
$list = canvass_list($pdo);
check('地図の一覧に人と出どころが付く', count($list) === 3 && count($list[0]['p']) === 3 && $list[0]['p'][0]['src'] === ['政活費', '政活費冨病退職金']);
check('生年月日が読めない人は元の文字を一覧に出す', in_array('', array_column(array_merge(...array_column($list, 'p')), 'b'), true));

// ---- 位置 ----
$calls = [];
$fake = static function (string $url) use (&$calls): ?string {
    $q = rawurldecode(substr($url, strpos($url, 'q=') + 2));
    $calls[] = $q;
    if ($q === '大阪府富田林市喜志町10' || $q === '大阪府富田林市喜志町10番地') {
        return '[{"geometry":{"coordinates":[135.61,34.52]},"properties":{"title":"大阪府富田林市喜志町１０番"}}]';
    }
    if ($q === '大阪府富田林市寺池台2-5' || $q === '大阪府富田林市寺池台2丁目5') {
        return '[{"geometry":{"coordinates":[135.6,34.48]},"properties":{"title":"大阪府富田林市寺池台二丁目"}}]';
    }
    return '[]';
};
$found = canvass_geocode('大阪府富田林市喜志町10', $fake);
check('位置: 見つかれば found', $found === ['status' => 'found', 'lat' => 34.52, 'lon' => 135.61, 'title' => '大阪府富田林市喜志町１０番']);
check('位置の細かさ: 丁目と番まで合えば found', canvass_geocode_is_close('大阪府富田林市津々山台4丁目20-3', '大阪府富田林市津々山台四丁目２０番'));
check('位置の細かさ: 町名や丁目だけなら approx', !canvass_geocode_is_close('大阪府富田林市津々山台4丁目20-3', '大阪府富田林市津々山台四丁目')
    && !canvass_geocode_is_close('大阪府富田林市新堂3丁目16-28', '大阪府富田林市新堂')
    && !canvass_geocode_is_close('富田林市津々山台635番地', '大阪府富田林市津々山台'));
check('位置の細かさ: 別の町なら approx', !canvass_geocode_is_close('大阪府富田林市金剛伏山台5丁目5-1', '大阪府河内長野市本町５番'));
$calls = [];
$approx = canvass_geocode('大阪府富田林市寺池台2-5-1', $fake);
check('位置: 番地を削って見つかれば approx', $approx['status'] === 'approx' && $calls === ['大阪府富田林市寺池台2-5-1', '大阪府富田林市寺池台2-5']);
check('位置: 見つからなければ not_found', canvass_geocode('どこでもない', $fake)['status'] === 'not_found');
check('位置の候補: 建物名と番地を落としていく（丁目は丁目のまま）', canvass_geocode_candidates('寺池台2丁目5-1 コーポ富田101') === ['寺池台2丁目5-1コーポ富田101', '寺池台2丁目5-1', '寺池台2丁目5', '寺池台2丁目', '寺池台']);
$pending = canvass_geocode_pending($pdo, 10, $fake, 0);
$summary = canvass_summary($pdo);
check('位置がまだの家だけ探す（手で直した家は触らない）', $pending['done'] === 2 && $pending['remaining'] === 0
    && ($summary['geo']['manual'] ?? 0) === 1 && ($summary['geo']['found'] ?? 0) === 1 && ($summary['geo']['approx'] ?? 0) === 1);

// ---- 名簿とグループ（doc/groups.md 3.5） ----
$groupsPdo = groups_open();
$registry = canvass_registry_open();
$admin = ['id' => (string)((load_config()['ADMIN_LINE_IDS'] ?? [])[0] ?? ''), 'name' => '管理者'];
$leader = ['id' => 'U-leader', 'name' => '中山'];
$member = ['id' => 'U-member', 'name' => '田中'];
$outsider = ['id' => 'U-outsider', 'name' => '関係ない人'];
$group = groups_create($groupsPdo, '南河内オンブズマン', $admin);
groups_accept_invite($groupsPdo, groups_create_invite($groupsPdo, $group, $admin, 'leader')['token'], $leader);
groups_accept_invite($groupsPdo, groups_create_invite($groupsPdo, $group, $leader, 'member')['token'], $member);
$deniedRoster = static function (array $who) use ($registry, $groupsPdo, $group): bool {
    try {
        canvass_roster_create($registry, $groupsPdo, $group, $who, '名簿', '');
    } catch (GroupsDenied) {
        return true;
    }
    return false;
};
check('名簿を作れるのはグループの世話役と管理者（仲間・ほかの人は ×）', $deniedRoster($member) && $deniedRoster($outsider));
$threw = false;
try {
    canvass_roster_create($registry, $groupsPdo, $group, $leader, '  ', '');
} catch (GroupsDenied) {
    $threw = true;
}
check('名簿の名前は空にできない', $threw);
$slug = canvass_roster_create($registry, $groupsPdo, $group, $leader, '富田林　直接請求の訪問', '大阪府富田林市');
check('世話役が名簿を作る（ID は 10 字、グループに結び付く）', preg_match('/^[a-z0-9]{10}$/', $slug) === 1
    && canvass_roster_find($registry, $slug)['group_slug'] === $group['slug'] && canvass_roster_find($registry, $slug)['title'] === '富田林 直接請求の訪問');
check('住所の頭は名簿の設定に入る', canvass_meta(canvass_open($slug), 'prefix') === '大阪府富田林市');
$list = canvass_rosters_for_user($registry, $groupsPdo, $member);
check('仲間には名簿が見え、設定はできない', count($list) === 1 && $list[0]['slug'] === $slug && $list[0]['group_name'] === '南河内オンブズマン' && $list[0]['can_manage'] === false);
check('世話役は設定できる', canvass_rosters_for_user($registry, $groupsPdo, $leader)[0]['can_manage'] === true);
check('ほかの人には見えない', canvass_rosters_for_user($registry, $groupsPdo, $outsider) === [] && canvass_rosters_for_user($registry, $groupsPdo, null) === []);
canvass_roster_set_title($registry, $slug, '富田林の訪問');
check('名簿の名前を変える', canvass_roster_find($registry, $slug)['title'] === '富田林の訪問');
groups_close($groupsPdo, $group, $admin);
check('グループを閉じると、仲間からは名簿が消え、管理者には見える', canvass_rosters_for_user($registry, $groupsPdo, $member) === []
    && canvass_rosters_for_user($registry, $groupsPdo, $admin)[0]['group_status'] === 'closed');
groups_reopen($groupsPdo, $group, $admin);
check('名簿の ID は決まった形だけ（無ければ null）', canvass_project('tondabayashi') === 'tondabayashi' && canvass_project($slug) === $slug
    && canvass_project('../x') === null && canvass_project('') === null);
check('登録の無い名簿は見つからない', canvass_roster_find($registry, 'test') === null);
check('新しい名簿の DB に古い仲間の表は作らない', canvass_open($slug)->query("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('members', 'requests')")->fetchColumn() == 0);

// ---- ダミー ----
$dummy = canvass_dummy_sheets(60);
check('ダミーは届いた署名簿と同じ見出し', $dummy[0]['rows'][0] === ['番号', '氏名', 'フリガナ', '姓', '名', '郵便番号', '住所１', '住所２', '生年月日']
    && $dummy[1]['rows'][0] === ['氏名', '氏名②', 'フリガナ', '郵便番号', '住所１', '住所２', '生年月日']);
$pdo2 = canvass_open('dummy');
$rd = canvass_import($pdo2, canvass_xlsx_read(canvass_xlsx_build($dummy, true)), '大阪府富田林市');
check('ダミーを取り込める（重なりがまとまる）', $rd['people_new'] > 50 && $rd['people_merged'] > 0 && $rd['households_new'] < $rd['people_new']);

// ---- 配線 ----
check('ログイン後に戻ってよい道', canvass_is_return_path('/canvass/') && canvass_is_return_path('/canvass/admin.php?p=tondabayashi')
    && !canvass_is_return_path('/canvass/../login/') && !canvass_is_return_path('https://example.com/canvass/'));
$callback = (string)file_get_contents($root . '/domains/election_poster_boards/http/line/callback.php');
check('LINE のログインの戻り先に戸別訪問マップがある', str_contains($callback, "#^/canvass/(?:admin\\.php)?(?:\\?p=[a-z0-9][a-z0-9-]{0,40})?$#"));
check('LINE のログインの戻り先にグループがある（groups_is_return_path と同じ形）', str_contains($callback, "#^/groups/(?:join\\.php|\\?g=[a-z0-9]{10})?$#")
    && str_contains((string)file_get_contents($root . '/domains/groups/php/groups.php'), "'#^/groups/(?:join\\.php|\\?g=[a-z0-9]{10})?$#'"));
require_once $root . '/lib/site_assets.php';
check('GA と広告を読み込まない', in_array('/canvass', SITE_GA_SKIPPED_PATH_PREFIXES, true) && in_array('/groups', SITE_GA_SKIPPED_PATH_PREFIXES, true));
check('robots.txt で止める', str_contains((string)file_get_contents($root . '/app/robots.txt'), "Disallow: /canvass/\nDisallow: /groups/"));
check('配備はグループの置き場所も web のグループだけにする', str_contains((string)file_get_contents($root . '/deploy/deploy.py'), 'for d in canvass groups; do'));
check('nginx は取り込みのために 20MB まで受ける', str_contains((string)file_get_contents($root . '/nginx/default.conf'), "location = /canvass/admin.php {\n        client_max_body_size 20m;"));
check('配備は名簿を同期しない', !str_contains((string)file_get_contents($root . '/deploy/deploy.py'), '("data/canvass/"'));

// 後片付け
$pdo = null;
$pdo2 = null;
$groupsPdo = null;
$registry = null;
foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($tmp, FilesystemIterator::SKIP_DOTS), RecursiveIteratorIterator::CHILD_FIRST) as $f) {
    $f->isDir() ? @rmdir($f->getPathname()) : @unlink($f->getPathname());
}
@rmdir($tmp);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} failed\n");
    exit(1);
}
