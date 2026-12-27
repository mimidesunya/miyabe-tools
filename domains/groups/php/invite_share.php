<?php
declare(strict_types=1);

// 作った招待リンクを渡すための欄（リンク・写す・LINE で送る・QR・印刷）。doc/groups.md 2.3・R15。
// グループの画面と、署名マップの名簿の管理者の画面が使う。見た目は groups.css と canvass.css の .invite-share。

require_once __DIR__ . '/groups.php';
require_once dirname(__DIR__, 3) . '/lib/qr.php';
require_once dirname(__DIR__, 3) . '/lib/site_assets.php';

/** 招待リンクの URL。 */
function groups_invite_url(string $token): string
{
    return site_base_url() . '/groups/join.php?t=' . $token;
}

/**
 * 作った直後の招待リンクの欄。鍵はここでしか出さないので、QR もこのときだけ作る。
 * @param array{token: string, role: string, max_uses: int, expires_at: string} $invite
 */
function groups_invite_share_html(array $group, array $invite): string
{
    $h = static fn(mixed $v): string => htmlspecialchars((string)$v, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    $url = groups_invite_url($invite['token']);
    $roleLabel = GROUPS_ROLE_LABELS[$invite['role']] ?? 'ボランティア';
    $expires = groups_jst($invite['expires_at']);
    $uses = (int)$invite['max_uses'];
    $line = 'https://line.me/R/share?text=' . rawurlencode('「' . $group['name'] . '」への招待です。リンクを開いて LINE でログインすると、' . $roleLabel . 'として参加できます。' . "\n" . $url);
    $qr = qr_svg($url, '「' . $group['name'] . '」への招待の QR コード');
    ob_start();
    ?>
    <section class="invite-share" aria-labelledby="invite-share-title">
        <h2 id="invite-share-title">作成した招待リンク</h2>
        <p class="invite-print-title">「<?php echo $h($group['name']); ?>」への招待</p>
        <p><?php echo $h($roleLabel); ?>として <?php echo $uses; ?> 人まで、<?php echo $h($expires); ?> まで有効です。
            <strong class="invite-screen-only">このリンクと QR コードが表示されるのは今回だけです</strong><span class="invite-screen-only">（後から確認できません。紛失した場合は再作成してください）。</span></p>
        <p class="invite-screen-only"><input type="text" class="invite-url" value="<?php echo $h($url); ?>" readonly aria-label="招待リンク"></p>
        <p class="invite-actions invite-screen-only">
            <button class="button invite-copy" type="button">リンクをコピー</button>
            <a class="button-quiet" href="<?php echo $h($line); ?>" target="_blank" rel="noopener">LINE で送る</a>
            <button class="button-quiet invite-print" type="button">印刷する</button>
        </p>
        <figure class="invite-qr">
            <?php echo $qr; ?>
            <figcaption>スマホのカメラで読み取り、開いた画面から LINE でログインすると参加できます。</figcaption>
        </figure>
        <p class="note invite-screen-only">QR コードを見た人や、写真に撮った人も参加できます（<?php echo $uses; ?> 人まで・期限まで）。集会などで見せる場合は、人数と期限を限定してください。不要になったリンクは取り消してください。</p>
    </section>
    <script>
    (function () {
        var box = document.currentScript.previousElementSibling;
        var input = box.querySelector('.invite-url');
        var copy = box.querySelector('.invite-copy');
        copy.addEventListener('click', function () {
            input.select();
            var done = function () { copy.textContent = 'コピーしました'; };
            (navigator.clipboard ? navigator.clipboard.writeText(input.value) : Promise.reject()).then(done, function () { document.execCommand('copy'); done(); });
        });
        box.querySelector('.invite-print').addEventListener('click', function () { window.print(); });
    })();
    </script>
    <?php
    return (string)ob_get_clean();
}
