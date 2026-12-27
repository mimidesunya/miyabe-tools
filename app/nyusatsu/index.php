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
    $description = '神奈川県と県内の市町村が公開している入札結果を共通の基準で調べ、談合や価格の漏えいが疑われる傾向がないかを自治体ごとにまとめています。';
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
                <span><?php echo notes_h(notes_format_date($item['date'])); ?>の調査結果</span>
                <?php if ($item['municipality'] !== ''): ?>
                    <a href="/search/?slug=<?php echo rawurlencode($item['municipality']); ?>"><?php echo notes_h($item['place']); ?>の会議録・条例</a>
                <?php endif; ?>
                <?php if ($item['draft']): ?>
                    <span class="notes-draft">下書き（管理者のみ閲覧可）</span>
                <?php endif; ?>
            </p>
        </header>

        <article class="notes-body nyusatsu-body">
<?php echo notes_render_markdown($item['body']); ?>
        </article>

        <section class="docs-section notes-about">
            <h2>読むときの注意</h2>
            <p>
                公開されている入札結果だけを使った分析で、会社同士が話し合った証拠は含まれていません。
                会社や役所への取材もしていません。不審な点があっても、談合や不正があったと断定するものではありません。
                また、不審な点が見つからなくても、談合がなかった証明にはなりません。
            </p>
            <p>
                <a href="/nyusatsu/#shirabekata">調査方法と「偶然に起こる確率」の意味</a>は、一覧ページで説明しています。
                誤りにお気づきの場合は、<a href="/support/">お問い合わせ</a>からお知らせください。確認のうえ修正します。
            </p>
        </section>
<?php elseif ($slug !== ''): ?>
        <section class="docs-hero">
            <h1>見つかりません</h1>
            <p>この自治体の分析はありません。<a href="/nyusatsu/">入札の分析の一覧</a>をご覧ください。</p>
        </section>
<?php else: ?>
        <section class="docs-hero">
            <h1>神奈川県内の自治体の入札の分析</h1>
            <p>
                神奈川県と県内の市町村が公開している入札結果を収集し、談合や価格の漏えいが疑われる傾向がないかを共通の基準で調べました。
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
                                        <span>偶然に起こる確率：<strong><?php echo notes_h($entry['chance']); ?></strong></span>
                                        <span>正常な入札として説明できるか：<?php echo notes_h($entry['normal']); ?></span>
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
            <h2>調査方法</h2>
            <p>競争が成立している入札では、各社は他社の金額を知らずに入札額を決めます。その場合に起こりにくい次の傾向を、すべての自治体で同じ方法で集計しました。</p>
            <ul>
                <li><strong>落札した1社だけが予定価格以下で、他社はすべて超える。</strong>予定価格は、自治体が決める契約金額の上限です。落札する会社が事前に決まっていて、他社が意図的に高い金額で応札すると、この結果になります。</li>
                <li><strong>同じ2社だけが何度も同じ金額で応札する。</strong>個別に積算していれば、1円まで同じになることはほとんどありません。計算で求められる最低制限価格での一致は除きました。</li>
                <li><strong>再度入札でも1位が毎回同じ。</strong>全社が予定価格を超えると、その場で再度入札を行います。1位と2位の差が小さければ、通常は順位が入れ替わることがあります。</li>
                <li><strong>最低制限価格と1円まで同じ応札が続く。</strong>下回ると失格になる金額を、事前に知っていた疑いがあります。</li>
                <li><strong>毎年行われる業務で、参加する会社はいつも同じなのに、業務ごとに落札する会社が決まっている。</strong>会社同士で業務を分け合うと、この結果になります。前年の受注者は業務内容を把握していて有利なため、同じ会社が続くだけでは不審とみなしません。</li>
                <li><strong>落札額が、公表前の予定価格とほぼ同額。</strong>落札した会社だけが上限額を知っていた疑いがあります。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>「偶然に起こる確率」の意味</h2>
            <p>各社が個別に入札額を決めていると仮定した場合に、同程度に偏った結果が出る確率です。<strong>「談合ではない確率」ではありません。</strong>確率がほぼ0%でも、談合以外の理由（予定価格の根拠となる見積もりを提出した会社が落札している場合など）で起きていることがあります。そのため、不審な点ごとに「正常な入札として説明できるか」を記載しています。</p>
            <p>確率は、会社に有利になるよう大きめに計算しています。調べる組が多いほど、偶然に偏った組も含まれやすくなるため、調べた組の数を掛けて補正した値を掲載しています。</p>
        </section>

        <section class="docs-section">
            <h2>判定の基準</h2>
            <p>1社だけが応札した入札は、相談する相手がいないため、判定には使っていません。競争のない業務として、自治体ごとのページに別の表で掲載しています。</p>
            <ul>
                <li><strong>不審な点あり</strong>：偶然に起こる確率が1%未満で、正常な入札としては十分に説明できないもの</li>
                <li><strong>気になる点あり</strong>：偶然には起こりにくいが、正常な入札として説明できる可能性があるもの。または、偶然に起こる確率が1〜10%のもの</li>
                <li><strong>不審な点は見つからなかった</strong>：上のいずれにも該当しないもの。談合がなかった証明ではありません</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>使用したデータ</h2>
            <p>
                <a href="https://nyusatsu.e-kanagawa.lg.jp/" target="_blank" rel="noopener">かながわ電子入札共同システム</a>、横浜市・川崎市の入札情報サイト、逗子市・愛川町・真鶴町・山北町が公開している入札結果のPDFを使いました。
                結果のページに各社の入札額が掲載されていない入札は、添付された入札調書のPDFから読み取りました。画像だけのPDFは読み取れていません。
                随意契約（入札をしない契約）と、企画の審査で選ぶ契約は除いています。水道企業団以外の一部事務組合や広域連合の入札は調査していません。
                掲載期間は自治体によって異なり、小規模な町では1〜2年分しかない場合があります。予定価格を公開していない自治体では、調べられない項目があります。
            </p>
        </section>
<?php endif; ?>
    </main>

<?php echo site_render_footer(); ?>
</body>
</html>
