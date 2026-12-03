<?php
declare(strict_types=1);

// 行政文書の受付（/gyosei/submit/）の部品。
//
// 送られたファイルと説明は、本番の非公開の置き場（work/gyosei-inbox/<受付番号>/）に入れるだけで、公開はしない。
// nginx は /data/ の下の PDF・画像を出すので、置き場は data/ の下に置かない（work/ は nginx が出さない）。
// 知らせのメールは置き場の _outbox/<受付番号>.eml に書き、本番のホストの定期の台本
// （tools/gyosei/send_inbox_mail.sh）がメールサーバーの sendmail で tatsuhiko@miya.be へ送る。
// 取り込み・確認・公開は手元の tools/gyosei/inbox.py。決まりは doc/gyosei.md の「受け付ける仕組み」。
//
//     work/gyosei-inbox/
//         .secret                 時刻の印と IP のハッシュの鍵（初回に作る。PHP だけが読む）
//         .lock                   件数の確かめと保存を 1 つずつにする
//         <受付番号>/submission.json  説明・名前・連絡先・ファイルの一覧・IP の鍵つきハッシュ
//         <受付番号>/01.pdf …      送られたファイル（名前はこちらで振り直す。元の名前は submission.json に）
//         <受付番号>/notify.eml   知らせのメールの控え
//         _outbox/<受付番号>.eml   これから送る知らせ（送った物は _outbox/sent/ へ）

const GYOSEI_SUBMIT_MAX_BYTES = 100 * 1024 * 1024;
const GYOSEI_SUBMIT_MAX_FILES = 20;
// 置き場の合計の上限。取り込んで消すまでに溜まりすぎないように。
const GYOSEI_SUBMIT_INBOX_QUOTA = 5 * 1024 * 1024 * 1024;
// 1 日（24 時間）に受け付ける数。IP ごとと全体。
const GYOSEI_SUBMIT_PER_IP_PER_DAY = 5;
const GYOSEI_SUBMIT_PER_DAY = 50;
// 時刻の印: 画面を出してからこれより早い送信（機械）と、古すぎる印は断る。
// ポスト（app/gyosei/post.js）は画面を開いてすぐ送ることがあるので短め。JS は印を受け取ってからこれだけ待って送る。
const GYOSEI_SUBMIT_MIN_SECONDS = 2;
// 画面を開いたまま置いておいても送れるよう、長めにする（古すぎる印は機械の使い回しとみなす）。
const GYOSEI_SUBMIT_TOKEN_MAX_AGE = 24 * 3600;
const GYOSEI_SUBMIT_NOTIFY_TO = 'tatsuhiko@miya.be';
const GYOSEI_SUBMIT_NOTIFY_FROM = 'noreply@miya.be';
const GYOSEI_SUBMIT_ID_PATTERN = '/^\d{8}-\d{6}-[0-9a-f]{6}$/';
// 手に入れた経路（鍵は I:\行政文書 の case.json の route に寄せた言葉）。
const GYOSEI_SUBMIT_ROUTES = [
    '公開請求' => '情報公開請求で開示された',
    'ウェブ' => 'ウェブで公開されていた',
    '窓口' => '窓口などで受け取った',
    'その他' => 'その他',
];
// 文字の欄の上限（字数）。
const GYOSEI_SUBMIT_LIMITS = [
    'agency' => 100,
    'title' => 200,
    'obtained_on' => 40,
    'description' => 4000,
    'name' => 100,
    'contact' => 200,
];

function gyosei_inbox_dir(): string
{
    $dir = getenv('MIYABE_GYOSEI_INBOX');
    if (is_string($dir) && $dir !== '') {
        return rtrim($dir, '/\\');
    }
    return dirname(__DIR__) . DIRECTORY_SEPARATOR . 'work' . DIRECTORY_SEPARATOR . 'gyosei-inbox';
}

/** 置き場の中の場所を作る。ホストの台本（同じ組）が読み書きできるよう、組に書ける形にする。 */
function gyosei_submit_mkdir(string $dir): void
{
    if (!is_dir($dir) && !mkdir($dir, 02770, true) && !is_dir($dir)) {
        throw new RuntimeException('置き場を作れません');
    }
    @chmod($dir, 02770);
}

/** 鍵（無ければ作る）。時刻の印と IP のハッシュに使う。 */
function gyosei_submit_secret(string $inbox): string
{
    gyosei_submit_mkdir($inbox);
    $path = $inbox . DIRECTORY_SEPARATOR . '.secret';
    $value = is_file($path) ? trim((string)file_get_contents($path)) : '';
    if (preg_match('/^[0-9a-f]{64}$/', $value) === 1) {
        return $value;
    }
    $value = bin2hex(random_bytes(32));
    $handle = fopen($path, 'c+');
    if ($handle === false) {
        throw new RuntimeException('鍵を書けません');
    }
    try {
        flock($handle, LOCK_EX);
        // ほかの要求が先に作っていたらそれを使う。
        $existing = trim((string)stream_get_contents($handle));
        if (preg_match('/^[0-9a-f]{64}$/', $existing) === 1) {
            return $existing;
        }
        ftruncate($handle, 0);
        rewind($handle);
        fwrite($handle, $value . "\n");
        fflush($handle);
    } finally {
        flock($handle, LOCK_UN);
        fclose($handle);
    }
    @chmod($path, 0600);
    return $value;
}

