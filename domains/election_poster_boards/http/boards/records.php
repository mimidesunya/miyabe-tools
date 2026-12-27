<?php
declare(strict_types=1);

// ポスター貼りツールの画面（/boards/records.php）。自分のグループの記録の一覧と、管理者が記録を作る・消す。
// 仕様と状態遷移は doc/groups.md 2.8・3.5〜3.7。画面の枠はグループの画面と同じ。

require_once dirname(__DIR__, 2) . '/php/records.php';
require_once dirname(__DIR__, 3) . '/groups/http/layout.php';

groups_private_headers();
groups_redirect_out_of_line_app();

$user = poster_boards_current_user();
if (!$user) {
    $_SESSION['login_return_path'] = '/boards/records.php';
    header('Location: /line/login.php');
    exit;
}
try {
    $pdo = groups_open();
} catch (Throwable $e) {
    error_log('boards records open failed: ' . $e->getMessage());
    groups_render_message('ポスター貼りツール', '記録を読み込めませんでした。', 500);
}

$notice = '';
$error = '';
if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
    $action = (string)($_POST['action'] ?? '');
    if (!groups_check_csrf($_POST['csrf'] ?? null)) {
        $error = '画面の有効期限が切れました。ページを再読み込みしてください。';
        $action = '';
    }
    try {
        if ($action === 'create') {
            $group = groups_find($pdo, (string)($_POST['group'] ?? ''));
            if ($group === null) {
                throw new GroupsDenied('グループを選択してください。');
            }
            $record = boards_record_create($pdo, $group, $user, (string)($_POST['municipality'] ?? ''), (string)($_POST['note'] ?? ''));
            $item = groups_item_find($pdo, 'boards', $record);
            header('Location: ' . (string)($item['url'] ?? '/boards/records.php'), true, 303);
            exit;
        }
        if ($action === 'delete') {
            $record = (string)($_POST['record'] ?? '');
            $item = preg_match(GROUPS_SLUG_PATTERN, $record) === 1 ? groups_item_find($pdo, 'boards', $record) : null;
            $group = $item !== null ? groups_find_by_id($pdo, (int)$item['group_id']) : null;
            if ($item === null || $group === null) {
                throw new GroupsDenied('記録が見つかりません（削除済みです）。');
            }
            boards_record_delete($pdo, $group, $user, $record, ($_POST['confirm'] ?? '') === '1');
            $notice = '記録「' . $item['title'] . '」を削除しました。';
        }
    } catch (GroupsDenied $e) {
        $error = $e->getMessage();
    } catch (Throwable $e) {
        error_log('boards records action failed: ' . $e->getMessage());
        $error = '処理に失敗しました。';
    }
}

$isAdmin = poster_boards_is_admin($user);
$records = boards_records_for_user($pdo, $user);
$groups = groups_for_user($pdo, $user);
$manageable = array_values(array_filter($groups, static fn(array $g): bool => $g['status'] === 'active' && groups_can_manage($g, $g['role'])));
$counts = [];
foreach ($manageable as $g) {
    $counts[$g['slug']] = count(groups_items($pdo, (int)$g['id'], 'boards'));
}
$municipalities = $manageable !== [] ? boards_record_municipalities() : [];

ob_start();
?>
<header class="docs-hero">
    <h1>ポスター貼りツール</h1>
    <p>選挙ポスターを、グループのボランティアで分担して貼るための地図です。貼り終えた掲示場を記録すると、他の人の地図にもすぐ反映され、残りの掲示場を確認できます。記録を閲覧できるのはグループの参加者だけで、他のグループや<a href="/boards/">共有の記録</a>（誰でも閲覧できる記録）とは別に保存されます。</p>
</header>
<?php if ($notice !== ''): ?><p class="groups-notice" role="status"><?php echo groups_h($notice); ?></p><?php endif; ?>
<?php if ($error !== ''): ?><p class="groups-error" role="alert"><?php echo groups_h($error); ?></p><?php endif; ?>

<section class="docs-section">
    <h2>利用できる記録</h2>
    <?php if ($records === []): ?>
        <p>記録はまだありません。<?php echo $manageable === [] ? 'グループの管理者が記録を作成すると、ここに表示されます。' : '下のフォームから作成してください。'; ?></p>
    <?php else: ?>
        <ul class="groups-list">
            <?php foreach ($records as $r): ?>
                <li>
                    <a href="<?php echo groups_h($r['url']); ?>"><?php echo groups_h($r['title']); ?></a>
                    <span class="note">グループ「<?php echo groups_h($r['group_name']); ?>」<?php echo $r['group_status'] === 'closed' ? '・閉鎖中' : ''; ?>・<?php echo groups_h(groups_jst($r['created_at'])); ?> に作成</span>
                    <?php if ($r['can_manage']): ?>
                        <form method="post" class="groups-inline boards-record-delete" data-confirm="記録「<?php echo groups_h($r['title']); ?>」を削除します。状態・コメント・履歴もすべて削除され、元に戻せません。">
                            <?php echo groups_form_fields('delete'); ?>
                            <input type="hidden" name="record" value="<?php echo groups_h($r['slug']); ?>">
                            <label class="groups-check"><input type="checkbox" name="confirm" value="1" required> <span>元に戻せないことを確認しました</span></label>
                            <button class="button-danger" type="submit">削除</button>
                        </form>
                    <?php endif; ?>
                </li>
            <?php endforeach; ?>
        </ul>
    <?php endif; ?>
