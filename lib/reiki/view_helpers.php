<?php
declare(strict_types=1);

/**
 * 例規集ページで使う表示補助と HTML 整形の共通関数。
 */

function h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function decode_html_text(?string $value): string
{
    $decoded = html_entity_decode((string)($value ?? ''), ENT_QUOTES | ENT_HTML5, 'UTF-8');
    return trim((string)$decoded);
}

function normalize_document_type(?string $documentType): string
{
    $value = trim((string)$documentType);
    return match ($value) {
        '条例' => '条例',
        '規則' => '規則',
        '規程' => '規程',
        '要綱' => '要綱',
        default => 'その他',
    };
}

// 既存データは UTF-8 / CP932 / gzipped HTML が混在するため、可能な範囲で自動判定する。
function read_text_auto(string $path): string
{
    $encodings = ['UTF-8', 'SJIS-win', 'CP932', 'EUC-JP', 'ISO-2022-JP'];
    $raw = @file_get_contents($path);
    if ($raw === false) {
        return '';
    }
    if (str_ends_with(strtolower($path), '.gz')) {
        $decoded = @gzdecode($raw);
        if ($decoded === false) {
            return '';
        }
        $raw = $decoded;
    }

    foreach ($encodings as $enc) {
        $converted = @mb_convert_encoding($raw, 'UTF-8', $enc);
        if ($converted !== false && $converted !== '') {
            return $converted;
        }
    }

    return (string)$raw;
}

function read_text_head_auto(string $path, int $maxBytes = 65536): string
{
    $raw = @file_get_contents($path, false, null, 0, max(1024, $maxBytes));
    if ($raw === false) {
        return '';
    }

    foreach (['UTF-8', 'SJIS-win', 'CP932', 'EUC-JP', 'ISO-2022-JP'] as $enc) {
        $converted = @mb_convert_encoding($raw, 'UTF-8', $enc);
        if ($converted !== false && $converted !== '') {
            return $converted;
        }
    }

    return (string)$raw;
}

function extract_title(string $html, string $fallback): string
{
    if (preg_match('/<title[^>]*>(.*?)<\/title>/is', $html, $m)) {
        $title = decode_html_text(strip_tags($m[1]));
        if ($title !== '') {
            return $title;
        }
    }

    // 整えた例規の HTML（clean_html_dir）は <title> を持たず、先頭の law-title に題名がある。
    // これを見ないと、一覧にファイル名が並び、題名での絞り込みも当たらなかった（2026-12-22 まで）。
    if (preg_match('/<div class="law-title"[^>]*>(.*?)<\/div>/is', $html, $m)) {
        $title = trim(decode_html_text(strip_tags($m[1])));
        if ($title !== '') {
            return $title;
        }
    }

    if (preg_match('/○([^\r\n<]{2,120})/u', $html, $m)) {
        $title = decode_html_text($m[1]);
        if ($title !== '') {
            return $title;
        }
    }

    return decode_html_text($fallback);
}

function normalize_text(string $html): string
{
    $text = preg_replace('/<script\b[^>]*>.*?<\/script>/is', '', $html);
    $text = preg_replace('/<style\b[^>]*>.*?<\/style>/is', '', (string)$text);
    $text = preg_replace('/<br\s*\/?>/i', "\n", (string)$text);
    $text = strip_tags((string)$text);
    $text = html_entity_decode((string)$text, ENT_QUOTES | ENT_HTML5, 'UTF-8');
    $text = preg_replace("/\r\n|\r/", "\n", (string)$text);
    $text = preg_replace("/\n{3,}/", "\n\n", (string)$text);
    return trim((string)$text);
}

// DB に題名が無い旧データでも、HTML から題名を拾って一覧表示を破綻させない。
function resolve_record_title(array $record, array &$cache): string {
    $name = (string)($record['name'] ?? '');
    if ($name !== '' && isset($cache[$name])) {
        return $cache[$name];
    }
    if (!empty($record['title'])) {
        $cache[$name] = decode_html_text((string)$record['title']);
        return $cache[$name];
    }
    
    $html = read_text_head_auto((string)$record['path']);
    $title = extract_title($html, $name !== '' ? $name : '無題');
    if ($name !== '') {
        $cache[$name] = $title;
    }
    return $title;
}

