<?php
declare(strict_types=1);

// 公開ページ共通の軽量 asset helper。favicon のようなサイト共通資産を一元管理する。

function site_asset_disk_path(string $normalized): string
{
    $relative = str_replace('/', DIRECTORY_SEPARATOR, $normalized);
    $candidates = [];
    $documentRoot = (string)($_SERVER['DOCUMENT_ROOT'] ?? '');
    if ($documentRoot !== '') {
        $candidates[] = rtrim($documentRoot, '/\\') . DIRECTORY_SEPARATOR . $relative;
    }
    // ローカル開発はリポジトリ直下の app/、本番コンテナは /var/www/lib と並ぶ html/。
    $candidates[] = dirname(__DIR__) . DIRECTORY_SEPARATOR . 'app' . DIRECTORY_SEPARATOR . $relative;
    $candidates[] = dirname(__DIR__) . DIRECTORY_SEPARATOR . 'html' . DIRECTORY_SEPARATOR . $relative;
    foreach ($candidates as $candidate) {
        if (is_file($candidate)) {
            return $candidate;
        }
    }
    return '';
}

function site_asset_url(string $relativePath): string
{
    $normalized = trim(str_replace('\\', '/', $relativePath), '/');
    $publicPath = '/' . $normalized;
    // asset に filemtime を ?v= として付け、nginx の長期 immutable キャッシュと両立させる。
    // 解決に失敗して版なし URL を返すと更新がブラウザに届かなくなるので、候補は複数見る。
    $diskPath = site_asset_disk_path($normalized);
    $version = $diskPath !== '' ? (string)filemtime($diskPath) : '';
    return $version !== '' ? $publicPath . '?v=' . rawurlencode($version) : $publicPath;
}

function site_base_url(): string
{
    return 'https://tools.miya.be';
}

