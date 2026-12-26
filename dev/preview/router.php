<?php
declare(strict_types=1);

// 手元で画面を確かめるための入口。画面は手元のファイルで出し、データは本番の公開 API から借りる。
//
//     php -S 127.0.0.1:18091 -t app dev/preview/router.php
//     php -S 127.0.0.1:18092 dev/preview/opensearch_stub.php   （詳細画面を見るときだけ）
//
// - /api/ への GET は https://tools.miya.be の同じ道へ取りに行き、10 分だけ手元に控える。
//   公開している API を読むだけで、本番に書き込むことは無い。
// - 詳細画面（/search/detail/）は PHP が OpenSearch を直接読むので、2 つ目の入口
//   （opensearch_stub.php）へ向ける。そちらが公開 API の /api/document から 1 件を作る。
// - 本番の nginx の書き換えのうち、画面を見るのに要るものだけ真似る。

const PREVIEW_UPSTREAM = 'https://tools.miya.be';
const PREVIEW_CACHE_SECONDS = 600;

// 手元の本物の OpenSearch を使うときは MIYABE_PREVIEW_OPENSEARCH_URL（例: http://127.0.0.1:19200）。
$previewOpenSearch = (string)getenv('MIYABE_PREVIEW_OPENSEARCH_URL');
putenv('OPENSEARCH_URL=' . ($previewOpenSearch !== '' ? $previewOpenSearch : 'http://127.0.0.1:18092'));
if ($previewOpenSearch !== '') {
    putenv('OPENSEARCH_INSECURE_DEV=true');
}

$uri = (string)($_SERVER['REQUEST_URI'] ?? '/');
$path = (string)(parse_url($uri, PHP_URL_PATH) ?: '/');

// 行政文書の API（/api/gyosei-*.php）を手元のコードで確かめるときは MIYABE_PREVIEW_LOCAL_GYOSEI=1。
// 全文検索は OpenSearch が要るので、MIYABE_PREVIEW_OPENSEARCH_URL に tools/gyosei/gyosei_search.py --rebuild で索引を作っておく。
if (getenv('MIYABE_PREVIEW_LOCAL_GYOSEI') === '1' && str_starts_with($path, '/api/gyosei-')) {
    if (getenv('MIYABE_GYOSEI_DIR') === false) {
        putenv('MIYABE_GYOSEI_DIR=' . dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'work' . DIRECTORY_SEPARATOR . 'gyosei' . DIRECTORY_SEPARATOR . 'public');
    }
    return false;
}

// 予算・決算などの文書（/zaisei/・/api/zaisei-*.php）は、検索も文書の文字も OpenSearch から読む。手元のコードで確かめるときは
// MIYABE_PREVIEW_LOCAL_ZAISEI=1 と MIYABE_PREVIEW_OPENSEARCH_URL（tools/municipal_docs/zaisei_search.py --rebuild で作った索引）。
if (getenv('MIYABE_PREVIEW_LOCAL_ZAISEI') === '1' && str_starts_with($path, '/api/zaisei-')) {
    return false;
}

// 国連の人権文書（/un/・/api/un-*.php）は、tools/un_docs/build_public.py が手元に作った束（work/un_docs/public）を読む。
// 全文検索は OpenSearch が要るので、MIYABE_PREVIEW_OPENSEARCH_URL に tools/un_docs/un_search.py --rebuild で索引を作っておく。
if (getenv('MIYABE_UN_DIR') === false) {
    putenv('MIYABE_UN_DIR=' . dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'work' . DIRECTORY_SEPARATOR . 'un_docs' . DIRECTORY_SEPARATOR . 'public');
}
if (str_starts_with($path, '/api/un-')) {
    return false;
}

// お知らせの API（/api/news*.php）も本番から借りる。手元の索引（work/news/index.sqlite）で API そのものを
// 確かめるときは、環境変数 MIYABE_PREVIEW_LOCAL_NEWS=1 を付けて起動する（全文検索は OpenSearch が要るので手元では引けない）。
if (getenv('MIYABE_PREVIEW_LOCAL_NEWS') === '1' && in_array($path, ['/api/news.php', '/api/news-item.php'], true)) {
    return false;
}

// 行政文書（/gyosei/）は、tools/gyosei/build_public.py が手元に作った束（work/gyosei/public）を読む。
// 本番の data/gyosei と同じ形。PDF は nginx の /data/ の代わりにここで出す。
$gyoseiDir = dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'work' . DIRECTORY_SEPARATOR . 'gyosei' . DIRECTORY_SEPARATOR . 'public';
if (getenv('MIYABE_GYOSEI_DIR') === false) {
    putenv('MIYABE_GYOSEI_DIR=' . $gyoseiDir);
}
if (preg_match('#^/data/gyosei/([a-z0-9][a-z0-9-]*)/([0-9]{2,3}\.pdf)$#', $path, $m) === 1) {
    $file = (string)getenv('MIYABE_GYOSEI_DIR') . DIRECTORY_SEPARATOR . $m[1] . DIRECTORY_SEPARATOR . $m[2];
    if (!is_file($file)) {
        http_response_code(404);
        return true;
    }
    header('Content-Type: application/pdf');
    header('Content-Length: ' . (string)filesize($file));
    readfile($file);
    return true;
}