function reiki_title_index_cache_path(string $slug): string
{
    $key = preg_replace('/[^a-zA-Z0-9_-]/', '_', $slug);
    if (!is_string($key) || $key === '') {
        $key = sha1($slug);
    }
    return data_path('background_tasks/reiki_title_index_' . $key . '.json');
}

function reiki_records_signature(array $records): array
{
    $maxMtime = 0;
    foreach ($records as $record) {
        $maxMtime = max($maxMtime, (int)($record['mtime'] ?? 0));
    }
    return [
        'count' => count($records),
        'max_mtime' => $maxMtime,
        // 題名の取り方を変えたら上げる。前の取り方で作った覚えを使わないため（2: law-title を見る）。
        'title_rule' => 2,
    ];
}

function reiki_build_title_index(array $records, array &$titleCache): array
{
    $titles = [];
    foreach ($records as $record) {
        $name = (string)($record['name'] ?? '');
        if ($name === '') {
            continue;
        }
        $title = resolve_record_title($record, $titleCache);
        $titles[$name] = $title;
        $titleCache[$name] = $title;
    }
    return $titles;
}

function reiki_load_title_index(string $slug, array $records, array &$titleCache): array
{
    $signature = reiki_records_signature($records);
    $cachePath = reiki_title_index_cache_path($slug);
    $cached = read_json_cache_file($cachePath, 0);
    if (
        is_array($cached)
        && ($cached['signature'] ?? null) === $signature
        && is_array($cached['titles'] ?? null)
    ) {
        foreach ($cached['titles'] as $name => $title) {
            if (is_scalar($name) && is_scalar($title)) {
                $titleCache[(string)$name] = (string)$title;
            }
        }
        return $titleCache;
    }

    $titles = reiki_build_title_index($records, $titleCache);
    if (is_writable(dirname($cachePath))) {
        write_json_cache_file($cachePath, [
            'schema' => 'reiki-title-index-v1',
            'slug' => $slug,
            'signature' => $signature,
            'titles' => $titles,
        ]);
    }
    return $titles;
}

// ─────────────────────────────────────
// 例規の一覧（ファイル名・更新時刻・題名）を自治体ごとに SSD 側へ覚えておく。
//
// 例規の本文は HDD（本番は /mnt/big）にあり、頁を開くたびにフォルダを全部なめ
// （800〜3,000 本）、一覧の 50 本の頭を読んでいた。取得が HDD をふさいでいると、
// OS の覚えに無い初回は 2〜9 秒かかり（2026-12-22 に本番で測った。2 回目は 0.2 秒）、
// 4.5 万頁を巡る Google はほぼ毎回この初回に当たる。
//
// 覚えた一覧は、フォルダの更新時刻（本を足す・消す・名前を変えると変わる）が同じで、
// なめ直してから REIKI_LISTING_TTL 秒以内なら、そのまま使う（HDD はフォルダの
// stat 1 回だけ）。同じ名前のまま書き換えた本は、なめ直しまで前の題名のまま。
// 題名は読んだ分から足していくので、頁を一度開けば次からは頭を読まない。
// ─────────────────────────────────────
const REIKI_LISTING_TTL = 86400;

function reiki_listing_cache_path(string $slug): string
{
    $key = preg_replace('/[^a-zA-Z0-9_-]/', '_', $slug);
    if (!is_string($key) || $key === '') {
        $key = sha1($slug);
    }
    return data_path('background_tasks/reiki_listing_' . $key . '.json');
}

/**
 * フォルダをなめて、本文の HTML（*_j.html）を見つけた順に並べる。
 *
 * @return list<array{name: string, path: string, mtime: int, title: string}>
 */
