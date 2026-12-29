<?php
declare(strict_types=1);

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'municipalities.php';
require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'news.php';
require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'hyoka_display.php';
require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_submit.php';
require_once dirname(__DIR__) . '/lib/gikai_live_public.php';
require_once dirname(__DIR__) . '/lib/notes.php';

function home_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

// 各地のお知らせ。一覧がまだ無ければ（取得の worker が 1 回も書いていない手元など）出さない。
$homeNews = news_latest_load('all');

// 事務事業評価を検索できる自治体。「自分のまちから探す」で、文書のある自治体にだけ入口を出す。
$homeHyokaSlugs = [];
foreach (miyabe_hyoka_display_status_by_slug() as $slug => $row) {
    if ((int)($row['indexed_documents'] ?? 0) > 0) {
        $homeHyokaSlugs[] = (string)$slug;
    }
}

// 新しい調査メモ。下書きは除く（トップではログイン中かを調べない）。
$homeNotes = array_slice(notes_all(false), 0, 3);

// 行政文書のポスト（ファイルを入れるだけで送れる）。置き場に書けなければ出さない。
$homePostToken = gyosei_post_token();

// 試しに引く言葉。資料の種類ごとに、その資料でよく当たる言葉を並べる。
$homeExamples = [
    'minutes' => ['空き家', '学校統廃合', 'メガソーラー', '給食費', '官製談合'],
    'reiki' => ['空家', '太陽光発電', '政務活動費', 'ハラスメント', '手数料'],
    'hyoka' => ['敬老', '補助金', '委託料', '廃止', '見直し'],
];

?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>自治体マップ｜全国の会議録・例規集を横断検索</title>
    <?php echo site_render_page_meta(
        '自治体マップ｜全国の会議録・例規集を横断検索',
        '全国の自治体が公開している議会の会議録と例規集（条例・規則）を、まとめて検索できます。ChatGPTやClaudeなどのAIからも利用できます。自治体ごとの収集状況を地図で確認でき、検索結果には原典へのリンクを付けています。無料・登録不要。',
        '/'
    ); ?>
    <?php echo site_render_favicon_links(); ?>
    <script type="application/ld+json">
    {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": "自治体マップ",
        "url": "https://tools.miya.be/",
        "description": "全国の自治体の会議録・例規集を横断検索できるサイト。ChatGPTやClaudeなどのAIからの利用と、公開状況の地図表示に対応",
        "potentialAction": {
            "@type": "SearchAction",
            "target": {
                "@type": "EntryPoint",
                "urlTemplate": "https://tools.miya.be/search/?q={search_term_string}"
            },
            "query-input": "required name=search_term_string"
        }
    }
    </script>
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo home_h(site_asset_url('assets/css/home.css')); ?>">
    <link rel="stylesheet" href="<?php echo home_h(site_asset_url('assets/css/gikai-ticker.css')); ?>">
    <script defer src="<?php echo home_h(site_asset_url('assets/js/gikai-ticker.js')); ?>"></script>
<?php if ($homePostToken !== null): ?>
    <?php echo gyosei_post_assets(); ?>
<?php endif; ?>
</head>
<body>
<?php echo site_render_header('home'); ?>

