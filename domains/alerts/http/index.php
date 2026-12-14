<?php
declare(strict_types=1);

// 議会中継の新着通知の頁（ログインなし・検索に載せる）。購読はブラウザの台本（app/alerts/alerts.js）が API へ送る。
// 設計は doc/alerts.md。

require_once dirname(__DIR__, 3) . '/lib/site_assets.php';
require_once dirname(__DIR__) . '/php/alerts.php';

$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$municipalities = alerts_municipalities();
$publicKey = '';
try {
    $publicKey = alerts_vapid_keys()['public'];
} catch (Throwable $error) {
    error_log('[alerts] ' . $error->getMessage());
}
$ready = $publicKey !== '' && $municipalities !== [];

$title = '議会中継の新着通知｜自治体マップ';
$description = '選んだ自治体の議会中継の要約がそろった日の夕方に、スマホやパソコンへ通知を1つ送ります。登録やログインは要りません。メールアドレスや位置は預かりません。';
header('Cache-Control: public, max-age=300');
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo $h($title); ?></title>
    <?php echo site_render_page_meta($title, $description, '/alerts/'); ?>
    <?php echo site_render_favicon_links(); ?>
    <link rel="manifest" href="/alerts/manifest.webmanifest">
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo $h(site_asset_url('alerts/alerts.css')); ?>">
</head>
<body>
<?php echo site_render_header(''); ?>

    <main id="main" class="docs-page">
        <section class="docs-hero">
            <h1>議会中継の新着通知</h1>
            <p>
                選んだ自治体の議会中継の要約がそろった日の夕方に、スマホやパソコンへ通知を 1 つ送ります。
                押すと、その日の<a href="/gikai-live/">議会中継の書き起こしと要約</a>が開きます。登録やログインは要りません。
            </p>
        </section>

        <section class="docs-section alerts-panel" id="alerts"
                 data-vapid-key="<?php echo $h($publicKey); ?>" data-api="/alerts/api.php">
            <h2>通知を受け取る</h2>
<?php if (!$ready): ?>
            <p>いまは通知を受け付けていません。</p>
<?php else: ?>
            <label class="alerts-field">
                <span>自治体</span>
                <select id="alerts-municipality">
<?php foreach ($municipalities as $code => $council): ?>
                    <option value="<?php echo $h($code); ?>"><?php echo $h($council); ?></option>
<?php endforeach; ?>
                </select>
            </label>
            <div class="alerts-actions">
                <button class="button" type="button" id="alerts-subscribe" disabled>通知を受け取る</button>
                <button class="button-quiet" type="button" id="alerts-unsubscribe" hidden>通知を止める</button>
            </div>
            <p class="alerts-status" id="alerts-status" role="status" aria-live="polite">確かめています…</p>
            <noscript><p>通知を受け取るには、JavaScript を有効にしてください。</p></noscript>
            <p class="alerts-note">いま選べるのは、議会中継を録っている議会だけです。</p>
<?php endif; ?>
        </section>

        <section class="docs-section" id="iphone">
            <h2>iPhone・iPad で受け取るには</h2>
            <p>iPhone と iPad では、この頁をホーム画面に追加してから開いたときだけ通知を受け取れます（iOS 16.4 以降）。</p>
            <ol>
                <li>Safari でこの頁を開きます。</li>
                <li>下の共有ボタン（四角から上向きの矢印）を押し、「ホーム画面に追加」を選びます。</li>
                <li>ホーム画面にできた「議会の通知」を開き、「通知を受け取る」を押します。</li>
            </ol>
        </section>

        <section class="docs-section" id="trouble">
            <h2>通知が出ないとき</h2>
            <p>ブラウザで許可していても、端末の設定でブラウザの通知が止まっていると出ません。</p>
            <ul>
                <li>Windows: 設定 → システム → 通知 で、使っているブラウザ（Google Chrome など）をオンにします。「応答不可」がオンだと、通知は通知センターに入るだけになります。</li>
                <li>Mac: システム設定 → 通知 で、使っているブラウザの通知を許可します。</li>
                <li>Android: 設定 → アプリ → 使っているブラウザ → 通知 をオンにします。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>通知の中身</h2>
            <ul>
                <li>送るのは、議会中継の要約がそろった日の夕方に 1 回だけです。中継が無い日は送りません。</li>
                <li>中身は会議の名前と要約の見出しだけです。運営者からのお知らせは送りません。</li>
                <li>要約は AI による機械の書き起こしと要約で、誤りを含みます。正確な内容は議会の会議録や録画中継で確かめてください。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>預かる情報と止め方</h2>
            <ul>
                <li>預かるのは、ブラウザごとの通知の宛先（プッシュ通知の窓口の URL）と、選んだ自治体と、日時だけです。</li>
                <li>メールアドレス、名前、位置は預かりません。</li>
                <li>止めるには、この頁で「通知を止める」を押すか、ブラウザや端末の設定でこのサイトの通知を止めてください。止めた宛先は消します。</li>
                <li>くわしくは<a href="/privacy/#alerts">プライバシーポリシー</a>を読んでください。</li>
            </ul>
        </section>
    </main>

<?php echo site_render_footer(); ?>
<?php if ($ready): ?>
<script src="<?php echo $h(site_asset_url('alerts/alerts.js')); ?>" defer></script>
<?php endif; ?>
</body>
</html>
