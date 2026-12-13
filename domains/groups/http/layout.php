<?php
declare(strict_types=1);

// グループの画面の枠（サイトのヘッダーと足元で包む）。

require_once dirname(__DIR__) . '/php/groups.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';

function groups_h(mixed $value): string
{
    return htmlspecialchars((string)$value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function groups_render(string $title, string $body, int $status = 200): never
{
    http_response_code($status);
    header('Content-Type: text/html; charset=UTF-8');
    $css = (int)@filemtime(dirname(__DIR__, 3) . '/app/groups/assets/groups.css');
    echo '<!doctype html><html lang="ja"><head><meta charset="utf-8">'
        . '<meta name="viewport" content="width=device-width, initial-scale=1">'
        . '<meta name="robots" content="noindex, nofollow">'
        . '<title>' . groups_h($title) . '｜自治体マップ</title>'
        . site_render_favicon_links()
        . site_render_stylesheet()
        . '<link rel="stylesheet" href="/groups/assets/groups.css?v=' . $css . '">'
        . '</head><body>'
        . site_render_header('login')
        . '<main id="main" class="docs-page groups-page">' . $body . '</main>'
        . site_render_footer()
        . '</body></html>';
    exit;
}

/** 一言だけの画面（断る・終わったなど）。 */
function groups_render_message(string $title, string $message, int $status = 200, string $links = ''): never
{
    groups_render($title, '<header class="docs-hero"><h1>' . groups_h($title) . '</h1></header>'
        . '<section class="docs-section"><p>' . groups_h($message) . '</p>'
        . ($links !== '' ? $links : '<p><a href="/groups/">グループの一覧へ</a></p>') . '</section>', $status);
}

/** 書き換えのフォームの頭（合言葉と操作の名前）。 */
function groups_form_fields(string $action): string
{
    return '<input type="hidden" name="csrf" value="' . groups_h(groups_csrf_token()) . '">'
        . '<input type="hidden" name="action" value="' . groups_h($action) . '">';
}
