<?php
declare(strict_types=1);

// 例規の一覧の覚え（lib/reiki/view_helpers.php の reiki_load_listing・reiki_save_listing）。
// `php tests/reiki_listing_test.php` で走る。例規の HTML は一時フォルダに作り、覚えは
// data/background_tasks に試験用の名前で書いて最後に消す。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'municipalities.php';
require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'reiki' . DIRECTORY_SEPARATOR . 'view_helpers.php';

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

function law_html(string $title): string
{
    return '<html><head><title>' . $title . '</title></head><body><div class="law-title">' . $title . '</div></body></html>';
}

function load(string $slug, string $dir, array &$titleCache, ?int $now = null): array
{
    clearstatcache();
    return reiki_load_listing($slug, $dir, $titleCache, $now);
}

function names(array $listing): array
{
    return array_map(static fn(array $r): string => $r['name'], $listing['records']);
}

// 整えた例規の HTML は <title> を持たず、先頭の law-title に題名がある。
check('law-title から題名を取る', extract_title('<div class="law-title">夕張市の位置、面積</div>' . "\n" . '<div class="law-content">…</div>', 'x_j.html') === '夕張市の位置、面積');
check('<title> があればそちらを取る', extract_title(law_html('大東市公有財産規則'), 'x_j.html') === '大東市公有財産規則');
check('どちらも無ければファイル名', extract_title('<p>本文</p>', 'x_j.html') === 'x_j.html');
check('題名の取り方は索引の覚えの鍵に入る', (reiki_records_signature([])['title_rule'] ?? 0) === 2);

$slug = 'test-reiki-listing-' . bin2hex(random_bytes(4));
$dir = sys_get_temp_dir() . DIRECTORY_SEPARATOR . $slug;
mkdir($dir);
$cachePath = reiki_listing_cache_path($slug);
if (!is_dir(dirname($cachePath))) {
    mkdir(dirname($cachePath), 0775, true);
}

try {
    file_put_contents($dir . '/A1_j.html', law_html('大東市公有財産規則'));
    file_put_contents($dir . '/B2_j.html', law_html('大東市情報公開条例'));
    file_put_contents($dir . '/C3_j.txt', 'not a law');
    sleep(1);

    // 1 回目: 覚えが無いのでなめる。題名はまだ無い。
    $titles = [];
    $first = load($slug, $dir, $titles);
    $order = names($first);
    sort($order);
    check('1 回目はなめ直す', $first['dirty'] === true);
    check('*_j.html だけを拾う', $order === ['A1_j.html', 'B2_j.html']);
    check('1 回目は題名を持っていない', $titles === []);

    // 頁を出すときに題名を読み、覚えに書く。
    foreach ($first['records'] as $record) {
        resolve_record_title($record, $titles);
    }
    reiki_save_listing($slug, $dir, $first, $titles);
    check('覚えが書かれる', is_file($cachePath));

    // 2 回目: フォルダが変わっていなければ覚えをそのまま使い、題名も覚えから出す。
    file_put_contents($dir . '/A1_j.html', law_html('書き換えた題名'));
    touch($dir . '/A1_j.html', time() + 5);
    $titles2 = [];
    $second = load($slug, $dir, $titles2);
    check('2 回目はなめ直さない', $second['dirty'] === false);
    check('並びは 1 回目と同じ', names($second) === names($first));
    check('題名は覚えから出る（本文を読まない）', ($titles2['A1_j.html'] ?? '') === '大東市公有財産規則');
    check('本の場所は元のフォルダ', $second['records'][0]['path'] === $dir . DIRECTORY_SEPARATOR . $second['records'][0]['name']);

    // 何も変わらなければ覚えを書き直さない。
    $before = filemtime($cachePath);
    $cacheBody = file_get_contents($cachePath);
    reiki_save_listing($slug, $dir, $second, $titles2);
    clearstatcache();
    check('変わらなければ書き直さない', file_get_contents($cachePath) === $cacheBody && filemtime($cachePath) === $before);

    // 本を足すとフォルダの更新時刻が変わり、なめ直す。更新時刻の変わった本は題名を読み直す。
    sleep(1);
    file_put_contents($dir . '/D4_j.html', law_html('大東市新しい条例'));
    touch($dir, time());
    sleep(1);
    $titles3 = [];
    $third = load($slug, $dir, $titles3);
    $order3 = names($third);
    sort($order3);
    check('本を足すとなめ直す', $third['dirty'] === true);
    check('足した本が一覧に入る', $order3 === ['A1_j.html', 'B2_j.html', 'D4_j.html']);
    check('変わっていない本の題名は引き継ぐ', ($titles3['B2_j.html'] ?? '') === '大東市情報公開条例');
    check('書き換えた本の題名は引き継がない', !isset($titles3['A1_j.html']));
    foreach ($third['records'] as $record) {
        resolve_record_title($record, $titles3);
    }
    reiki_save_listing($slug, $dir, $third, $titles3);
    $titles4 = [];
    $fourth = load($slug, $dir, $titles4);
    check('読み直した題名が覚えに入る', ($titles4['A1_j.html'] ?? '') === '書き換えた題名' && $fourth['dirty'] === false);

    // 1 日たつと、フォルダが同じでもなめ直す。
    $titles5 = [];
    $later = load($slug, $dir, $titles5, (int)$fourth['checked_at'] + REIKI_LISTING_TTL + 1);
    check('1 日たつとなめ直す', $later['dirty'] === true);
    check('なめ直しても題名は引き継ぐ', ($titles5['D4_j.html'] ?? '') === '大東市新しい条例');

    // なめたのと同じ秒にフォルダが変わった覚えは信じない。
    $raw = json_decode((string)file_get_contents($cachePath), true);
    $raw['checked_at'] = $raw['dir_mtime'];
    file_put_contents($cachePath, json_encode($raw, JSON_UNESCAPED_UNICODE));
    $titles6 = [];
    check('同じ秒の覚えはなめ直す', load($slug, $dir, $titles6)['dirty'] === true);

    // 別のフォルダの覚えは使わない。
    $titles7 = [];
    $other = $dir . '_other';
    mkdir($other);
    check('別のフォルダの覚えは使わない', load($slug, $other, $titles7)['records'] === []);
    rmdir($other);
} finally {
    foreach (glob($dir . DIRECTORY_SEPARATOR . '*') ?: [] as $file) {
        @unlink($file);
    }
    @rmdir($dir);
    @unlink($cachePath);
}

if ($failures > 0) {
    fwrite(STDERR, "{$failures} failure(s)\n");
    exit(1);
}
echo "all passed\n";