function reiki_scan_records(string $dir): array
{
    $records = [];
    $it = new RecursiveIteratorIterator(
        new RecursiveDirectoryIterator($dir, FilesystemIterator::SKIP_DOTS)
    );
    foreach ($it as $entry) {
        if (!$entry instanceof SplFileInfo || !$entry->isFile()) {
            continue;
        }
        $name = $entry->getFilename();
        if (!preg_match('/_j\.html$/', $name)) {
            continue;
        }
        $records[] = [
            'name' => $name,
            'path' => $entry->getPathname(),
            'mtime' => $entry->getMTime(),
            'title' => '',
        ];
    }
    return $records;
}

/**
 * 一覧を覚えから、無いか古ければフォルダから取る。覚えにある題名は $titleCache に入れる。
 *
 * @return array{records: list<array{name: string, path: string, mtime: int, title: string}>, dir_mtime: int, checked_at: int, titles: array<string, string>, dirty: bool}
 */
function reiki_load_listing(string $slug, string $dir, array &$titleCache, ?int $now = null): array
{
    $now ??= time();
    $dirMtime = (int)@filemtime($dir);
    $cachePath = reiki_listing_cache_path($slug);
    $cached = read_json_cache_file($cachePath, 0);
    $cachedTitles = [];

    if (
        is_array($cached)
        && ($cached['schema'] ?? null) === 'reiki-listing-v1'
        && ($cached['dir'] ?? null) === $dir
        && is_array($cached['entries'] ?? null)
    ) {
        $checkedAt = (int)($cached['checked_at'] ?? 0);
        // 更新時刻は秒単位なので、なめたのと同じ秒にフォルダが変わると見分けられない。
        // なめたのがフォルダの変更より後の秒のときだけ覚えを信じる。
        $fresh = (int)($cached['dir_mtime'] ?? -1) === $dirMtime
            && $checkedAt > $dirMtime
            && $checkedAt <= $now
            && $now - $checkedAt <= REIKI_LISTING_TTL;
        $records = [];
        foreach ($cached['entries'] as $entry) {
            if (!is_array($entry) || !is_string($entry[0] ?? null) || $entry[0] === '') {
                continue;
            }
            $name = $entry[0];
            $mtime = (int)($entry[1] ?? 0);
            $title = (string)($entry[2] ?? '');
            $sub = (string)($entry[3] ?? $name);
            if ($title !== '') {
                $cachedTitles[$name] = ['mtime' => $mtime, 'title' => $title];
            }
            $records[] = [
                'name' => $name,
                'path' => $dir . DIRECTORY_SEPARATOR . $sub,
                'mtime' => $mtime,
                'title' => '',
            ];
        }
        if ($fresh) {
            $titles = [];
            foreach ($cachedTitles as $name => $item) {
                $titles[$name] = $item['title'];
                $titleCache[$name] ??= $item['title'];
            }
            return [
                'records' => $records,
                'dir_mtime' => $dirMtime,
                'checked_at' => $checkedAt,
                'titles' => $titles,
                'dirty' => false,
            ];
        }
    }

    // なめ直す。題名は、更新時刻が変わっていない本だけ前の覚えから引き継ぐ。
    $records = reiki_scan_records($dir);
    $titles = [];
    foreach ($records as $record) {
        $name = $record['name'];
        $old = $cachedTitles[$name] ?? null;
        if ($old !== null && $old['mtime'] === $record['mtime']) {
            $titles[$name] = $old['title'];
            $titleCache[$name] ??= $old['title'];
        }
    }
    return [
        'records' => $records,
        'dir_mtime' => $dirMtime,
        'checked_at' => $now,
        'titles' => $titles,
        'dirty' => true,
    ];
}

/**
 * なめ直したとき、または新しく題名を読んだときだけ、一覧の覚えを書き直す。
 */