function gyosei_submit_token(string $secret, int $now): string
{
    return $now . '.' . substr(hash_hmac('sha256', 'gyosei-submit|' . $now, $secret), 0, 32);
}

/** 時刻の印を確かめる。よければ null、だめなら利用者に見せる理由。 */
function gyosei_submit_token_error(string $token, string $secret, int $now): ?string
{
    if (preg_match('/^(\d{1,12})\.([0-9a-f]{32})$/', $token, $m) !== 1) {
        return '画面が古くなっています。読み込み直してから送ってください。';
    }
    $issued = (int)$m[1];
    if (!hash_equals(gyosei_submit_token($secret, $issued), $token)) {
        return '画面が古くなっています。読み込み直してから送ってください。';
    }
    if ($now - $issued < GYOSEI_SUBMIT_MIN_SECONDS) {
        return '送るのが早すぎます。少し待ってから、もう一度送ってください。';
    }
    if ($now - $issued > GYOSEI_SUBMIT_TOKEN_MAX_AGE) {
        return '画面を開いてから時間がたちすぎました。読み込み直してから送ってください。';
    }
    return null;
}

/**
 * 送った人の IP。前の Traefik が X-Forwarded-For の最後に接続元を足すので、手前が内側の住所のときはそれを使う
 * （最初のほうは送る側が自由に書けるので見ない）。
 */
function gyosei_submit_client_ip(array $server): string
{
    $remote = (string)($server['REMOTE_ADDR'] ?? '');
    $isInner = $remote === '' || filter_var($remote, FILTER_VALIDATE_IP, FILTER_FLAG_NO_PRIV_RANGE | FILTER_FLAG_NO_RES_RANGE) === false;
    $forwarded = (string)($server['HTTP_X_FORWARDED_FOR'] ?? '');
    if ($isInner && $forwarded !== '') {
        $parts = array_values(array_filter(array_map('trim', explode(',', $forwarded)), static fn(string $part): bool => $part !== ''));
        $last = $parts !== [] ? $parts[count($parts) - 1] : '';
        if (filter_var($last, FILTER_VALIDATE_IP) !== false) {
            return $last;
        }
    }
    return $remote;
}

/** IP は鍵つきのハッシュだけを残す（件数の確かめだけに使う）。 */
function gyosei_submit_ip_hash(string $ip, string $secret): string
{
    return substr(hash_hmac('sha256', 'ip|' . $ip, $secret), 0, 16);
}

/** ファイルの形を中身の先頭の印で決める。PDF・JPEG・PNG のほかは null。 */
function gyosei_submit_detect_type(string $path): ?string
{
    $handle = @fopen($path, 'rb');
    if ($handle === false) {
        return null;
    }
    $head = (string)fread($handle, 1024);
    fclose($handle);
    // PDF は先頭の少し後ろに印が来ることがある（仕様では 1024 バイトまで許す）。
    $pdf = strpos($head, '%PDF-');
    if ($pdf !== false && $pdf < 1024) {
        return 'pdf';
    }
    if (str_starts_with($head, "\xFF\xD8\xFF")) {
        return 'jpg';
    }
    if (str_starts_with($head, "\x89PNG\r\n\x1A\n")) {
        return 'png';
    }
    return null;
}

/** 欄の文字を整える。制御文字を除き、改行をそろえ、前後の空白を落とす。 */
function gyosei_submit_clean_text(mixed $value, bool $multiline): string
{
    $text = is_string($value) ? $value : '';
    if (!mb_check_encoding($text, 'UTF-8')) {
        return '';
    }
    $text = str_replace(["\r\n", "\r"], "\n", $text);
    if (!$multiline) {
        // 改行とタブは空白にしてから、ほかの制御文字を落とす（語がくっつかないように）。
        $text = str_replace(["\n", "\t"], ' ', $text);
    }
    $text = (string)preg_replace($multiline ? '/[^\P{C}\n\t]/u' : '/\p{C}/u', '', $text);
    if (!$multiline) {
        $text = (string)preg_replace('/\s+/u', ' ', $text);
    }
    return trim($text);
}

/** 元のファイルの名前（記録だけに使う）。道の部分と制御文字を落とす。 */
function gyosei_submit_clean_filename(string $name): string
{
    $name = basename(str_replace('\\', '/', $name));
    $name = gyosei_submit_clean_text($name, false);
    return mb_substr($name, 0, 200);
}

/**
 * $_FILES['files']（複数）を 1 件ずつの並びにする。選ばれなかった空の欄は落とす。
 *
 * @return list<array{name:string, tmp_name:string, size:int, error:int}>
 */
function gyosei_submit_normalize_files(mixed $entry): array
{
    if (!is_array($entry) || !isset($entry['name'])) {
        return [];
    }
    $names = (array)$entry['name'];
    $files = [];
    foreach (array_keys($names) as $key) {
        $error = (int)(((array)($entry['error'] ?? []))[$key] ?? UPLOAD_ERR_NO_FILE);
        if ($error === UPLOAD_ERR_NO_FILE) {
            continue;
        }
        $files[] = [
            'name' => (string)$names[$key],
            'tmp_name' => (string)(((array)($entry['tmp_name'] ?? []))[$key] ?? ''),
            'size' => (int)(((array)($entry['size'] ?? []))[$key] ?? 0),
            'error' => $error,
        ];
    }
    return $files;
}

