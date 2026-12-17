<?php
declare(strict_types=1);

// 署名マップ・掲示場の記録の案内（ログインなしで読める・検索に載せる）。仕様は doc/groups.md R16。
// 道具のコードは読み込まない（ログインの仕組みがセッションを始め、公開の頁が保存できなくなるため）。
// 上限の数は文に直接書き、tests/boards_records_test.php が道具の定数と同じかを確かめる。

require_once dirname(__DIR__, 2) . '/lib/site_assets.php';

$title = '署名マップ・選挙ポスター掲示場の記録の使い方｜自治体マップ';
$description = '署名集めや選挙の準備に使う、無料の地図です。名簿の家を地図に出して訪ねた結果を書き込む署名マップと、掲示場ごとにポスターを貼ったかを記録する掲示場の記録があります。書き込んだ内容はグループに入った人だけが見られます。党派や団体を問わず使えます。';
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo htmlspecialchars($title, ENT_QUOTES, 'UTF-8'); ?></title>
    <?php echo site_render_page_meta($title, $description, '/team/'); ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
</head>
<body>
<?php echo site_render_header(''); ?>

    <main id="main" class="docs-page">
        <section class="docs-hero">
            <h1>署名マップ・掲示場の記録</h1>
            <p>
                署名集めや選挙の準備に使う地図です。書き込んだ内容は、グループに入った人だけが見られます。
                党派や団体、立場を問わず、LINE でログインすればだれでも無料で使えます。
            </p>
        </section>

        <section class="docs-section">
            <h2>できること</h2>
            <h3>署名マップ</h3>
            <p>
                名簿（Excel）を取り込むと、名簿の家を地図にピンで出します。
                訪ねた結果（不在・署名済み・また行く など）とメモを書き込むと、同じグループの人の地図にもすぐ出ます。
                名前・ふりがな・住所で探せて、今いる場所の近くの家から回れます。
            </p>
            <h3>選挙ポスター掲示場の記録</h3>
            <p>
                自治体の<a href="/boards/">選挙ポスター掲示場の地図</a>に、貼った掲示場を記録します。
                記録はグループごとに分かれていて、ほかのグループからは見えません。
            </p>
            <p class="site-callout">
                <strong>自分の自治体の掲示場が無いときは、追加を依頼してください。</strong>
                記録を作れるのは、掲示場の一覧を取り込んだ自治体だけです。いま使える自治体は、<a href="/boards/">掲示場の地図</a>で選べます。
                一覧にない自治体は、グループの管理者がサイト管理者に依頼すれば、選挙管理委員会が公表している一覧から取り込みます。
                <a href="/support/#boards-list">一覧の追加の頼み方</a>
            </p>
        </section>

        <section class="docs-section">
            <h2>始め方</h2>
            <ol>
                <li><a href="/groups/">グループ</a>を作ります。作った人が「管理者」になります。</li>
                <li>管理者が、署名マップで名簿を作って Excel を取り込むか、<a href="/boards/records.php">掲示場の記録</a>を作ります。Excel の取り込みはパソコンが楽です。パソコンの<a href="/login/">ログインの画面</a>に出る QR コードを、LINE でログインしたスマホで読み取れば、パソコンもログインできます。</li>
                <li>管理者が招待リンクを作り、LINE で送るか、集まりで QR コードを見せます。受け取った人は、開いて LINE でログインすると入れます。</li>
            </ol>
            <p>
                1 人が作れるグループは 3 つまで、名簿は 1 グループ 5 つまで（1 つの名簿に 20,000 人まで）、
                掲示場の記録は 1 グループ 20 件までです。
            </p>
        </section>

        <section class="docs-section">
            <h2>中身の扱い</h2>
            <ul>
                <li>名簿と記録は、そのグループに入っている人だけが見られます。検索にも出しません。</li>
                <li>運営者は、名簿の中身を見たり使ったりしません。障害に対応するとき、法令に基づくとき、権利侵害などの申し出を確かめるときは除きます。</li>
                <li>管理者が名簿やグループを消すと、サーバーから消えます。元には戻せません。</li>
                <li>運営者は、党派や立場によって使える人を分けません。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>守ってほしいこと</h2>
            <ul>
                <li>名簿に載せてよいのは、手に入れることと、その目的で使うことが法令で許されている名簿だけです。</li>
                <li>選挙運動のための戸別訪問は、公職選挙法で禁じられています。署名マップを、そうした法令で禁じられた使い方に使わないでください。</li>
                <li>くわしくは、<a href="/terms/#groups">利用規約の「グループと名簿」</a>と<a href="/privacy/">プライバシーポリシー</a>を読んでください。グループや名簿を作るときと、招待で入るときに、同意してもらいます。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>問い合わせ</h2>
            <p>使い方や不具合、名簿についての申し出は、<a href="/support/">サポート・お問い合わせ</a>の窓口へお寄せください。</p>
        </section>
    </main>

<?php echo site_render_footer(); ?>
</body>
</html>
