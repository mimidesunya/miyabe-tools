<?php
declare(strict_types=1);

// 行政文書の受付（lib/gyosei_submit.php）。`php tests/gyosei_submit_test.php` で走る。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_submit.php';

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

function remove_tree(string $dir): void
{
    if (!is_dir($dir)) {
        return;
    }
    foreach (scandir($dir) ?: [] as $name) {
        if ($name === '.' || $name === '..') {
            continue;
        }
        $path = $dir . DIRECTORY_SEPARATOR . $name;
        is_dir($path) ? remove_tree($path) : unlink($path);
    }
    rmdir($dir);
}

$base = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'gyosei-submit-test-' . getmypid();
$inbox = $base . DIRECTORY_SEPARATOR . 'inbox';
$uploads = $base . DIRECTORY_SEPARATOR . 'uploads';
mkdir($uploads, 0777, true);

/** 送られたファイルの代わり。 */
function upload(string $dir, string $name, string $bytes): array
{
    $path = $dir . DIRECTORY_SEPARATOR . 'php' . bin2hex(random_bytes(4));
    file_put_contents($path, $bytes);
    return ['name' => $name, 'tmp_name' => $path, 'size' => strlen($bytes), 'error' => UPLOAD_ERR_OK];
}

$pdf = "%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n";
$jpg = "\xFF\xD8\xFF\xE0" . str_repeat('x', 20);
$png = "\x89PNG\r\n\x1A\n" . str_repeat('x', 20);

// ファイルの形
check('PDF・JPEG・PNG は中身の印で分かる', gyosei_submit_detect_type(upload($uploads, 'a', $pdf)['tmp_name']) === 'pdf'
    && gyosei_submit_detect_type(upload($uploads, 'b', $jpg)['tmp_name']) === 'jpg'
    && gyosei_submit_detect_type(upload($uploads, 'c', $png)['tmp_name']) === 'png');
check('名前が .pdf でも中身が違えば断る', gyosei_submit_detect_type(upload($uploads, 'x.pdf', "<html><script>")['tmp_name']) === null);
check('先頭の少し後ろの PDF の印も見る', gyosei_submit_detect_type(upload($uploads, 'd', "\n\n%PDF-1.4\n")['tmp_name']) === 'pdf');

// 文字の欄
check('1 行の欄は改行と制御文字を落とす', gyosei_submit_clean_text("  川崎市\n\t役所\x07 ", false) === '川崎市 役所');
check('説明は改行を残す', gyosei_submit_clean_text("一行目\r\n二行目\x00", true) === "一行目\n二行目");
check('壊れた UTF-8 は空にする', gyosei_submit_clean_text("\xFF\xFE", false) === '');
check('元のファイルの名前は道の部分を落とす', gyosei_submit_clean_filename('C:\\Users\\a\\開示 文書.pdf') === '開示 文書.pdf' && gyosei_submit_clean_filename('../../x.pdf') === 'x.pdf');

// 複数のファイルの欄
$normalized = gyosei_submit_normalize_files([
    'name' => ['a.pdf', ''],
    'tmp_name' => ['/tmp/php1', ''],
    'size' => [10, 0],
    'error' => [UPLOAD_ERR_OK, UPLOAD_ERR_NO_FILE],
]);
check('選ばれなかった欄は落とす', count($normalized) === 1 && $normalized[0]['name'] === 'a.pdf');
check('欄が無ければ空', gyosei_submit_normalize_files(null) === []);

// 送った人の IP
check('前に Traefik があれば X-Forwarded-For の最後', gyosei_submit_client_ip(['REMOTE_ADDR' => '172.18.0.5', 'HTTP_X_FORWARDED_FOR' => '1.2.3.4, 203.0.113.9']) === '203.0.113.9');
check('外の住所から直に来たら X-Forwarded-For は見ない', gyosei_submit_client_ip(['REMOTE_ADDR' => '198.51.100.7', 'HTTP_X_FORWARDED_FOR' => '203.0.113.9']) === '198.51.100.7');
check('X-Forwarded-For の形が違えば接続元', gyosei_submit_client_ip(['REMOTE_ADDR' => '10.0.0.2', 'HTTP_X_FORWARDED_FOR' => 'evil']) === '10.0.0.2');