/**
 * 書き添えの欄（どれも任意）を整えて確かめる。経路は選ばなければ空（分からない）。
 *
 * @param array<string,mixed> $post
 * @return array{0:list<string>, 1:array<string,string>} [理由, 欄]
 */
function gyosei_submit_clean_fields(array $post): array
{
    $errors = [];
    $fields = [];
    foreach (GYOSEI_SUBMIT_LIMITS as $key => $limit) {
        $fields[$key] = gyosei_submit_clean_text($post[$key] ?? '', $key === 'description');
        if (mb_strlen($fields[$key]) > $limit) {
            $errors[] = gyosei_submit_field_label($key) . 'は' . $limit . '字までにしてください。';
        }
    }
    $fields['route'] = array_key_exists((string)($post['route'] ?? ''), GYOSEI_SUBMIT_ROUTES) ? (string)$post['route'] : '';
    if ($fields['contact'] !== '' && filter_var($fields['contact'], FILTER_VALIDATE_EMAIL) === false) {
        $errors[] = '連絡先のメールの形が違います。書かなくても送れます。';
    }
    return [$errors, $fields];
}

/**
 * 送られた物を確かめる。
 *
 * @param array<string,mixed> $post
 * @param list<array{name:string, tmp_name:string, size:int, error:int}> $files
 * @return array{errors:list<string>, fields:array<string,string>, files:list<array{tmp_name:string, original_name:string, type:string, bytes:int}>}
 */
function gyosei_submit_validate(array $post, array $files): array
{
    // 要るのはファイルだけ。ほかの欄はどれも任意（送るハードルを下げる。2026-12-03 ユーザー）。
    [$errors, $fields] = gyosei_submit_clean_fields($post);

    $accepted = [];
    $total = 0;
    if ($files === []) {
        $errors[] = 'ファイルを選んでください。';
    }
    if (count($files) > GYOSEI_SUBMIT_MAX_FILES) {
        $errors[] = 'ファイルは 1 回に ' . GYOSEI_SUBMIT_MAX_FILES . ' 個までです。分けて送ってください。';
        $files = [];
    }
    foreach ($files as $file) {
        $original = gyosei_submit_clean_filename($file['name']);
        $label = $original !== '' ? '「' . $original . '」' : 'ファイル';
        if ($file['error'] === UPLOAD_ERR_INI_SIZE || $file['error'] === UPLOAD_ERR_FORM_SIZE) {
            $errors[] = $label . 'が大きすぎます。合計 100MB までです。';
            continue;
        }
        if ($file['error'] !== UPLOAD_ERR_OK || $file['tmp_name'] === '' || !is_file($file['tmp_name'])) {
            $errors[] = $label . 'を受け取れませんでした。もう一度送ってください。';
            continue;
        }
        $bytes = (int)filesize($file['tmp_name']);
        if ($bytes === 0) {
            $errors[] = $label . 'は空です。';
            continue;
        }
        $type = gyosei_submit_detect_type($file['tmp_name']);
        if ($type === null) {
            $errors[] = $label . 'は PDF・JPEG・PNG ではありません。';
            continue;
        }
        $total += $bytes;
        $accepted[] = ['tmp_name' => $file['tmp_name'], 'original_name' => $original, 'type' => $type, 'bytes' => $bytes];
    }
    if ($total > GYOSEI_SUBMIT_MAX_BYTES) {
        $errors[] = 'ファイルの合計が 100MB を超えています。分けて送ってください。';
    }
    return ['errors' => $errors, 'fields' => $fields, 'files' => $accepted];
}

function gyosei_submit_field_label(string $key): string
{
    return [
        'agency' => '機関',
        'title' => '何の文書か',
        'route' => '手に入れた経路',
        'obtained_on' => '手に入れた日',
        'description' => '説明',
        'name' => '名前',
        'contact' => '連絡先のメール',
    ][$key] ?? $key;
}

/**
 * 置き場の受付（submission.json）を読む。$since より新しい物だけ（受付番号の日時で見る）。
 *
 * @return list<array<string,mixed>>
 */
function gyosei_submit_entries(string $inbox, int $since = 0): array
{
    $entries = [];
    foreach (glob($inbox . DIRECTORY_SEPARATOR . '*' . DIRECTORY_SEPARATOR . 'submission.json') ?: [] as $path) {
        $id = basename(dirname($path));
        if (preg_match(GYOSEI_SUBMIT_ID_PATTERN, $id) !== 1) {
            continue;
        }
        $time = DateTimeImmutable::createFromFormat('!Ymd-His', substr($id, 0, 15), new DateTimeZone('Asia/Tokyo'));
        if ($time === false || $time->getTimestamp() < $since) {
            continue;
        }
        $data = json_decode((string)file_get_contents($path), true);
        if (is_array($data)) {
            $entries[] = $data;
        }
    }
    return $entries;
}

/**
 * 受け付けてよいか（1 日の数・置き場の合計）。よければ null。
 *
 * @param list<array<string,mixed>> $all 置き場の全部の受付
 */
