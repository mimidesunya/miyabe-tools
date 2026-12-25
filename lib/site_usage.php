<?php
declare(strict_types=1);

// 署名マップとポスター貼りツールの利用状況（サイト管理者の画面 /login/usage.php。doc/groups.md 2.9）。
// 数えるのは各道具の関数（groups_usage・canvass_usage・boards_record_usage）で、ここはまとめるだけ。
// 人の名前・LINE の ID・名簿の中身・状態の内訳は返さない。

require_once dirname(__DIR__) . '/domains/election_poster_boards/php/records.php';
require_once dirname(__DIR__) . '/domains/canvass/php/canvass.php';

/**
 * @param array<string, string>|null $sharedPaths 共有の記録の置き場所（自治体 => tasks.sqlite）。試験で渡す
 */
function site_usage_report(PDO $groupsPdo, ?int $now = null, ?array $sharedPaths = null): array
{
    $now ??= time();
    $weekAgo = gmdate('Y-m-d H:i:s', $now - 7 * 86400);
    $monthAgo = gmdate('Y-m-d H:i:s', $now - 30 * 86400);
    $tools = [];
    foreach (['canvass', 'boards', 'shared'] as $key) {
        $tools[$key] = ['groups' => 0, 'items' => 0, 'touched' => 0, 'week' => 0, 'month' => 0, 'people' => [], 'last' => null];
    }
    $read = static function (string $label, callable $fn): ?array {
        try {
            return $fn();
        } catch (Throwable $e) {
            error_log("site usage {$label} failed: " . $e->getMessage());
            return null;
        }
    };
    $add = static function (string $tool, ?array $usage) use (&$tools): ?array {
        $tools[$tool]['items']++;
        if ($usage === null) {
            return null;
        }
        foreach (['touched', 'week', 'month'] as $key) {
            $tools[$tool][$key] += $usage[$key];
        }
        $tools[$tool]['people'] += array_fill_keys($usage['people'], true);
        $tools[$tool]['last'] = max($tools[$tool]['last'], $usage['last']);
        $usage['people'] = count($usage['people']);
        return $usage;
    };

    $report = groups_usage($groupsPdo);
    foreach ($report['groups'] as &$group) {
        $group['last'] = null;
        $used = [];
        foreach ($group['items'] as &$item) {
            $slug = $item['slug'];
            $item['usage'] = match ($item['tool']) {
                'canvass' => $add('canvass', $read("canvass {$slug}", static fn() => canvass_usage($slug, $weekAgo, $monthAgo))),
                'boards' => $add('boards', $read("boards {$slug}", static fn() => boards_record_usage(boards_record_municipality($slug), boards_record_db_path($slug), $weekAgo, $monthAgo))),
                default => null,
            };
            $used[$item['tool']] = true;
            $group['last'] = max($group['last'], $item['usage']['last'] ?? null);
        }
        unset($item);
        foreach (array_keys($used) as $tool) {
            if (isset($tools[$tool])) {
                $tools[$tool]['groups']++;
            }
        }
    }
    unset($group);
    // 最後の記録が新しい順。記録が無いグループは、作ったのが新しい順でそのあと。
    usort($report['groups'], static fn(array $a, array $b): int => [$b['last'] ?? '', $b['created_at']] <=> [$a['last'] ?? '', $a['created_at']]);

    $shared = [];
    $unused = [];
    foreach (poster_boards_municipality_switcher_items() as $entry) {
        $path = $sharedPaths !== null ? ($sharedPaths[$entry['slug']] ?? '') : ($entry['enabled'] ? (string)($entry['boards']['tasks_db_path'] ?? '') : '');
        if ($sharedPaths !== null ? $path === '' : !$entry['enabled']) {
            continue;
        }
        // 状態のファイルは、初めて地図を開いたときにできる。無いのは、まだ使われていないということ。
        $usage = is_file($path) ? $read("shared {$entry['slug']}", static fn() => boards_record_usage($entry['slug'], $path, $weekAgo, $monthAgo))
            : ['touched' => 0, 'last' => null];
        if ($usage !== null && $usage['touched'] === 0 && $usage['last'] === null) {
            $unused[] = $entry['name'];
            continue;
        }
        $shared[] = ['slug' => $entry['slug'], 'name' => $entry['name'], 'usage' => $add('shared', $usage)];
    }
    usort($shared, static fn(array $a, array $b): int => ($b['usage']['last'] ?? '') <=> ($a['usage']['last'] ?? ''));
    foreach ($tools as &$tool) {
        $tool['people'] = count($tool['people']);
    }
    unset($tool);

    return [
        'people' => $report['people'], 'groups' => $report['groups'], 'tools' => $tools, 'shared' => $shared, 'unused' => $unused,
        'login' => $read('login', static fn() => boards_login_usage($monthAgo)),
    ];
}