<main id="main" class="page home">
    <div class="home-top">
    <div class="home-main">
    <section class="search-panel" aria-labelledby="home-title">
        <h1 id="home-title">全国の自治体の文書を検索</h1>
        <p class="lead">
            全国の自治体が公開している議会の会議録、条例・規則、事業の評価をまとめて検索できます。無料・登録不要です。
        </p>

        <form class="search-box" action="/search/" method="get" role="search" aria-label="自治体の文書を検索">
            <fieldset class="doc-tabs">
                <legend class="visually-hidden">検索する資料</legend>
                <label class="doc-tab" data-doc="minutes">
                    <input type="radio" name="doc_type" value="minutes" checked>
                    <span class="doc-tab-main">議会の発言</span>
                    <span class="doc-tab-sub">会議録</span>
                </label>
                <label class="doc-tab" data-doc="reiki">
                    <input type="radio" name="doc_type" value="reiki">
                    <span class="doc-tab-main">条例・規則</span>
                    <span class="doc-tab-sub">例規集</span>
                </label>
                <label class="doc-tab" data-doc="hyoka">
                    <input type="radio" name="doc_type" value="hyoka">
                    <span class="doc-tab-main">事業の評価</span>
                    <span class="doc-tab-sub">事務事業評価</span>
                </label>
            </fieldset>

            <div class="search-box-body">
                <p class="doc-about" data-doc-about="minutes">議会での議員の質問と、市長や職員の答弁などの記録です。</p>
                <p class="doc-about" data-doc-about="reiki">自治体の条例・規則・要綱の本文です。</p>
                <p class="doc-about" data-doc-about="hyoka">自治体が自らの事業を評価した資料です。事業費や成果、今後の方向性が記載されています。</p>

                <div class="search-row">
                    <label class="visually-hidden" for="home-record-search">検索キーワード</label>
                    <input id="home-record-search" name="q" type="search" enterkeyhint="search" autocomplete="off" placeholder="キーワードを入力">
                    <button class="button" type="submit">検索</button>
                </div>

                <?php foreach ($homeExamples as $exampleType => $exampleWords): ?>
                <p class="search-examples" data-doc-examples="<?php echo home_h($exampleType); ?>">
                    <span>例：</span>
                    <?php foreach ($exampleWords as $exampleWord): ?>
                    <a href="/search/?<?php echo home_h(http_build_query(['q' => $exampleWord, 'doc_type' => $exampleType])); ?>"><?php echo home_h($exampleWord); ?></a>
                    <?php endforeach; ?>
                </p>
                <?php endforeach; ?>

                <details class="search-tips">
                    <summary>検索のコツ</summary>
                    <ul>
                        <li>キーワードをスペースで区切ると、すべてを含む文書を検索します。例：<code>空き家 補助金</code></li>
                        <li><code>"</code>で囲むと、語句が完全に一致する文書を検索します。例：<code>"学校給食費の無償化"</code></li>
                        <li>いずれかを含む文書は <code>OR</code>、含まない文書は <code>NOT</code> で指定します。例：<code>盛土 OR 土砂</code></li>
                        <li>都道府県・自治体・期間は、検索結果の画面で絞り込めます。</li>
                    </ul>
                </details>
            </div>
        </form>

        <p class="search-coverage" data-home-coverage-line>検索できる自治体の数を読み込んでいます。</p>
    </section>

    <?php // 横断検索と並ぶ、このサイトのもう一つの使い方なので、検索のすぐ下に置く。 ?>
    <section class="home-ai" aria-labelledby="home-ai-title">
        <div class="section-head">
            <h2 id="home-ai-title">AIに質問して調べる</h2>
        </div>
        <p class="lead">
            お使いのAIを接続すると、「川崎市議会での給食費の無償化に関する議論を調べて」のように質問するだけで、AIが本サイトの文書を検索して回答します。
        </p>
        <?php echo site_render_ai_choices(); ?>
        <p class="note">本サイトへの登録は不要です。接続の手順や質問の例は、<a href="/api-guide/">AIから使う方法</a>をご覧ください。</p>
    </section>
    </div>

    <div class="home-side">
    <section class="town-picker" aria-labelledby="town-title">
        <div class="section-head">
            <h2 id="town-title">市区町村から探す</h2>
        </div>
        <div class="town-picker-body">
            <label class="field" for="home-town-input">
                <span>市区町村名・都道府県名</span>
                <input id="home-town-input" type="search" autocomplete="off" placeholder="例：川崎市" data-home-town-input aria-controls="home-town-suggest">
            </label>
            <div class="town-suggest" id="home-town-suggest" data-home-town-suggest hidden></div>
            <div class="town-result" data-home-town-result hidden aria-live="polite"></div>
        </div>
    </section>
<?php if ($homePostToken !== null): ?>
    <?php echo gyosei_post_render($homePostToken, ['prefix' => 'home-post']); ?>
