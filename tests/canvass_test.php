<?php
declare(strict_types=1);

// 署名マップ（domains/canvass）。`php tests/canvass_test.php` で走る。名簿はダミーだけを使う。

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
// 👤（最後に訪問結果を付けたのが自分）。メモや位置の修正では変わらず、ほかの人が結果を付けたら外れる。
$mineOf = static fn(string $me): array => array_column(array_filter(canvass_list($pdo, $me), static fn(array $h): bool => $h['w']), 'id');
$other = ['id' => 'U-test-2', 'name' => '別の人'];
canvass_set_memo($pdo, $hid, '別の人のメモ', $other);
check('最後に訪問結果を付けた人の家に 👤 の印', $mineOf('U-test-1') === [$hid] && $mineOf('U-test-2') === [] && $mineOf('') === []);
canvass_set_status($pdo, $hid, 'revisit', '', $other);
check('ほかの人が訪問結果を付けたら、その人の家になる', $mineOf('U-test-1') === [] && $mineOf('U-test-2') === [$hid]);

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

// ---- 地図から家を足す ----
canvass_set_meta($pdo, 'prefix', '大阪府富田林市');
$walker = ['id' => 'U-walker', 'name' => '回る人'];
$other = ['id' => 'U-other', 'name' => 'ほかの人'];
$householdsBefore = (int)$pdo->query('SELECT COUNT(*) FROM households')->fetchColumn();
$same = canvass_add_household($pdo, '喜志町10番地', '田中 花子', 'タナカ ハナコ', null, $walker, $fake);
$kishi = canvass_detail($pdo, $same['id']);
check('同じ住所の家があれば足さず、その家に名前を足す', !$same['created'] && $same['person_added'] && $kishi['added_at'] === null
    && (int)$pdo->query('SELECT COUNT(*) FROM people WHERE household_id = ' . $same['id'])->fetchColumn() === 2
    && $kishi['history'][0]['kind'] === 'person' && $kishi['history'][0]['note'] === '田中 花子');
$again = canvass_add_household($pdo, '富田林市喜志町10', '田中　花子', '', null, $walker, $fake);
check('同じ家に同じ名前の人は足さない', !$again['created'] && !$again['person_added'] && $again['id'] === $same['id']);
$placed = canvass_add_household($pdo, '寺池台3丁目1-1 コーポ若葉101', '', '', [34.481, 135.601], $walker, $fake);
$placedDetail = canvass_detail($pdo, $placed['id']);
check('地図で置いた位置で足し、名簿の住所の頭を付ける', $placed['created'] && !$placed['person_added']
    && $placedDetail['address'] === '大阪府富田林市寺池台3丁目1-1 コーポ若葉101' && $placedDetail['geo_status'] === 'manual'
    && (float)$placedDetail['lat'] === 34.481 && $placedDetail['added_by'] === '回る人' && $placedDetail['added_at'] !== null
    && count($placedDetail['history']) === 1 && $placedDetail['history'][0]['kind'] === 'add');
$calls = [];
$geocoded = canvass_add_household($pdo, '喜志町10番地の2', '', '', null, $walker, static function (string $url) use ($fake): ?string {
    return $fake(str_replace(rawurlencode('喜志町10-2'), rawurlencode('喜志町10'), $url));
});
check('位置を置かなければ住所から探す', canvass_detail($pdo, $geocoded['id'])['geo_status'] !== 'pending' && canvass_detail($pdo, $geocoded['id'])['lat'] !== null);
$lost = canvass_add_household($pdo, 'どこでもない町1', '新井 一', '', null, $walker, $fake);
check('位置が見つからなくても足す（地図で置いてもらう）', $lost['created'] && $lost['person_added'] && canvass_detail($pdo, $lost['id'])['lat'] === null
    && canvass_detail($pdo, $lost['id'])['geo_status'] === 'not_found');
