<?php
declare(strict_types=1);

require_once dirname(__DIR__, 2) . '/lib/gikai_live_public.php';

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: public, max-age=10');
header('X-Robots-Tag: noindex');
echo json_encode(gikai_live_public_latest(), JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES
    | JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE);