function reiki_save_listing(string $slug, string $dir, array $listing, array $titleCache): void
{
    $records = $listing['records'] ?? [];
    $known = $listing['titles'] ?? [];
    $dirty = !empty($listing['dirty']);
    $entries = [];
    $prefix = $dir . DIRECTORY_SEPARATOR;
    foreach ($records as $record) {
        $name = (string)($record['name'] ?? '');
        if ($name === '') {
            continue;
        }
        $title = (string)($titleCache[$name] ?? ($known[$name] ?? ''));
        if ($title !== '' && !isset($known[$name])) {
            $dirty = true;
        }
        $entry = [$name, (int)($record['mtime'] ?? 0), $title];
        $path = (string)($record['path'] ?? '');
        $sub = str_starts_with($path, $prefix) ? substr($path, strlen($prefix)) : $name;
        if ($sub !== $name) {
            $entry[] = $sub;
        }
        $entries[] = $entry;
    }
    $cachePath = reiki_listing_cache_path($slug);
    if (!$dirty || !is_writable(dirname($cachePath))) {
        return;
    }
    write_json_cache_file($cachePath, [
        'schema' => 'reiki-listing-v1',
        'slug' => $slug,
        'dir' => $dir,
        'dir_mtime' => (int)($listing['dir_mtime'] ?? 0),
        'checked_at' => (int)($listing['checked_at'] ?? time()),
        'entries' => $entries,
    ]);
}

// 配信前に危険な属性を落とし、画像パスだけ自治体ごとの公開 URL へ寄せる。
//
// 手元に画像を持たない取得元（taikei・g-reiki は `word/…` を本文から相対で指す）は、
// $sourceDocumentUrl（取得元の個票の URL）があれば、取得元の画像を直接指す。
// 相対のまま返すと /reiki/word/… になり、6 時間で 278 件 404 になっていた。
function sanitize_law_html(string $html, string $imageBaseUrl = '/data/reiki/images', string $sourceDocumentUrl = ''): string
{
    $dom = new DOMDocument();
    libxml_use_internal_errors(true);
    $dom->loadHTML('<?xml encoding="utf-8" ?>' . $html, LIBXML_HTML_NOIMPLIED | LIBXML_HTML_NODEFDTD);
    libxml_clear_errors();

    $xpath = new DOMXPath($dom);
    foreach ($xpath->query('//script|//style') as $node) {
        if ($node && $node->parentNode) {
            $node->parentNode->removeChild($node);
        }
    }

    foreach ($xpath->query('//*') as $el) {
        if (!($el instanceof DOMElement)) {
            continue;
        }

        $toRemove = [];
        foreach ($el->attributes as $attr) {
            $name = strtolower($attr->name);
            if (str_starts_with($name, 'on')) {
                $toRemove[] = $attr->name;
            }
            if (($name === 'href' || $name === 'src') && preg_match('/^\s*javascript:/i', $attr->value)) {
                $toRemove[] = $attr->name;
            }
        }
        foreach ($toRemove as $name) {
            $el->removeAttribute($name);
        }
    }

    foreach ($xpath->query('//img[@src]') as $img) {
        if ($img instanceof DOMElement) {
            $src = str_replace('\\', '/', $img->getAttribute('src'));
            if ($src === '' || preg_match('#^(https?://|//)#i', $src)) {
                continue;
            }

            $filename = basename($src);
            if ($filename === '' || strtolower($filename) === 'download_default.gif') {
                continue;
            }

            $shouldRewrite = !str_contains($src, '/')
                || preg_match('#^\.\./(?:[a-z0-9_-]+_images|images)/#i', $src)
                || preg_match('#^(?:[a-z0-9_-]+_images|images)/#i', $src)
                || preg_match('#^/data/reiki/[a-z0-9_-]+(?:/images|_images)/#i', $src);

            if ($shouldRewrite) {
                $img->setAttribute('src', rtrim($imageBaseUrl, '/') . '/' . $filename);
            } elseif ($sourceDocumentUrl !== '' && !str_starts_with($src, '/')) {
                $absolute = resolve_relative_url($sourceDocumentUrl, $src);
                if ($absolute !== '') {
                    $img->setAttribute('src', $absolute);
                    // 取得元へこのページの URL を送らない。
                    $img->setAttribute('referrerpolicy', 'no-referrer');
                    $img->setAttribute('loading', 'lazy');
                }
            }
        }
    }

    return $dom->saveHTML() ?: '';
}

