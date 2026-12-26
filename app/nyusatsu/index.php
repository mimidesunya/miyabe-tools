<?php
declare(strict_types=1);

// 入札の分析。/nyusatsu/ は一覧、/nyusatsu/<名前>/ は 1 自治体（nginx が index.php?slug= へ書き換える）。
// 頁の元は lib/nyusatsu/<名前>.md。決まりは doc/nyusatsu.md。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'nyusatsu.php';

// 管理者には下書きも出す。応答の頭（控えに残さない）を本文より先に送るため、ここで決める。
notes_show_drafts();

$slug = is_string($_GET['slug'] ?? null) ? (string)$_GET['slug'] : '';
$item = $slug !== '' ? nyusatsu_load($slug) : null;
$groups = $slug === '' ? nyusatsu_by_verdict() : [];

if ($slug !== '' && $item === null) {
    http_response_code(404);
}

if ($item !== null) {
    $pageTitle = $item['title'] . '｜自治体マップ';
    $description = $item['summary'] !== '' ? $item['summary'] : $item['title'];
    $canonical = '/nyusatsu/' . $item['slug'] . '/';
} elseif ($slug !== '') {
    $pageTitle = '見つかりません｜入札の分析｜自治体マップ';
    $description = 'この自治体の入札の分析は見つかりません。';
    $canonical = '/nyusatsu/';
} else {
    $pageTitle = '神奈川県内の自治体の入札の分析｜自治体マップ';
    $description = '神奈川県と県内の市町村が公開している入札結果を同じ物差しで調べ、談合や価格の漏れが疑われる札の並びが無いかを自治体ごとにまとめています。';
    $canonical = '/nyusatsu/';
}
$hasDraft = ($item !== null && $item['draft']);
foreach ($groups as $items) {
    foreach ($items as $entry) {
        $hasDraft = $hasDraft || $entry['draft'];
    }
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo notes_h($pageTitle); ?></title>
    <?php echo site_render_page_meta($pageTitle, $description, $canonical); ?>
    <?php if (($slug !== '' && $item === null) || $hasDraft): ?>
    <meta name="robots" content="noindex">
    <?php endif; ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
</head>
<body>
<?php echo site_render_header(''); ?>

    <main id="main" class="docs-page notes-page nyusatsu-page">
<?php if ($item !== null): ?>
        <p class="notes-crumb"><a href="/nyusatsu/">入札の分析</a></p>
        <header class="docs-hero">
            <h1><?php echo notes_h($item['title']); ?></h1>
            <p class="notes-meta">
                <span class="nyusatsu-verdict is-<?php echo notes_h($item['verdict']); ?>"><?php echo notes_h(NYUSATSU_VERDICTS[$item['verdict']]); ?></span>
                <span><?php echo notes_h(notes_format_date($item['date'])); ?>に調べた結果</span>
                <?php if ($item['municipality'] !== ''): ?>
                    <a href="/search/?slug=<?php echo rawurlencode($item['municipality']); ?>"><?php echo notes_h($item['place']); ?>の会議録・条例</a>
                <?php endif; ?>
                <?php if ($item['draft']): ?>
                    <span class="notes-draft">下書き（管理者にだけ見える）</span>
                <?php endif; ?>
            </p>
        </header>

        <article class="notes-body nyusatsu-body">
<?php echo notes_render_markdown($item['body']); ?>
        </article>

        <section class="docs-section notes-about">
            <h2>読むときの注意</h2>
            <p>
                公開されている入札結果だけを使った分析です。会社どうしが話し合った証拠は、この中にはありません。
                会社や役所への取材もしていません。不審な点があっても、談合や不正があったと決まったわけではありません。
                逆に、不審な点が見つからなくても、談合が無かった証明にはなりません。
            </p>
            <p>
                <a href="/nyusatsu/#shirabekata">調べ方と「偶然の確率」の意味</a>は一覧の頁に書いています。
                誤りに気づいたときは<a href="/support/">お問い合わせ</a>からお知らせください。確かめて直します。
            </p>
        </section>
<?php elseif ($slug !== ''): ?>
        <section class="docs-hero">
            <h1>見つかりません</h1>
            <p>この自治体の分析はありません。<a href="/nyusatsu/">入札の分析の一覧</a>から探してください。</p>
        </section>
<?php else: ?>
        <section class="docs-hero">
            <h1>神奈川県内の自治体の入札の分析</h1>
            <p>
                神奈川県と県内の市町村が公開している入札結果を集め、談合や価格の漏れが疑われる札の並びが無いかを、同じ物差しで調べました。
            </p>
        </section>

        <?php if ($groups === []): ?>
            <p class="notes-empty">まだありません。</p>
        <?php endif; ?>
        <?php foreach ($groups as $verdict => $items): ?>
            <section class="docs-section">
                <h2><span class="nyusatsu-verdict is-<?php echo notes_h($verdict); ?>"><?php echo notes_h(NYUSATSU_VERDICTS[$verdict]); ?></span> <span class="nyusatsu-count"><?php echo count($items); ?>自治体</span></h2>
                <?php if ($verdict === 'fushin' || $verdict === 'kininaru'): ?>
                    <ul class="notes-list">
                        <?php foreach ($items as $entry): ?>
                            <li>
                                <a href="/nyusatsu/<?php echo notes_h($entry['slug']); ?>/"><?php echo notes_h($entry['place']); ?></a>
                                <p><?php echo notes_h($entry['summary']); ?></p>
                                <?php if ($entry['chance'] !== ''): ?>
                                    <p class="notes-meta">
                                        <span>偶然でこうなる確率：<strong><?php echo notes_h($entry['chance']); ?></strong></span>
                                        <span>正常な入札での説明：<?php echo notes_h($entry['normal']); ?></span>
                                    </p>
                                <?php endif; ?>
                            </li>
                        <?php endforeach; ?>
                    </ul>
                <?php else: ?>
                    <ul class="nyusatsu-chips">
                        <?php foreach ($items as $entry): ?>
                            <li><a href="/nyusatsu/<?php echo notes_h($entry['slug']); ?>/"><?php echo notes_h($entry['place']); ?></a><?php if ($entry['cases'] > 0): ?> <span><?php echo number_format($entry['cases']); ?>件</span><?php endif; ?></li>
                        <?php endforeach; ?>
                    </ul>
                <?php endif; ?>
            </section>
        <?php endforeach; ?>

        <section class="docs-section" id="shirabekata">
            <h2>調べ方</h2>
            <p>入札が本当の競争なら、各社は相手の値段を知らずに、それぞれ値段を決めます。そのときに起こりにくい並びを、すべての自治体で同じように数えました。</p>
            <ul>
                <li><strong>落札した1社だけが予定価格以下で、ほかは全員超える。</strong>予定価格は、市が「これ以上は出さない」と決めた上限の額です。勝つ会社が決まっていて、ほかの会社がわざと高い値段を入れると、この形になります。</li>
                <li><strong>同じ2社だけが何度も同じ金額を出す。</strong>別々に計算していれば、1円まで同じになることはめったにありません。計算で出せる最低制限価格ちょうどの一致は除きました。</li>
                <li><strong>やり直しの入札でも1位が毎回同じ。</strong>全員が予定価格を超えると、その場でもう一度札を入れます。1位と2位の差が小さければ、ふつうは順位が入れ替わります。</li>
                <li><strong>最低制限価格と1円まで同じ札が続く。</strong>それより安いと失格になる線を、前もって知っていた疑いがあります。</li>
                <li><strong>毎年ある仕事を、いつも同じ顔ぶれで争っているのに、仕事ごとに勝つ会社が決まっている。</strong>会社どうしで仕事を分け合うと、この形になります。前の年にやった会社は仕事の中身が分かって有利なので、同じ会社が続くだけでは不審とみなしません。</li>
                <li><strong>落札額が、公表前の予定価格とほとんど同じ。</strong>上限の額を、落札する会社だけが知っていた疑いがあります。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>「偶然でこうなる確率」の意味</h2>
            <p>各社がばらばらに値段を決めているとしたら、同じくらい片寄った結果が出る確率です。<strong>「談合ではない確率」ではありません。</strong>確率がほぼ0%でも、談合ではない理由（値段を決めるもとの見積もりを出した会社が勝っている、など）で起きていることがあります。そのため、不審な点ごとに「正常な入札でも説明がつくか」を書いています。</p>
            <p>確率は、会社に有利になるよう大きめに計算しています。たくさんの組を調べれば、偶然に片寄った組も必ず混じります。そこで、調べた組の数を掛けて割り引いた値を載せています。</p>
        </section>

        <section class="docs-section">
            <h2>判定の分け方</h2>
            <p>1社しか札を入れなかった入札は、相談する相手がいないので、判定には使っていません。競争の無い仕事として、自治体ごとの頁に別の表で載せています。</p>
            <ul>
                <li><strong>不審な点あり</strong>：偶然で起こる確率が1%未満で、正常な入札だけでは説明しきれないもの</li>
                <li><strong>気になる点あり</strong>：偶然では起きにくいが、正常な入札でも説明がつく可能性があるもの。または、偶然の確率が1〜10%のもの</li>
                <li><strong>不審な点は見つからなかった</strong>：上のどれにも当たらなかったもの。談合が無かった証明ではありません</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>使ったデータ</h2>
            <p>
                <a href="https://nyusatsu.e-kanagawa.lg.jp/" target="_blank" rel="noopener">かながわ電子入札共同システム</a>、横浜市・川崎市の入札情報のサイト、逗子市・愛川町・真鶴町・山北町が公開している入札結果のPDFを使いました。
                結果の頁に札が載っていない入札は、添付された入札調書のPDFから読みました。画像だけのPDFは読めていません。
                随意契約（入札をしない契約）と企画の審査で選ぶ契約は除いています。水道企業団のほかの一部事務組合や広域連合の入札は、まだ調べていません。
                載っている期間は自治体によって違い、小さな町は1〜2年分しかないところがあります。予定価格を載せていない自治体では、調べられない項目があります。
            </p>
        </section>
<?php endif; ?>
    </main>

<?php echo site_render_footer(); ?>
</body>
</html>