<?php endif; ?>
    </div>
    </div>

    <?php if ($homeNotes !== []): ?>
    <section class="section home-notes" aria-labelledby="home-notes-title">
        <div class="section-head">
            <h2 id="home-notes-title">調査メモ</h2>
            <p>会議録などの公開資料を調査し、分かったことをまとめています。</p>
        </div>
        <ul class="home-notes-list">
            <?php foreach ($homeNotes as $homeNote): ?>
            <li>
                <p class="notes-meta">
                    <?php if ($homeNote['place'] !== ''): ?><span><?php echo home_h($homeNote['place']); ?></span><?php endif; ?>
                    <span><?php echo home_h(notes_format_date($homeNote['date'])); ?></span>
                </p>
                <a href="/notes/<?php echo home_h($homeNote['slug']); ?>/"><?php echo home_h($homeNote['title']); ?></a>
            </li>
            <?php endforeach; ?>
        </ul>
        <a class="button-quiet" href="/notes/">調査メモの一覧を見る</a>
    </section>
    <?php endif; ?>

    <section class="section home-kawasaki" aria-labelledby="home-kawasaki-title">
        <div class="section-head">
            <h2 id="home-kawasaki-title">川崎市</h2>
            <p>川崎市から始めたサイトのため、川崎市については他の自治体より多くの情報を掲載しています。</p>
        </div>
        <?php echo gikai_live_public_ticker(gikai_live_public_latest()); ?>
        <?php echo gikai_live_public_alerts_invite(); ?>
        <div class="home-kawasaki-ways">
            <div class="more-way">
                <h3>議会中継の書き起こし</h3>
                <p>川崎市議会のインターネット中継を AI で書き起こし、要約しています。中継中の会議も順次掲載し、キーワードで検索できます。公式の会議録ではありません。</p>
                <a class="button-quiet" href="/gikai-live/">書き起こしと要約を見る</a>
            </div>
            <div class="more-way">
                <h3>議会の会議録</h3>
                <p>川崎市議会の会議録を検索できます。</p>
                <a class="button-quiet" href="/search/?slug=14130-kawasaki-shi">川崎市の会議録を検索</a>
            </div>
            <div class="more-way">
                <h3>選挙ポスター掲示場の地図</h3>
                <p>市内 1,326 か所の掲示場を地図に表示しています（2026 年 2 月の衆院選で市が公表した一覧）。</p>
                <a class="button-quiet" href="/boards/?slug=14130-kawasaki-shi">掲示場の地図を開く</a>
            </div>
        </div>
    </section>

    <?php // 署名マップとポスター貼りツールは全国で使える。川崎市の欄に入れていたのを、2026-12-14 に分けた（ユーザー「川崎市カテゴリにあるのはおかしい」）。 ?>
    <section class="section home-tools" aria-labelledby="home-tools-title">
        <div class="section-head">
            <h2 id="home-tools-title">署名マップ・ポスター貼りツール</h2>
            <p>署名集めやポスター貼りをボランティアで分担するときに使う地図です。地域や党派を問わず、無料で利用できます。記録した内容はグループの参加者だけが閲覧できます。</p>
        </div>
        <div class="home-tool-ways">
            <div class="more-way">
                <h3>署名マップ</h3>
                <p>名簿の住所を地図に表示し、訪問結果（不在・署名済みなど）をボランティアの間で共有します。名簿にない家も地図から追加できます。</p>
                <a class="button-quiet" href="/canvass/">署名マップを開く</a>
            </div>
            <div class="more-way">
                <h3>ポスター貼りツール</h3>
                <p>選挙ポスターをボランティアで分担して貼るときに使う地図です。掲示済みにした場所は全員の地図にすぐ反映され、残りの掲示場が分かります。</p>
                <a class="button-quiet" href="/boards/records.php">ポスター貼りツールを開く</a>
            </div>
            <div class="more-way">
                <h3>利用方法</h3>
                <p>LINE でログインしてグループを作成し、招待リンクでボランティアを招待します。</p>
                <a class="button-quiet" href="/team/">使い方を見る</a>
            </div>
        </div>
        <?php // 一覧が無い自治体の人があきらめないよう、トップでも追加を頼めると出す（2026-12-17、ユーザー）。doc/groups.md R17。 ?>
        <p class="site-callout home-tools-request">
            <strong>お住まいの自治体の掲示場がない場合は、追加を依頼できます。</strong>
            ポスター貼りツールは、掲示場の一覧を登録済みの自治体で利用できます。未登録の自治体は、グループの管理者からサイト管理者に依頼があれば、選挙管理委員会が公表している一覧をもとに登録します。
            <a href="/support/#boards-list">掲示場の追加を依頼する方法</a>
        </p>
    </section>

    <?php if ($homeNews !== null): ?>
    <section class="section news-latest" aria-labelledby="home-news-title" data-home-news>
        <div class="section-head">
            <h2 id="home-news-title">各地のお知らせ</h2>
            <label class="control-field" for="home-news-prefecture">
                <span>都道府県</span>
                <select id="home-news-prefecture" data-home-news-prefecture>
                    <option value="all">全国</option>
                    <?php foreach (municipality_prefecture_names() as $prefCode => $prefName): ?>
                    <option value="<?php echo home_h((string)$prefCode); ?>"><?php echo home_h($prefName); ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
        </div>
        <ol class="news-list" data-home-news-list aria-live="polite"><?php echo news_render_items($homeNews); ?></ol>
        <button type="button" class="button-quiet news-more" data-home-news-more hidden>もっと見る</button>
        <p class="note news-note">
            自治体のホームページの新着情報を 3 時間ごとに取得し、直近 7 日間のお知らせを新しい順に掲載しています（全国は 1 自治体につき 1 件、都道府県別は 3 件まで）。タイトルを選択すると自治体のサイトが開きます。
            <span data-home-news-updated><?php echo home_h(news_render_updated($homeNews)); ?></span>
        </p>
    </section>
    <?php endif; ?>

    <section class="section map-section" id="map" aria-labelledby="map-title">
        <div class="section-head">
            <h2 id="map-title">地図で見る</h2>
            <p data-home-display-count></p>
        </div>
        <p class="lead">マーカーを選択すると、その自治体で検索できる資料と公開元のサイトを確認できます。</p>

        <div class="toolbar">
            <div class="control-field">
                <span id="home-feature-label">表示する資料</span>
                <div class="feature-switch" role="group" aria-labelledby="home-feature-label">
                    <button type="button" class="is-active" data-doc="minutes" data-feature-filter="gijiroku">会議録</button>
                    <button type="button" data-doc="reiki" data-feature-filter="reiki">例規集</button>
                </div>
            </div>
            <label class="control-field" for="home-prefecture-filter">
                <span>都道府県</span>
                <select id="home-prefecture-filter" data-home-prefecture-filter>
                    <option value="all">全国</option>
                </select>
            </label>
            <label class="control-field" for="home-issue-filter">
                <span>状態</span>
                <select id="home-issue-filter" data-home-issue-filter>
                    <option value="all">すべて</option>
                    <option value="ready">検索可能</option>
                    <option value="issues">エラー・警告あり</option>
                    <option value="pending">準備中・未公開</option>
                </select>
            </label>
            <label class="control-field control-field-search" for="home-municipality-search">
                <span>自治体名で絞り込む</span>
                <input id="home-municipality-search" type="search" placeholder="例：熱海" data-home-search>
            </label>
        </div>

        <div class="map-workspace">
            <div class="map-stage">
                <div class="map-stage-head">
                    <p data-home-filter-hint>地図を読み込んでいます。</p>
                    <div class="legend" aria-label="マーカーの色">
                        <span><i class="legend-dot legend-dot-minutes"></i>会議録</span>
                        <span><i class="legend-dot legend-dot-reiki"></i>例規集</span>
                        <span><i class="legend-dot legend-dot-pending"></i>準備中（薄い色）</span>
                    </div>
                </div>
                <div class="map-frame">
                    <div id="coverage-map" class="coverage-map" role="region" aria-label="自治体ごとの収集状況の地図（国土地理院の地図）" data-coverage-map></div>
                    <div class="map-loading" data-home-loading>自治体のデータを読み込んでいます。</div>
                </div>
            </div>

            <aside class="detail-panel" data-home-detail aria-live="polite">
                <div class="detail-empty">
                    <h3>自治体を選んでください</h3>
                    <p>地図のマーカーか下の一覧から自治体を選択すると、ここに詳細が表示されます。</p>
                </div>
            </aside>
        </div>

        <div class="municipality-results">
            <h3 id="index-title" tabindex="-1">地図に表示中の自治体</h3>
            <div class="municipality-list" data-home-grid>
                <div class="loading-panel">自治体のデータを読み込んでいます。</div>
            </div>
        </div>
        <p class="note">
            <span data-home-municipality-count>自治体の数を読み込んでいます</span>・<span data-home-generated-at>更新日時を読み込んでいます</span>
        </p>
    </section>

    <section class="section more-ways" aria-label="その他のページ">
        <div class="more-way">
            <h2>公開元を確認する</h2>
            <p>すべての文書に自治体のサイトへのリンクを付けています。自治体ごとの公開元は一覧にまとめています。</p>
            <a class="button-quiet" href="/municipalities/">自治体一覧を見る</a>
        </div>
        <div class="more-way">
            <h2>収集状況</h2>
            <p>未収集の自治体や、検索に反映されていない文書もあります。最新の収集状況を自治体ごとに公開しています。</p>
            <a class="button-quiet" href="/status/">収集状況を見る</a>
        </div>
        <div class="more-way">
            <h2>選挙ポスター掲示場の地図</h2>
            <p>選挙管理委員会が公表した掲示場の一覧を、自治体別の地図に表示しています。</p>
            <a class="button-quiet" href="/boards/">掲示場の地図を開く</a>
        </div>
    </section>
</main>

<?php echo site_render_footer(); ?>

<script>
window.HOMEPAGE_API_URL = '/api/home.php';
// 実行中の処理は /status/ でだけ扱う。初めて来た人はまず検索したいので、
// 3秒ごとの状態ポーリングと1分ごとの全件再取得はトップでは行わない。
window.HOMEPAGE_TASK_STATUS_POLL_MS = 0;
window.HOMEPAGE_REFRESH_MS = 600000;
</script>
<script id="home-hyoka-slugs" type="application/json"><?php echo json_encode($homeHyokaSlugs, JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT); ?></script>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" defer></script>
<script src="<?php echo home_h(site_asset_url('assets/js/municipality-coordinates.js')); ?>" defer></script>
<script src="<?php echo home_h(site_asset_url('assets/js/home.js')); ?>" defer></script>
<script src="<?php echo home_h(site_asset_url('assets/js/home-news.js')); ?>" defer></script>
</body>
</html>