function gyosei_submit_limit_error(array $all, string $ipHash, int $bytes, int $now): ?string
{
    $since = $now - 86400;
    $recent = array_filter($all, static fn(array $entry): bool => strtotime((string)($entry['received_at'] ?? '')) >= $since);
    if (count($recent) >= GYOSEI_SUBMIT_PER_DAY) {
        return 'いまは受付が混んでいます。日をおいて送ってください。';
    }
    $mine = array_filter($recent, static fn(array $entry): bool => ($entry['ip_hash'] ?? '') === $ipHash);
    if (count($mine) >= GYOSEI_SUBMIT_PER_IP_PER_DAY) {
        return '1 日に送れる数を超えました。日をおいて送ってください。';
    }
    $stored = array_sum(array_map(static fn(array $entry): int => (int)($entry['total_bytes'] ?? 0), $all));
    if ($stored + $bytes > GYOSEI_SUBMIT_INBOX_QUOTA) {
        return 'いまは受付の置き場がいっぱいです。日をおいて送ってください。';
    }
    return null;
}

function gyosei_submit_new_id(int $now): string
{
    $time = (new DateTimeImmutable('@' . $now))->setTimezone(new DateTimeZone('Asia/Tokyo'));
    return $time->format('Ymd-His') . '-' . bin2hex(random_bytes(3));
}

/**
 * 受付を置き場に入れる。ファイルは $move（本番は move_uploaded_file）で動かす。
 * いったん <受付番号>.part に作り、全部そろってから名前を変える（途中で切れた物を取り込まない）。
 *
 * @param array<string,string> $fields
 * @param list<array{tmp_name:string, original_name:string, type:string, bytes:int}> $files
 * @param callable(string,string):bool $move
 * @return array<string,mixed> submission.json の中身
 */
function gyosei_submit_store(string $inbox, array $fields, array $files, string $ipHash, int $now, callable $move): array
{
    $id = gyosei_submit_new_id($now);
    $final = $inbox . DIRECTORY_SEPARATOR . $id;
    $part = $final . '.part';
    gyosei_submit_mkdir($part);
    $stored = [];
    try {
        foreach ($files as $index => $file) {
            $name = sprintf('%02d.%s', $index + 1, $file['type']);
            $target = $part . DIRECTORY_SEPARATOR . $name;
            if (!$move($file['tmp_name'], $target)) {
                throw new RuntimeException('ファイルを置けません');
            }
            @chmod($target, 0660);
            $stored[] = [
                'file' => $name,
                'original_name' => $file['original_name'],
                'type' => $file['type'],
                'bytes' => (int)filesize($target),
                'sha256' => (string)hash_file('sha256', $target),
            ];
        }
        $submission = [
            'id' => $id,
            'received_at' => (new DateTimeImmutable('@' . $now))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format(DATE_ATOM),
            'agency' => $fields['agency'],
            'title' => $fields['title'],
            'route' => $fields['route'],
            'obtained_on' => $fields['obtained_on'],
            'description' => $fields['description'],
            'name' => $fields['name'],
            'contact' => $fields['contact'],
            'files' => $stored,
            'total_bytes' => array_sum(array_column($stored, 'bytes')),
            'ip_hash' => $ipHash,
        ];
        $json = json_encode($submission, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT) . "\n";
        file_put_contents($part . DIRECTORY_SEPARATOR . 'submission.json', $json);
        @chmod($part . DIRECTORY_SEPARATOR . 'submission.json', 0660);
        if (!rename($part, $final)) {
            throw new RuntimeException('受付を置けません');
        }
    } catch (Throwable $exception) {
        foreach (glob($part . DIRECTORY_SEPARATOR . '*') ?: [] as $leftover) {
            @unlink($leftover);
        }
        @rmdir($part);
        throw $exception;
    }
    return $submission;
}

/** メールの見出しの文字（UTF-8 の B 符号。長い物は折り返す）。 */
function gyosei_submit_mime_header(string $text): string
{
    $text = gyosei_submit_clean_text($text, false);
    if (preg_match('/^[\x20-\x7E]*$/', $text) === 1) {
        return $text;
    }
    $chunks = [];
    for ($offset = 0, $length = mb_strlen($text); $offset < $length; $offset += 15) {
        $chunks[] = '=?UTF-8?B?' . base64_encode(mb_substr($text, $offset, 15)) . '?=';
    }
    return implode("\n ", $chunks);
}

function gyosei_submit_bytes_label(int $bytes): string
{
    return $bytes >= 1000000 ? number_format($bytes / 1000000, 1) . 'MB' : max(1, (int)round($bytes / 1000)) . 'KB';
}

