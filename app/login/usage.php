<?php
declare(strict_types=1);

// 署名マップとポスター貼りツールの利用状況。サイト管理者だけが開ける（doc/groups.md 2.9）。
// 出すのは数と日時だけ。名簿の中身・状態の内訳・だれが記録したかは出さない（/terms/#groups・/privacy/ の約束）。

require_once dirname(__DIR__, 2) . '/lib/site_usage.php';
require_once dirname(__DIR__, 2) . '/domains/groups/http/layout.php';

groups_private_headers();
$user = poster_boards_current_user();
if (!$user) {
    $_SESSION['login_return_path'] = '/login/usage.php';
    header('Location: /line/login.php');
    exit;
}
if (!poster_boards_is_admin($user)) {
    groups_render_message('利用状況', 'サイト管理者だけが開けます。', 403, '<p><a href="/login/">ログインの画面へ</a></p>');
}
try {
    $report = site_usage_report(groups_open());
} catch (Throwable $e) {
    error_log('site usage failed: ' . $e->getMessage());
    groups_render_message('利用状況', '利用状況を読めませんでした。', 500, '<p><a href="/login/">ログインの画面へ</a></p>');
}

$n = static fn(int $value): string => number_format($value);
$time = static fn(?string $utc): string => $utc !== null ? groups_h(groups_jst($utc)) : '—';
$cells = static function (?array $usage, string $unit) use ($n, $time): string {
    if ($usage === null) {
        return '<td colspan="5">読めませんでした</td>';
    }
    $total = isset($usage['total']) ? '<span class="note"> / ' . $n($usage['total']) . ' ' . $unit . '</span>' : '';
    return '<td class="is-time">' . $time($usage['last']) . '</td><td class="is-num">' . $n($usage['touched']) . $total . '</td><td class="is-num">' . $n($usage['week']) . '</td><td class="is-num">' . $n($usage['month'])
        . '</td><td class="is-num">' . $n($usage['people']) . '</td>';
};
$head = '<th scope="col">最後の記録</th><th scope="col" class="is-num">記録した数</th><th scope="col" class="is-num">この 7 日</th>'
    . '<th scope="col" class="is-num">この 30 日</th><th scope="col" class="is-num">記録した人<br>（30 日）</th>';
$active = count(array_filter($report['groups'], static fn(array $g): bool => $g['status'] === 'active'));
$closed = count($report['groups']) - $active;
$tools = $report['tools'];
ob_start();
?>
    <header class="docs-hero">
        <h1>利用状況</h1>
        <p>署名マップとポスター貼りツールが、どれだけ使われているかの数です。「記録した数」は、状態やメモを一度でも書いた家・掲示場の数で、同じ所に何度書いても 1 と数えます。地図を開いて見ただけの人は数えていません。</p>
        <p class="note">利用規約の約束に合わせて、名簿に載っている人、署名をもらえたかやどこに貼ったかなどの中身、だれが記録したかは出しません。</p>
    </header>
    <section class="docs-section">
        <h2>全体</h2>
        <p>運用中のグループ <strong><?php echo $n($active); ?></strong><?php echo $closed > 0 ? '（ほかに閉じたもの ' . $n($closed) . '）' : ''; ?>、グループに入っている人 <strong><?php echo $n($report['people']); ?></strong> 人。<?php if ($report['login'] !== null): ?>
            LINE でログインしたことのある人 <strong><?php echo $n($report['login']['total']); ?></strong> 人（この 30 日に初めての人 <?php echo $n($report['login']['new']); ?> 人）。<?php endif; ?></p>
        <div class="table-scroll"><table class="usage-table">
            <thead><tr><th scope="col">道具</th><?php echo $head; ?></tr></thead>
            <tbody>
                <tr><th scope="row">署名マップ<span class="note"><?php echo $n($tools['canvass']['groups']); ?> グループ、名簿 <?php echo $n($tools['canvass']['items']); ?> 件</span></th><?php echo $cells($tools['canvass'], '軒'); ?></tr>
                <tr><th scope="row">ポスター貼りツール（グループ）<span class="note"><?php echo $n($tools['boards']['groups']); ?> グループ、記録 <?php echo $n($tools['boards']['items']); ?> 件</span></th><?php echo $cells($tools['boards'], 'か所'); ?></tr>
                <tr><th scope="row">ポスター貼りツール（共有の記録）<span class="note"><?php echo $n($tools['shared']['items']); ?> 自治体</span></th><?php echo $cells($tools['shared'], 'か所'); ?></tr>
            </tbody>
        </table></div>
    </section>
    <section class="docs-section">
        <h2>グループごと</h2>
        <?php if ($report['groups'] === []): ?>
            <p>まだグループがありません。</p>
        <?php else: ?>
        <div class="table-scroll"><table class="usage-table">
            <thead><tr><th scope="col">グループと、名簿・記録</th><?php echo $head; ?></tr></thead>
            <?php foreach ($report['groups'] as $group): ?>
            <tbody>
                <tr class="usage-group"><th scope="rowgroup" colspan="6"><a href="/groups/?g=<?php echo groups_h($group['slug']); ?>"><?php echo groups_h($group['name']); ?></a>
                    <span class="note"><?php echo $group['status'] === 'closed' ? '閉じています。' : ''; ?>管理者 <?php echo $n($group['leaders']); ?>・ボランティア <?php echo $n($group['members']); ?>、<?php echo $time($group['created_at']); ?> に作成</span></th></tr>
                <?php if ($group['items'] === []): ?>
                <tr><td colspan="6">名簿も記録もまだ作っていません。</td></tr>
                <?php endif; ?>
                <?php foreach ($group['items'] as $item): ?>
                <tr><th scope="row"><?php echo groups_h($item['title']); ?><span class="note"><?php echo ['canvass' => '署名マップ', 'boards' => 'ポスター貼りツール'][$item['tool']] ?? groups_h($item['tool']); ?></span></th><?php echo $cells($item['usage'], $item['tool'] === 'canvass' ? '軒' : 'か所'); ?></tr>
                <?php endforeach; ?>
            </tbody>
            <?php endforeach; ?>
        </table></div>
        <?php endif; ?>
    </section>
    <section class="docs-section">
        <h2>共有の記録（グループなし）</h2>
        <p>ログインした人ならだれでも書ける、自治体ごとの記録です。</p>
        <?php if ($report['shared'] !== []): ?>
        <div class="table-scroll"><table class="usage-table">
            <thead><tr><th scope="col">自治体</th><?php echo $head; ?></tr></thead>
            <tbody>
                <?php foreach ($report['shared'] as $row): ?>
                <tr><th scope="row"><a href="/boards/users.php?slug=<?php echo groups_h(rawurlencode(municipality_public_slug($row['slug']))); ?>"><?php echo groups_h($row['name']); ?></a></th><?php echo $cells($row['usage'], 'か所'); ?></tr>
                <?php endforeach; ?>
            </tbody>
        </table></div>
        <?php endif; ?>
        <?php if ($report['unused'] !== []): ?>
        <p>掲示場の一覧があって、共有の記録がまだ無い自治体: <?php echo groups_h(implode('、', $report['unused'])); ?></p>
        <?php endif; ?>
    </section>
    <p><a href="/login/">ログインの画面へ</a></p>
<?php
groups_render('利用状況', (string)ob_get_clean());
