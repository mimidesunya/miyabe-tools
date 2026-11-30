<?php
declare(strict_types=1);

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';

function privacy_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>プライバシーポリシー｜自治体マップ</title>
    <?php echo site_render_page_meta(
        'プライバシーポリシー｜自治体マップ',
        '自治体マップと、その検索機能をAI（MCP）やAPIから利用する場合の個人情報の取り扱いについて説明します。',
        '/privacy/'
    ); ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
</head>
<body>
<?php echo site_render_header(''); ?>

    <main id="main" class="docs-page">
        <section class="docs-hero">
            <h1>プライバシーポリシー</h1>
            <p>
                このページは、「自治体マップ」と、その検索APIをAIやGPTから利用する場合の
                個人情報の取り扱いについて説明するものです。
            </p>
            <p>制定日: 2026年5月18日<br>改定日: 2026年10月1日（保存期間、提供先、利用者が選べることを追記）<br>改定日: 2026年11月30日（行政文書の受付で預かる情報を追記）</p>
        </section>

        <?php echo site_render_service_identity(); ?>

        <section class="docs-section">
            <h2>取得する情報</h2>
            <p>
                本サイトは、行政文書の受付（次の項）を除き、利用者の氏名、メールアドレス、住所、電話番号など、利用者を直接識別する情報の入力を求めていません。
                アカウント登録、ログイン、問い合わせフォーム、決済機能も設けていません。
            </p>
            <p>
                検索APIでは、利用者が指定した検索語、検索対象、都道府県、自治体、ページ番号などのリクエスト内容を、
                検索結果を返すために処理します。
                同じ検索語を速く処理するため、検索語の解析結果を、利用者とは結び付けない形で一時的に保存することがあります
                （おおむね1日で削除します）。
            </p>
        </section>

        <section class="docs-section" id="gyosei-submit">
            <h2>行政文書の受付で預かる情報</h2>
            <p>
                <a href="/gyosei/submit/">行政文書を送る</a>のページでは、送られたファイルと、機関・件名・手に入れた経路と日・説明など、
                書いていただいた内容を預かります。名前と連絡先のメールアドレスは任意で、書いていただいたときだけ預かります。
            </p>
            <p>
                1日に送れる数を絞るため、送った方のIPアドレスを元に戻せない形（鍵をかけたハッシュ）に変えて、受付と一緒に記録します。
                受付の記録にIPアドレスそのものは残しません（アクセスログには、上のとおり残ります）。
            </p>
            <p>
                預かった情報は、文書を公開するかどうかを確かめるため（個人の情報、黒塗りの漏れ、送った方が分かる書き込みが無いか）と、
                内容について問い合わせるためだけに使います。届いたことは運営者あてのメールで知らせます（ファイルは付けません）。
                名前・連絡先・説明は公開しません。公開するのは、確かめて公開してよいと判断した文書だけです。
            </p>
            <p>
                受付の置き場からは、公開するかどうかを決めたあとに消します。公開した文書と、名前・連絡先などの記録は、
                運営者の手元で公開せずに保管します。
            </p>
        </section>

        <section class="docs-section">
            <h2>アクセスログ</h2>
            <p>
                サーバーの運用のため、アクセス日時、IPアドレス、リクエストURL（検索語を含む場合があります）、
                参照元、User-Agent、応答ステータスをアクセスログに記録します。
                障害が起きたときのエラー記録にも、IPアドレスやリクエストURLが含まれることがあります。
            </p>
            <p>
                これらは障害対応、不正アクセス対策、負荷対策、サービス改善のためだけに利用し、
                広告や、利用者ごとの行動の追跡・分析には使いません。
            </p>
        </section>

        <section class="docs-section">
            <h2>保存期間</h2>
            <p>
                アクセスログとエラー記録は、記録から30日以内に自動的に削除します。
                利用者ごとの検索履歴を、これとは別に保存することはありません。
            </p>
        </section>

        <section class="docs-section">
            <h2>Cookieと外部トラッキング</h2>
            <p>
                現在、検索ページおよび検索APIでは、広告配信、行動追跡、第三者解析のためのCookieやトラッキングタグを使用していません。
            </p>
        </section>

        <section class="docs-section">
            <h2>公開情報の取り扱い</h2>
            <p>
                本サイトとAPIは、自治体などが公開している会議録、例規集、関連情報を検索しやすくするためのものです。
                APIの検索結果や詳細APIの本文には、元の公開資料に含まれる情報が表示される場合があります。
            </p>
            <p>
                公開資料そのものの内容については、原則として各自治体または元の公開元が管理しています。
            </p>
        </section>

        <section class="docs-section">
            <h2>AIからの利用</h2>
            <p>
                MCPやGPT Actionsなどを通じてAIから本サイトの検索機能を利用する場合、AIサービスの提供者が検索語やAPIへのリクエスト内容を処理することがあります。
                AIサービス側でのデータの取り扱いは、それぞれのサービスの規約やプライバシーポリシーをご確認ください。
            </p>
        </section>

        <section class="docs-section">
            <h2>情報の提供先</h2>
            <p>
                本サイトは、アクセスログを含め、取得した情報を第三者へ販売または提供することはありません。
                ただし、法令に基づいて開示を求められた場合を除きます。
                外部の解析サービスや広告配信事業者へ情報を送ることもありません。
            </p>
        </section>

        <section class="docs-section">
            <h2>利用者が選べること</h2>
            <ul>
                <li>本サイトと検索APIは、アカウント登録や個人情報の入力なしで利用できます。行政文書の受付も、名前と連絡先を書かずに送れます。</li>
                <li>
                    行政文書の受付で送った物を取り下げたいとき、預けた情報を消してほしいときは、受付番号を添えて
                    <a href="/support/">サポート</a>の窓口へご連絡ください。
                </li>
                <li>
                    ChatGPTなどのAIから利用している場合は、AIサービス側の設定で本サイトとの接続（プラグインやコネクタ）を
                    いつでも外せます。外すと、本サイトへ検索のリクエストは送られなくなります。
                </li>
                <li>
                    ご自分のアクセスに関する記録の開示や削除を希望する場合は、<a href="/support/">サポート</a>の窓口へご連絡ください。
                    記録を探すため、アクセスした日時とIPアドレスをお知らせください。30日を過ぎた記録は、すでに削除されています。
                </li>
            </ul>
        </section>

        <section class="docs-section">
            <h2>変更</h2>
            <p>
                本ポリシーは、サービス内容の変更や法令上の必要に応じて改定することがあります。
                重要な変更がある場合は、このページで分かるようにします。
            </p>
        </section>

        <section class="docs-section">
            <h2>連絡先</h2>
            <p>
                本ポリシーや本サイトに関するお問い合わせは、<a href="/support/">サポート</a>のページに
                窓口をまとめています。
            </p>
        </section>
    </main>

<?php echo site_render_footer(); ?>
</body>
</html>