/** 知らせのメール（sendmail -t に渡す形。改行は LF）。ファイルは付けない。 */
function gyosei_submit_mail(array $submission): string
{
    $none = '（書いていない）';
    $routeLabel = GYOSEI_SUBMIT_ROUTES[(string)$submission['route']] ?? $none;
    $lines = [
        '行政文書の受付に、新しい文書が届きました。まだ公開していません。',
        '',
        '受付番号: ' . $submission['id'],
        '受け付けた日時: ' . $submission['received_at'],
        '機関: ' . ($submission['agency'] !== '' ? $submission['agency'] : $none),
        '何の文書か: ' . ($submission['title'] !== '' ? $submission['title'] : $none),
        '手に入れた経路: ' . $routeLabel,
        '手に入れた日: ' . ($submission['obtained_on'] !== '' ? $submission['obtained_on'] : '（書いていない）'),
        '名前: ' . ($submission['name'] !== '' ? $submission['name'] : '（書いていない）'),
        '連絡先: ' . ($submission['contact'] !== '' ? $submission['contact'] : '（書いていない）'),
        '',
        'ファイル（' . count($submission['files']) . ' 個・' . gyosei_submit_bytes_label((int)$submission['total_bytes']) . '）:',
    ];
    foreach ($submission['files'] as $file) {
        $lines[] = '- ' . $file['file'] . '（' . gyosei_submit_bytes_label((int)$file['bytes']) . '）' . ($file['original_name'] !== '' ? ' 元の名前: ' . $file['original_name'] : '');
    }
    $lines[] = '';
    $lines[] = '説明:';
    $lines[] = $submission['description'] !== '' ? $submission['description'] : '（書いていない）';
    $lines[] = '';
    $lines[] = '確かめ方（手元の miyabe-tools で）:';
    $lines[] = '  python tools/gyosei/inbox.py pull';
    $lines[] = '  python tools/gyosei/inbox.py sheet   → work/gyosei/inbox/index.html';
    $lines[] = '';
    $lines[] = '-- ';
    $lines[] = '自治体マップ https://tools.miya.be/gyosei/';

    $about = trim($submission['agency'] . ' ' . mb_substr((string)$submission['title'], 0, 40));
    $subject = '[行政文書の受付] ' . $submission['id'] . ' ' . ($about !== '' ? $about : '（書き添えなし）');
    $headers = [
        'From: ' . gyosei_submit_mime_header('自治体マップ 行政文書の受付') . ' <' . GYOSEI_SUBMIT_NOTIFY_FROM . '>',
        'To: ' . GYOSEI_SUBMIT_NOTIFY_TO,
        'Subject: ' . gyosei_submit_mime_header($subject),
        'Date: ' . (new DateTimeImmutable((string)$submission['received_at']))->format(DATE_RFC2822),
        'Message-ID: <gyosei-' . $submission['id'] . '@tools.miya.be>',
        'MIME-Version: 1.0',
        'Content-Type: text/plain; charset=UTF-8',
        'Content-Transfer-Encoding: base64',
        'Auto-Submitted: auto-generated',
    ];
    // 返信の先は、書いてくれた連絡先（形を確かめ済み。改行は入らない）。
    if ($submission['contact'] !== '' && filter_var($submission['contact'], FILTER_VALIDATE_EMAIL) !== false) {
        $headers[] = 'Reply-To: ' . $submission['contact'];
    }
    return implode("\n", $headers) . "\n\n" . rtrim(chunk_split(base64_encode(implode("\n", $lines) . "\n"), 76, "\n")) . "\n";
}

/** 知らせを受付の控えと _outbox に書く。$suffix は書き添えの知らせ（"-note1" など）。 */
function gyosei_submit_queue_mail(string $inbox, array $submission, ?string $mail = null, string $suffix = ''): void
{
    $mail ??= gyosei_submit_mail($submission);
    $own = $inbox . DIRECTORY_SEPARATOR . $submission['id'] . DIRECTORY_SEPARATOR . 'notify' . $suffix . '.eml';
    file_put_contents($own, $mail);
    @chmod($own, 0660);
    $outbox = $inbox . DIRECTORY_SEPARATOR . '_outbox';
    gyosei_submit_mkdir($outbox);
    $queued = $outbox . DIRECTORY_SEPARATOR . $submission['id'] . $suffix . '.eml';
    file_put_contents($queued . '.part', $mail);
    @chmod($queued . '.part', 0660);
    rename($queued . '.part', $queued);
}

/**
 * 受け付ける（件数の確かめから知らせまで）。成功なら ['submission' => …]、断るなら ['errors' => …]。
 * 時刻の印が悪いときは token_error が真（ポストは印を取り直して送り直す）。
 *
 * @param array<string,mixed> $post
 * @param list<array{name:string, tmp_name:string, size:int, error:int}> $files
 * @param callable(string,string):bool $move
 * @return array{errors?:list<string>, fields?:array<string,string>, token_error?:bool, submission?:array<string,mixed>}
 */
