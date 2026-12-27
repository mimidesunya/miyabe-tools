<?php
declare(strict_types=1);

function expect_value(bool $condition, string $message): void
{
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

$root = dirname(__DIR__, 3);
require_once $root . '/lib/municipalities.php';
require_once dirname(__DIR__) . '/php/municipality_feature.php';

$feature = poster_boards_normalize_municipality_feature(
    '99999-test-shi',
    '99999-test-shi',
    'テスト市',
    []
);
expect_value($feature['url'] === '/boards/99999-test-shi/', 'public board URL changed');
expect_value($feature['list_url'] === '/boards/list.php?slug=99999-test-shi', 'list URL changed');
expect_value(
    str_replace('\\', '/', (string)$feature['db_path_rel']) === 'boards/99999-test-shi/boards.sqlite',
    'board DB path changed'
);
expect_value(str_contains($feature['title'], '選挙ポスター掲示場'), 'domain title is ambiguous');

// 決まった場所ではない一覧には、選ぶ欄と画面に注意書きが付く。
$notice = poster_boards_list_notice('13215-kunitachi-shi');
expect_value($notice !== null && str_contains($notice['label'], '暫定') && str_contains($notice['text'], '変更される場合があります'), 'provisional list notice is missing');
$notice = poster_boards_list_notice('12212-sakura-shi');
expect_value($notice !== null && str_contains($notice['label'], '暫定') && str_starts_with($notice['source_url'] ?? '', 'https://www.city.sakura.lg.jp/'), 'sakura list notice or its source is missing');
expect_value(poster_boards_list_notice('14130-kawasaki-shi') === null, 'notice leaked to another municipality');

require_once dirname(__DIR__) . '/php/runtime.php';
$orderPdo = new PDO('sqlite::memory:');
$orderPdo->exec('CREATE TABLE b (code TEXT)');
foreach (['10', 'S-02', '2', '1-10', '100', '1-2', 'S-01', '1', '10-1'] as $code) {
    $orderPdo->prepare('INSERT INTO b VALUES (?)')->execute([$code]);
}
$ordered = $orderPdo->query('SELECT code FROM b ORDER BY ' . poster_boards_code_order_sql('b.code'))->fetchAll(PDO::FETCH_COLUMN);
expect_value($ordered === ['1', '1-2', '1-10', '2', '10-1', '10', '100', 'S-01', 'S-02'], 'board codes are not in number order: ' . implode(', ', $ordered));
expect_value(function_exists('poster_boards_current_user'), 'domain auth API is missing');

echo "election poster boards domain boundary: OK\n";
