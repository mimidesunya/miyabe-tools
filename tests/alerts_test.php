<?php
declare(strict_types=1);

// 議会中継の新着通知（domains/alerts/php/alerts.php）。`php tests/alerts_test.php` で走る。
// doc/alerts.md の「購読の状態」の表、送ってよい窓口、VAPID の署名、その日のまとめ、送る台本（二度送らない・消す・残す）、
// 頁・配備・nginx・プライバシーポリシーの決まりを確かめる。

$root = dirname(__DIR__);
$tmp = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'alerts_test_' . bin2hex(random_bytes(4));
mkdir($tmp);
putenv('MIYABE_ALERTS_DIR=' . $tmp . DIRECTORY_SEPARATOR . 'alerts');
$live = $tmp . DIRECTORY_SEPARATOR . 'gikai-live';
putenv('MIYABE_GIKAI_LIVE_ROOT=' . $live);

require_once $root . '/domains/alerts/php/alerts.php';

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
function invalid(callable $fn): bool
{
    try {
        $fn();
    } catch (AlertsInvalid) {
        return true;
    }
    return false;
}

/** 偽の議会中継を 1 件作る。$complete が false なら要約の途中（まだ送らない物）。 */
function make_session(string $root, string $id, string $council, string $room, string $headline, bool $complete): void
{
    $dir = $root . '/' . $id;
    mkdir($dir, 0777, true);
    [, $day, $name] = explode('/', $id);
    $start = $day . 'T' . substr($name, 7, 2) . ':' . substr($name, 9, 2) . ':00+09:00';
    file_put_contents($dir . '/meta.json', json_encode([
        'council' => $council, 'room_label' => $room, 'title' => '定例会', 'status' => 'done',
        'started_at' => $start, 'ended_at' => $start, 'duration' => 100.0, 'audio_duration' => 100.0,
    ], JSON_UNESCAPED_UNICODE));
    file_put_contents($dir . '/transcript.jsonl', json_encode(['start' => 0, 'end' => 100, 'at' => $start, 'text' => '発言'], JSON_UNESCAPED_UNICODE) . "\n");
    file_put_contents($dir . '/summary.json', json_encode([
        'headline' => $headline, 'overview' => '', 'until' => 100.0, 'complete' => $complete, 'topics' => [], 'decisions' => [],
    ], JSON_UNESCAPED_UNICODE));
}

make_session($live, '14130/2026-12-10/room03-093000', '川崎市議会', '総務委員会', '総務委員会で補正予算を審査', true);
make_session($live, '14130/2026-12-10/room07-100000', '川崎市議会', '環境委員会', '環境委員会で処理センターを審査', true);
make_session($live, '14130/2026-12-10/room05-110000', '川崎市議会', '健康福祉委員会', 'まだ途中', false);
make_session($live, '14130/2026-12-09/room01-094638', '川崎市議会', '本会議', '代表質問', true);
make_session($live, '23100/2026-12-10/room01-100000', '名古屋市会', '本会議', '名古屋の会議', true);

$fcm = 'https://fcm.googleapis.com/fcm/send/abc:DEF_123';
$moz = 'https://updates.push.services.mozilla.com/wpush/v2/gAAAA';
$apple = 'https://web.push.apple.com/QGxyz';
$wns = 'https://wns2-par02p.notify.windows.com/w/?token=BQYAAA';

// ---- 送ってよい窓口 ----
foreach ([$fcm, $moz, $apple, $wns] as $endpoint) {
    check("窓口として受け付ける: {$endpoint}", alerts_valid_endpoint($endpoint));
}
foreach ([
    'http://fcm.googleapis.com/fcm/send/x' => 'https でない',
    'https://evil.example.com/fcm/send/x' => '知らない窓口',
    'https://fcm.googleapis.com.evil.example/x' => '窓口の名前で始まる別の所',
    'https://notify.windows.com/x' => 'notify.windows.com そのもの',
    'https://user:pw@fcm.googleapis.com/x' => '利用者名つき',
    'https://fcm.googleapis.com:8443/x' => 'ポートつき',
    'https://fcm.googleapis.com' => '道のりなし',
    'https://fcm.googleapis.com/x y' => '空白入り',
    'https://fcm.googleapis.com/' . str_repeat('a', 1000) => '長すぎる',
    '' => '空',
] as $endpoint => $why) {
    check("窓口として受け付けない（{$why}）", !alerts_valid_endpoint($endpoint));
}

