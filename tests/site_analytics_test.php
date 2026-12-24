<?php
declare(strict_types=1);

// Google Analytics と AdSense のタグ（lib/site_assets.php）。`php tests/site_analytics_test.php` で走る。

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
check('落とす引数が付いたページでは GA も AdSense も読み込まない', str_contains($tag, 'site-ads.js') && str_contains($tag, 'if (all !== left) return;') && strpos($tag, 'if (all !== left) return;') < strpos($tag, 'gtag("js"') && strpos($tag, 'if (all !== left) return;') < strpos($tag, 'window.siteAds = c.ads'));
check('広告の台本は版つきの URL で読む', preg_match('~"script":"/assets/js/site-ads\.js\?v=[0-9]+"~', $tag) === 1);
check('自動広告の台本を head で直接読まない', !str_contains($tag, 'adsbygoogle.js'));
foreach ([SITE_ADSENSE_SLOT_MIDDLE, SITE_ADSENSE_SLOT_END] as $slot) {
    check("広告枠 {$slot} の形", preg_match('/^[0-9]{10}$/', $slot) === 1);
}
foreach (['/privacy', '/terms', '/support', '/gyosei/submit', '/alerts'] as $prefix) {
    check("{$prefix} では広告を出さない", in_array($prefix, SITE_ADS_SKIPPED_PATH_PREFIXES, true));
}

// 途中の広告を置く区切りの選び方（assets/js/site-ads.js）。node が無い所では飛ばす。
$script = dirname(__DIR__) . '/app/assets/js/site-ads.js';
$pick = static function (string $arguments) use ($script): ?string {
    $code = 'console.log(require(process.argv[1]).pickMiddle(' . $arguments . '))';
    $output = @shell_exec('node -e ' . escapeshellarg($code) . ' ' . escapeshellarg($script));
    return is_string($output) && trim($output) !== '' ? trim($output) : null;
};
if ($pick('[],0,0') === null) {
    echo "skip: node が無いので site-ads.js の試験を飛ばす\n";
} else {
    check('真ん中にいちばん近い区切りを選ぶ', $pick('[300,1800,2900,5200],6000,1200') === '2');
    check('頭と終わりに近い区切りは選ばない', $pick('[300,1100,5000],6000,1200') === '-1');
    check('短いページでは途中に置かない', $pick('[500,1000,1500],2000,1200') === '-1');
}
$adsTxt = (string)@file_get_contents(dirname(__DIR__) . '/app/ads.txt');
check('ads.txt の発行者 ID がタグと同じ', str_contains($adsTxt, 'google.com, ' . substr(SITE_ADSENSE_CLIENT, 3) . ', DIRECT, f08c47fec0942fa0'));

check('ページの頭（favicon と一緒）に出る', str_contains(site_render_favicon_links(), site_render_analytics()));

exit($failures === 0 ? 0 : 1);
