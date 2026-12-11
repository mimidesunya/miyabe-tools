<?php
declare(strict_types=1);

// Google Analytics のタグ（lib/site_assets.php）。`php tests/site_analytics_test.php` で走る。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';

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

check('ID が空ならタグを出さない', site_render_analytics('') === '');
check('ID の形でなければタグを出さない', site_render_analytics('UA-1234-1') === '' && site_render_analytics('G-1"><x') === '');
check('設定の ID は空か G- の形', SITE_GA_MEASUREMENT_ID === '' || preg_match('/^G-[A-Z0-9]+$/', SITE_GA_MEASUREMENT_ID) === 1);

$tag = site_render_analytics('G-TEST123');
check('ID があればタグを出す', str_contains($tag, '"id":"G-TEST123"') && str_contains($tag, 'googletagmanager.com/gtag/js'));
check('自動のページビューは止める（URL の検索語を送らない）', str_contains($tag, 'send_page_view: false'));
check("どのイベントも絞った URL を使う（set）", str_contains($tag, "gtag(\"set\", { page_location: url"));
check('本番のホストのときだけ読み込む', str_contains($tag, '"host":"tools.miya.be"'));
check('Google シグナルと広告の個人化は使わない', str_contains($tag, 'allow_google_signals: false') && str_contains($tag, 'allow_ad_personalization_signals: false'));

// 送ってよい引数に、検索語・ログインの値・位置を入れない。
foreach (['q', 'query', 'keyword', 'state', 'token', 'code', 'code_verifier', 'lat', 'lng', 'msg', 'file', 'doc'] as $param) {
    check("引数 {$param} は送らない", !in_array($param, SITE_GA_ALLOWED_PARAMS, true));
}
foreach (['/login', '/boards'] as $prefix) {
    check("{$prefix} は数えない", in_array($prefix, SITE_GA_SKIPPED_PATH_PREFIXES, true));
}

check('AdSense の ID は ca-pub- の形', preg_match('/^ca-pub-[0-9]+$/', SITE_ADSENSE_CLIENT) === 1);
check('落とす引数が付いたページでは GA も AdSense も読み込まない', str_contains($tag, 'adsbygoogle.js') && str_contains($tag, 'if (all !== left) return;') && strpos($tag, 'if (all !== left) return;') < strpos($tag, 'gtag("js"'));
$adsTxt = (string)@file_get_contents(dirname(__DIR__) . '/app/ads.txt');
check('ads.txt の発行者 ID がタグと同じ', str_contains($adsTxt, 'google.com, ' . substr(SITE_ADSENSE_CLIENT, 3) . ', DIRECT, f08c47fec0942fa0'));

check('ページの頭（favicon と一緒）に出る', str_contains(site_render_favicon_links(), site_render_analytics()));

exit($failures === 0 ? 0 : 1);