// ---- 選べる自治体 ----
$municipalities = alerts_municipalities();
check('選べる自治体は議会中継を録っている団体（コード順）', $municipalities === ['14130' => '川崎市議会', '23100' => '名古屋市会']);

// ---- 購読の状態（doc/alerts.md の表） ----
$pdo = alerts_pdo();
check('なし → 受け取る → 配信中', (function () use ($pdo, $fcm, $municipalities): bool {
    alerts_subscribe($pdo, $fcm, '14130', $municipalities);
    return alerts_subscription($pdo, $fcm) === '14130';
})());
check('同じ購読をもう一度送っても 1 件のまま', (function () use ($pdo, $fcm, $municipalities): bool {
    alerts_subscribe($pdo, $fcm, '14130', $municipalities);
    return (int)$pdo->query('SELECT COUNT(*) FROM subscriptions')->fetchColumn() === 1;
})());
check('配信中 → 自治体を変える → 配信中（自治体だけ変わる）', (function () use ($pdo, $fcm, $municipalities): bool {
    alerts_subscribe($pdo, $fcm, '23100', $municipalities);
    $ok = alerts_subscription($pdo, $fcm) === '23100';
    alerts_subscribe($pdo, $fcm, '14130', $municipalities);
    return $ok && alerts_subscription($pdo, $fcm) === '14130';
})());
check('知らない窓口の購読は断る', invalid(fn() => alerts_subscribe($pdo, 'https://evil.example.com/x', '14130', $municipalities)));
check('選べない自治体は断る', invalid(fn() => alerts_subscribe($pdo, $moz, '99999', $municipalities)));
check('配信中 → 止める → なし（消す）', (function () use ($pdo, $moz, $municipalities): bool {
    alerts_subscribe($pdo, $moz, '14130', $municipalities);
    return alerts_unsubscribe($pdo, $moz) && alerts_subscription($pdo, $moz) === null && !alerts_unsubscribe($pdo, $moz);
})());
$columns = array_column($pdo->query('PRAGMA table_info(subscriptions)')->fetchAll(PDO::FETCH_ASSOC), 'name');
check('預かるのは宛先・自治体・日時だけ（鍵やメールの欄が無い）', $columns === ['endpoint', 'municipality', 'created_at', 'updated_at', 'last_sent_on']);

// ---- その日のまとめ ----
$digest = alerts_digest('14130', '2026-12-10');
check('まとめは要約のそろった会議だけを数える', $digest !== null && $digest['title'] === '川崎市議会 12月10日 の中継 2 件');
check('まとめの本文は会議の名前と見出し', $digest !== null && $digest['body'] === "総務委員会・環境委員会\n総務委員会で補正予算を審査");
check('まとめのリンクは議会中継の一覧（?from=alert）', $digest !== null && $digest['url'] === '/gikai-live/?from=alert');
check('ほかの自治体の会議は混ぜない', alerts_digest('23100', '2026-12-10')['title'] === '名古屋市会 12月10日 の中継 1 件');
check('中継の無い日は null', alerts_digest('14130', '2026-12-11') === null);
check('おかしな自治体コードには何も返さない', alerts_latest_digest('../x') === null);

// ---- VAPID の署名 ----
$keys = alerts_vapid_keys();
check('鍵は置き場に 1 回だけ作る', alerts_vapid_keys() === $keys && is_file($tmp . '/alerts/vapid.json'));
check('公開鍵は 65 バイトの形（04 で始まる）', strlen(base64_decode(strtr($keys['public'], '-_', '+/'))) === 65
    && base64_decode(strtr($keys['public'], '-_', '+/'))[0] === "\x04");
