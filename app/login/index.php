<?php
declare(strict_types=1);

// ログインの入口と、ログインしたあとのポータル。ログインは掲示場の LINE ログインを使い、
// サイト管理者の判定は ADMIN_LINE_IDS（doc/domain-boundaries.md の「共有してよいもの」）。
// 掲示場のユーザー DB には触らない。

require_once dirname(__DIR__, 2) . '/domains/election_poster_boards/php/runtime.php';
require_once dirname(__DIR__, 2) . '/lib/site_assets.php';
require_once dirname(__DIR__, 2) . '/lib/notes.php';
require_once dirname(__DIR__, 2) . '/domains/groups/php/groups.php';

header('Cache-Control: private, no-store');
header('X-Robots-Tag: noindex, nofollow, noarchive');

// 「LINE でログイン」を押したら、済んだあとここへ戻るように覚えてから LINE へ送る。
if (($_GET['start'] ?? '') === '1') {
    unset($_SESSION['login_return_slug']);
    $_SESSION['login_return_path'] = '/login/';
    header('Location: /line/login.php');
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
        <section class="docs-section">
            <p>ログインすると、選挙ポスター掲示場の作業を記録できます。サイト管理者は、管理用の画面も開けます。</p>
            <p><a class="button login-line" href="/login/?start=1">LINE でログイン</a></p>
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
                    <span class="note"><?php echo $myGroups !== [] ? $h(implode('、', array_column($myGroups, 'name'))) . '。メンバーの一覧と、招待リンク（管理者）。' : 'グループを作ると、署名マップや掲示場の記録を、入った人だけで使えます。誰でも作れます（<a href="/team/">使い方</a>）。'; ?></span>
                </li>
<?php if ($myGroups !== [] || $isAdmin): ?>
                <li>
                    <a href="/canvass/">署名マップ</a>
                    <span class="note">グループの名簿の家を地図に出し、回った結果をグループの人と共有します。</span>
                </li>
                <li>
                    <a href="/boards/records.php">選挙ポスター掲示場の記録（グループ）</a>
                    <span class="note">掲示場の地図に、どこまで貼ったかをグループのメンバーだけで記録します。</span>
                </li>
<?php endif; ?>
            </ul>
        </section>

<?php if ($isAdmin): ?>
        <section class="docs-section">
            <h2>サイト管理者の画面</h2>
            <ul class="login-links">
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

        <section class="docs-section">
            <p><a class="button-quiet" href="/line/logout.php">ログアウト</a></p>
        </section>
<?php endif; ?>
    </main>

<?php echo site_render_footer(); ?>
</body>
</html>