function gyosei_submit_handle(string $inbox, array $post, array $files, array $server, int $now, callable $move): array
{
    $secret = gyosei_submit_secret($inbox);
    // 罠の欄（人には見えない）。埋まっていたら機械とみなし、受け付けたように見せて捨てる。
    if (trim((string)($post['website'] ?? '')) !== '') {
        return ['submission' => ['id' => gyosei_submit_new_id($now), 'discarded' => true]];
    }
    $tokenError = gyosei_submit_token_error((string)($post['token'] ?? ''), $secret, $now);
    $checked = gyosei_submit_validate($post, $files);
    if ($tokenError !== null) {
        array_unshift($checked['errors'], $tokenError);
    }
    if ($checked['errors'] !== []) {
        return ['errors' => $checked['errors'], 'fields' => $checked['fields'], 'token_error' => $tokenError !== null];
    }
    $ipHash = gyosei_submit_ip_hash(gyosei_submit_client_ip($server), $secret);
    $bytes = array_sum(array_column($checked['files'], 'bytes'));

    $lock = fopen($inbox . DIRECTORY_SEPARATOR . '.lock', 'c');
    if ($lock === false) {
        throw new RuntimeException('置き場を開けません');
    }
    try {
        flock($lock, LOCK_EX);
        $limit = gyosei_submit_limit_error(gyosei_submit_entries($inbox), $ipHash, $bytes, $now);
        if ($limit !== null) {
            return ['errors' => [$limit], 'fields' => $checked['fields']];
        }
        $submission = gyosei_submit_store($inbox, $checked['fields'], $checked['files'], $ipHash, $now, $move);
    } finally {
        flock($lock, LOCK_UN);
        fclose($lock);
    }
    gyosei_submit_queue_mail($inbox, $submission);
    return ['submission' => $submission];
}

// --- 書き添え（送ったあとで、分かることを足す） ----------------------------------------
//
// ポストは送ったら受付番号と鍵（受付番号の鍵つきハッシュ）を返す。鍵を持つ人（送った本人）だけが、
// その受付に欄を書き添えられる。書き添えた欄は submission.json に足し、知らせのメールも送る。

// 書き添えられるのは、受け付けてからこの日数まで・この回数まで。
const GYOSEI_SUBMIT_NOTE_DAYS = 7;
const GYOSEI_SUBMIT_MAX_NOTES = 5;

function gyosei_submit_annotate_key(string $secret, string $id): string
{
    return substr(hash_hmac('sha256', 'annotate|' . $id, $secret), 0, 24);
}

/** 書き添えの知らせのメール。 */
function gyosei_submit_note_mail(array $submission, array $given, int $number, int $now): string
{
    $lines = ['行政文書の受付 ' . $submission['id'] . ' に、送った人が書き添えました（' . $number . ' 回目）。', ''];
    foreach ($given as $key => $value) {
        $label = gyosei_submit_field_label((string)$key);
        $shown = $key === 'route' ? (GYOSEI_SUBMIT_ROUTES[$value] ?? $value) : $value;
        $lines[] = $label . ': ' . (str_contains($shown, "\n") ? "\n" . $shown : $shown);
    }
    $lines[] = '';
    $lines[] = '受付の submission.json に足しました。手元では python tools/gyosei/inbox.py pull で取り直してください。';
    $about = trim((string)$submission['agency'] . ' ' . mb_substr((string)$submission['title'], 0, 40));
    $subject = '[行政文書の受付] ' . $submission['id'] . ' 書き添え' . ($about !== '' ? ' ' . $about : '');
    $headers = [
        'From: ' . gyosei_submit_mime_header('自治体マップ 行政文書の受付') . ' <' . GYOSEI_SUBMIT_NOTIFY_FROM . '>',
        'To: ' . GYOSEI_SUBMIT_NOTIFY_TO,
        'Subject: ' . gyosei_submit_mime_header($subject),
        'Date: ' . (new DateTimeImmutable('@' . $now))->format(DATE_RFC2822),
        'Message-ID: <gyosei-' . $submission['id'] . '-note' . $number . '@tools.miya.be>',
        'In-Reply-To: <gyosei-' . $submission['id'] . '@tools.miya.be>',
        'References: <gyosei-' . $submission['id'] . '@tools.miya.be>',
        'MIME-Version: 1.0',
        'Content-Type: text/plain; charset=UTF-8',
        'Content-Transfer-Encoding: base64',
        'Auto-Submitted: auto-generated',
    ];
    if ((string)$submission['contact'] !== '' && filter_var($submission['contact'], FILTER_VALIDATE_EMAIL) !== false) {
        $headers[] = 'Reply-To: ' . $submission['contact'];
    }
    return implode("\n", $headers) . "\n\n" . rtrim(chunk_split(base64_encode(implode("\n", $lines) . "\n"), 76, "\n")) . "\n";
}

/**
 * 受付に書き添える。成功なら ['submission' => …]、断るなら ['errors' => …]。
 *
 * @param array<string,mixed> $post id・key と書き添えの欄
 * @return array{errors?:list<string>, submission?:array<string,mixed>}
 */