$listed = array_column(canvass_list($pdo), null, 'id');
check('地図の一覧で足した家が分かる', $listed[$placed['id']]['ad'] === true && $listed[$same['id']]['ad'] === false && $listed[$placed['id']]['p'] === []);
check('足した家の数', (int)$pdo->query('SELECT COUNT(*) FROM households')->fetchColumn() === $householdsBefore + 3);
foreach ([
    '住所が空なら足さない' => static fn() => canvass_add_household($pdo, '　', '名前', '', null, $walker, $fake),
    '住所が長すぎれば足さない' => static fn() => canvass_add_household($pdo, str_repeat('長', CANVASS_ADDRESS_MAX + 1), '', '', null, $walker, $fake),
    '名前が長すぎれば足さない' => static fn() => canvass_add_household($pdo, '喜志町99', str_repeat('名', CANVASS_NAME_MAX + 1), '', null, $walker, $fake),
    '日本の外には置かない' => static fn() => canvass_add_household($pdo, '喜志町99', '', '', [0.0, 0.0], $walker, $fake),
    '名簿の人数の上限を超えて足さない' => static fn() => canvass_add_household($pdo, '喜志町98', '上限 超え', '', [34.5, 135.6], $walker, $fake, 1),
] as $label => $fn) {
    $threw = false;
    try {
        $fn();
    } catch (InvalidArgumentException) {
        $threw = true;
    }
    check($label, $threw);
}
check('上限で断った家は残さない', (int)$pdo->query("SELECT COUNT(*) FROM households WHERE address LIKE '%喜志町98'")->fetchColumn() === 0);

check('住所の細かさ: 丁目のあとの番まで、無ければ番地まで', canvass_address_is_specific('大阪府富田林市寺池台2丁目5') && canvass_address_is_specific('喜志町10')
    && !canvass_address_is_specific('大阪府富田林市寺池台二丁目') && !canvass_address_is_specific('喜志町') && !canvass_address_is_specific(''));
$townA = canvass_add_household($pdo, '大阪府富田林市寺池台二丁目', '', '', [34.4801, 135.6001], $walker, $fake);
$townB = canvass_add_household($pdo, '寺池台二丁目', '', '', [34.4810, 135.6020], $walker, $fake);
$townC = canvass_add_household($pdo, '寺池台二丁目', '北 三郎', '', [34.4810, 135.6020], $walker, $fake);
check('町名だけの住所で地図に置いた家は、位置が違えば別の家にする', $townA['created'] && $townB['created'] && $townA['id'] !== $townB['id']);
check('町名だけの住所でも、同じ位置なら同じ家にする', !$townC['created'] && $townC['id'] === $townB['id'] && $townC['person_added']);
$reverse = static fn(string $json): callable => static fn(string $url): ?string => str_contains($url, 'LonLatToAddress?lat=34.480000&lon=135.600000') || !str_contains($url, '34.48') ? $json : null;
check('位置から住所: 市区町村と町名', canvass_reverse_geocode(34.48, 135.6, $reverse('{"results":{"muniCd":"27214","lv01Nm":"富田林町"}}')) === '大阪府富田林市富田林町');
check('位置から住所: 政令市の区は市の名前まで', canvass_reverse_geocode(34.48, 135.6, $reverse('{"results":{"muniCd":"14131","lv01Nm":"駅前本町"}}')) === '神奈川県川崎市駅前本町'
    && canvass_reverse_geocode(34.48, 135.6, $reverse('{"results":{"muniCd":"1101","lv01Nm":"北一条西"}}')) === '北海道札幌市北一条西');
check('位置から住所: 町名が無ければ市区町村だけ', canvass_reverse_geocode(34.48, 135.6, $reverse('{"results":{"muniCd":"27214","lv01Nm":"－"}}')) === '大阪府富田林市');
check('位置から住所: 分からなければ空', canvass_reverse_geocode(34.48, 135.6, $reverse('{"results":{}}')) === '' && canvass_reverse_geocode(34.48, 135.6, static fn(string $u): ?string => null) === '');

check('消せるのは足した人と管理者', canvass_can_delete($pdo, $placed['id'], $walker, false) && !canvass_can_delete($pdo, $placed['id'], $other, false)
    && canvass_can_delete($pdo, $placed['id'], $other, true));
check('名簿から取り込んだ家は管理者でも消せない', !canvass_can_delete($pdo, $same['id'], $walker, true));
$threw = false;
try {
    canvass_delete_household($pdo, $same['id'], $walker, true);
} catch (InvalidArgumentException) {
    $threw = true;
}
check('名簿から取り込んだ家を消そうとすると断る', $threw && canvass_detail($pdo, $same['id']) !== null);
canvass_set_status($pdo, $lost['id'], 'absent', '', $walker);
check('足した家を消すと、人と記録も消える', canvass_delete_household($pdo, $lost['id'], $walker, false) && canvass_detail($pdo, $lost['id']) === null
    && (int)$pdo->query('SELECT COUNT(*) FROM people WHERE household_id = ' . $lost['id'])->fetchColumn() === 0
    && (int)$pdo->query('SELECT COUNT(*) FROM history WHERE household_id = ' . $lost['id'])->fetchColumn() === 0);
