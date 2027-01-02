<?php
declare(strict_types=1);

// 入札の分析。/nyusatsu/ は全国の入口、/nyusatsu/tokyo/ などは都道府県の一覧、/nyusatsu/<名前>/ は 1 自治体
// （どちらも nginx が index.php?slug= へ書き換える）。
// 頁の元は lib/nyusatsu/<名前>.md。決まりは doc/nyusatsu.md。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'nyusatsu.php';

// 管理者には下書きも出す。応答の頭（控えに残さない）を本文より先に送るため、ここで決める。
notes_show_drafts();

$slug = is_string($_GET['slug'] ?? null) ? (string)$_GET['slug'] : '';
$prefName = NYUSATSU_PREF_SLUGS[$slug] ?? '';
$item = $slug !== '' && $prefName === '' ? nyusatsu_load($slug) : null;
$notFound = $slug !== '' && $prefName === '' && $item === null;
$prefs = $item === null && !$notFound ? nyusatsu_by_prefecture($prefName) : [];
// 表の行の id（#p44 など）。都道府県ごとのページに分ける前のリンクが、その都道府県の行で止まるように残す
$prefCodes = array_flip(municipality_prefecture_names());
$regions = nyusatsu_prefs_by_region($prefName !== '' ? array_values(NYUSATSU_PREF_SLUGS) : array_keys($prefs));
$prefSummary = '';
if ($prefName !== '') {
    $groups = $prefs[$prefName] ?? [];
    $counts = [];
    foreach ($groups as $verdict => $items) {
        $counts[] = '「' . NYUSATSU_VERDICTS[$verdict] . '」が' . count($items);
    }
    $prefSummary = $groups === []
        ? $prefName . '内の自治体の分析は、まだありません。'
        : $prefName . '内の' . array_sum(array_map('count', $groups)) . '自治体の入札結果を調べました。' . implode('、', $counts) . '自治体です。';
}

if ($notFound) {
    http_response_code(404);
}