// 時刻の印
$secret = gyosei_submit_secret($inbox);
check('鍵は初回に作り、次からは同じ', preg_match('/^[0-9a-f]{64}$/', $secret) === 1 && gyosei_submit_secret($inbox) === $secret);
$now = 1796000000;
$token = gyosei_submit_token($secret, $now - 60);
check('よい印', gyosei_submit_token_error($token, $secret, $now) === null);
check('早すぎる送信は断る', gyosei_submit_token_error(gyosei_submit_token($secret, $now - 1), $secret, $now) !== null);
check('開いたまま半日置いた画面の印は通す', gyosei_submit_token_error(gyosei_submit_token($secret, $now - 12 * 3600), $secret, $now) === null);
check('古い印は断る', gyosei_submit_token_error(gyosei_submit_token($secret, $now - 25 * 3600), $secret, $now) !== null);
check('書き換えた印は断る', gyosei_submit_token_error(($now - 60) . '.' . str_repeat('0', 32), $secret, $now) !== null && gyosei_submit_token_error('', $secret, $now) !== null);
check('IP は鍵つきのハッシュだけ', gyosei_submit_ip_hash('203.0.113.9', $secret) !== gyosei_submit_ip_hash('203.0.113.9', str_repeat('a', 64)) && strlen(gyosei_submit_ip_hash('203.0.113.9', $secret)) === 16);

// 欄の確かめ
$post = ['agency' => '川崎市', 'title' => '補助金の実績報告書', 'route' => '公開請求', 'consent' => '1', 'contact' => ''];
$checked = gyosei_submit_validate($post, [upload($uploads, '報告書.pdf', $pdf)]);
check('よい送信は通る', $checked['errors'] === [] && $checked['files'][0]['type'] === 'pdf' && $checked['files'][0]['original_name'] === '報告書.pdf');
$checked = gyosei_submit_validate(['route' => '???'], []);
check('要るのはファイルだけ（無ければそれだけを言う）', $checked['errors'] === ['ファイルを選んでください。'] && $checked['fields']['route'] === '');
$checked = gyosei_submit_validate([], [upload($uploads, 'scan.pdf', $pdf)]);
check('ファイルだけで通る（ほかの欄は空・経路は分からない）', $checked['errors'] === [] && $checked['fields']['agency'] === '' && $checked['fields']['route'] === '');
check('連絡先の形が違えば断る', gyosei_submit_validate(array_merge($post, ['contact' => 'a@']), [upload($uploads, 'a.pdf', $pdf)])['errors'] !== []);
check('連絡先に見出しを足す書き方は断る', gyosei_submit_validate(array_merge($post, ['contact' => "a@b.jp\nBcc: x@y"]), [upload($uploads, 'a.pdf', $pdf)])['errors'] !== []);
check('長すぎる欄は断る', gyosei_submit_validate(array_merge($post, ['title' => str_repeat('あ', 201)]), [upload($uploads, 'a.pdf', $pdf)])['errors'] !== []);
check('PDF でないファイルは断る', gyosei_submit_validate($post, [upload($uploads, 'a.pdf', 'MZ...')])['errors'] !== []);
check('空のファイルは断る', gyosei_submit_validate($post, [upload($uploads, 'a.pdf', '')])['errors'] !== []);
check('上限を超えたファイルは断る', gyosei_submit_validate($post, [['name' => 'big.pdf', 'tmp_name' => '', 'size' => 0, 'error' => UPLOAD_ERR_INI_SIZE]])['errors'] !== []);
$many = [];
for ($i = 0; $i < GYOSEI_SUBMIT_MAX_FILES + 1; $i++) {
    $many[] = upload($uploads, "p{$i}.png", $png);
}
check('数が多すぎれば断る', gyosei_submit_validate($post, $many)['errors'] !== []);

// 1 日の数と置き場の合計
$recent = static fn(string $hash): array => ['received_at' => date(DATE_ATOM, $now - 3600), 'ip_hash' => $hash, 'total_bytes' => 10];
check('同じ IP の 1 日の数を超えたら断る', gyosei_submit_limit_error(array_fill(0, GYOSEI_SUBMIT_PER_IP_PER_DAY, $recent('aa')), 'aa', 10, $now) !== null);
check('ほかの IP の分は数えない', gyosei_submit_limit_error(array_fill(0, GYOSEI_SUBMIT_PER_IP_PER_DAY, $recent('bb')), 'aa', 10, $now) === null);
check('1 日より前の分は数えない', gyosei_submit_limit_error(array_fill(0, 9, ['received_at' => date(DATE_ATOM, $now - 90000), 'ip_hash' => 'aa', 'total_bytes' => 1]), 'aa', 10, $now) === null);
check('全体の 1 日の数を超えたら断る', gyosei_submit_limit_error(array_fill(0, GYOSEI_SUBMIT_PER_DAY, $recent('cc')), 'aa', 10, $now) !== null);
check('置き場の合計を超えたら断る', gyosei_submit_limit_error([['received_at' => date(DATE_ATOM, $now - 90000), 'ip_hash' => 'x', 'total_bytes' => GYOSEI_SUBMIT_INBOX_QUOTA]], 'aa', 1, $now) !== null);