check('無い家を消すと false', canvass_delete_household($pdo, 99999, $walker, true) === false);

// 足した人の列が無い古い DB を開くと、列を足す。
$oldPath = canvass_db_path('old');
mkdir(dirname($oldPath), 0777, true);
$oldPdo = new PDO('sqlite:' . $oldPath);
$oldPdo->exec("CREATE TABLE households (id INTEGER PRIMARY KEY, address_key TEXT NOT NULL UNIQUE, address TEXT NOT NULL, lat REAL, lon REAL,
    geo_status TEXT NOT NULL DEFAULT 'pending', geo_title TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'unvisited',
    memo TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT '', updated_at TEXT)");
$oldPdo->exec("INSERT INTO households(address_key, address) VALUES('k', '古い家')");
$oldPdo = null;
$oldPdo = canvass_open('old');
$oldColumns = array_column($oldPdo->query('PRAGMA table_info(households)')->fetchAll(), 'name');
check('古い DB に足した人の列を足す（取り込んだ家は空のまま）', in_array('added_by', $oldColumns, true) && in_array('added_by_id', $oldColumns, true)
    && in_array('added_at', $oldColumns, true) && canvass_list($oldPdo)[0]['ad'] === false);
$oldPdo = null;

$api = (string)file_get_contents($root . '/domains/canvass/http/api.php');
$js = (string)file_get_contents($root . '/app/canvass/assets/canvass.js');
check('API で家を足し、消せる', str_contains($api, "\$action === 'add'") && str_contains($api, "\$action === 'delete'") && str_contains($api, 'canvass_detail_for('));
// 本番のコンテナには app/ が無い（html/ にある）。自分で app/ を見て版の番号を作ると 0 のままになり、
// 直した JavaScript や CSS がブラウザに届かない（2026-12-14、「家を足す」が動かなかった）。
$assetPages = ['domains/canvass/http/index.php', 'domains/canvass/http/admin.php', 'domains/canvass/http/list.php', 'domains/groups/http/layout.php'];
// ピンを置いている間に近くの家の印をタップすると、置くのをやめてその家が開いていた（2026-12-14）。
check('位置を選んでいる間は家の印を押せない', str_contains($js, "document.body.classList.add('picking')") && str_contains($js, "document.body.classList.remove('picking')")
    && str_contains($js, "marker.on('click', function () { if (!state.pick) openHouse(h.id); })")
    && str_contains((string)file_get_contents($root . '/app/canvass/assets/canvass.css'), ".picking .hm-icon,\n.picking .leaflet-overlay-pane path.leaflet-interactive {\n    pointer-events: none;"));
check('署名マップとグループの画面は、版の番号を site_asset_url で付ける', array_filter($assetPages, static fn(string $f): bool =>
    str_contains((string)file_get_contents($root . '/' . $f), "/app/") || !str_contains((string)file_get_contents($root . '/' . $f), 'site_asset_url(')) === []
    && str_contains((string)file_get_contents($root . '/domains/canvass/http/index.php'), "site_asset_url('canvass/assets/canvass.js')"));
// 「家を足す」は欄を開き、「地図で位置を選んで足す」で地図をタップすると、ピンが立って住所が入る（2026-12-14、ユーザーの求めた流れ）。
// 地図の画面の決まり（2026-12-14 に作り直した）。下の欄はいつも 1 つ、凡例はいつも出す、位置を選ぶ仕組みは 1 つ。
$indexPhp = (string)file_get_contents($root . '/domains/canvass/http/index.php');
check('地図の画面に、検索・現在地・家を追加・メニュー・凡例・位置を選ぶ帯がある', str_contains($indexPhp, 'id="add-house" class="primary"><span aria-hidden="true">＋</span>家を追加</button>')
    && str_contains($indexPhp, 'id="search-open"') && str_contains($indexPhp, 'id="menu-toggle"') && str_contains($indexPhp, 'id="legend"')
    && str_contains($indexPhp, 'id="pick-bar"') && str_contains($indexPhp, '>名簿の管理</a>') && !str_contains($indexPhp, 'id="results"'));
