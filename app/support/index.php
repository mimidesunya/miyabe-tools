<?php
declare(strict_types=1);

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';

function support_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>サポート・お問い合わせ｜自治体マップ</title>
    <?php echo site_render_page_meta(
        'サポート・お問い合わせ｜自治体マップ',
        '自治体マップの使い方、不具合、掲載内容の修正、AI連携（MCP）についての問い合わせ窓口です。',
        '/support/'
    ); ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
</head>
<body>
<?php echo site_render_header(''); ?>

    <main id="main" class="docs-page">
        <section class="docs-hero">
            <h1>サポート・お問い合わせ</h1>
            <p>
                使い方、不具合、掲載内容の修正、AI連携（MCP）については、
                このページの窓口へお寄せください。
            </p>
        </section>

        <?php echo site_render_service_identity(); ?>

        <section class="docs-section">
            <h2>連絡方法</h2>
            <p>
                次のいずれかの方法でご連絡ください。
            </p>
            <ul>
                <li>
                    <a href="https://tatsuhiko.miya.be/contact.html" target="_blank" rel="noopener">お問い合わせフォーム</a>
                    （運営者サイト内）
                </li>
                <li>
                    <a href="https://x.com/K_JINKEN" target="_blank" rel="noopener">X（旧Twitter）@K_JINKEN</a>
                </li>
            </ul>
            <p>
                個人で運営しています。内容を読んだうえで順に返信しますが、
                返信までに日数をいただくことがあります。
            </p>
        </section>

        <section class="docs-section">
            <h2>不具合の報告</h2>
            <p>
                次の情報を添えていただくと、原因の特定が早まります。
            </p>
            <ul>
                <li>問題が起きたページのURL、または検索した語</li>
                <li>対象の自治体名と文書の種類（会議録か例規集か）</li>
                <li>期待した結果と、実際の結果</li>
                <li>発生日時</li>
                <li>AIから利用している場合は、AIの名前（ChatGPT、Claudeなど）と接続方法（プラグイン、コネクタなど）、AIに入力した質問</li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>よくある質問</h2>
            <h3>自分の自治体が見つからない</h3>
            <p>
                取得元のURLが不明な自治体や、対応していない形式で公開している自治体は表示されません。
                現在の状況は<a href="/status/">収集状況</a>のページで自治体ごとに確認できます。
            </p>
            <h3 id="boards-list">ポスター貼りツールで、使いたい自治体を選べない</h3>
            <p>
                ポスター貼りツールで記録を作れるのは、サイト管理者が掲示場の一覧を取り込んである自治体だけです。
                一覧にない自治体で利用する場合は、グループの管理者が上記の窓口から一覧の追加を依頼してください。
                依頼の際は、次の情報を添えてください。
            </p>
            <ul>
                <li>自治体名</li>
                <li>対象の選挙と、その時期</li>
                <li>選挙管理委員会が公表している掲示場の一覧のページの URL（分かる場合）</li>
            </ul>
            <p>
                一覧が公表されていない自治体や、一覧の形式によっては、追加できないことがあります。
                選挙の直前では間に合わない場合があるため、早めにご依頼ください。
                追加した自治体は、党派や団体を問わず、他のグループや共有の記録でも利用できます。
            </p>
            <h3>内容が古い、または取得元と違う</h3>
            <p>
                取得元を定期的に巡回しているため、更新が反映されるまでに時間がかかります。
                取り込みの失敗や文字の認識誤りにより、取得元と内容が異なる場合もあります。
                正確な内容が必要な場合は、検索結果に表示される原典のURLから元の文書を確認してください。
            </p>
            <h3>掲載の停止や内容の修正を依頼したい</h3>
            <p>
                取得元の権利者の方は、上記の窓口へご連絡ください。
                対象の文書のURLを添えていただければ、内容を確認のうえ対応します。
            </p>
            <h3>ChatGPTから利用したい</h3>
            <p>
                <a href="<?php echo SITE_CHATGPT_PLUGIN_URL; ?>" target="_blank" rel="noopener">プラグイン「日本自治体会議録例規集横断調査」</a>を追加すると利用できます。
                手順は<a href="/api-guide/">AIで調べる</a>のページにまとめています。
                会社や学校の契約で追加できない場合は、組織の管理者に確認してください。
            </p>
            <h3>ChatGPT以外のAIから利用したい</h3>
            <p>
                ClaudeなどのAIへの接続手順も、<a href="/api-guide/">AIで調べる</a>のページにまとめています。
                MCPサーバーのエンドポイントは <code>https://tools.miya.be/mcp</code> で、認証は不要です。
            </p>
            <h3>大量のデータを取得したい</h3>
            <p>
                当サイトと取得元のサーバーに負荷がかかるため、全件の一括取得はお控えください。
                研究や報道などで大量のデータが必要な場合は、目的を添えてご相談ください。
            </p>
        </section>

        <section class="docs-section">
            <h2>関連ページ</h2>
            <ul>
                <li><a href="/terms/">利用規約</a> — 利用の条件</li>
                <li><a href="/privacy/">プライバシーポリシー</a> — 個人情報の取り扱い</li>
                <li><a href="/status/">収集状況</a> — 自治体ごとの収集の進捗</li>
            </ul>
        </section>
    </main>

<?php echo site_render_footer(); ?>
</body>
</html>
