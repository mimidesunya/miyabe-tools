<?php
declare(strict_types=1);

// ログインの入口と、ログインしたあとのポータル。ログインは掲示場の LINE ログインを使い、
// サイト管理者の判定は ADMIN_LINE_IDS（doc/domain-boundaries.md の「共有してよいもの」）。
// 掲示場のユーザー DB には触らない。

require_once dirname(__DIR__, 2) . '/domains/election_poster_boards/php/runtime.php';
require_once dirname(__DIR__, 2) . '/domains/election_poster_boards/php/qr_login.php';
require_once dirname(__DIR__, 2) . '/lib/site_assets.php';
require_once dirname(__DIR__, 2) . '/lib/notes.php';
require_once dirname(__DIR__, 2) . '/domains/groups/php/groups.php';

header('Cache-Control: private, no-store');
header('X-Robots-Tag: noindex, nofollow, noarchive');

// 「LINE でログイン」を押したら、済んだあとここへ戻るようにしてから LINE へ送る。
if (($_GET['start'] ?? '') === '1') {
    unset($_SESSION['login_return_slug']);
    $_SESSION['login_return_path'] = '/login/';
    header('Location: /line/login.php?via=line');
    exit;
}

$h = static fn(mixed $value): string => htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$user = poster_boards_current_user();
$isAdmin = $user !== null && poster_boards_is_admin($user);
$name = trim((string)($user['name'] ?? ''));
$avatar = (string)($user['avatar'] ?? '');
$avatar = preg_match('#^https://#', $avatar) === 1 ? $avatar : '';

$drafts = $isAdmin ? notes_drafts() : [];
// 入っているグループ（グループの画面と署名マップへの入口を出すため）。開けなくてもポータルは出す。
$myGroups = [];
if ($user) {
    try {
        $myGroups = groups_for_user(groups_open(), $user);
    } catch (Throwable $e) {
        error_log('login portal groups failed: ' . $e->getMessage());
    }
}
// パソコンでは、スマホで QR コードを読んでログインする道も出す（domains/election_poster_boards/php/qr_login.php）。
// ほかの画面から送られてきたとき（?choose=1。line/login.php）は、戻り先をセッションに残したまま LINE へ進める。
$isMobile = qr_login_is_mobile((string)($_SERVER['HTTP_USER_AGENT'] ?? ''));
$lineHref = ($_GET['choose'] ?? '') === '1' ? '/line/login.php?via=line' : '/login/?start=1';
$pageTitle = ($user ? 'ログイン中' : 'ログイン') . '｜自治体マップ';
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo $h($pageTitle); ?></title>
    <meta name="robots" content="noindex, nofollow">
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
</head>
<body>
<?php echo site_render_header('login'); ?>

    <main id="main" class="docs-page login-page">
<?php if (!$user): ?>
        <header class="docs-hero">
            <h1>ログイン</h1>
            <p>LINE のアカウントでログインします。検索や閲覧には、ログインは要りません。</p>
        </header>
<?php if (!$isMobile): ?>
        <section class="docs-section qr-login" data-qr-login data-csrf="<?php echo $h(qr_login_csrf()); ?>">
            <h2>スマホで読み取ってログイン</h2>
            <div class="qr-login-box">
                <div class="qr-login-code" data-qr-code><p class="note">QR コードを用意しています…</p></div>
                <ol class="docs-steps qr-login-steps">
                    <li>スマホのカメラで、この QR コードを読み取ります。</li>
                    <li>スマホに出る「パソコンでログインする」を押します。スマホでこのサイトにログインしていなければ、先に LINE でログインします。</li>
                    <li>このパソコンが、そのままログインします。</li>
                </ol>
            </div>
            <p class="qr-login-status" data-qr-status aria-live="polite"></p>
            <p><button type="button" class="button-quiet" data-qr-renew hidden>QR コードを出し直す</button></p>
        </section>
<?php endif; ?>
        <section class="docs-section">
<?php if (!$isMobile): ?>
            <h2>LINE でログイン</h2>
            <p>パソコンの LINE のログインの画面に進みます。LINE に登録したメールアドレスとパスワードでもログインできます。</p>
<?php else: ?>
            <p>ログインすると、選挙ポスター掲示場の作業を記録できます。サイト管理者は、管理用の画面も開けます。</p>
<?php endif; ?>
            <p><a class="button login-line" href="<?php echo $h($lineHref); ?>">LINE でログイン</a></p>
            <p class="note">LINE から受け取るのは、表示名とプロフィール画像と、LINE の利用者を見分ける番号だけです。くわしくは<a href="/privacy/#line-login">プライバシーポリシー</a>をご覧ください。</p>
        </section>
<?php else: ?>
        <header class="docs-hero login-identity">
            <?php if ($avatar !== ''): ?>
            <img class="login-avatar" src="<?php echo $h($avatar); ?>" alt="" width="56" height="56" referrerpolicy="no-referrer">
            <?php endif; ?>
            <div>
                <h1><?php echo $h($name !== '' ? $name : '名前未設定'); ?></h1>
                <p class="login-state">LINE でログイン中<?php if ($isAdmin): ?><span class="kicker">サイト管理者</span><?php endif; ?></p>
            </div>
        </header>

        <section class="docs-section">
            <h2>使える画面</h2>
            <ul class="login-links">
                <li>
                    <a href="/line/profile.php">選挙ポスター掲示場</a>
                    <span class="note">掲示場の地図と、貼り付けの作業の記録。<?php if ($isAdmin): ?>参加者の一覧と作業の割り振りもここから。<?php endif; ?></span>
                </li>
                <li>
                    <a href="/groups/">グループ</a>
                    <span class="note"><?php echo $myGroups !== [] ? $h(implode('、', array_column($myGroups, 'name'))) . '。入っている人の一覧と、招待リンク（管理者）。' : 'グループを作ると、署名マップやポスター貼りツールを、入った人だけで使えます。誰でも作れます（<a href="/team/">使い方</a>）。'; ?></span>
                </li>