check('下の欄はいつも 1 つ（開くときに、位置を選ぶのとメニューを片付ける）', preg_match("/function showPanel\(view, build\) \{\n\s+stopPicking\(\);\n\s+closeMenu\(\);/", $js) === 1
    && substr_count($js, 'showPanel({ mode: ') === 5);
check('「家を追加」は欄から地図をタップして選び、住所は位置から入れる', str_contains($js, "$('add-house').addEventListener('click', openAdd)")
    && str_contains($js, "text: '📍 地図をタップして位置を選ぶ'") && str_contains($js, 'onTap: lookUp')
    && str_contains($js, 'if (state.pick) placePin(e.latlng);') && str_contains($js, "'action=reverse&lat='") && str_contains($api, "\$action === 'reverse'"));
check('位置の修正も同じ仕組み（欄は出したまま）', str_contains($js, "function startMove(h) {\n        startPicking({") && !str_contains($js, 'move-bar'));
check('家の追加・削除（削除の確認は欄の中）', str_contains($js, "action: 'add'") && str_contains($js, "action: 'delete'") && str_contains($js, 'detail.can_delete')
    && !str_contains($js, 'window.confirm'));
check('訪問結果は全部、名前・絵文字・色・説明を持つ', array_filter(CANVASS_STATUSES, static fn(array $s): bool =>
    !isset($s['label'], $s['emoji'], $s['color'], $s['hint']) || $s['hint'] === '') === []
    && array_column(CANVASS_STATUSES, 'label') === ['未訪問', '不在', '署名済み', 'お断り', '再訪問', '転居・空き家', '入院・施設', '死去']);
// 画面の言葉は今のアプリで普通に使う日本語にする（2026-12-14、ユーザーの求め）。古い言い回しを戻さない。
$canvassScreens = ['app/canvass/assets/canvass.js', 'domains/canvass/http/index.php', 'domains/canvass/http/admin.php', 'domains/canvass/http/list.php'];
$oldWords = ['家を足', '人を足', 'として足', '覚え', '割り出', '住所の頭', '回った', 'ひとこと', '世話役', '仲間', 'を消す', 'を消し', '断られた', 'また行く'];
$stale = [];
foreach ($canvassScreens as $f) {
    foreach ($oldWords as $w) {
        if (str_contains((string)file_get_contents($root . '/' . $f), $w)) {
            $stale[] = $f . ': ' . $w;
        }
    }
}
check('署名マップの画面に古い言い回しが無い', $stale === []);
if ($stale !== []) {
    echo implode("\n", $stale), "\n";
}

// ---- 名簿とグループ（doc/groups.md 3.5・3.6） ----
$groupsPdo = groups_open();
$admin = ['id' => (string)((load_config()['ADMIN_LINE_IDS'] ?? [])[0] ?? ''), 'name' => 'サイト管理者'];
$leader = ['id' => 'U-leader', 'name' => '中山'];
$member = ['id' => 'U-member', 'name' => '田中'];
$outsider = ['id' => 'U-outsider', 'name' => '関係ない人'];
$group = groups_create($groupsPdo, '南河内オンブズマン', $leader, true);
groups_accept_invite($groupsPdo, groups_create_invite($groupsPdo, $group, $leader, 'member')['token'], $member);
$deniedWith = static function (callable $fn, string $needle): bool {
    try {
        $fn();
    } catch (GroupsDenied $e) {
        return str_contains($e->getMessage(), $needle);
    }
    return false;
};
check('名簿を作れるのはグループの管理者とサイト管理者（メンバー・ほかの人は ×）',
    $deniedWith(fn() => canvass_roster_create($groupsPdo, $group, $member, '名簿', '', true), '管理者')
    && $deniedWith(fn() => canvass_roster_create($groupsPdo, $group, $outsider, '名簿', '', true), '管理者'));
