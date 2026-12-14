<?php
declare(strict_types=1);

// 議会中継の新着通知を、その日の分だけ送る（本番のホストの cron から夕方に流す）。設計は doc/alerts.md。
// php の容器の中で www-data として流す（置き場 data/alerts と鍵の持ち主に合わせる）:
//
//     docker compose exec -T -u www-data php php /var/www/domains/alerts/cli/send_daily.php
//
// 同じ日に二度流しても、送れた購読へは二度送らない（送れなかった物だけもう一度送る）。

if (PHP_SAPI !== 'cli') {
    exit(1);
}

require_once dirname(__DIR__) . '/php/alerts.php';

$day = $argv[1] ?? alerts_now()->format('Y-m-d');
if (preg_match('/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/', $day) !== 1) {
    fwrite(STDERR, "日付は YYYY-MM-DD で渡してください。\n");
    exit(2);
}
$keys = alerts_vapid_keys();
$stats = alerts_send_daily(alerts_pdo(), $day, static fn(string $endpoint): int => alerts_push($endpoint, $keys));
echo date('c') . ' ' . json_encode($stats, JSON_UNESCAPED_UNICODE) . "\n";