if ($item !== null) {
    $pageTitle = $item['title'] . '｜自治体マップ';
    $description = $item['summary'] !== '' ? $item['summary'] : $item['title'];
    $canonical = '/nyusatsu/' . $item['slug'] . '/';
} elseif ($prefName !== '') {
    $pageTitle = $prefName . '内の自治体の入札の分析｜自治体マップ';
    $description = $prefSummary . '談合や価格の漏えいが疑われる傾向がないかを、自治体ごとにまとめています。';
    $canonical = nyusatsu_pref_url($prefName);
} elseif ($slug !== '') {
    $pageTitle = '見つかりません｜入札の分析｜自治体マップ';
    $description = 'この自治体の入札の分析は見つかりません。';
    $canonical = '/nyusatsu/';
} else {
    $pageTitle = '自治体の入札の分析｜自治体マップ';
    $description = '都道府県と市区町村が公開している入札結果を共通の基準で調べ、談合や価格の漏えいが疑われる傾向がないかを自治体ごとにまとめています。';
    $canonical = '/nyusatsu/';
}
$hasDraft = ($item !== null && $item['draft']);
foreach ($prefs as $groups) {
    foreach ($groups as $items) {
        foreach ($items as $entry) {
            $hasDraft = $hasDraft || $entry['draft'];
        }
    }
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo notes_h($pageTitle); ?></title>
    <?php echo site_render_page_meta($pageTitle, $description, $canonical); ?>
    <?php if ($notFound || $hasDraft): ?>
    <meta name="robots" content="noindex">
    <?php endif; ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
</head>
<body>
<?php echo site_render_header(''); ?>

    <main id="main" class="docs-page notes-page nyusatsu-page">
<?php if ($item !== null): ?>
        <p class="notes-crumb"><a href="/nyusatsu/">入札の分析</a><?php if (nyusatsu_pref_url($item['pref']) !== ''): ?> › <a href="<?php echo nyusatsu_pref_url($item['pref']); ?>"><?php echo notes_h($item['pref']); ?></a><?php endif; ?></p>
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
<?php elseif ($prefName !== ''): ?>
        <p class="notes-crumb"><a href="/nyusatsu/">入札の分析</a></p>
        <section class="docs-hero">
            <h1><?php echo notes_h($prefName); ?>内の自治体の入札の分析</h1>
            <p>
                <?php echo notes_h($prefSummary); ?>
                自治体名を選ぶと、根拠となる件数や、正常な入札として説明できるかどうかを確認できます。
            </p>
        </section>

        <?php foreach ($prefs[$prefName] ?? [] as $verdict => $items): ?>
        <section class="docs-section" id="<?php echo notes_h($verdict); ?>">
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

        <?php if (isset(NYUSATSU_MISSING[$prefName])): ?>
        <section class="docs-section" id="nai">
            <h2>ページのない自治体 <span class="nyusatsu-count"><?php echo count(array_merge(...array_column(NYUSATSU_MISSING[$prefName], 'places'))); ?>自治体</span></h2>
            <ul>
                <?php foreach (NYUSATSU_MISSING[$prefName] as $row): ?>
                <li><strong><?php echo notes_h($row['reason']); ?></strong>：<?php echo notes_h(implode('、', $row['places'])); ?></li>
                <?php endforeach; ?>
            </ul>
            <p>入札結果が公開されているページをご存じの場合は、<a href="/support/">お問い合わせ</a>からお知らせください。</p>
        </section>
        <?php endif; ?>

        <section class="docs-section notes-about">
            <h2>読むときの注意</h2>
            <p>
                公開されている入札結果だけを使った分析です。不審な点があっても、談合や不正があったと断定するものではありません。
                不審な点が見つからなくても、談合がなかった証明にはなりません。
                <a href="/nyusatsu/#shirabekata">調査方法と判定の基準</a>は、全国の一覧ページで説明しています。
            </p>
        </section>

        <nav class="docs-section" aria-label="ほかの都道府県">
            <h2>ほかの都道府県</h2>
            <?php foreach ($regions as $region => $regionPrefs): ?>
            <?php if (!in_array($prefName, $regionPrefs, true)) { continue; } ?>
            <ul class="nyusatsu-chips">
                <?php foreach (array_diff($regionPrefs, [$prefName]) as $pref): ?>
                <li><a href="<?php echo nyusatsu_pref_url($pref); ?>"><?php echo notes_h($pref); ?></a></li>
                <?php endforeach; ?>
                <li><a href="/nyusatsu/#ichiran">全国の都道府県</a></li>
            </ul>
            <?php endforeach; ?>
        </nav>
<?php elseif ($slug !== ''): ?>
        <section class="docs-hero">
            <h1>見つかりません</h1>
            <p>この自治体の分析はありません。<a href="/nyusatsu/">入札の分析の一覧</a>をご覧ください。</p>
        </section>
<?php else: ?>
        <section class="docs-hero">
            <h1>自治体の入札の分析</h1>
            <p>
                都道府県と市区町村が公開している入札結果を収集し、談合や価格の漏えいが疑われる傾向がないかを共通の基準で調べました。
                不審な点がある自治体については、根拠となる件数や、正常な入札として説明できるかどうかも掲載しています。
            </p>
        </section>

        <?php if ($prefs === []): ?>
            <p class="notes-empty">まだありません。</p>
        <?php else: ?>
        <section class="docs-section" id="ichiran">
            <h2>都道府県から探す</h2>
            <p>都道府県名を選ぶと、都道府県と市区町村の結果を一覧できます。数字は自治体の数です。</p>
            <ul class="nyusatsu-chips nyusatsu-regions" aria-label="地方">
                <?php foreach (array_keys($regions) as $i => $region): ?>
                    <li><a href="#chiho-<?php echo $i + 1; ?>"><?php echo notes_h($region); ?></a></li>
                <?php endforeach; ?>
            </ul>
            <div class="notes-body nyusatsu-summary">
                <table>
                    <thead><tr><th>都道府県</th><?php foreach (NYUSATSU_VERDICT_SHORT as $label): ?><th><?php echo $label; ?></th><?php endforeach; ?></tr></thead>
                    <?php foreach (array_keys($regions) as $i => $region): ?>
                    <tbody id="chiho-<?php echo $i + 1; ?>">
                        <?php if (count($regions[$region]) > 1): ?>
                        <tr class="nyusatsu-region"><th scope="rowgroup"><?php echo notes_h($region); ?></th><?php foreach (array_keys(NYUSATSU_VERDICTS) as $verdict): ?><td><?php echo array_sum(array_map(static fn(string $pref): int => count($prefs[$pref][$verdict] ?? []), $regions[$region])); ?></td><?php endforeach; ?></tr>
                        <?php endif; ?>
                        <?php foreach ($regions[$region] as $pref): ?>
                        <tr id="p<?php echo $prefCodes[$pref]; ?>"><td><a href="<?php echo nyusatsu_pref_url($pref); ?>"><?php echo notes_h($pref); ?></a></td><?php foreach (array_keys(NYUSATSU_VERDICTS) as $verdict): ?><td><?php echo count($prefs[$pref][$verdict] ?? []); ?></td><?php endforeach; ?></tr>
                        <?php endforeach; ?>
                    </tbody>
                    <?php endforeach; ?>
                </table>
            </div>
            <?php foreach (['fushin', 'kininaru'] as $verdict): ?>
            <?php $total = array_sum(array_map(static fn(array $groups): int => count($groups[$verdict] ?? []), $prefs)); ?>
            <?php if ($total === 0) { continue; } ?>
            <details class="docs-details">
                <summary>全国の「<?php echo notes_h(NYUSATSU_VERDICTS[$verdict]); ?>」の自治体（<?php echo $total; ?>）</summary>
                <div class="docs-details-body">
                    <?php foreach ($prefs as $pref => $groups): ?>
                    <?php if (!isset($groups[$verdict])) { continue; } ?>
                    <div class="nyusatsu-zenkoku">
                        <strong><?php echo notes_h($pref); ?></strong>
                        <ul class="nyusatsu-chips">
                            <?php foreach ($groups[$verdict] as $entry): ?>
                            <li><a href="/nyusatsu/<?php echo notes_h($entry['slug']); ?>/"><?php echo notes_h($entry['place']); ?></a></li>
                            <?php endforeach; ?>
                        </ul>
                    </div>
                    <?php endforeach; ?>
                </div>
            </details>
            <?php endforeach; ?>
        </section>
        <?php endif; ?>

        <section class="docs-section" id="nai">
            <h2>まだ調べられていない自治体</h2>
            <p>
                ページのない自治体とその理由は、都道府県ごとのページの最後にまとめています。
                各自治体の公式サイトは、2026年12月にプログラムで確認しました。見落としがあるかもしれません。
                入札結果が公開されているページをご存じの場合は、<a href="/support/">お問い合わせ</a>からお知らせください。
            </p>
            <p>次の県と区市町村は、公式サイトに各社の応札額まで掲載している自治体だけを調べています。</p>
            <ul>
                <li><strong>岩手県・滋賀県・佐賀県</strong>：入札情報サービスから入札結果を収集しているが、各社の応札額がまだそろっていない</li>
                <li><strong>東京都内の区市町村</strong>：電子調達サービスの入札結果に、落札した会社の金額しか掲載されていない</li>
            </ul>
            <p>茨城県と県内の市町村の共同の入札情報サービスには、予定価格も最低制限価格も掲載されていません。公式サイトの資料でも予定価格が分からない自治体は、予定価格がなくても調べられる項目だけを調べています。</p>
        </section>

        <section class="docs-section" id="shirabekata">
            <h2>調査方法</h2>
            <p>競争が成立している入札では、各社は他社の金額を知らずに入札額を決めます。その場合に起こりにくい次の傾向を、すべての自治体で同じ方法で集計しました。</p>
            <ul>
                <li><strong>落札した1社だけが予定価格以下で、他社はすべて超える。</strong>予定価格は、自治体が決める契約金額の上限です。落札する会社が事前に決まっていて、他社が意図的に高い金額で応札すると、この結果になります。</li>
                <li><strong>落札した1社だけが、予定価格の一定の割合以下で応札する。</strong>予定価格が事前に公表される自治体では、予定価格を超える応札はほとんどありません。そこで、予定価格の90%から100%までの9段階を境目として、境目以下で応札したのが1社だけの入札を数えました（神奈川県以外）。各社のふだんの金額の傾向は差し引いています。</li>
                <li><strong>同じ2社だけが何度も同じ金額で応札する。</strong>個別に積算していれば、1円まで同じになることはほとんどありません。計算で求められる最低制限価格での一致は除きました。最低制限価格を公開していない自治体では除けないため、その旨を記載しています。</li>
                <li><strong>参加した会社の応札額が、重ならずに等間隔に並ぶ。</strong>他社の金額を知らなければ、金額が近い会社どうしの間隔はばらばらになります。7社以上が近い金額で応札した入札を対象に、隣り合う間隔のそろい方を計算し、偶然なら多くても100件に1件しかないほどそろった入札を数えました。予定価格が分からない入札では、応札額の中央値をもとに、金額が近いかどうかを決めています。最低制限価格の計算に使う係数の刻みに、各社が合わせて応札した場合も含めて計算しています。神奈川県も同じ方法で調べましたが、該当する自治体はありませんでした。</li>
                <li><strong>ある日を境に、落札した1社だけが低い金額で応札する入札が、一斉に始まる、またはなくなる。</strong>各社の費用や受注の希望が、同じ日に一斉に変わることは考えにくいためです。最低制限価格の変更で説明できるものは除きました（神奈川県以外）。</li>
                <li><strong>再度入札でも1位が毎回同じ。</strong>全社が予定価格を超えると、その場で再度入札を行います。1位と2位の差が小さければ、通常は順位が入れ替わることがあります。</li>
                <li><strong>最低制限価格と1円まで同じ応札が続く。</strong>下回ると失格になる金額を、事前に知っていた疑いがあります。</li>
                <li><strong>毎年行われる業務で、参加する会社はいつも同じなのに、業務ごとに落札する会社が決まっている。</strong>会社同士で業務を分け合うと、この結果になります。前年の受注者は業務内容を把握していて有利なため、同じ会社が続くだけでは不審とみなしません。</li>
                <li><strong>毎年行われる業務で、1位の会社だけが翌年も入れ替わらない。</strong>1位と2位の差が小さい業務では、翌年に順位が入れ替わることがあります。2位と3位は入れ替わるのに1位だけが変わらない場合、落札する会社が決まっている可能性があります（神奈川県以外）。</li>
                <li><strong>落札額が、公表前の予定価格とほぼ同額。</strong>落札した会社だけが上限額を知っていた疑いがあります（神奈川県のみ）。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>「偶然に起こる確率」の意味</h2>
            <p>各社が個別に入札額を決めていると仮定した場合に、同程度に偏った結果が出る確率です。<strong>「談合ではない確率」ではありません。</strong>確率がほぼ0%でも、談合以外の理由（予定価格の根拠となる見積もりを提出した会社が落札している場合など）で起きていることがあります。そのため、不審な点ごとに「正常な入札として説明できるか」を記載しています。</p>
            <p>確率は、会社に有利になるよう大きめに計算しています。同じ日に行われた入札は互いに似やすいため、1件にまとめて計算しました。調べる組が多いほど、偶然に偏った組も含まれやすくなるため、調べた組の数を掛けて補正した値を掲載しています。</p>
            <p>1日に何件もの入札をまとめて行う自治体では、1件にまとめると偏りを見落とします。そのため、2026年12月30日からは、各社がその日に低い金額で応札した件数は変えずに、どの入札で応札したかだけを無作為に入れ替える計算も行っています。2つの計算のうち小さいほうの確率を2倍にして使います（神奈川県以外）。この計算を加え、調べた自治体も増えたため、先に公開していた30自治体の判定が変わりました。</p>
        </section>

        <section class="docs-section" id="teisei">
            <h2>判定の訂正（2026年12月31日）</h2>
            <h3>予定価格の読み違い</h3>
            <p>公式サイトの資料を使ったページのうち42自治体で、入札の5%以上に予定価格の読み違いがありました。多くは、税込みの予定価格を、税抜きの応札額と比べていたものです。正しい金額で調べ直し、北海道登別市を「不審な点あり」、福島県富岡町と東京都日の出町を「気になる点あり」に訂正しました。以前は、いずれも「不審な点は見つからなかった」と掲載していました。青森県大間町は、予定価格の分かる入札が30件に届かなくなったため、「データ不足のため判定なし」に変えました。</p>
            <p>福岡県太宰府市のページでは、契約金額を予定価格と読み違えていました。「委託・物品などで、予定価格の93%以下で応札したのが落札した1社だけ」という記述は誤りだったため、削除しました。工事の再度入札に関する記述は変わらず、判定は「気になる点あり」のままです。</p>
            <h3>応札額が等間隔に並ぶ入札の見落とし</h3>
            <p>大阪市・吹田市・枚方市・東大阪市のページに「不審な点は見つからなかった」と掲載していましたが、誤りでした。以前の方法では、同じ金額の応札が何組もある入札を除いていたため、数十社が参加する入札で応札額が等間隔に並んでいることを見落としていました。調査方法を改めて全国を調べ直し、大阪市・吹田市・枚方市を「不審な点あり」、東大阪市を「気になる点あり」に訂正しました。</p>
            <p>埼玉県・千葉県・富山県・福井県・静岡県・岡山県・愛媛県・大分県・熊本県・群馬県などのページには、この傾向を「調べられない」と書いていましたが、誤りでした。調べ直した結果、岡山県浅口市を「気になる点あり」に訂正し、福井県福井市のページに土木一式工事についての記述を加えました。</p>
            <h3>資料と調べた自治体が増えたことによる変更</h3>
            <p>公式サイトから読み取れる資料が増えたため、次の自治体の判定が変わりました。</p>
            <ul>
                <li><strong>「不審な点あり」に変更</strong>：青森県五戸町、茨城県つくばみらい市・八千代町、徳島県鳴門市</li>
                <li><strong>「気になる点あり」に変更</strong>：岩手県軽米町、埼玉県坂戸市・美里町、岐阜県中津川市、愛知県津島市、鳥取県湯梨浜町</li>
            </ul>
            <p>黒部市・羽島市・菊川市・国東市・筑西市・羽咋市は、「気になる点あり」から「不審な点は見つからなかった」に変わりました。調べた自治体が増え、偶然に起こる確率の補正が大きくなったためです。</p>
            <p>東京都中央区・世田谷区、北海道南幌町、宮城県大和町、栃木県上三川町は、資料を正しく読み取れていないと判断したため、ページを取り下げました。</p>
        </section>

        <section class="docs-section">
            <h2>判定の基準</h2>
            <p>1社だけが応札した入札は、相談する相手がいないため、判定には使っていません。競争のない業務として、自治体ごとのページに別の表で掲載しています。</p>
            <ul>
                <li><strong>不審な点あり</strong>：偶然に起こる確率が1%未満で、正常な入札としては十分に説明できないもの</li>
                <li><strong>気になる点あり</strong>：偶然には起こりにくいが、正常な入札として説明できる可能性があるもの。または、偶然に起こる確率が1〜10%のもの。落札した1社だけが予定価格以下だった傾向は、その会社の見積もりをもとに予定価格を決めた場合にも起こるため、予定価格を事前に公表していない自治体では、確率が低くてもここに分類しています（神奈川県以外）。応札額が等間隔に並ぶ入札は、調べた入札の20%以上で、10件以上ある場合だけを「不審な点あり」とし、それより少ない場合はここに分類しています</li>
                <li><strong>不審な点は見つからなかった</strong>：上のいずれにも該当しないもの。談合がなかった証明ではありません</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>使用したデータ</h2>
            <p>
                各都道府県の電子入札システムや入札情報サービスなどで公開されている入札結果を使いました。
                神奈川県では、<a href="https://nyusatsu.e-kanagawa.lg.jp/" target="_blank" rel="noopener">かながわ電子入札共同システム</a>、横浜市・川崎市の入札情報サイト、逗子市・愛川町・真鶴町・山北町が公開しているPDFを使っています。
                千葉県の柏市は、<a href="https://www.city.kashiwa.lg.jp/jigyosha/tender_contract/nyusatsujoho/hyojiyou/kekka.html" target="_blank" rel="noopener">市の入札結果のページ</a>を使っています。
            </p>
            <p>
                共同の入札情報サービスなどに各社の応札額が掲載されていない市区町村などでは、公式サイトのPDF・Excel・ウェブページを使いました。
                プログラムで読み取っているため、読み取りの誤りが残っている可能性があります。画像だけのPDFは文字認識（OCR）で読み取り、会社名や金額に読めないところがある入札は除いています。
                予定価格が税込みで書かれている資料では、税抜きに直してから応札額と比べています。税込みか税抜きかが書かれていない資料では、落札額の分布から判断しました。
                落札した会社が書かれていない資料では、最も低い金額の会社を落札した会社とみなし、その件数を自治体のページに記載しています。
            </p>
            <p>
                随意契約（入札をしない契約）と、企画の審査で選ぶ契約は除いています。一部事務組合や広域連合の入札は、一部を除いて調査していません。
                掲載期間は自治体によって異なり、1〜2年分しかない場合があります。
            </p>
        </section>
<?php endif; ?>
    </main>

<?php echo site_render_footer(); ?>
</body>
</html>
