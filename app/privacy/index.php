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
            <p>制定日: 2026年5月18日<br>改定日: 2026年10月1日（保存期間、提供先、利用者が選べることを追記）<br>改定日: 2026年11月30日（行政文書の受付で預かる情報を追記）<br>改定日: 2026年12月4日（LINEでのログインで預かる情報を追記）<br>改定日: 2026年12月11日（Google アナリティクスによるアクセス解析を追記）<br>改定日: 2026年12月11日（Google AdSense による広告を追記）</p>
        </section>

        <?php echo site_render_service_identity(); ?>

        <section class="docs-section">
            <h2>取得する情報</h2>
            <p>
                本サイトは、行政文書の受付とLINEでのログイン（次の項以降）を除き、利用者の氏名、メールアドレス、住所、電話番号など、利用者を直接識別する情報の入力を求めていません。
                ログインはLINEでのものだけで、検索や閲覧には要りません。問い合わせフォームと決済機能は設けていません。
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

        <section class="docs-section" id="line-login">
            <h2>LINEでのログインで預かる情報</h2>
            <p>
                <a href="/login/">ログイン</a>は、選挙ポスター掲示場の作業の記録と、戸別訪問マップ（招かれた団体の人だけが使う、署名集めなどの訪問の記録）と、運営者の管理用の画面のためのものです。
                LINEでログインすると、LINEから受け取った表示名、プロフィール画像のURL、LINEの利用者を見分ける番号（ユーザーID）を預かり、
                初めてログインした日時と最後に更新した日時とともに記録します。メールアドレスや電話番号、友だちの一覧は受け取りません。
            </p>
            <p>
                選挙ポスター掲示場で作業を記録すると、どの掲示場をだれがいつ記録したかも残ります。戸別訪問マップで記録すると、どの家をだれがいつ記録したかも残り、その名簿の仲間に見えます。
                招待リンクでグループに入ると、どのグループにいつ入ったか、役割（世話役か仲間か）、だれが招待・変更したかが残り、表示名がそのグループの仲間に見えます。
                預かった情報は、ログインの状態を保つこと、掲示場の作業を記録して運営者が割り振ること、グループの仲間だけで道具を使えるようにすること、管理者かどうかを見分けることだけに使い、公開しません。
            </p>
            <p>
                ログインしている間は、ログインの状態を保つためのCookie（セッションCookie）を使います。ブラウザを閉じるか、ログアウトすると無効になります。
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
                ページの閲覧数の集計は、次の項の Google アナリティクスで行います。
            </p>
        </section>

        <section class="docs-section">
            <h2>保存期間</h2>
            <p>
                アクセスログとエラー記録は、記録から30日以内に自動的に削除します。
                利用者ごとの検索履歴を、これとは別に保存することはありません。
                Google アナリティクスでは、閲覧を見分ける番号に結び付いたデータを2か月で消す設定にしています。
            </p>
        </section>

        <section class="docs-section">
            <h2 id="analytics">アクセス解析（Google アナリティクス）と外部送信</h2>
            <p>
                どのページがどれだけ読まれているかを数えてサイトの改善に使うため、Google LLC の Google アナリティクスを使っています。
                ページを開くと、ブラウザから Google へ次の情報が送られます。
            </p>
            <ul>
                <li>開いたページのURL（検索語などは取り除き、自治体や文書を示す部分だけを残します）と、ページの題</li>
                <li>ほかのサイトから来た場合は、そのサイトのドメイン</li>
                <li>ブラウザと端末の種類、画面の大きさ、言語、おおよその地域（Google がIPアドレスから推定します）</li>
                <li>同じブラウザからの閲覧を見分けるために Cookie（_ga など）に置く、ランダムな番号</li>
            </ul>
            <p>
                検索語、ログインのページ、選挙ポスター掲示場の作業のページ、戸別訪問マップのページ、グループのページは送りません。検索語などが付いたURLで開いたページでは、Google アナリティクスを読み込みません。
                検索APIと、MCPやGPT ActionsなどAIからの利用では、Google アナリティクスを使いません。
                Google アナリティクスの情報は広告配信には使わず、Google シグナルと広告のパーソナライズは無効にしています。
            </p>
            <p>
                Google での情報の扱いは、<a href="https://policies.google.com/technologies/partner-sites?hl=ja" target="_blank" rel="noopener">Google のサービスを使うサイトやアプリから収集した情報の Google による使用</a>
                をご覧ください。
            </p>
            <p>
                このほか、LINEでのログインには、上のとおりログインの状態を保つためのCookieを使います。
            </p>
        </section>

        <section class="docs-section">
            <h2 id="ads">広告（Google AdSense）と外部送信</h2>
            <p>
                サイトの運営費に充てるため、Google LLC の Google AdSense で広告を出しています。
                広告を出すページを開くと、ブラウザから Google と、Google が認めた第三者の広告配信事業者へ、次の情報が送られます。
            </p>
            <ul>
                <li>開いたページのURLと、ほかのサイトから来た場合はそのサイトのURL</li>
                <li>ブラウザと端末の種類、IPアドレス、言語</li>
                <li>広告の表示やクリックを記録し、利用者の興味に合わせた広告を出すために Cookie などに置く番号</li>
            </ul>
            <p>
                検索語などが付いたページ、ログインのページ、選挙ポスター掲示場の作業のページ、戸別訪問マップのページ、グループのページでは広告を読み込みません。
                検索APIと、MCPやGPT ActionsなどAIからの利用でも広告は出しません。
            </p>
            <p>
                Google などの第三者配信事業者は Cookie を使い、本サイトやほかのサイトへの過去のアクセスに基づいて広告を出します。
                Google での情報の扱いは、<a href="https://policies.google.com/technologies/ads?hl=ja" target="_blank" rel="noopener">Google の広告に関するポリシー</a>
                をご覧ください。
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
                外部へ送るのは、<a href="#analytics">上の Google アナリティクス</a>へ送る閲覧の情報と、<a href="#ads">上の Google AdSense</a>の広告のために送られる情報だけです。
            </p>
        </section>

        <section class="docs-section">
            <h2>利用者が選べること</h2>
            <ul>
                <li>本サイトと検索APIは、アカウント登録や個人情報の入力なしで利用できます。行政文書の受付も、名前と連絡先を書かずに送れます。</li>
                <li>
                    Google アナリティクスに閲覧の情報を送りたくないときは、ブラウザで Cookie を拒否するか、
                    <a href="https://tools.google.com/dlpage/gaoptout?hl=ja" target="_blank" rel="noopener">Google アナリティクス オプトアウト アドオン</a>を使ってください。
                    送らなくても、本サイトはそのまま使えます。
                </li>
                <li>
                    興味に合わせた広告（パーソナライズ広告）を止めたいときは、<a href="https://adssettings.google.com/?hl=ja" target="_blank" rel="noopener">Google の広告設定</a>で無効にできます。
                    第三者配信事業者の Cookie は、<a href="https://optout.aboutads.info/?lang=ja" target="_blank" rel="noopener">aboutads.info</a> から無効にできます。
                </li>
                <li>
                    LINEでのログインで預けた情報を消してほしいときは、<a href="/support/">サポート</a>の窓口へご連絡ください。
                    LINEのアプリの設定から、本サイトとの連携を外すこともできます。
                </li>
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