// 相対 URL を、基準の URL（http/https の絶対 URL）に対して解く。解けなければ空。
function resolve_relative_url(string $base, string $relative): string
{
    $parts = parse_url($base);
    if (!is_array($parts) || !in_array(strtolower((string)($parts['scheme'] ?? '')), ['http', 'https'], true)
        || (string)($parts['host'] ?? '') === '') {
        return '';
    }
    $origin = strtolower((string)$parts['scheme']) . '://' . $parts['host']
        . (isset($parts['port']) ? ':' . $parts['port'] : '');
    $relative = trim($relative);
    if ($relative === '' || preg_match('#^[a-z][a-z0-9+.-]*:#i', $relative) === 1) {
        return '';
    }
    $query = '';
    if (preg_match('/^([^?#]*)([?#].*)?$/', $relative, $m) === 1) {
        $relative = $m[1];
        $query = $m[2] ?? '';
    }
    $basePath = (string)($parts['path'] ?? '/');
    $directory = str_starts_with($relative, '/') ? '' : substr($basePath, 0, (int)strrpos($basePath, '/') + 1);
    $segments = [];
    foreach (explode('/', $directory . $relative) as $index => $segment) {
        if ($segment === '..') {
            array_pop($segments);
        } elseif ($segment !== '.' && ($segment !== '' || $index === 0)) {
            $segments[] = $segment;
        }
    }
    $path = implode('/', $segments);
    if (!str_starts_with($path, '/')) {
        $path = '/' . $path;
    }
    return $origin . $path . $query;
}

// 収録一覧（source_manifest.json.gz）から、保存ファイル名に対応する取得元の個票 URL を引く。
// 本文に相対の画像があるときだけ呼ぶ（一覧は数百 KB あるので、毎回は読まない）。
function reiki_source_document_url(string $workDir, string $fileName): string
{
    $path = rtrim($workDir, '/\\') . DIRECTORY_SEPARATOR . 'source_manifest.json.gz';
    if ($workDir === '' || !is_file($path)) {
        return '';
    }
    $raw = @file_get_contents($path);
    if (!is_string($raw) || $raw === '') {
        return '';
    }
    $decoded = @gzdecode($raw);
    $records = json_decode(is_string($decoded) ? $decoded : $raw, true);
    if (!is_array($records)) {
        return '';
    }
    $stem = preg_replace('/\.(?:html?)(?:\.gz)?$/i', '', basename($fileName)) ?? $fileName;
    foreach ($records as $record) {
        if (!is_array($record)) {
            continue;
        }
        $source = preg_replace('/\.(?:html?)(?:\.gz)?$/i', '', (string)($record['source_file'] ?? '')) ?? '';
        if ($source !== '' && $source === $stem) {
            $url = trim((string)($record['detail_url'] ?? ''));
            return preg_match('#^https?://#i', $url) === 1 ? $url : '';
        }
    }
    return '';
}

// 本文に、手元の画像置き場へ寄せられない相対の画像があるか。
function law_html_has_external_relative_images(string $html): bool
{
    if (preg_match_all('/<img\b[^>]*\ssrc\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))/i', $html, $matches, PREG_SET_ORDER) < 1) {
        return false;
    }
    foreach ($matches as $match) {
        $src = str_replace('\\', '/', trim(($match[1] ?? '') . ($match[2] ?? '') . ($match[3] ?? '')));
        if ($src === '' || str_starts_with($src, '/') || preg_match('#^(?:[a-z][a-z0-9+.-]*:|//)#i', $src) === 1) {
            continue;
        }
        // sanitize_law_html が手元の画像置き場へ寄せる形と、表示しない既定画像。
        if (!str_contains($src, '/') || preg_match('#^(?:\.\./)?(?:[a-z0-9_-]+_images|images)/#i', $src) === 1
            || strtolower(basename($src)) === 'download_default.gif') {
            continue;
        }
        return true;
    }
    return false;
}

function query_with(array $patch): string
{
    $params = $_GET;
    foreach ($patch as $k => $v) {
        if ($v === null) {
            unset($params[$k]);
        } else {
            $params[$k] = (string)$v;
        }
    }
    return '?' . http_build_query($params);
}