<?php if ($myGroups !== [] || $isAdmin): ?>
                <li>
                    <a href="/canvass/">署名マップ</a>
                    <span class="note">グループの名簿の家を地図に出し、回った結果をグループの人と共有します。</span>
                </li>
                <li>
                    <a href="/boards/records.php">ポスター貼りツール（グループ）</a>
                    <span class="note">選挙ポスターをグループのボランティアで手分けして貼るための地図です。</span>
                </li>
<?php endif; ?>
            </ul>
        </section>

<?php if ($isAdmin): ?>
        <section class="docs-section">
            <h2>サイト管理者の画面</h2>
            <ul class="login-links">
                <li>
                    <a href="/login/usage.php">利用状況</a>
                    <span class="note">署名マップとポスター貼りツールが、どのグループでどれだけ使われているか。</span>
                </li>
                <li>
                    <a href="/gikai-live/recordings/">議会中継の録音</a>
                    <span class="note">議会の生中継の録音と、その書き起こし・要約。録音はサイト管理者だけが聞けます。</span>
                </li>
                <li>
                    <a href="/notes/">調査メモ</a>
                    <span class="note">下書きの記事も、サイト管理者には一覧と記事の頁に出ます（ほかの人には出ません）。</span>
<?php if ($drafts !== []): ?>
                    <ul>
<?php foreach ($drafts as $draft): ?>
                        <li><a href="/notes/<?php echo $h($draft['slug']); ?>/"><?php echo $h($draft['title']); ?></a> <span class="notes-draft">下書き</span></li>
<?php endforeach; ?>
                    </ul>
<?php endif; ?>
                </li>
                <li>
                    <a href="/status/">収集状況</a>
                    <span class="note">会議録・例規集などの収集の進み具合と、全体の巡回の遅れ。だれでも見られる頁です。</span>
                </li>
            </ul>
        </section>
<?php endif; ?>

<?php if ($isMobile): ?>
        <section class="docs-section">
            <h2>パソコンでもログインする</h2>
            <p>パソコンで <strong>tools.miya.be/login/</strong> を開くと、QR コードが出ます。それをこのスマホのカメラで読み取り、「パソコンでログインする」を押すと、パソコンもログインします。名簿の Excel の取り込みなどは、パソコンのほうが楽です。</p>
        </section>
<?php endif; ?>

        <section class="docs-section">
            <p><a class="button-quiet" href="/line/logout.php">ログアウト</a></p>
        </section>
<?php endif; ?>
    </main>
<?php if (!$user && !$isMobile): ?>
    <script>
    (function () {
        // スマホで読み取ってログイン: QR コードを出し、スマホで押されるのを 2 秒おきに待つ（app/login/qr.php）。
        var box = document.querySelector('[data-qr-login]');
        if (!box) return;
        var code = box.querySelector('[data-qr-code]');
        var status = box.querySelector('[data-qr-status]');
        var renew = box.querySelector('[data-qr-renew]');
        var timer = null;
        var deadline = 0;
        function stop(message) {
            if (timer) clearInterval(timer);
            timer = null;
            code.classList.add('is-expired');
            status.textContent = message;
            renew.hidden = false;
        }
        function poll() {
            var left = Math.ceil((deadline - Date.now()) / 60000);
            if (left <= 0) { stop('QR コードの期限（10 分）が切れました。「QR コードを出し直す」を押してください。'); return; }
            status.textContent = 'スマホで読み取るのを待っています（あと ' + left + ' 分使えます）。';
            fetch('/login/qr.php?action=poll', { credentials: 'same-origin', cache: 'no-store' })
                .then(function (r) { return r.json(); })
                .then(function (d) {
                    if (!timer) return;
                    if (d.state === 'done') {
                        clearInterval(timer);
                        timer = null;
                        status.textContent = 'ログインしました。画面を移ります…';
                        location.href = d.next || '/login/';
                    } else if (d.state === 'denied') {
                        stop('スマホで「やめる」が押されました。ログインするときは、「QR コードを出し直す」を押してください。');
                    } else if (d.state === 'expired') {
                        stop('この QR コードは使えなくなりました。「QR コードを出し直す」を押してください。');
                    }
                })
                .catch(function () {});
        }
        function start() {
            if (timer) clearInterval(timer);
            timer = null;
            renew.hidden = true;
            code.classList.remove('is-expired');
            status.textContent = '';
            var body = new URLSearchParams();
            body.set('action', 'start');
            body.set('csrf', box.getAttribute('data-csrf'));
            fetch('/login/qr.php', { method: 'POST', body: body, credentials: 'same-origin' })
                .then(function (r) { return r.json(); })
                .then(function (d) {
                    if (!d.svg) throw new Error(d.error || '');
                    code.innerHTML = d.svg;
                    deadline = Date.now() + d.expires_in * 1000;
                    timer = setInterval(poll, 2000);
                    poll();
                })
                .catch(function (e) { stop(e.message || 'QR コードを出せませんでした。「QR コードを出し直す」を押してください。'); });
        }
        renew.addEventListener('click', start);
        start();
    })();
    </script>
<?php endif; ?>

<?php echo site_render_footer(); ?>
</body>
</html>
