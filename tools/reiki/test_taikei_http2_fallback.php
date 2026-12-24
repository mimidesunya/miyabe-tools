#!/usr/bin/env php
<?php
declare(strict_types=1);

// HTTP/2 で書けないヘッダを返す配信元を、HTTP/1.1 で取り直すかの判定を確かめる。
//
// 今治市は 864 件のうち 27 件が毎回これで落ち、件数が減ったとみなされて
// 残りの更新も反映されていなかった（2026-12）。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'scrapers' . DIRECTORY_SEPARATOR . 'taikei.php';

$failures = 0;

function check(string $label, bool $condition): void
{
    global $failures;
    if ($condition) {
        echo "ok   {$label}\n";
        return;
    }
    $failures += 1;
    echo "FAIL {$label}\n";
}

check('今治市の応答', is_http2_protocol_error(
    'Invalid HTTP header field was received: frame type: 1, stream: 1, name: [upgrade], value: [h2,h2c]'
));
check('HTTP/2 の流れの異常終了', is_http2_protocol_error('HTTP/2 stream 1 was not closed cleanly: PROTOCOL_ERROR (err 1)'));
check('時間切れは取り直しの対象にしない', !is_http2_protocol_error('Operation timed out after 120000 milliseconds'));
check('証明書の誤りは取り直しの対象にしない', !is_http2_protocol_error('SSL certificate problem: unable to get local issuer certificate'));
check('誤りが無い', !is_http2_protocol_error(''));

exit($failures === 0 ? 0 : 1);