function gyosei_submit_annotate(string $inbox, array $post, int $now): array
{
    $secret = gyosei_submit_secret($inbox);
    $id = (string)($post['id'] ?? '');
    $key = (string)($post['key'] ?? '');
    $path = $inbox . DIRECTORY_SEPARATOR . $id . DIRECTORY_SEPARATOR . 'submission.json';
    if (preg_match(GYOSEI_SUBMIT_ID_PATTERN, $id) !== 1 || !hash_equals(gyosei_submit_annotate_key($secret, $id), $key) || !is_file($path)) {
        return ['errors' => ['書き添える先の受付が見つかりません。']];
    }
    [$errors, $fields] = gyosei_submit_clean_fields($post);
    if ($errors !== []) {
        return ['errors' => $errors];
    }
    $given = array_filter($fields, static fn(string $value): bool => $value !== '');
    if ($given === []) {
        return ['errors' => ['書き添える欄が空です。']];
    }

    $lock = fopen($inbox . DIRECTORY_SEPARATOR . '.lock', 'c');
    if ($lock === false) {
        throw new RuntimeException('置き場を開けません');
    }
    try {
        flock($lock, LOCK_EX);
        $submission = json_decode((string)file_get_contents($path), true);
        if (!is_array($submission)) {
            return ['errors' => ['書き添える先の受付が見つかりません。']];
        }
        if (strtotime((string)($submission['received_at'] ?? '')) < $now - GYOSEI_SUBMIT_NOTE_DAYS * 86400) {
            return ['errors' => ['受け付けてから日がたったので、書き添えられません。受付番号を添えてサポートの窓口へ送ってください。']];
        }
        $notes = (array)($submission['notes'] ?? []);
        if (count($notes) >= GYOSEI_SUBMIT_MAX_NOTES) {
            return ['errors' => ['書き添えられる回数を超えました。受付番号を添えてサポートの窓口へ送ってください。']];
        }
        foreach ($given as $field => $value) {
            $submission[$field] = $value;
        }
        $notes[] = ['at' => (new DateTimeImmutable('@' . $now))->setTimezone(new DateTimeZone('Asia/Tokyo'))->format(DATE_ATOM), 'fields' => $given];
        $submission['notes'] = $notes;
        $json = json_encode($submission, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT) . "\n";
        file_put_contents($path . '.part', $json);
        @chmod($path . '.part', 0660);
        rename($path . '.part', $path);
    } finally {
        flock($lock, LOCK_UN);
        fclose($lock);
    }
    $number = count($notes);
    gyosei_submit_queue_mail($inbox, $submission, gyosei_submit_note_mail($submission, $given, $number, $now), '-note' . $number);
    return ['submission' => $submission];
}

// --- ポスト（ファイルを入れるだけで送る箱） -----------------------------------------------
//
// トップ（/）・行政文書の入口（/gyosei/）・受付の頁（/gyosei/submit/）に置く。app/gyosei/post.js が、ファイルを
// 選ぶか落とした時点で送り、送れたら受付番号と書き添えの欄を出す。JavaScript が無ければふつうのフォームとして
// 「送る」で送る。見た目は app/gyosei/post.css。頁は gyosei_post_assets() で 2 つを読み込む。

function gyosei_submit_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

/** ポストに埋める時刻の印。置き場に書けないとき（手元で work/ が無いなど）は null（ポストを出さない）。 */
function gyosei_post_token(): ?string
{
    try {
        return gyosei_submit_token(gyosei_submit_secret(gyosei_inbox_dir()), time());
    } catch (Throwable $exception) {
        error_log('gyosei post: ' . $exception->getMessage());
        return null;
    }
}

/** ポストの見た目と動き（site_assets.php の site_asset_url() を使う）。 */
function gyosei_post_assets(): string
{
    return '<link rel="stylesheet" href="' . gyosei_submit_h(site_asset_url('gyosei/post.css')) . '">' . "\n"
        . '    <script src="' . gyosei_submit_h(site_asset_url('gyosei/post.js')) . '" defer></script>';
}

/**
 * 書き添えの欄（どれも任意）。ポストの「送ったあと」と、受付の頁のたたんだ欄で使う。
 *
 * @param array<string,string> $values
 */
function gyosei_post_fields(string $prefix, array $values = []): string
{
    $v = static fn(string $key): string => gyosei_submit_h($values[$key] ?? '');
    $max = static fn(string $key): string => (string)GYOSEI_SUBMIT_LIMITS[$key];
    $routes = '<option value="">分からない・書かない</option>';
    foreach (GYOSEI_SUBMIT_ROUTES as $key => $label) {
        $routes .= '<option value="' . gyosei_submit_h($key) . '"' . (($values['route'] ?? '') === $key ? ' selected' : '') . '>' . gyosei_submit_h($label) . '</option>';
    }
    $field = static fn(string $key, string $label, string $control): string => '<div class="field"><label class="field-label" for="' . $prefix . '-' . $key . '">' . $label . '</label>' . $control . '</div>';
    $text = static fn(string $key, string $placeholder = '', string $type = 'text', string $extra = ''): string => '<input id="' . $prefix . '-' . $key . '" type="' . $type . '" name="' . $key . '" maxlength="' . $max($key) . '" value="' . $v($key) . '"' . ($placeholder !== '' ? ' placeholder="' . gyosei_submit_h($placeholder) . '"' : '') . $extra . '>';
    return '<div class="gyosei-post-fields">'
        . $field('agency', '機関', $text('agency', '例: 川崎市、法務省、○○県教育委員会'))
        . $field('title', '何の文書か', $text('title', '例: 人権啓発事業の補助金の実績報告書'))
        . $field('route', '手に入れた経路', '<select id="' . $prefix . '-route" name="route">' . $routes . '</select>')
        . $field('obtained_on', '手に入れた日', $text('obtained_on', '例: 2026年10月'))
        . $field('description', '説明', '<textarea id="' . $prefix . '-description" name="description" rows="4" maxlength="' . $max('description') . '" placeholder="請求した内容、黒塗りの部分、気をつけてほしいことなど">' . $v('description') . '</textarea>')
        . '<div class="gyosei-post-pair">'
        . $field('name', '名前（公開しません）', $text('name', '', 'text', ' autocomplete="name"'))
        . $field('contact', '連絡先のメール（公開しません）', $text('contact', '', 'email', ' autocomplete="email"'))
        . '</div></div>';
}

