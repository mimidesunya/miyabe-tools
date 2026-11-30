<?php
declare(strict_types=1);

// 行政文書を送る（/gyosei/submit/）。
//   GET                 受付の画面
//   POST                受け取って本番の非公開の置き場へ入れ、知らせのメールを _outbox に書く → ?done=<受付番号> へ
//   GET ?done=<受付番号>  受け付けた知らせ
// 送られた物はここでは公開しない。仕組みは lib/gyosei_submit.php と doc/gyosei.md の「受け付ける仕組み」。

require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 3) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_submit.php';

function submit_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

$inbox = gyosei_inbox_dir();
$now = time();
$errors = [];
$fields = array_fill_keys(array_keys(GYOSEI_SUBMIT_LIMITS), '') + ['route' => '公開請求'];
$doneId = '';
$broken = false;

try {
    if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
        if ($_POST === [] && (int)($_SERVER['CONTENT_LENGTH'] ?? 0) > 0) {
            // post_max_size を超えると PHP は中身を捨てる。
            $errors[] = 'ファイルが大きすぎます。1 回の合計は 100MB までです。分けて送ってください。';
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
                header('Location: /gyosei/submit/?done=' . rawurlencode((string)$result['submission']['id']), true, 303);
                exit;
            }
            $errors = $result['errors'] ?? [];
            $fields = array_merge($fields, $result['fields'] ?? []);
        }
        http_response_code(422);
    } elseif (preg_match(GYOSEI_SUBMIT_ID_PATTERN, (string)($_GET['done'] ?? '')) === 1) {
        $doneId = (string)$_GET['done'];
    }
    $token = gyosei_submit_token(gyosei_submit_secret($inbox), $now);
} catch (Throwable $exception) {
    error_log('gyosei submit: ' . $exception->getMessage());
    http_response_code(503);
    $broken = true;
    $token = '';
}

$title = '行政文書を送る｜行政文書｜自治体マップ';
$description = '情報公開請求で開示された文書など、手に入れた行政文書を送ってください。中身を確かめてから公開します。';
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo submit_h($title); ?></title>
<?php if ($doneId !== '' || $errors !== [] || $broken): ?>
    <meta name="robots" content="noindex">
<?php endif; ?>
<?php echo site_render_page_meta($title, $description, '/gyosei/submit/'); ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo submit_h(site_asset_url('gyosei/gyosei.css')); ?>">
</head>
<body>
<?php echo site_render_header('gyosei'); ?>

<main id="main" class="gyosei-page">
    <nav class="gyosei-trail" aria-label="現在地"><a href="/gyosei/">行政文書</a></nav>
<?php if ($doneId !== ''): ?>
    <header class="gyosei-head">
        <h1>受け付けました</h1>
        <p class="gyosei-summary">受付番号は <strong><?php echo submit_h($doneId); ?></strong> です。</p>
    </header>
    <ul class="gyosei-notes">
        <li>中身を確かめてから公開します。公開するかどうか、いつ公開するかは、お約束できません。</li>
        <li>連絡先を書いた方には、こちらから問い合わせることがあります。</li>
        <li>取り下げたいときは、受付番号を添えて<a href="/support/">サポート</a>の窓口へ連絡してください。</li>
    </ul>
    <p><a href="/gyosei/">行政文書の一覧へ戻る</a></p>
<?php elseif ($broken): ?>
    <h1>いまは受け付けられません</h1>
    <p>受付の置き場に書けませんでした。時間をおいて、もう一度開いてください。</p>
<?php else: ?>
    <header class="gyosei-head">
        <h1>行政文書を送る</h1>
        <p class="gyosei-summary">情報公開請求で開示された文書や、役所から受け取った文書を送ってください。届いた物は、公開する前にこちらで中身を確かめます。</p>
    </header>
    <ul class="gyosei-notes">
        <li>確かめるのは、個人の名前・住所・電話番号、黒塗りの漏れ、送った方が分かる書き込みが無いかです。公開するかどうかは、こちらで決めます。</li>
        <li>請求書・決定通知・封筒など、あなたの名前や住所が書いてある紙は送らなくてかまいません。送るときは、名前と住所を消してください。</li>
        <li>名前と連絡先は書かなくても送れます。書いたときも公開しません（<a href="/privacy/">プライバシーポリシー</a>）。</li>
    </ul>

<?php if ($errors !== []): ?>
    <div class="gyosei-form-errors" role="alert">
        <p>送れませんでした。</p>
        <ul>
<?php foreach ($errors as $error): ?>
            <li><?php echo submit_h($error); ?></li>
<?php endforeach; ?>
        </ul>
<?php if ($_POST !== []): ?>
        <p>ファイルはもう一度選んでください。</p>
<?php endif; ?>
    </div>