if (DIRECTORY_SEPARATOR === '/') {
    check('鍵のファイルはほかの人に読ませない（600）', (fileperms($tmp . '/alerts/vapid.json') & 0777) === 0600);
}
$jwt = alerts_vapid_jwt($fcm, $keys, 1_800_000_000);
[$head, $body, $sig] = explode('.', $jwt);
$b64 = static fn(string $s): string => (string)base64_decode(strtr($s, '-_', '+/'));
$claims = json_decode($b64($body), true);
check('署名の宛先は窓口の scheme と host だけ', $claims['aud'] === 'https://fcm.googleapis.com');
check('署名の期限は 12 時間（24 時間を超えない）', $claims['exp'] === 1_800_000_000 + 43200);
check('署名に運営の連絡先（サイトの URL）を入れる', $claims['sub'] === ALERTS_SUBJECT);
check('署名は ES256', json_decode($b64($head), true) === ['typ' => 'JWT', 'alg' => 'ES256']);
$raw = $b64($sig);
$int = static function (string $v): string {
    $v = ltrim($v, "\0");
    if ($v === '' || ord($v[0]) & 0x80) {
        $v = "\0" . $v;
    }
    return "\x02" . chr(strlen($v)) . $v;
};
$der = $int(substr($raw, 0, 32)) . $int(substr($raw, 32));
$der = "\x30" . chr(strlen($der)) . $der;
$publicPem = openssl_pkey_get_details(openssl_pkey_get_private($keys['private_pem']))['key'];
check('署名は公開鍵で確かめられる（r と s の 64 バイト）', strlen($raw) === 64
    && openssl_verify($head . '.' . $body, $der, $publicPem, OPENSSL_ALGO_SHA256) === 1);

// ---- 送る台本 ----
$pdo->exec('DELETE FROM subscriptions');
$gone = 'https://fcm.googleapis.com/fcm/send/gone';
$flaky = 'https://fcm.googleapis.com/fcm/send/flaky';
foreach ([$fcm, $gone, $flaky] as $endpoint) {
    alerts_subscribe($pdo, $endpoint, '14130', $municipalities);
}
alerts_subscribe($pdo, $apple, '23100', $municipalities);
$calls = [];
$responses = [$fcm => 201, $gone => 410, $flaky => 503, $apple => 201];
$push = static function (string $endpoint) use (&$calls, &$responses): int {
    $calls[] = $endpoint;
    return $responses[$endpoint];
};
$stats = alerts_send_daily($pdo, '2026-12-10', $push);
check('要約のそろった自治体の購読者へ送る', $stats === ['day' => '2026-12-10', 'municipalities' => 2, 'sent' => 2, 'removed' => 1, 'failed' => 1]);
check('410 を返した購読は消す', alerts_subscription($pdo, $gone) === null);
check('503 だった購読は残す', alerts_subscription($pdo, $flaky) === '14130');
check('送ったまとめを書き置く（端末はこれを読む）', json_decode((string)file_get_contents(alerts_digest_path('14130')), true)['title'] === '川崎市議会 12月10日 の中継 2 件');
check('端末には書き置いたまとめを返す（日が古くても、直前に送った物と対になる）', alerts_latest_digest('14130')['day'] === '2026-12-10');
$calls = [];
$responses[$flaky] = 201;
$stats = alerts_send_daily($pdo, '2026-12-10', $push);
check('同じ日にもう一度流すと、送れなかった物だけ送る', $calls === [$flaky] && $stats['sent'] === 1);
$calls = [];
$stats = alerts_send_daily($pdo, '2026-12-11', $push);
check('中継の無い日は送らない', $calls === [] && $stats['municipalities'] === 0);
check('自治体を変えると、その日にもう送ったかを忘れる', (function () use ($pdo, $fcm, $municipalities, $push, &$calls): bool {
    alerts_subscribe($pdo, $fcm, '23100', $municipalities);
    $calls = [];
    alerts_send_daily($pdo, '2026-12-10', $push);
    return $calls === [$fcm];
})());
check('窓口でない宛先へは送らない（410 として消す）', alerts_push('https://evil.example.com/x', $keys) === 410);