// description / canonical / OGP をまとめて出力する。$canonicalPath は「/search/」のような
// サイト内パス（必要ならクエリ付き）を渡す。
function site_render_page_meta(string $title, string $description, string $canonicalPath): string
{
    $h = static fn(string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    $canonicalUrl = site_base_url() . $canonicalPath;
    $imageUrl = site_base_url() . '/assets/ken-dog.png';
    return '<meta name="description" content="' . $h($description) . '">' . "\n"
        . '    <link rel="canonical" href="' . $h($canonicalUrl) . '">' . "\n"
        . '    <meta property="og:site_name" content="自治体マップ">' . "\n"
        . '    <meta property="og:type" content="website">' . "\n"
        . '    <meta property="og:title" content="' . $h($title) . '">' . "\n"
        . '    <meta property="og:description" content="' . $h($description) . '">' . "\n"
        . '    <meta property="og:url" content="' . $h($canonicalUrl) . '">' . "\n"
        . '    <meta property="og:image" content="' . $h($imageUrl) . '">' . "\n"
        . '    <meta name="twitter:card" content="summary">';
}

function site_render_favicon_links(): string
{
    $faviconUrl = htmlspecialchars(site_asset_url('assets/ken-dog.png'), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    return '<link rel="icon" type="image/png" href="' . $faviconUrl . '">' . "\n"
        . '    <link rel="shortcut icon" href="' . $faviconUrl . '">' . "\n"
        . '    <link rel="apple-touch-icon" href="' . $faviconUrl . '">' . "\n"
        . '    <meta name="theme-color" content="#173845">'
        . site_render_analytics();
}

// ---- Google Analytics（GA4） ----
//
// 測定 ID は示現舎の Google アカウントのプロパティ。空のあいだはタグを出さない。
// ID はページの HTML に出る値なので、秘密ではない。
const SITE_GA_MEASUREMENT_ID = 'G-PGZ5REPCZB';

// Google へ送る URL に残してよい引数。検索語（q）、ログインの state・token、
// 掲示場の位置（lat・lng）などは送らない。プライバシーポリシー（/privacy/）の
// 「外部送信」の記述はこの一覧が前提なので、足すときはポリシーも見直す。
const SITE_GA_ALLOWED_PARAMS = [
    'id', 'slug', 'prefecture', 'pref', 'feature', 'status',
    'doc_type', 'doctype', 'year', 'tag', 'page', 'sort',
];

// 数えないページ。ログインと、選挙ポスター掲示場の作業の画面と、署名マップ（名簿の個人情報がある）と、
// グループ（メンバーの名前と招待リンクがある）。
const SITE_GA_SKIPPED_PATH_PREFIXES = ['/login', '/boards', '/line', '/canvass', '/groups'];

// Google AdSense（示現舎のアカウント）。広告の読み込みはページの URL をそのまま Google へ送るので、
// 上の一覧で落とす引数（検索語など）が付いたページでは読み込まない。数えないページ（ログイン・掲示場）でも出さない。
// 置く場所は assets/js/site-ads.js が決める（1 ページに 2 枚まで。本文の途中と終わり）。
// AdSense の自動広告は使わない（管理画面で切ってある。6 枚より減らせないため）。
// ads.txt は app/ads.txt（miya.be/ads.txt は Traefik がここへ回す）。
const SITE_ADSENSE_CLIENT = 'ca-pub-2010141249258384';

// 広告枠（AdSense の「自治体マップ_本文の途中」「自治体マップ_本文の終わり」）。
const SITE_ADSENSE_SLOT_MIDDLE = '4751547920';
const SITE_ADSENSE_SLOT_END = '6116600488';

// 数えるが、広告は出さないページ。規約・問い合わせ・送信や設定の画面で、広告をサイトのボタンと間違えないように。
const SITE_ADS_SKIPPED_PATH_PREFIXES = ['/privacy', '/terms', '/support', '/team', '/alerts', '/gyosei/submit'];

function site_render_analytics(?string $measurementId = null): string
{
    $id = $measurementId ?? SITE_GA_MEASUREMENT_ID;
    if (preg_match('/^G-[A-Z0-9]+$/', $id) !== 1) {
        return '';
    }
    $config = json_encode(
        [
            'id' => $id,
            'host' => parse_url(site_base_url(), PHP_URL_HOST),
            'allowed' => SITE_GA_ALLOWED_PARAMS,
            'skipped' => SITE_GA_SKIPPED_PATH_PREFIXES,
            'ads' => preg_match('/^ca-pub-[0-9]+$/', SITE_ADSENSE_CLIENT) === 1 ? [
                'client' => SITE_ADSENSE_CLIENT,
                'middle' => SITE_ADSENSE_SLOT_MIDDLE,
                'end' => SITE_ADSENSE_SLOT_END,
                'skipped' => SITE_ADS_SKIPPED_PATH_PREFIXES,
                'script' => site_asset_url('assets/js/site-ads.js'),
            ] : null,
        ],
        JSON_UNESCAPED_SLASHES | JSON_HEX_TAG | JSON_HEX_AMP
    );
    // 本番のホストのときだけ読み込む（手元の開発やプレビューを数えない）。
    // 自動のページビューは止め、引数を絞った URL で 1 回だけ送る。スクロールなどの
    // 拡張計測のイベントは config の page_location を使わずブラウザの URL を送るので、
    // set で全部のイベントの URL を絞る（2026-12-11 に本番で q が出ていた）。
    // 検索ページは URL の q を書き換えるので、自動のままだと検索語が Google に渡る。
    // 落とす引数（検索語など）が付いた URL で開いたページでは、GA も AdSense も読み込まない。
    // gtag.js の「履歴イベントに基づくページの変更」が、読み込み直後のページビューに実際の URL を
    // 載せていた（2026-12-11、管理画面でオフにしても配られる gtag.js にしばらく残る）。
    return "\n" . '    <script id="site-analytics">' . "\n"
        . '    (function (c) {' . "\n"
        . '        if (location.hostname !== c.host) return;' . "\n"
        . '        if (c.skipped.some(function (p) { return location.pathname.indexOf(p) === 0; })) return;' . "\n"
        . '        var src = new URLSearchParams(location.search), kept = new URLSearchParams();' . "\n"
        . '        c.allowed.forEach(function (k) { src.getAll(k).forEach(function (v) { kept.append(k, v); }); });' . "\n"
        . '        var qs = kept.toString(), url = location.origin + location.pathname + (qs ? "?" + qs : "");' . "\n"
        . '        var all = 0; src.forEach(function () { all++; });' . "\n"
        . '        var left = 0; kept.forEach(function () { left++; });' . "\n"
        . '        if (all !== left) return;' . "\n"
        . '        var ref = "";' . "\n"
        . '        try { if (document.referrer && new URL(document.referrer).hostname !== c.host) ref = new URL(document.referrer).origin + "/"; } catch (e) {}' . "\n"
        . '        window.dataLayer = window.dataLayer || [];' . "\n"
        . '        window.gtag = function () { dataLayer.push(arguments); };' . "\n"
        . '        gtag("js", new Date());' . "\n"
        . '        gtag("set", { page_location: url, page_referrer: ref });' . "\n"
        . '        gtag("config", c.id, { send_page_view: false, page_location: url, page_referrer: ref, allow_google_signals: false, allow_ad_personalization_signals: false });' . "\n"
        . '        gtag("event", "page_view", { page_location: url, page_referrer: ref, page_title: document.title });' . "\n"
        . '        var s = document.createElement("script");' . "\n"
        . '        s.async = true;' . "\n"
        . '        s.src = "https://www.googletagmanager.com/gtag/js?id=" + encodeURIComponent(c.id);' . "\n"
        . '        document.head.appendChild(s);' . "\n"
        . '        if (c.ads && !c.ads.skipped.some(function (p) { return location.pathname.indexOf(p) === 0; })) {' . "\n"
        . '            window.siteAds = c.ads;' . "\n"
        . '            var a = document.createElement("script");' . "\n"
        . '            a.async = true;' . "\n"
        . '            a.src = c.ads.script;' . "\n"
        . '            document.head.appendChild(a);' . "\n"
        . '        }' . "\n"
        . '    })(' . $config . ');' . "\n"
        . '    </script>';
}

// ロゴとサイト名はトップへ、運営者名は tatsuhiko.miya.be へ。入れ子アンカーを避けるため
// 外側はアンカーではなく span にする（.brand img / .brand > span のセレクタは維持）。
function site_render_brand(string $href = '/'): string
{
    $brandHref = htmlspecialchars($href, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    $mascotUrl = htmlspecialchars(site_asset_url('assets/ken-dog.png'), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    return '<span class="brand">'
        . '<a href="' . $brandHref . '" aria-label="自治体マップ トップへ"><img src="' . $mascotUrl . '" alt=""></a>'
        . '<span>'
        . '<a href="' . $brandHref . '"><strong>自治体マップ</strong></a>'
        . '<small><a href="https://tatsuhiko.miya.be/" target="_blank" rel="noopener">宮部たつひこ＠川崎市</a></small>'
        . '</span>'
        . '</span>';
}

// ---- 全ページ共通の枠（ヘッダー・移動・フッター） ----
//
// どのページでも同じ 6 つの行き先を、同じ言葉・同じ順番で出す。スマホでは画面の下に固定の
// タブとして並び、PC ではヘッダーの右に並ぶ（見た目の切り替えは assets/css/site.css）。
// ページごとに案内の中身が違うと、初めての人は自分がどこにいるのか分からなくなる。

/** @return array<string, array{label: string, href: string, icon: string}> */
function site_nav_items(): array
{
    return [
        'home' => [
            'label' => 'ホーム',
            'href' => '/',
            'icon' => '<path d="M4 11.5 12 4l8 7.5"/><path d="M6.5 10v9.5h11V10"/><path d="M10 19.5v-5h4v5"/>',
        ],
        'search' => [
            'label' => '検索',
            'href' => '/search/',
            'icon' => '<circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5 5"/>',
        ],
        'municipalities' => [
            'label' => '自治体一覧',
            'href' => '/municipalities/',
            'icon' => '<path d="M5 6.5h14M5 12h14M5 17.5h14"/><circle cx="3" cy="6.5" r=".6"/><circle cx="3" cy="12" r=".6"/><circle cx="3" cy="17.5" r=".6"/>',
        ],
        'gyosei' => [
            'label' => '行政文書',
            'href' => '/gyosei/',
            'icon' => '<path d="M6.5 3.5h7.5l4 4v13h-11.5z"/><path d="M14 3.5v4h4"/><path d="M9.5 12h5.5M9.5 15.5h5.5"/>',
        ],
        'ai' => [
            'label' => 'AIで調べる',
            'href' => '/api-guide/',
            'icon' => '<path d="M5 5.5h14v10.5H12l-4.5 3.5V16H5z"/><path d="M9 9.5h6M9 12.5h4"/>',
        ],
        'status' => [
            'label' => '収集状況',
            'href' => '/status/',
            'icon' => '<path d="M5 19.5V13M10 19.5V8M15 19.5v-4.5M20 19.5V5"/>',
        ],
    ];
}

/** 共通のスタイル。各ページの専用 CSS より前に読む。 */
function site_render_stylesheet(): string
{
    $url = htmlspecialchars(site_asset_url('assets/css/site.css'), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    return '<link rel="stylesheet" href="' . $url . '">';
}

/** ヘッダーと移動。$current は site_nav_items() の鍵（どれでもないページは空）。 */
function site_render_header(string $current = ''): string
{
    $h = static fn(string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    $links = '';
    foreach (site_nav_items() as $key => $item) {
        $links .= '<a href="' . $h($item['href']) . '"' . ($key === $current ? ' aria-current="page"' : '') . '>'
            . '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8"'
            . ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' . $item['icon'] . '</svg>'
            . '<span>' . $h($item['label']) . '</span></a>';
    }
    return '<a class="skip-link" href="#main">本文へ移動</a>' . "\n"
        . '<header class="site-header">' . "\n"
        . '    <div class="site-header-inner">' . "\n"
        . '        ' . site_render_brand('/') . "\n"
        . '        <nav class="site-nav" aria-label="サイト内メニュー">' . $links . '</nav>' . "\n"
        // ログインはだれにでも同じリンクにする（頁ごとにセッションを開かず、控えにも載せられる）。ログイン中かは /login/ で出す。
        . '        <a class="site-login" href="/login/"' . ($current === 'login' ? ' aria-current="page"' : '') . '>'
        . '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8"'
        . ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8.5" r="3.5"/>'
        . '<path d="M5 19.5c1.2-3.5 3.8-5.5 7-5.5s5.8 2 7 5.5"/></svg><span>ログイン</span></a>' . "\n"
        . '    </div>' . "\n"
        . '</header>';
}

// 2026-12-29 に公開した ChatGPT のプラグインのページ
const SITE_CHATGPT_PLUGIN_URL = 'https://chatgpt.com/plugins/plugin_asdk_app_6a87dc6e89ac8191893ae7d252ab7678';
const SITE_CHATGPT_PLUGIN_NAME = '日本自治体会議録例規集横断調査';

/**
 * AI ごとの入口。特定の AI だけを勧めない（doc/mcp.md）ので、同じ大きさで並べる。
 * ChatGPT は、手順の載っている /api-guide/ の中ではページ内へ、それ以外ではプラグインのページへ直接つなぐ。
 */
function site_render_ai_choices(bool $insideGuide = false): string
{
    $chatgpt = $insideGuide
        ? 'href="#chatgpt"'
        : 'href="' . SITE_CHATGPT_PLUGIN_URL . '" target="_blank" rel="noopener"';
    $guide = $insideGuide ? '' : '/api-guide/';
    return '<ul class="ai-choices">'
        . '<li><a class="ai-choice" ' . $chatgpt . '>'
        . '<strong>ChatGPT</strong><span>プラグイン「' . SITE_CHATGPT_PLUGIN_NAME . '」を追加する</span></a></li>'
        . '<li><a class="ai-choice" href="' . $guide . '#claude">'
        . '<strong>Claude</strong><span>カスタムコネクタとして追加する</span></a></li>'
        . '<li><a class="ai-choice" href="' . $guide . '#grok">'
        . '<strong>Grok</strong><span>コネクタとして追加する</span></a></li>'
        . '</ul>';
}

/**
 * フッターの行き先。上の移動（6 つ）に入れていないページは、ここから行く。
 *
 * @return array<string, array<string, string>>
 */
function site_footer_groups(): array
{
    return [
        '文書を探す' => [
            '/search/' => '検索',
            '/municipalities/' => '自治体一覧',
            '/gyosei/' => '行政文書',
            '/zaisei/' => '予算・決算など',
            '/un/' => '国連の人権文書',
            '/status/' => '収集状況',
        ],
        '調査と分析' => [
            '/notes/' => '調査メモ',
            '/nyusatsu/' => '入札の分析',
            '/gikai-live/' => '議会中継の要約',
        ],
        'AIで調べる' => [
            SITE_CHATGPT_PLUGIN_URL => 'ChatGPTのプラグイン',
            '/api-guide/' => 'AIから使う方法',
        ],
        '署名・選挙の地図' => [
            '/canvass/' => '署名マップ',
            '/boards/records.php' => 'ポスター貼りツール',
            '/boards/' => 'ポスター掲示場の地図',
        ],
        'このサイトについて' => [
            '/support/' => 'お問い合わせ',
            '/terms/' => '利用規約',
            '/privacy/' => 'プライバシー',
        ],
    ];
}

function site_render_footer(): string
{
    $h = static fn(string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    $groups = '';
    foreach (site_footer_groups() as $title => $links) {
        $items = '';
        foreach ($links as $href => $label) {
            $external = str_starts_with($href, 'https://') ? ' target="_blank" rel="noopener"' : '';
            $items .= '<li><a href="' . $h($href) . '"' . $external . '>' . $h($label) . '</a></li>';
        }
        $groups .= '<div><p>' . $h($title) . '</p><ul>' . $items . '</ul></div>';
    }
    return '<footer class="site-footer">' . "\n"
        . '    <div class="site-footer-inner">' . "\n"
        . '        <nav class="site-footer-links" aria-label="サイト内のページ">' . $groups . '</nav>' . "\n"
        . '        <p class="site-footer-about"><strong>自治体マップ</strong>は、全国の自治体が公開している議会の会議録、条例・規則、事業の評価を収集し、'
        . 'まとめて検索できるようにしたサイトです。掲載している文書には、公開元の自治体のページへのリンクを付けています。無料・登録不要です。</p>' . "\n"
        . '        <p class="site-footer-owner">運営: <a href="https://tatsuhiko.miya.be/" target="_blank" rel="noopener">宮部たつひこ＠川崎市</a></p>' . "\n"
        . '    </div>' . "\n"
        . '</footer>';
}

// ChatGPTのプラグイン名がサイト名と異なるため、審査や利用者が同一サービスだと
// 確認できるよう、規約・プライバシー・サポートの各ページで名称の対応を明示する。
//
// 運営者名は、プラグインを提出した OpenAI アカウントの本人確認済みの氏名（宮部龍彦）を先に出す。
// 2026-09-17 の審査で「確認済みの個人がこのアプリ・ブランドを所有していると
// 確認できない」と不承認になり、09-25 の返答で「開発者名は本人確認済みの氏名と
// 完全に一致させること」と指示された。プラグインの開発者名もこの氏名に揃えている。
// 三川ミミ・宮部たつひこの名前でも活動しているので、同一人物であることと本人の X も示す。
function site_render_service_identity(): string
{
    return '<section class="docs-section">' . "\n"
        . '            <h2>サービスの名称</h2>' . "\n"
        . '            <p>' . "\n"
        . '                本サイト「自治体マップ」（<a href="https://tools.miya.be/">https://tools.miya.be/</a>）は、' . "\n"
        . '                宮部龍彦（Tatsuhiko Miyabe）が運営しています。' . "\n"
        . '                三川ミミ（<a href="https://x.com/mimidesunya" target="_blank" rel="noopener">@mimidesunya</a>）・宮部たつひこの名前でも活動しており、いずれも同一人物です。' . "\n"
        . '                本サイトの検索機能をChatGPTから利用するためのプラグイン' . "\n"
        . '                「<a href="' . SITE_CHATGPT_PLUGIN_URL . '" target="_blank" rel="noopener">' . SITE_CHATGPT_PLUGIN_NAME . '</a>」（開発者名の表示は「龍彦 宮部」）も、同じ運営者による同一のサービスです。' . "\n"
        . '                プラグインは本サイトのMCPサーバー（<code>https://tools.miya.be/mcp</code>）に接続しており、' . "\n"
        . '                本ページの内容はプラグインの利用にもそのまま適用されます。' . "\n"
        . '            </p>' . "\n"
        . '        </section>';
}
