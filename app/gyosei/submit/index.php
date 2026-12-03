<?php
declare(strict_types=1);

// 行政文書を送る（/gyosei/submit/）。トップや行政文書の入口の「ポスト」も、ここへ送る。
//   GET                     受付の頁（ポストと、たたんだ書き添えの欄）
//   GET  ?token=1            新しい時刻の印（JSON。ポストが印を取り直す）
//   POST                    受け取って本番の非公開の置き場へ入れ、知らせのメールを _outbox に書く
//                           → JSON を求められたら {ok, id, key}、ふつうのフォームなら ?done=<受付番号> へ
//   POST action=annotate     送ったあとの書き添え（id・key と欄。JSON）
//   GET  ?done=<受付番号>     受け付けた知らせ（JavaScript の無いとき）
// 送られた物はここでは公開しない。仕組みは lib/gyosei_submit.php と doc/gyosei.md の「受け付ける仕組み」。

require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_submit.php';

function submit_json(int $status, array $body): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=UTF-8');
    header('Cache-Control: no-store');
    echo json_encode($body, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

$inbox = gyosei_inbox_dir();
$now = time();
$method = (string)($_SERVER['REQUEST_METHOD'] ?? 'GET');
$wantsJson = str_contains((string)($_SERVER['HTTP_ACCEPT'] ?? ''), 'application/json');
$errors = [];
$fields = array_fill_keys(array_keys(GYOSEI_SUBMIT_LIMITS), '') + ['route' => ''];
$doneId = '';
$broken = false;
$token = '';
header('Cache-Control: no-store');

try {
    if ($method === 'GET' && isset($_GET['token'])) {
        submit_json(200, ['token' => gyosei_submit_token(gyosei_submit_secret($inbox), $now)]);
    }
    if ($method === 'POST' && ($_POST['action'] ?? '') === 'annotate') {
        $result = gyosei_submit_annotate($inbox, $_POST, $now);
        if (isset($result['submission'])) {
            submit_json(200, ['ok' => true]);
        }
        submit_json(422, ['ok' => false, 'errors' => $result['errors'] ?? []]);
    }
    if ($method === 'POST') {
        if ($_POST === [] && (int)($_SERVER['CONTENT_LENGTH'] ?? 0) > 0) {
            // post_max_size を超えると PHP は中身を捨てる。
            $errors[] = 'ファイルが大きすぎます。1 回の合計は 100MB までです。分けて送ってください。';
            if ($wantsJson) {
                submit_json(413, ['ok' => false, 'errors' => $errors]);
            }
        } else {
            $result = gyosei_submit_handle(
                $inbox,
                $_POST,
                gyosei_submit_normalize_files($_FILES['files'] ?? null),
                $_SERVER,
                $now,
                static fn(string $from, string $to): bool => move_uploaded_file($from, $to)
            );
            if (isset($result['submission'])) {
                $id = (string)$result['submission']['id'];
                if ($wantsJson) {
                    // 罠の欄で捨てた物にも同じ形で返す（機械に見分けさせない）。
                    submit_json(200, ['ok' => true, 'id' => $id, 'key' => gyosei_submit_annotate_key(gyosei_submit_secret($inbox), $id)]);
                }
                header('Location: /gyosei/submit/?done=' . rawurlencode($id), true, 303);
                exit;
            }
            $errors = $result['errors'] ?? [];
            $fields = array_merge($fields, $result['fields'] ?? []);
            if ($wantsJson) {
                submit_json(422, ['ok' => false, 'errors' => $errors, 'token' => !empty($result['token_error'])]);
            }
        }
        http_response_code(422);
    } elseif (preg_match(GYOSEI_SUBMIT_ID_PATTERN, (string)($_GET['done'] ?? '')) === 1) {
        $doneId = (string)$_GET['done'];
    }
    $token = gyosei_submit_token(gyosei_submit_secret($inbox), $now);
} catch (Throwable $exception) {
    error_log('gyosei submit: ' . $exception->getMessage());
    if ($wantsJson) {
        submit_json(503, ['ok' => false, 'errors' => ['いまは受け付けられません。時間をおいて、もう一度送ってください。']]);
    }
    http_response_code(503);
    $broken = true;
}

$title = '行政文書を送る｜行政文書｜自治体マップ';
$description = '情報公開請求で開示された文書など、手に入れた行政文書をファイルを入れるだけで送れます。名前は要りません。中身を確かめてから公開します。';
$filled = array_filter($fields, static fn(string $value): bool => $value !== '') !== [];
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo gyosei_submit_h($title); ?></title>
<?php if ($doneId !== '' || $errors !== [] || $broken): ?>
    <meta name="robots" content="noindex">
<?php endif; ?>
<?php echo site_render_page_meta($title, $description, '/gyosei/submit/'); ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo gyosei_submit_h(site_asset_url('gyosei/gyosei.css')); ?>">
    <?php echo gyosei_post_assets(); ?>
</head>
<body>
<?php echo site_render_header('gyosei'); ?>

<main id="main" class="gyosei-page">
    <nav class="gyosei-trail" aria-label="現在地"><a href="/gyosei/">行政文書</a></nav>
<?php if ($doneId !== ''): ?>
    <header class="gyosei-head">
        <h1>受け付けました</h1>
        <p class="gyosei-summary">受付番号は <strong><?php echo gyosei_submit_h($doneId); ?></strong> です。</p>
    </header>
    <ul class="gyosei-notes">
        <li>中身を確かめてから公開します。公開するかどうか、いつ公開するかは、お約束できません。</li>
        <li>連絡先を書いた方には、こちらから問い合わせることがあります。</li>
        <li>取り下げたいときや、書き添えたいことがあるときは、受付番号を添えて<a href="/support/">サポート</a>の窓口へ連絡してください。</li>
    </ul>
    <p><a href="/gyosei/submit/">ほかの文書も送る</a>・<a href="/gyosei/">行政文書の一覧へ戻る</a></p>
<?php elseif ($broken): ?>
    <h1>いまは受け付けられません</h1>
    <p>受付の置き場に書けませんでした。時間をおいて、もう一度開いてください。</p>
<?php else: ?>
    <header class="gyosei-head">
        <h1>行政文書を送る</h1>
        <p class="gyosei-summary">情報公開請求で開示された文書や、役所から受け取った文書を送ってください。ファイルを入れるだけで送れます。名前は要りません。</p>
    </header>

<?php if ($errors !== []): ?>
    <div class="gyosei-form-errors" role="alert">
        <p>送れませんでした。</p>
        <ul>
<?php foreach ($errors as $error): ?>
            <li><?php echo gyosei_submit_h($error); ?></li>
<?php endforeach; ?>
        </ul>
<?php if ($_POST !== []): ?>
        <p>ファイルはもう一度選んでください。</p>
<?php endif; ?>
    </div>
<?php endif; ?>

    <?php echo gyosei_post_render($token, [
        'prefix' => 'submit',
        'heading' => null,
        'lead' => '',
        'with_fields' => true,
        'values' => $fields,
        'open' => $filled,
    ]); ?>

    <section class="gyosei-section">
        <h2>送る前に</h2>
        <ul class="gyosei-notes">
            <li>届いた物は、公開する前にこちらで中身を確かめます。確かめるのは、個人の名前・住所・電話番号、黒塗りの漏れ、送った方が分かる書き込みが無いかです。公開するかどうかは、こちらで決めます。</li>
            <li>請求書・決定通知・封筒など、あなたの名前や住所が書いてある紙は送らなくてかまいません。送るときは、名前と住所を消してください。</li>
            <li>名前と連絡先は書かなくても送れます。書いたときも公開しません（<a href="/privacy/#gyosei-submit">プライバシーポリシー</a>）。</li>
            <li>間違えて送ったときや取り下げたいときは、受付番号を添えて<a href="/support/">サポート</a>の窓口へ連絡してください。</li>
        </ul>
    </section>
<?php endif; ?>
</main>

<?php echo site_render_footer(); ?>
</body>
</html>
