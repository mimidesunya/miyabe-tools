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
    groups_render_message('ポスター貼りツール', '記録を開けませんでした。', 500);
}

$notice = '';
$error = '';
if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
    $action = (string)($_POST['action'] ?? '');
    if (!groups_check_csrf($_POST['csrf'] ?? null)) {
        $error = '画面を開き直してください（合言葉が合いません）。';
        $action = '';
    }
    try {
        if ($action === 'create') {
            $group = groups_find($pdo, (string)($_POST['group'] ?? ''));
            if ($group === null) {
                throw new GroupsDenied('グループを選んでください。');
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
                throw new GroupsDenied('記録が見つかりません（もう消されています）。');
            }
            boards_record_delete($pdo, $group, $user, $record, ($_POST['confirm'] ?? '') === '1');
            $notice = '記録「' . $item['title'] . '」を消しました。元に戻せません。';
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
    <p>選挙ポスターを、グループのボランティアで手分けして貼るための地図です。貼った掲示場に印を付けると、ほかの人の地図にもすぐ出て、どこが残っているかが分かります。印はグループに入っている人だけが見られ、ほかのグループや<a href="/boards/">共有の記録</a>（誰でも見られる記録）とは別に残ります。</p>
</header>
<?php if ($notice !== ''): ?><p class="groups-notice" role="status"><?php echo groups_h($notice); ?></p><?php endif; ?>
<?php if ($error !== ''): ?><p class="groups-error" role="alert"><?php echo groups_h($error); ?></p><?php endif; ?>

<section class="docs-section">
    <h2>使える記録</h2>
    <?php if ($records === []): ?>
        <p>まだありません。<?php echo $manageable === [] ? 'グループの管理者が記録を作ると、ボランティアはここから開けます。' : '下で作ってください。'; ?></p>
    <?php else: ?>
        <ul class="groups-list">
            <?php foreach ($records as $r): ?>
                <li>
                    <a href="<?php echo groups_h($r['url']); ?>"><?php echo groups_h($r['title']); ?></a>
                    <span class="note">グループ「<?php echo groups_h($r['group_name']); ?>」<?php echo $r['group_status'] === 'closed' ? '・閉じています' : ''; ?>・<?php echo groups_h(groups_jst($r['created_at'])); ?> に作った</span>
                    <?php if ($r['can_manage']): ?>
                        <form method="post" class="groups-inline boards-record-delete" data-confirm="記録「<?php echo groups_h($r['title']); ?>」を消します。状態とコメントと履歴を全部消し、元に戻せません。">
                            <?php echo groups_form_fields('delete'); ?>
                            <input type="hidden" name="record" value="<?php echo groups_h($r['slug']); ?>">
                            <label class="groups-check"><input type="checkbox" name="confirm" value="1" required> <span>元に戻せないことを確かめました</span></label>
                            <button class="button-danger" type="submit">消す</button>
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
        <li><a href="/groups/">グループ</a>を作ります。作った人が管理者になります。</li>
        <li>このページの下の「記録を作る」で、自治体を選んで記録を作ります。添え書きに選挙の名前（例: 2027年4月 市議選）を入れておくと、あとで見分けられます。</li>
        <li><a href="/groups/">グループの画面</a>で招待リンクを作り、LINE で送るか、集まりで QR コードを見せます。受け取った人は、LINE でログインすると入れます。</li>
    </ol>
    <h3>貼る（ボランティア）</h3>
    <ol>
        <li><b>地図を開く</b>: <a href="/boards/records.php">ポスター貼りツール</a>の「使える記録」から、記録の地図を開きます。区のある市では、地図の上の「市全体」を区に切り替えると、その区の掲示場だけが出ます。</li>
        <li><b>近くの掲示場へ行く</b>: 「現在地を追う」を押すと、歩くのに合わせて地図が動きます。掲示場の番号を押すと、設置場所の説明と Google マップで開くリンクが出ます。</li>
        <li><b>貼ったら印を付ける</b>: 掲示場の番号を押して、貼り始めたら「着手」、貼り終えたら「掲示」を選びます。壊れている・ほかのポスターでふさがっているなどで貼れないときは「異常」にして、コメントに様子を書きます。</li>
        <li><b>残りを確かめる</b>: 印はほかの人の地図にもすぐ出ます。地図の右下に状態ごとの数が出るので、あと何か所残っているかが分かります。「一覧」では掲示場を表で見られます。</li>
    </ol>
    <p>ポスターをはがすときは、新しく記録を作ると、同じ手順で使えます（はがし終えたら「掲示」にします）。地図の「使い方」のボタンからも、くわしい説明を見られます。</p>
</section>

<section class="docs-section">
    <h2>記録を作る</h2>
    <p class="site-callout"><strong>使いたい自治体が選べないときは、サイト管理者に追加を依頼してください。</strong>
        記録を作れるのは、掲示場の一覧を取り込んだ自治体だけです。グループの管理者が依頼すれば、選挙管理委員会が公表している一覧から取り込みます。追加した自治体は、ほかのグループや共有の記録でも使えるようになります。
        <a href="/support/#boards-list">一覧の追加の頼み方</a></p>
    <?php if ($manageable === []): ?>
        <p>記録を作れるのは、グループの管理者です。<a href="/groups/">グループ</a>を作ると、作った人が管理者になります。グループに入るには、管理者から招待リンクをもらってください。</p>
    <?php else: ?>
        <p>自治体を選んで作ります。作った記録は、そのグループに入っている人だけが見て、書けます。
            1 つのグループで <?php echo BOARDS_RECORD_LIMIT; ?> 件まで作れます<?php echo $isAdmin ? '（サイト管理者は上限なし）' : ''; ?>。選べるのは、掲示場の一覧がある自治体だけです。</p>
        <form method="post" class="groups-form">
            <?php echo groups_form_fields('create'); ?>
            <label class="field"><span>グループ</span><select name="group" required>
                <?php foreach ($manageable as $g): ?>
                    <option value="<?php echo groups_h($g['slug']); ?>"><?php echo groups_h($g['name']); ?>（いまの記録 <?php echo (int)$counts[$g['slug']]; ?>）</option>
                <?php endforeach; ?>
            </select></label>
            <label class="field"><span>自治体</span><select name="municipality" required>
                <?php foreach ($municipalities as $slug => $name): ?>
                    <option value="<?php echo groups_h($slug); ?>"><?php echo groups_h($name . (($listNotice = poster_boards_list_notice((string)$slug)) !== null ? '（' . $listNotice['label'] . '）' : '')); ?></option>
                <?php endforeach; ?>
            </select></label>
            <label class="field"><span>添え書き（なくてもよい。例: 2027年4月 市議選）</span><input type="text" name="note" maxlength="<?php echo BOARDS_RECORD_NOTE_MAX; ?>"></label>
            <button class="button" type="submit">記録を作る</button>
        </form>
        <p class="note">ボランティアを招くには、<a href="/groups/">グループの画面</a>で招待リンクを作り、LINE で送るか QR コードを見せてください。</p>
    <?php endif; ?>
</section>
<script>
document.querySelectorAll('form[data-confirm]').forEach(function (f) {
    f.addEventListener('submit', function (e) { if (!window.confirm(f.getAttribute('data-confirm'))) e.preventDefault(); });
});
</script>
<?php
groups_render('ポスター貼りツール', (string)ob_get_clean());