// 受け付けて置く
$copy = static fn(string $from, string $to): bool => rename($from, $to);
$server = ['REMOTE_ADDR' => '172.18.0.5', 'HTTP_X_FORWARDED_FOR' => '203.0.113.9'];
$fullPost = array_merge($post, [
    'token' => gyosei_submit_token($secret, $now - 60),
    'name' => '山田', 'contact' => 'yamada@example.jp', 'obtained_on' => '2026年10月', 'description' => "黒塗りあり\n2頁目",
]);
$result = gyosei_submit_handle($inbox, $fullPost, [upload($uploads, '開示.pdf', $pdf), upload($uploads, '写真.jpg', $jpg)], $server, $now, $copy);
$submission = $result['submission'] ?? [];
$id = (string)($submission['id'] ?? '');
$dir = $inbox . DIRECTORY_SEPARATOR . $id;
check('受付番号の形', preg_match(GYOSEI_SUBMIT_ID_PATTERN, $id) === 1);
check('ファイルは名前を振り直して置く', is_file($dir . '/01.pdf') && is_file($dir . '/02.jpg') && !is_dir($dir . '.part'));
$stored = json_decode((string)@file_get_contents($dir . '/submission.json'), true);
check('submission.json に欄・元の名前・ハッシュ', is_array($stored) && $stored['agency'] === '川崎市' && $stored['files'][0]['original_name'] === '開示.pdf'
    && $stored['files'][0]['sha256'] === hash('sha256', $pdf) && $stored['ip_hash'] === gyosei_submit_ip_hash('203.0.113.9', $secret)
    && !str_contains((string)json_encode($stored), '203.0.113.9'));
$mail = (string)@file_get_contents($inbox . '/_outbox/' . $id . '.eml');
check('知らせを _outbox と受付の控えに書く', $mail !== '' && $mail === (string)@file_get_contents($dir . '/notify.eml'));
[$head, $body] = array_pad(explode("\n\n", $mail, 2), 2, '');
$decoded = base64_decode(str_replace("\n", '', $body), true);
check('知らせの宛先と返信の先', str_contains($head, "To: tatsuhiko@miya.be\n") && str_contains($head, 'Reply-To: yamada@example.jp') && !str_contains($mail, "\r"));
check('知らせの件名は符号にする', preg_match('/^Subject: =\?UTF-8\?B\?/m', $head) === 1);
check('知らせの本文に受付番号・説明・ファイル', is_string($decoded) && str_contains($decoded, $id) && str_contains($decoded, "黒塗りあり\n2頁目") && str_contains($decoded, '01.pdf') && str_contains($decoded, '元の名前: 開示.pdf'));
check('置き場の受付を読む', count(gyosei_submit_entries($inbox)) === 1);

// ファイルだけの送信と、その知らせ
$bare = gyosei_submit_handle($inbox, ['token' => gyosei_submit_token($secret, $now - 60)], [upload($uploads, 'scan.pdf', $pdf)], $server, $now, $copy);
$bareId = (string)($bare['submission']['id'] ?? '');
$bareMail = (string)@file_get_contents($inbox . '/_outbox/' . $bareId . '.eml');
[$bareHead, $bareBody] = array_pad(explode("\n\n", $bareMail, 2), 2, '');
$bareText = (string)base64_decode(str_replace("\n", '', $bareBody), true);
check('ファイルだけで受け付ける', preg_match(GYOSEI_SUBMIT_ID_PATTERN, $bareId) === 1 && ($bare['submission']['route'] ?? null) === '');
check('ファイルだけの知らせは「書いていない」と書く', str_contains($bareText, '機関: （書いていない）') && str_contains($bareText, '手に入れた経路: （書いていない）') && !str_contains($bareHead, 'Reply-To'));
preg_match('/^Subject: (.+(?:\n .+)*)/m', $bareHead, $subjectMatch);
$subjectText = (string)iconv_mime_decode(str_replace("\n", '', $subjectMatch[1] ?? ''), 0, 'UTF-8');
check('ファイルだけの知らせの件名', str_contains($subjectText, $bareId . ' （書き添えなし）'));

