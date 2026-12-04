<?php
declare(strict_types=1);

/**
 * 議会中継の録音の画面の入口の確かめ。管理者の判定は掲示場の LINE ログイン（ADMIN_LINE_IDS）を使う
 * （doc/domain-boundaries.md の「共有してよいもの」）。
 */

require_once dirname(__DIR__) . '/domains/election_poster_boards/php/runtime.php';
require_once __DIR__ . '/gikai_live.php';

/** 管理者でなければ止める。ログインしていなければ（画面なら）LINE のログインへ送り、済んだらここへ戻す。 */
function gikai_live_require_admin(bool $page = true): void
{
    header('Cache-Control: private, no-store');
    header('X-Robots-Tag: noindex, nofollow, noarchive');
    $user = poster_boards_current_user();
    if (!$user && $page) {
        $_SESSION['login_return_path'] = '/gikai-live/recordings/';
        header('Location: /line/login.php');
        exit;
    }
    if (!$user || !poster_boards_is_admin($user)) {
        http_response_code(403);
        header('Content-Type: text/plain; charset=UTF-8');
        echo "管理者だけが開けます。\n";
        exit;
    }
}