/**
 * ポストの HTML。
 *
 * @param array{prefix?:string, heading?:?string, heading_class?:string, lead?:string, with_fields?:bool, values?:array<string,string>, open?:bool} $options
 */
function gyosei_post_render(string $token, array $options = []): string
{
    $prefix = (string)($options['prefix'] ?? 'gyosei-post');
    // 見出しを出さないときは heading に null を渡す（?? では null と「指定なし」を見分けられない）。
    $heading = array_key_exists('heading', $options) ? $options['heading'] : '行政文書のポスト';
    $lead = (string)($options['lead'] ?? '情報公開請求で手に入れた文書などを、ここに入れるだけで送れます。名前は要りません。公開する前に、こちらで中身を確かめます。');
    $named = $heading !== null || $lead !== '' ? ' aria-labelledby="' . $prefix . '-title"' : ' aria-label="行政文書のポスト"';
    $html = '<section class="gyosei-post"' . $named . ' data-max-bytes="' . GYOSEI_SUBMIT_MAX_BYTES . '" data-max-files="' . GYOSEI_SUBMIT_MAX_FILES . '">' . "\n";
    if ($heading !== null) {
        $html .= '<div class="' . gyosei_submit_h((string)($options['heading_class'] ?? 'section-head')) . '"><h2 id="' . $prefix . '-title">' . gyosei_submit_h($heading) . '</h2></div>' . "\n";
    }
    if ($lead !== '') {
        $html .= '<p class="gyosei-post-lead"' . ($heading === null ? ' id="' . $prefix . '-title"' : '') . '>' . gyosei_submit_h($lead) . '</p>' . "\n";
    }
    $html .= '<form class="gyosei-post-form" method="post" action="/gyosei/submit/" enctype="multipart/form-data" data-gyosei-post>' . "\n"
        . '<input type="hidden" name="token" value="' . gyosei_submit_h($token) . '">' . "\n"
        . '<div class="gyosei-trap" aria-hidden="true"><label>この欄は空のままにしてください <input type="text" name="website" value="" tabindex="-1" autocomplete="off"></label></div>' . "\n"
        . '<label class="gyosei-post-drop" data-gyosei-post-drop>'
        . '<input class="gyosei-post-input" type="file" name="files[]" multiple accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" data-gyosei-post-input>'
        . '<svg class="gyosei-post-icon" viewBox="0 0 24 24" width="32" height="32" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 9.5h16v10H4z"/><path d="M8 13h8"/><path d="M12 3v7"/><path d="m9 7 3 3 3-3"/></svg>'
        . '<span class="gyosei-post-main">ファイルをここに入れる</span>'
        . '<span class="gyosei-post-sub" data-gyosei-post-hint>押して選んでから「送る」を押してください</span>'
        . '<span class="gyosei-post-limit">PDF・写真（JPEG・PNG）。1 回に ' . GYOSEI_SUBMIT_MAX_FILES . ' 個・100MB まで</span>'
        . '</label>' . "\n";
    if (!empty($options['with_fields'])) {
        $html .= '<details class="gyosei-post-more"' . (!empty($options['open']) ? ' open' : '') . '><summary>分かることを書き添える（任意）</summary>'
            . gyosei_post_fields($prefix . '-f', (array)($options['values'] ?? [])) . '</details>' . "\n";
    }
    $html .= '<p class="gyosei-post-send"><button class="button" type="submit" data-gyosei-post-send>送る</button></p>' . "\n"
        . '<div class="gyosei-post-status" role="status" aria-live="polite" data-gyosei-post-status hidden><progress max="100" value="0" data-gyosei-post-progress></progress><p data-gyosei-post-message></p></div>' . "\n"
        . '</form>' . "\n"
        . '<div class="gyosei-post-done" data-gyosei-post-done hidden tabindex="-1">'
        . '<p class="gyosei-post-ok">受け付けました。受付番号 <strong data-gyosei-post-id></strong></p>'
        . '<p class="note">中身を確かめてから公開します。分かることがあれば、書き添えてください（任意）。</p>'
        . '<form class="gyosei-post-note" method="post" action="/gyosei/submit/" data-gyosei-post-note>'
        . '<input type="hidden" name="action" value="annotate"><input type="hidden" name="id" value=""><input type="hidden" name="key" value="">'
        . gyosei_post_fields($prefix . '-n')
        . '<p><button class="button-quiet" type="submit">書き添える</button></p>'
        . '<p class="note" role="status" aria-live="polite" data-gyosei-post-note-message></p>'
        . '</form>'
        . '<p><button class="button-quiet" type="button" data-gyosei-post-again>ほかの文書も送る</button></p>'
        . '</div>' . "\n"
        . '<p class="note gyosei-post-terms">送ると、公開してよい文書であること、こちらで中身を確かめてから公開するかを決めることに同意したものとします。'
        . '<a href="/gyosei/submit/">くわしく</a>・<a href="/privacy/#gyosei-submit">預かる情報</a></p>' . "\n"
        . '</section>';
    return $html;
}