// 書き添え
$key = gyosei_submit_annotate_key($secret, $bareId);
check('鍵が違えば書き添えられない', (gyosei_submit_annotate($inbox, ['id' => $bareId, 'key' => str_repeat('0', 24), 'agency' => 'x'], $now)['errors'] ?? []) !== []);
check('無い受付には書き添えられない', (gyosei_submit_annotate($inbox, ['id' => '20200101-000000-aaaaaa', 'key' => gyosei_submit_annotate_key($secret, '20200101-000000-aaaaaa'), 'agency' => 'x'], $now)['errors'] ?? []) !== []);
check('空の書き添えは断る', (gyosei_submit_annotate($inbox, ['id' => $bareId, 'key' => $key, 'agency' => '  '], $now)['errors'] ?? []) !== []);
check('形の違う連絡先は断る', (gyosei_submit_annotate($inbox, ['id' => $bareId, 'key' => $key, 'contact' => 'x@'], $now)['errors'] ?? []) !== []);
$noted = gyosei_submit_annotate($inbox, ['id' => $bareId, 'key' => $key, 'agency' => '横浜市', 'route' => 'ウェブ', 'description' => "補足\n2行目", 'contact' => 'k@example.jp'], $now + 30);
$after = json_decode((string)file_get_contents($inbox . '/' . $bareId . '/submission.json'), true);
check('書き添えた欄を受付に足し、書かなかった欄は残す', isset($noted['submission']) && $after['agency'] === '横浜市' && $after['route'] === 'ウェブ' && $after['title'] === '' && $after['description'] === "補足\n2行目"
    && count($after['notes']) === 1 && $after['notes'][0]['fields'] == ['agency' => '横浜市', 'route' => 'ウェブ', 'description' => "補足\n2行目", 'contact' => 'k@example.jp']);
$noteMail = (string)@file_get_contents($inbox . '/_outbox/' . $bareId . '-note1.eml');
[$noteHead, $noteBody] = array_pad(explode("\n\n", $noteMail, 2), 2, '');
$noteText = (string)base64_decode(str_replace("\n", '', $noteBody), true);
check('書き添えの知らせを別に書く', $noteMail !== '' && is_file($inbox . '/' . $bareId . '/notify-note1.eml') && str_contains($noteHead, 'In-Reply-To: <gyosei-' . $bareId . '@tools.miya.be>')
    && str_contains($noteHead, 'Reply-To: k@example.jp') && str_contains($noteText, '機関: 横浜市') && str_contains($noteText, '手に入れた経路: ウェブで公開されていた'));
for ($i = 2; $i <= GYOSEI_SUBMIT_MAX_NOTES; $i++) {
    gyosei_submit_annotate($inbox, ['id' => $bareId, 'key' => $key, 'title' => '件名' . $i], $now + 30 * $i);
}
check('書き添えの回数に上限', (gyosei_submit_annotate($inbox, ['id' => $bareId, 'key' => $key, 'title' => 'もう一度'], $now + 600)['errors'] ?? []) !== []);
check('日がたった受付には書き添えられない', (gyosei_submit_annotate($inbox, ['id' => $id, 'key' => gyosei_submit_annotate_key($secret, $id), 'title' => 'x'], $now + 8 * 86400)['errors'] ?? []) !== []);

// ポストの HTML
$post = gyosei_post_render('123.' . str_repeat('a', 32), ['prefix' => 'p1', 'with_fields' => true, 'values' => ['agency' => '<川崎>', 'route' => '窓口']]);
check('ポストは受付へ送るフォームで、ファイルの欄と印と罠の欄を持つ', str_contains($post, 'action="/gyosei/submit/"') && str_contains($post, 'enctype="multipart/form-data"')
    && str_contains($post, 'name="files[]" multiple') && str_contains($post, 'value="123.' . str_repeat('a', 32) . '"') && str_contains($post, 'name="website"'));
check('ポストのファイルの欄は必須にしない（JS が無いときに空で送らせないのは画面側で）', !str_contains($post, ' required'));
check('書き添えの欄は値をエスケープし、選んだ経路を残す', str_contains($post, 'value="&lt;川崎&gt;"') && str_contains($post, '<option value="窓口" selected>'));
check('書き添えの欄はたためる・トップでは出さない', str_contains($post, '<details class="gyosei-post-more">') && !str_contains(gyosei_post_render('t', ['prefix' => 'p2']), 'gyosei-post-more'));

$trap = gyosei_submit_handle($inbox, array_merge($fullPost, ['website' => 'http://spam']), [upload($uploads, 'a.pdf', $pdf)], $server, $now, $copy);
check('罠の欄が埋まっていたら受け付けたように見せて捨てる', ($trap['submission']['discarded'] ?? false) === true && count(gyosei_submit_entries($inbox)) === 2);
$stale = gyosei_submit_handle($inbox, array_merge($fullPost, ['token' => 'x']), [upload($uploads, 'a.pdf', $pdf)], $server, $now, $copy);
check('印が悪ければ置かずに理由を返す', ($stale['errors'] ?? []) !== [] && count(gyosei_submit_entries($inbox)) === 2);
$moveFails = static fn(string $from, string $to): bool => false;
try {
    gyosei_submit_handle($inbox, $fullPost, [upload($uploads, 'a.pdf', $pdf)], $server, $now, $moveFails);
    check('置けなければ例外', false);
} catch (RuntimeException $exception) {
    check('置けなければ途中の物を残さない', count(glob($inbox . '/*.part') ?: []) === 0 && count(gyosei_submit_entries($inbox)) === 2);
}

remove_tree($base);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件失敗\n");
    exit(1);
}
echo "すべて通過\n";
