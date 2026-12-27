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
$description = '選択した自治体の議会中継の要約が完成した日の夕方に、スマホやパソコンへ通知を1件お送りします。登録やログインは不要です。メールアドレスや位置情報は取得しません。';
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
                選択した自治体の議会中継の要約が完成した日の夕方に、スマホやパソコンへ通知を 1 件お送りします。
                通知を開くと、その日の<a href="/gikai-live/">議会中継の書き起こしと要約</a>を表示します。登録やログインは不要です。
            </p>
        </section>

        <section class="docs-section alerts-panel" id="alerts"
                 data-vapid-key="<?php echo $h($publicKey); ?>" data-api="/alerts/api.php">
            <h2>通知を受け取る</h2>
<?php if (!$ready): ?>
            <p>現在、通知の登録を受け付けていません。</p>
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
                <button class="button-quiet" type="button" id="alerts-unsubscribe" hidden>通知を停止</button>
            </div>
            <p class="alerts-status" id="alerts-status" role="status" aria-live="polite">確認中です…</p>
            <noscript><p>通知を受け取るには、JavaScript を有効にしてください。</p></noscript>
            <p class="alerts-note">選択できるのは、議会中継の書き起こしに対応している議会のみです。</p>
<?php endif; ?>
        </section>

        <section class="docs-section" id="iphone">
            <h2>iPhone・iPad で受け取るには</h2>
            <p>iPhone と iPad では、このページをホーム画面に追加し、そこから開いた場合に限り通知を受け取れます（iOS 16.4 以降）。</p>
            <ol>
                <li>Safari でこのページを開きます。</li>
                <li>下の共有ボタン（四角から上向きの矢印）を押し、「ホーム画面に追加」を選びます。</li>
                <li>ホーム画面に追加された「議会の通知」を開き、「通知を受け取る」を押します。</li>
            </ol>
        </section>

        <section class="docs-section" id="trouble">
            <h2>通知が表示されない場合</h2>
            <p>ブラウザで許可していても、端末の設定でブラウザの通知がオフの場合は表示されません。</p>
            <ul>
                <li>Windows: 設定 → システム → 通知 で、使用中のブラウザ（Google Chrome など）をオンにします。「応答不可」がオンの場合、通知は通知センターにのみ届きます。</li>
                <li>Mac: システム設定 → 通知 で、使用中のブラウザの通知を許可します。</li>
                <li>Android: 設定 → アプリ → 使用中のブラウザ → 通知 をオンにします。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>通知の内容</h2>
            <ul>
                <li>議会中継の要約が完成した日の夕方に 1 回送信します。中継がない日は送信しません。</li>
                <li>内容は会議名と要約の見出しのみです。運営者からのお知らせは送信しません。</li>
                <li>要約は AI が自動で作成したもので、誤りを含みます。正確な内容は議会の会議録や録画中継で確認してください。</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>取得する情報と停止の方法</h2>
            <ul>
                <li>取得するのは、ブラウザごとの通知の宛先（プッシュ通知サービスの URL）、選択した自治体、日時のみです。</li>
                <li>メールアドレス、名前、位置情報は取得しません。</li>
                <li>停止するには、このページで「通知を停止」を押すか、ブラウザや端末の設定でこのサイトの通知をオフにしてください。停止した宛先は削除します。</li>
                <li>詳しくは<a href="/privacy/#alerts">プライバシーポリシー</a>をご覧ください。</li>
            </ul>
        </section>
    </main>

<?php echo site_render_footer(); ?>
<?php if ($ready): ?>
<script src="<?php echo $h(site_asset_url('alerts/alerts.js')); ?>" defer></script>
<?php endif; ?>
</body>
</html>