// 署名マップ（/canvass/）とグループ（/groups/）と掲示場（/boards/）は、手元で確かめるときは MIYABE_PREVIEW_CANVASS を付けて起動する。
// admin なら手元の data/config.json の最初の管理者、ほかの値（例: tanaka）なら「preview-tanaka」という LINE の人として
// ログインした扱いにする（招待リンクで入る流れを確かめるため）。クッキーの値が guest ならログインしていない扱い。
// 名簿は MIYABE_CANVASS_DIR、グループは MIYABE_GROUPS_DIR、掲示場のグループの記録は MIYABE_BOARDS_RECORDS_DIR
// （無ければ data/canvass・data/groups・data/boards/records）に置く。
if (is_string(getenv('MIYABE_PREVIEW_CANVASS')) && getenv('MIYABE_PREVIEW_CANVASS') !== ''
    && (str_starts_with($path, '/canvass/') || str_starts_with($path, '/groups/') || str_starts_with($path, '/boards/')
        || $path === '/login/' || $path === '/login/usage.php')) {
    require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'municipalities.php';
    if (session_status() !== PHP_SESSION_ACTIVE) {
        session_start();
    }
    $who = (string)getenv('MIYABE_PREVIEW_CANVASS');
    $who = is_string($_COOKIE['canvass_preview_as'] ?? null) && preg_match('/^[a-z0-9]{1,20}$/', $_COOKIE['canvass_preview_as']) === 1 ? $_COOKIE['canvass_preview_as'] : $who;
    $admins = load_config()['ADMIN_LINE_IDS'] ?? [];
    if ($who === 'guest') {
        unset($_SESSION['user']);
    } else {
        $_SESSION['user'] = $who === 'admin'
            ? ['provider' => 'line', 'id' => (string)($admins[0] ?? ''), 'name' => 'プレビュー管理者']
            : ['provider' => 'line', 'id' => 'preview-' . $who, 'name' => 'プレビュー' . $who];
    }
}

// 議会中継の録音の画面（/gikai-live/recordings/）は管理者だけが開ける。手元で確かめるときは
// MIYABE_PREVIEW_GIKAI_LIVE=1 を付けて起動する。手元の data/config.json の最初の管理者としてログインした扱いにし、
// 録音は MIYABE_GIKAI_LIVE_ROOT（無ければ work/gikai-live）から読む。nginx の X-Accel-Redirect の代わりに
// ここでファイルを出す。このルーターは本番へ送らない（deploy は dev/ を同期しない）。
if (getenv('MIYABE_PREVIEW_GIKAI_LIVE') === '1' && str_starts_with($path, '/gikai-live/recordings/')) {
    require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'municipalities.php';
    if (session_status() !== PHP_SESSION_ACTIVE) {
        session_start();
    }
    $admins = load_config()['ADMIN_LINE_IDS'] ?? [];
    $_SESSION['user'] = ['provider' => 'line', 'id' => (string)($admins[0] ?? ''), 'name' => 'プレビュー'];
    if ($path === '/gikai-live/recordings/audio.php') {
        ob_start();
        require dirname(__DIR__, 2) . '/app/gikai-live/recordings/audio.php';
        ob_end_clean();
        foreach (headers_list() as $line) {
            if (stripos($line, 'X-Accel-Redirect: /_gikai_live/') === 0) {
                header_remove('X-Accel-Redirect');
                $file = gikai_live_root() . '/' . substr($line, strlen('X-Accel-Redirect: /_gikai_live/'));
                $size = (int)filesize($file);
                header('Accept-Ranges: bytes');
                // nginx と同じく Range に答える（無いと、ブラウザーは聞く位置を動かせない）。
                if (preg_match('/^bytes=(\d*)-(\d*)$/', (string)($_SERVER['HTTP_RANGE'] ?? ''), $range) === 1 && $size > 0) {
                    $first = $range[1] === '' ? max(0, $size - (int)$range[2]) : (int)$range[1];
                    $last = ($range[1] === '' || $range[2] === '') ? $size - 1 : min((int)$range[2], $size - 1);
                    http_response_code(206);
                    header("Content-Range: bytes {$first}-{$last}/{$size}");
                    header('Content-Length: ' . (string)($last - $first + 1));
                    $handle = fopen($file, 'rb');
                    fseek($handle, $first);
                    echo fread($handle, $last - $first + 1);
                    fclose($handle);
                    break;
                }
                header('Content-Length: ' . (string)$size);
                readfile($file);
            }
        }
        return true;
    }
    if ($path === '/gikai-live/recordings/' || $path === '/gikai-live/recordings/index.php') {
        require dirname(__DIR__, 2) . '/app/gikai-live/recordings/index.php';
        return true;
    }
    return false;
}

