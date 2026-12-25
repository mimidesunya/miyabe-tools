<?php
declare(strict_types=1);

// 掲示場を区で絞る（川崎市など。市長の選挙は市全体、市議会の選挙は区ごとが選挙区）。
// domains/election_poster_boards/php/runtime.php の poster_boards_wards ほかと、地図・一覧・数・KML がそれを使うこと。
// `php tests/boards_wards_test.php` で走る。

$root = dirname(__DIR__);
require_once $root . '/domains/election_poster_boards/php/runtime.php';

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

/** 掲示場の表だけを持つ手元の DB（schema の boards と同じ列）。 */
function boards_db(array $rows): PDO
{
    $pdo = new PDO('sqlite::memory:', null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC]);
    $pdo->exec('CREATE TABLE boards (id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, address TEXT NOT NULL, place TEXT NOT NULL, lat REAL, lon REAL)');
    $stmt = $pdo->prepare('INSERT INTO boards(code, address, place, lat, lon) VALUES(?, ?, ?, 35.5, 139.6)');
    foreach ($rows as [$code, $address]) {
        $stmt->execute([$code, $address, '場所']);
    }
    return $pdo;
}

// 川崎市の形（番号の頭が区、住所が「○○区 …」）。
$kawasaki = boards_db([
    ['301-1', '中原区 小杉町1丁目'],
    ['101-1', '川崎区 砂子1丁目9番3号'],
    ['101-2', '川崎区 東田町8番地'],
    ['201-1', '幸区 南幸町'],
    ['701-1', '麻生区 東百合丘2丁目3番'],
]);
$wards = poster_boards_wards($kawasaki);
check('区は掲示場の番号の順に並ぶ', $wards === ['川崎区', '幸区', '中原区', '麻生区']);
check('区の名前は選べる', poster_boards_selected_ward($wards, '中原区') === '中原区');
check('一覧に無い区は市全体', poster_boards_selected_ward($wards, '港北区') === null);
check('区が無ければ市全体', poster_boards_selected_ward($wards, null) === null && poster_boards_selected_ward($wards, '') === null);
check('区を配列で渡されても市全体', poster_boards_selected_ward($wards, ['中原区']) === null);

[$sql, $params] = poster_boards_ward_condition('川崎区');
$stmt = $kawasaki->prepare("SELECT b.code FROM boards b WHERE {$sql} ORDER BY b.code");
$stmt->execute($params);
check('区で絞るとその区の掲示場だけ', $stmt->fetchAll(PDO::FETCH_COLUMN) === ['101-1', '101-2']);
check('市全体なら条件なし', poster_boards_ward_condition(null) === [null, []]);
check('URL の区', poster_boards_ward_query('中原区') === '&ku=' . rawurlencode('中原区') && poster_boards_ward_query(null) === '');

// 区で分けない自治体。
check('区の無い市は分けない', poster_boards_wards(boards_db([['1-1', '日野市 神明1丁目'], ['1-2', '日野市 万願寺']])) === []);
check('区ごとに別の自治体（京都市北区など）は分けない', poster_boards_wards(boards_db([['1', '北区 紫野'], ['2', '北区 上賀茂']])) === []);
check('住所の区のあとに空白が無い行は数えない', poster_boards_wards(boards_db([['1', '川崎区 砂子'], ['2', '幸区南幸町']])) === []);

// 地図・一覧・数・KML が区を使うこと。
$read = static fn(string $path): string => (string)file_get_contents($root . '/' . $path);
foreach (['api/query.php', 'api/stats.php', 'api/kml.php', 'list.php'] as $file) {
    $code = $read('domains/election_poster_boards/http/boards/' . $file);
    check("{$file} は ?ku= で区を絞る", str_contains($code, "poster_boards_selected_ward(") && str_contains($code, "\$_GET['ku']") && str_contains($code, 'poster_boards_ward_condition('));
}
$index = $read('domains/election_poster_boards/http/boards/index.php');
check('地図の頁に市全体か区かを選ぶ欄がある', str_contains($index, 'aria-label="市全体か区か"') && str_contains($index, '>市全体</option>'));
check('地図の頁から一覧と KML に区を渡す', substr_count($index, '$wardQuery') >= 3);
$api = $read('app/boards/assets/js/api.js');
check('地図の数と掲示場の読み込みに区を渡す', str_contains($api, "get('ku')") && str_contains($api, '${wardQuery}') && str_contains($api, "params.append('ku', KU)"));

// X などに貼ったときの見本。
require_once $root . '/lib/site_assets.php';
$meta = poster_boards_page_meta('川崎市 選挙ポスター掲示場（川崎区）', 'map', '14130-kawasaki-shi', '川崎市', '川崎区', $kawasaki);
check('見本に区の掲示場の数が入る', str_contains($meta, '川崎市川崎区の選挙ポスター掲示場2か所の地図です。') && str_contains($meta, 'name="twitter:card"'));
check('見本の URL に区が付き、地図の位置は付かない', str_contains($meta, 'property="og:url" content="https://tools.miya.be/boards/14130-kawasaki-shi/?ku=' . rawurlencode('川崎区') . '"'));
$meta = poster_boards_page_meta('掲示場の一覧 - 佐倉市', 'list', '12212-sakura-shi', '佐倉市', null, null);
check('暫定の一覧は見本にもそう出る', str_contains($meta, '佐倉市の選挙ポスター掲示場の一覧（2026年2月時点の暫定）です。') && str_contains($meta, 'content="https://tools.miya.be/boards/list.php?slug=12212-sakura-shi"'));
foreach (['index.php', 'list.php'] as $file) {
    check("{$file} はグループの記録では見本を出さない", preg_match('/if \(\$record !== null\): \?><meta name="robots" content="noindex, nofollow"><\?php else: echo poster_boards_page_meta\(/', $read('domains/election_poster_boards/http/boards/' . $file)) === 1);
}
$robots = explode('User-agent: *', $read('app/robots.txt'));
check('見本を作る取得は掲示場を開け、検索エンジンは今までどおり止める', count($robots) === 2 && str_contains($robots[0], 'User-agent: Twitterbot') && !str_contains($robots[0], "Disallow: /boards/\n") && str_contains($robots[1], "Disallow: /boards/\n"));
check('名簿とグループはどちらも止める', substr_count(implode('', $robots), "Disallow: /canvass/\nDisallow: /groups/\n") === 2);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件の失敗\n");
    exit(1);
}
echo "すべて OK\n";