<?php endif; ?>

    <form class="gyosei-form" method="post" action="/gyosei/submit/" enctype="multipart/form-data">
        <input type="hidden" name="token" value="<?php echo submit_h($token); ?>">
        <div class="gyosei-trap" aria-hidden="true">
            <label>この欄は空のままにしてください <input type="text" name="website" value="" tabindex="-1" autocomplete="off"></label>
        </div>

        <div class="field">
            <label class="field-label" for="submit-files">ファイル（必須）</label>
            <input id="submit-files" type="file" name="files[]" multiple required accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" aria-describedby="submit-files-note">
            <p class="note" id="submit-files-note">PDF・JPEG・PNG。1 回に <?php echo GYOSEI_SUBMIT_MAX_FILES; ?> 個・合計 100MB まで。写真は 1 頁ずつの画像でかまいません。</p>
            <p class="note gyosei-form-picked" id="submit-files-picked" aria-live="polite"></p>
        </div>

        <div class="field">
            <label class="field-label" for="submit-agency">機関（必須）</label>
            <input id="submit-agency" type="text" name="agency" required maxlength="<?php echo GYOSEI_SUBMIT_LIMITS['agency']; ?>" value="<?php echo submit_h($fields['agency']); ?>" placeholder="例: 川崎市、法務省、○○県教育委員会">
        </div>

        <div class="field">
            <label class="field-label" for="submit-title">何の文書か（必須）</label>
            <input id="submit-title" type="text" name="title" required maxlength="<?php echo GYOSEI_SUBMIT_LIMITS['title']; ?>" value="<?php echo submit_h($fields['title']); ?>" placeholder="例: 人権啓発事業の補助金の実績報告書">
        </div>

        <fieldset class="field gyosei-form-choices">
            <legend class="field-label">手に入れた経路</legend>
<?php foreach (GYOSEI_SUBMIT_ROUTES as $key => $label): ?>
            <label><input type="radio" name="route" value="<?php echo submit_h($key); ?>"<?php echo $fields['route'] === $key ? ' checked' : ''; ?>> <?php echo submit_h($label); ?></label>
<?php endforeach; ?>
        </fieldset>

        <div class="field">
            <label class="field-label" for="submit-obtained">手に入れた日（任意）</label>
            <input id="submit-obtained" type="text" name="obtained_on" maxlength="<?php echo GYOSEI_SUBMIT_LIMITS['obtained_on']; ?>" value="<?php echo submit_h($fields['obtained_on']); ?>" placeholder="例: 2026年10月">
        </div>

        <div class="field">
            <label class="field-label" for="submit-description">説明（任意）</label>
            <textarea id="submit-description" name="description" rows="6" maxlength="<?php echo GYOSEI_SUBMIT_LIMITS['description']; ?>" placeholder="請求した内容、黒塗りの部分、気をつけてほしいことなど"><?php echo submit_h($fields['description']); ?></textarea>
        </div>

        <div class="gyosei-form-pair">
            <div class="field">
                <label class="field-label" for="submit-name">名前（任意・公開しません）</label>
                <input id="submit-name" type="text" name="name" maxlength="<?php echo GYOSEI_SUBMIT_LIMITS['name']; ?>" value="<?php echo submit_h($fields['name']); ?>" autocomplete="name">
            </div>
            <div class="field">
                <label class="field-label" for="submit-contact">連絡先のメール（任意・公開しません）</label>
                <input id="submit-contact" type="email" name="contact" maxlength="<?php echo GYOSEI_SUBMIT_LIMITS['contact']; ?>" value="<?php echo submit_h($fields['contact']); ?>" autocomplete="email">
            </div>
        </div>

        <label class="gyosei-form-consent">
            <input type="checkbox" name="consent" value="1" required>
            <span>公開してよい文書で、送ってかまわない物です。公開の前に、こちらで個人の情報などを確かめ、公開するかを決めることを了承します。</span>
        </label>

        <p><button class="button" type="submit" id="submit-send">送る</button></p>
    </form>
<?php endif; ?>
</main>

<?php echo site_render_footer(); ?>
<?php if ($doneId === '' && !$broken): ?>
<script>
(function () {
    var input = document.getElementById('submit-files');
    var picked = document.getElementById('submit-files-picked');
    var form = input && input.form;
    var send = document.getElementById('submit-send');
    var limit = <?php echo GYOSEI_SUBMIT_MAX_BYTES; ?>;
    var maxFiles = <?php echo GYOSEI_SUBMIT_MAX_FILES; ?>;
    if (!input || !picked || !form || !send) {
        return;
    }
    function label(bytes) {
        return bytes >= 1e6 ? (bytes / 1e6).toFixed(1) + 'MB' : Math.max(1, Math.round(bytes / 1e3)) + 'KB';
    }
    input.addEventListener('change', function () {
        var total = 0;
        for (var i = 0; i < input.files.length; i++) {
            total += input.files[i].size;
        }
        var text = input.files.length + ' 個・' + label(total);
        var problem = '';
        if (input.files.length > maxFiles) {
            problem = maxFiles + ' 個を超えています。分けて送ってください。';
        } else if (total > limit) {
            problem = '合計が 100MB を超えています。分けて送ってください。';
        }
        picked.textContent = problem ? text + '。' + problem : text;
        picked.classList.toggle('gyosei-form-over', problem !== '');
        input.setCustomValidity(problem);
    });
    form.addEventListener('submit', function () {
        send.disabled = true;
        send.textContent = '送っています…';
    });
})();
</script>
<?php endif; ?>
</body>
</html>