// 公開の議会中継APIは公開頁と同じ手元の録音を読む。
if (in_array($path, ['/api/gikai-live-search.php', '/api/gikai-live-session.php'], true)) {
    return false;
}

if (str_starts_with($path, '/api/')) {
    if (($_SERVER['REQUEST_METHOD'] ?? 'GET') !== 'GET') {
        http_response_code(405);
        header('Content-Type: text/plain; charset=utf-8');
        echo "プレビューは GET だけを本番へ取りに行きます。\n";
        return true;
    }
    $cacheDir = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'miyabe-preview-cache';
    if (!is_dir($cacheDir)) {
        mkdir($cacheDir, 0700, true);
    }
    $cacheFile = $cacheDir . DIRECTORY_SEPARATOR . sha1($uri) . '.json';
    $cached = is_file($cacheFile) && (time() - filemtime($cacheFile)) < PREVIEW_CACHE_SECONDS
        ? json_decode((string)file_get_contents($cacheFile), true)
        : null;
    if (!is_array($cached)) {
        $context = stream_context_create(['http' => [
            'method' => 'GET',
            'timeout' => 30,
            'ignore_errors' => true,
            'header' => "User-Agent: miyabe-tools-preview\r\nAccept: application/json\r\n",
        ]]);
        $body = @file_get_contents(PREVIEW_UPSTREAM . $uri, false, $context);
        $status = 502;
        $type = 'application/json; charset=utf-8';
        foreach ($http_response_header ?? [] as $line) {
            if (preg_match('#^HTTP/\S+\s+(\d{3})#', $line, $m) === 1) {
                $status = (int)$m[1];
            } elseif (stripos($line, 'Content-Type:') === 0) {
                $type = trim(substr($line, 13));
            }
        }
        $cached = ['status' => $status, 'type' => $type, 'body' => base64_encode($body === false ? '' : $body)];
        if ($body !== false && $status === 200) {
            file_put_contents($cacheFile, json_encode($cached));
        }
    }
    http_response_code((int)$cached['status']);
    header('Content-Type: ' . (string)$cached['type']);
    header('X-Preview-Upstream: ' . PREVIEW_UPSTREAM);
    echo base64_decode((string)$cached['body']);
    return true;
}

// 公開の書き起こしはログイン不要。id の形は lib/gikai_live.php と nginx に合わせる。
if (preg_match('#^/gikai-live/([0-9A-Za-z-]+/[0-9]{4}-[0-9]{2}-[0-9]{2}/room[0-9]{2}-[0-9]{6})/?$#', $path, $m) === 1) {
    $_GET['id'] = $m[1];
    require dirname(__DIR__, 2) . '/app/gikai-live/index.php';
    return true;
}
// php -S が不正な子パスでも親の index.php を返すのを防ぐ。
if (str_starts_with($path, '/gikai-live/') && !str_starts_with($path, '/gikai-live/recordings/')
    && !in_array($path, ['/gikai-live/', '/gikai-live/index.php', '/gikai-live/latest.php', '/gikai-live/gikai-live.css'], true)) {
    http_response_code(404);
    return true;
}

// /notes/<名前>/ は index.php?slug= へ（nginx の書き換えと同じ）。手元では下書き（draft: true）も出す。
putenv('MIYABE_NOTES_SHOW_DRAFTS=1');
// 図は lib/notes/img/ から出す（nginx の /notes/img/ と同じ）。
if (str_starts_with($path, '/notes/img/')) {
    $figure = dirname(__DIR__, 2) . '/lib/notes/img/' . substr($path, strlen('/notes/img/'));
    if (preg_match('#^/notes/img/[a-z0-9][a-z0-9-]{0,80}\.(svg|png)$#', $path, $m) !== 1 || !is_file($figure)) {
        http_response_code(404);
        return true;
    }
    header('Content-Type: ' . ($m[1] === 'svg' ? 'image/svg+xml' : 'image/png'));
    header('X-Content-Type-Options: nosniff');
    header("Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox");
    readfile($figure);
    return true;
}
if (preg_match('#^/notes/([a-z0-9][a-z0-9-]*)/?$#', $path, $m) === 1) {
    $_GET['slug'] = $m[1];
    require dirname(__DIR__, 2) . '/app/notes/index.php';
    return true;
}
// /nyusatsu/<名前>/ も同じ形（入札の分析）。
if (preg_match('#^/nyusatsu/([a-z0-9][a-z0-9-]*)/?$#', $path, $m) === 1) {
    $_GET['slug'] = $m[1];
    require dirname(__DIR__, 2) . '/app/nyusatsu/index.php';
    return true;
}

// /boards/<slug>/ は index.php?slug= へ（nginx の書き換えと同じ）。
if (preg_match('#^/boards/([a-z0-9_-]+)/?$#', $path, $m) === 1) {
    $_GET['slug'] = $m[1];
    require dirname(__DIR__, 2) . '/app/boards/index.php';
    return true;
}

return false;