check('名簿の名前は空にできない', $deniedWith(fn() => canvass_roster_create($groupsPdo, $group, $leader, '  ', '', true), '名簿の名前'));
check('利用規約に同意しなければ名簿を作れない', $deniedWith(fn() => canvass_roster_create($groupsPdo, $group, $leader, '名簿', '', false), '利用規約'));
$slug = canvass_roster_create($groupsPdo, $group, $leader, '富田林　直接請求の訪問', '大阪府富田林市', true);
check('管理者が名簿を作る（ID は 10 字、グループのデータとして登録される）', preg_match('/^[a-z0-9]{10}$/', $slug) === 1
    && (int)canvass_roster_find($groupsPdo, $slug)['group_id'] === (int)$group['id'] && canvass_roster_find($groupsPdo, $slug)['title'] === '富田林 直接請求の訪問'
    && canvass_roster_find($groupsPdo, $slug)['url'] === '/canvass/?p=' . $slug);
check('住所の頭は名簿の設定に入る', canvass_meta(canvass_open($slug), 'prefix') === '大阪府富田林市');
$list = canvass_rosters_for_user($groupsPdo, $member);
check('メンバーには名簿が見え、設定はできない', count($list) === 1 && $list[0]['slug'] === $slug && $list[0]['group_name'] === '南河内オンブズマン' && $list[0]['can_manage'] === false);
check('管理者は設定できる', canvass_rosters_for_user($groupsPdo, $leader)[0]['can_manage'] === true);
check('ほかの人には見えない', canvass_rosters_for_user($groupsPdo, $outsider) === [] && canvass_rosters_for_user($groupsPdo, null) === []);
canvass_roster_set_title($groupsPdo, $group, $leader, $slug, '富田林の訪問');
check('名簿の名前を変える', canvass_roster_find($groupsPdo, $slug)['title'] === '富田林の訪問');
check('メンバーは名簿の名前を変えられない', $deniedWith(fn() => canvass_roster_set_title($groupsPdo, $group, $member, $slug, 'x'), '管理者'));
groups_close($groupsPdo, $group, $admin);
check('グループを閉じると、メンバーからは名簿が消え、サイト管理者には見える', canvass_rosters_for_user($groupsPdo, $member) === []
    && canvass_rosters_for_user($groupsPdo, $admin)[0]['group_status'] === 'closed');
groups_reopen($groupsPdo, $group, $admin);
$group = groups_find_by_id($groupsPdo, (int)$group['id']);
check('名簿の ID は決まった形だけ（無ければ null）', canvass_project('tondabayashi') === 'tondabayashi' && canvass_project($slug) === $slug
    && canvass_project('../x') === null && canvass_project('') === null);
check('登録の無い名簿は見つからない', canvass_roster_find($groupsPdo, 'test') === null);
check('新しい名簿の DB に古いメンバーの表は作らない', canvass_open($slug)->query("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('members', 'requests')")->fetchColumn() == 0);

// 上限（R11）: 名簿は 1 グループ 5 つまで（サイト管理者は上限なし）
$more = [];
for ($i = 2; $i <= CANVASS_ROSTER_LIMIT; $i++) {
    $more[] = canvass_roster_create($groupsPdo, $group, $leader, '名簿' . $i, '', true);
}
check('名簿は 1 グループ 5 つまで', $deniedWith(fn() => canvass_roster_create($groupsPdo, $group, $leader, '6 つ目', '', true), '5 つまで'));
$more[] = canvass_roster_create($groupsPdo, $group, $admin, 'サイト管理者の 6 つ目', '', true);
check('サイト管理者は上限なし', count(canvass_rosters_for_user($groupsPdo, $leader)) === CANVASS_ROSTER_LIMIT + 1);
check('名簿が残っているとグループは消せない', $deniedWith(fn() => groups_delete($groupsPdo, $group, $leader, true), '残っています'));

// 名簿を消す（3.6）
$dir = dirname(canvass_db_path($slug));
check('名簿の置き場所がある', is_file($dir . DIRECTORY_SEPARATOR . 'canvass.sqlite'));
check('メンバーは名簿を消せない', $deniedWith(fn() => canvass_roster_delete($groupsPdo, $group, $member, $slug, true), '管理者'));
check('名簿を消すには確かめのチェックが要る', $deniedWith(fn() => canvass_roster_delete($groupsPdo, $group, $leader, $slug, false), '元に戻せない'));
gc_collect_cycles();
canvass_roster_delete($groupsPdo, $group, $leader, $slug, true);
check('名簿を消す: 登録とフォルダが消え、グループの記録に残る', canvass_roster_find($groupsPdo, $slug) === null && !is_dir($dir)
    && in_array('item_deleted', array_column(groups_events($groupsPdo, (int)$group['id']), 'kind'), true));
