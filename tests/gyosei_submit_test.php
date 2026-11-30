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
check('古い印は断る', gyosei_submit_token_error(gyosei_submit_token($secret, $now - 7 * 3600), $secret, $now) !== null);
check('書き換えた印は断る', gyosei_submit_token_error(($now - 60) . '.' . str_repeat('0', 32), $secret, $now) !== null && gyosei_submit_token_error('', $secret, $now) !== null);
check('IP は鍵つきのハッシュだけ', gyosei_submit_ip_hash('203.0.113.9', $secret) !== gyosei_submit_ip_hash('203.0.113.9', str_repeat('a', 64)) && strlen(gyosei_submit_ip_hash('203.0.113.9', $secret)) === 16);

// 欄の確かめ
$post = ['agency' => '川崎市', 'title' => '補助金の実績報告書', 'route' => '公開請求', 'consent' => '1', 'contact' => ''];
$checked = gyosei_submit_validate($post, [upload($uploads, '報告書.pdf', $pdf)]);
check('よい送信は通る', $checked['errors'] === [] && $checked['files'][0]['type'] === 'pdf' && $checked['files'][0]['original_name'] === '報告書.pdf');
$checked = gyosei_submit_validate(['route' => '???'], []);
check('機関・何の文書か・同意・ファイルが無ければ断る', count($checked['errors']) === 4 && $checked['fields']['route'] === 'その他');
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

$trap = gyosei_submit_handle($inbox, array_merge($fullPost, ['website' => 'http://spam']), [upload($uploads, 'a.pdf', $pdf)], $server, $now, $copy);
check('罠の欄が埋まっていたら受け付けたように見せて捨てる', ($trap['submission']['discarded'] ?? false) === true && count(gyosei_submit_entries($inbox)) === 1);
$stale = gyosei_submit_handle($inbox, array_merge($fullPost, ['token' => 'x']), [upload($uploads, 'a.pdf', $pdf)], $server, $now, $copy);
check('印が悪ければ置かずに理由を返す', ($stale['errors'] ?? []) !== [] && count(gyosei_submit_entries($inbox)) === 1);
$moveFails = static fn(string $from, string $to): bool => false;
try {
    gyosei_submit_handle($inbox, $fullPost, [upload($uploads, 'a.pdf', $pdf)], $server, $now, $moveFails);
    check('置けなければ例外', false);
} catch (RuntimeException $exception) {
    check('置けなければ途中の物を残さない', count(glob($inbox . '/*.part') ?: []) === 0 && count(gyosei_submit_entries($inbox)) === 1);
}

remove_tree($base);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} 件失敗\n");
    exit(1);
}
echo "すべて通過\n";