</section>

<section class="docs-section" id="howto">
    <h2>使い方</h2>
    <h3>準備（グループの管理者）</h3>
    <ol>
        <li><a href="/groups/">グループ</a>を作成します。作成した人が管理者になります。</li>
        <li>このページの下の「記録の作成」で、自治体を選択して記録を作成します。備考に選挙の名前（例: 2027年4月 市議選）を入力しておくと、複数の記録を区別できます。</li>
        <li><a href="/groups/">グループの画面</a>で招待リンクを作成し、LINE で送るか、集会などで QR コードを見せます。招待を受けた人は、LINE でログインすると参加できます。</li>
    </ol>
    <h3>ポスター貼り（ボランティア）</h3>
    <ol>
        <li><b>地図を開く</b>: <a href="/boards/records.php">ポスター貼りツール</a>の「利用できる記録」から、記録の地図を開きます。区のある市では、地図の上部の「市全体」を区に切り替えると、その区の掲示場だけが表示されます。</li>
        <li><b>近くの掲示場へ行く</b>: 「現在地を追跡」を押すと、移動に合わせて地図が動きます。掲示場の番号を押すと、設置場所の説明と Google マップへのリンクが表示されます。</li>
        <li><b>状態を記録する</b>: 掲示場の番号を押して、作業を始めたら「着手」、貼り終えたら「掲示」を選びます。破損や他のポスターなどで貼れない場合は「異常」を選び、コメントに状況を記入します。</li>
        <li><b>残りを確認する</b>: 記録は他の人の地図にもすぐ反映されます。地図の右下に状態ごとの数が表示されるので、残りの数を確認できます。「一覧」では掲示場を表で確認できます。</li>
    </ol>
    <p>ポスターをはがす作業では、新しい記録を作成すれば同じ手順で利用できます（はがし終えたら「掲示」を選びます）。詳しい説明は、地図の「使い方」でも確認できます。</p>
</section>

<section class="docs-section">
    <h2>記録の作成</h2>
    <p class="site-callout"><strong>利用したい自治体が一覧にない場合は、サイト管理者に追加を依頼してください。</strong>
        記録を作成できるのは、掲示場の一覧を取り込んだ自治体だけです。グループの管理者からの依頼を受けて、選挙管理委員会が公表している一覧から取り込みます。追加した自治体は、他のグループや共有の記録でも利用できます。
        <a href="/support/#boards-list">一覧の追加を依頼する方法</a></p>
    <?php if ($manageable === []): ?>
        <p>記録を作成できるのは、グループの管理者です。<a href="/groups/">グループ</a>を作成すると、作成した人が管理者になります。既存のグループに参加するには、管理者から招待リンクを受け取ってください。</p>
    <?php else: ?>
        <p>自治体を選択して作成します。作成した記録を閲覧・編集できるのは、そのグループの参加者だけです。
            1 つのグループで <?php echo BOARDS_RECORD_LIMIT; ?> 件まで作成できます<?php echo $isAdmin ? '（サイト管理者は上限なし）' : ''; ?>。選択できるのは、掲示場の一覧がある自治体だけです。</p>
        <form method="post" class="groups-form">
            <?php echo groups_form_fields('create'); ?>
            <label class="field"><span>グループ</span><select name="group" required>
                <?php foreach ($manageable as $g): ?>
                    <option value="<?php echo groups_h($g['slug']); ?>"><?php echo groups_h($g['name']); ?>（現在の記録 <?php echo (int)$counts[$g['slug']]; ?>）</option>
                <?php endforeach; ?>
            </select></label>
            <label class="field"><span>自治体</span><select name="municipality" required>
                <?php foreach ($municipalities as $slug => $name): ?>
                    <option value="<?php echo groups_h($slug); ?>"><?php echo groups_h($name . (($listNotice = poster_boards_list_notice((string)$slug)) !== null ? '（' . $listNotice['label'] . '）' : '')); ?></option>
                <?php endforeach; ?>
            </select></label>
            <label class="field"><span>備考（任意。例: 2027年4月 市議選）</span><input type="text" name="note" maxlength="<?php echo BOARDS_RECORD_NOTE_MAX; ?>"></label>
            <button class="button" type="submit">記録を作成</button>
        </form>
        <p class="note">ボランティアを招待するには、<a href="/groups/">グループの画面</a>で招待リンクを作成し、LINE で送るか QR コードを見せてください。</p>
    <?php endif; ?>
</section>
<script>
document.querySelectorAll('form[data-confirm]').forEach(function (f) {
    f.addEventListener('submit', function (e) { if (!window.confirm(f.getAttribute('data-confirm'))) e.preventDefault(); });
});
</script>
<?php
groups_render('ポスター貼りツール', (string)ob_get_clean());