// ---- 頁・配備・nginx・ポリシー ----
$read = static fn(string $path): string => (string)file_get_contents($root . '/' . $path);
$page = $read('domains/alerts/http/index.php');
check('頁は設定ファイルを読み込む', str_contains($page, '<link rel="manifest" href="/alerts/manifest.webmanifest">'));
check('頁はログインの仕組みを読み込まない（公開の頁のまま）', !str_contains($page, 'login') && !str_contains($page, 'session_start'));
check('頁に iPhone の手順がある', str_contains($page, 'ホーム画面に追加'));
$manifest = json_decode($read('app/alerts/manifest.webmanifest'), true);
check('設定ファイルの範囲は /alerts/ だけ', $manifest['scope'] === '/alerts/' && $manifest['start_url'] === '/alerts/' && $manifest['display'] === 'standalone');
$js = $read('app/alerts/alerts.js');
check('台本は /alerts/ の範囲で登録する', str_contains($js, "register('/alerts/sw.js', {scope: '/alerts/'})"));
$sw = $read('app/alerts/sw.js');
check('裏の台本はプッシュを受けたら必ず通知を出す', str_contains($sw, 'showNotification') && str_contains($sw, 'FALLBACK'));
check('裏の台本は頁を保存しない', !str_contains($sw, 'caches.'));
check('通知を押して開くのは同じサイトの頁だけ', str_contains($sw, 'url.origin !== self.location.origin'));
$nginx = $read('nginx/default.conf');
check('nginx は裏の台本を長く保存させない', str_contains($nginx, "location = /alerts/sw.js {\n        add_header Cache-Control \"no-cache\" always;"));
check('nginx は設定ファイルの種類を manifest にする', str_contains($nginx, 'default_type application/manifest+json;'));
check('配備は購読と鍵の置き場をほかの人に読ませない（2770）', str_contains($read('deploy/deploy.py'), 'for d in canvass groups boards/records alerts login; do'));
$privacy = $read('app/privacy/index.php');
check('プライバシーポリシーに通知で預かる情報がある', str_contains($privacy, 'id="alerts"') && str_contains($privacy, 'メールアドレス、名前、位置情報は取得しません'));
$gikaiLive = $read('app/gikai-live/index.php');
check('案内の枠は通知の頁へのボタン付き', str_contains(gikai_live_public_alerts_invite(), '<a class="button" href="/alerts/">通知を受け取る</a>')
    && str_contains(gikai_live_public_alerts_invite(), 'class="alerts-invite"'));
check('議会中継の頁は、一覧の上（検索結果を除く）と会議の要約の下に案内を出す', str_contains($gikaiLive, '$alertsInvite = gikai_live_public_alerts_invite();')
    && str_contains($gikaiLive, '<?php if (!$isDetail && !$isSearch): echo $alertsInvite; endif; ?>')
    && preg_match('#</section>\s*<\?php echo \$alertsInvite; \?>\s*<section id="transcript"#', $gikaiLive) === 1);
check('トップページの川崎市の欄に案内を出す', str_contains($read('app/index.php'), "gikai_live_public_ticker(gikai_live_public_latest()); ?>\n        <?php echo gikai_live_public_alerts_invite(); ?>"));
check('案内の見た目は両方の頁で読む site.css にある', str_contains($read('app/assets/css/site.css'), '.alerts-invite {'));
check('サイトマップに通知の頁がある', str_contains($read('app/sitemap.xml'), '<loc>https://tools.miya.be/alerts/</loc>'));

// 後片付け
$pdo = null;
$it = new RecursiveIteratorIterator(new RecursiveDirectoryIterator($tmp, FilesystemIterator::SKIP_DOTS), RecursiveIteratorIterator::CHILD_FIRST);
foreach ($it as $file) {
    $file->isDir() ? rmdir($file->getPathname()) : unlink($file->getPathname());
}
rmdir($tmp);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} failure(s)\n");
    exit(1);
}
echo "all ok\n";