check('消した名簿は一覧に出ない', !in_array($slug, array_column(canvass_rosters_for_user($groupsPdo, $member), 'slug'), true));
foreach ($more as $s) {
    canvass_roster_delete($groupsPdo, $group, $leader, $s, true);
}
groups_delete($groupsPdo, $group, $leader, true);
check('名簿を全部消せば、グループを消せる', groups_find($groupsPdo, $group['slug']) === null && canvass_rosters_for_user($groupsPdo, $member) === []);

// 上限（R11）: 1 つの名簿に 2 万人まで（超えるなら、その取り込みを全部取り消す）
$limitPdo = canvass_open('limit');
$small = [['name' => '一', 'rows' => [['氏名', '住所１'], ['山田一郎', '寺池台1-1'], ['山田二郎', '寺池台1-1'], ['佐藤三郎', '寺池台1-2']]]];
canvass_import($limitPdo, $small, '大阪府富田林市', '', '', 3);
$threw = '';
try {
    canvass_import($limitPdo, [['name' => '二', 'rows' => [['氏名', '住所１'], ['鈴木四郎', '寺池台1-3']]]], '大阪府富田林市', '', '', 3);
} catch (RuntimeException $e) {
    $threw = $e->getMessage();
}
check('人の上限を超える取り込みは、全部取り消す', str_contains($threw, '3 人まで') && str_contains($threw, '4 人')
    && (int)$limitPdo->query('SELECT COUNT(*) FROM people')->fetchColumn() === 3
    && (int)$limitPdo->query('SELECT COUNT(*) FROM households')->fetchColumn() === 2);
check('同じ人をもう一度取り込むのは上限に当たらない', canvass_import($limitPdo, $small, '大阪府富田林市', '', '', 3)['people_merged'] === 3);
check('上限の既定は 2 万人', CANVASS_PEOPLE_MAX === 20000);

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
$backTo = static function (string $path): string {
    $_SESSION['login_return_path'] = $path;
    return poster_boards_after_login_location();
};
check('ログインのあとの戻り先に署名マップがある', $backTo('/canvass/admin.php?p=tondabayashi') === '/canvass/admin.php?p=tondabayashi' && $backTo('/canvass/') === '/canvass/');
check('ログインのあとの戻り先にグループがある（groups_is_return_path と同じ形）', $backTo('/groups/?g=abcdefghij') === '/groups/?g=abcdefghij' && $backTo('/groups/join.php') === '/groups/join.php'
    && str_contains((string)file_get_contents($root . '/domains/groups/php/groups.php'), "'#^/groups/(?:join\\.php|\\?g=[a-z0-9]{10})?$#'"));
check('知らない戻り先には戻さない', !str_starts_with($backTo('https://example.com/canvass/'), 'https://') && !str_starts_with($backTo('/canvass/../login/'), '/canvass/'));
require_once $root . '/lib/site_assets.php';
check('GA と広告を読み込まない', in_array('/canvass', SITE_GA_SKIPPED_PATH_PREFIXES, true) && in_array('/groups', SITE_GA_SKIPPED_PATH_PREFIXES, true));
check('robots.txt で止める', str_contains((string)file_get_contents($root . '/app/robots.txt'), "Disallow: /canvass/\nDisallow: /groups/"));
check('配備はグループの置き場所も web のグループだけにする', str_contains((string)file_get_contents($root . '/deploy/deploy.py'), 'for d in canvass groups boards/records alerts login; do'));
check('nginx は取り込みのために 20MB まで受ける', str_contains((string)file_get_contents($root . '/nginx/default.conf'), "location = /canvass/admin.php {\n        client_max_body_size 20m;"));
check('配備は名簿を同期しない', !str_contains((string)file_get_contents($root . '/deploy/deploy.py'), '("data/canvass/"'));

// 後片付け
$pdo = null;
$pdo2 = null;
$groupsPdo = null;
$limitPdo = null;
foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($tmp, FilesystemIterator::SKIP_DOTS), RecursiveIteratorIterator::CHILD_FIRST) as $f) {
    $f->isDir() ? @rmdir($f->getPathname()) : @unlink($f->getPathname());
}
@rmdir($tmp);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} failed\n");
    exit(1);
}
