<?php
declare(strict_types=1);

// 録音を聞く・落とす。管理者だけ。ファイルは nginx の内部の口（/_gikai_live/）が出す（頭出しのための Range も nginx が扱う）。
require_once dirname(__DIR__, 3) . '/lib/gikai_live_admin.php';

gikai_live_require_admin(false);

$relative = gikai_live_file((string)($_GET['id'] ?? ''), (string)($_GET['f'] ?? ''));
if ($relative === null) {
    http_response_code(404);
    header('Content-Type: text/plain; charset=UTF-8');
    echo "見つかりません。\n";
    exit;
}
header('Content-Type: ' . (str_ends_with($relative, '.ts') ? 'video/mp2t' : 'audio/mp4'));
if (isset($_GET['download'])) {
    $name = str_replace('/', '_', $relative);
    header('Content-Disposition: attachment; filename="' . $name . '"');
}
header('X-Accel-Redirect: /_gikai_live/' . $relative);
