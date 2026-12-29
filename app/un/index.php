<?php
declare(strict_types=1);

// 国連の人権文書（日本）。条約機関・UPR・特別報告者の文書と、一般的意見・一般的勧告、UHRI の勧告の段落。
//   /un/                       入口（主題・委員会の目次、検索）
//   /un/?topic=<鍵>            主題の文書（言及の多い順）
//   /un/?body=<鍵>             委員会などの文書（年ごと）
//   /un/?recs=1[&topic=][&body=][&p=]  UHRI の勧告の段落
//   /un/?rec=<rec-…>           勧告の段落 1 つ
//   /un/?doc=<id>[&page=N]     文書の文字（頁ごと。長い文書は 40 頁ずつ）
//   /un/?doc=<id>&lang=ja      政府の仮訳の文字（内閣府・こども家庭庁などのサイトにあるもの）
//   /un/?q=<言葉>[&kind=][&body=][&topic=][&p=]  全文検索
// 決まりは doc/un-docs.md。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'site_assets.php';
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'un_docs_search.php';

const UN_PAGES_PER_VIEW = 40;
const UN_RECS_PER_VIEW = 50;
const UN_SEARCH_PER_VIEW = 20;

function un_h(?string $value): string
{
    return htmlspecialchars($value ?? '', ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

/** 検索の抜粋。[[[ ]]] を <mark> に。 */
function un_excerpt_html(string $excerpt): string
{
    return str_replace(['[[[', ']]]'], ['<mark>', '</mark>'], un_h($excerpt));
}

function un_query_url(array $params): string
{
    $params = array_filter($params, static fn($value) => $value !== null && $value !== '');
    return '/un/' . ($params === [] ? '' : '?' . http_build_query($params));
}

function un_get(string $key): string
{
    $value = $_GET[$key] ?? '';
    return is_string($value) ? trim($value) : '';
}

/** 文書の一覧の 1 行。 */
function un_render_document_row(array $document, string $extra = ''): string
{
    $meta = array_filter([(string)($document['symbol'] ?? ''), un_date_label($document),
        (int)$document['pages'] > 0 ? (int)$document['pages'] . un_page_word($document) : '文字なし',
        un_translation($document) !== null ? '政府の仮訳あり' : '']);
    $title = (string)($document['title'] ?? '') !== '' ? (string)$document['title'] : (string)($document['lead'] ?? '');
    return '<li><a href="' . un_h(un_doc_url((string)$document['id'])) . '">' . un_h((string)$document['title_ja']) . '</a>'
        . ($title !== '' ? '<span class="un-title-en">' . un_h($title) . '</span>' : '')
        . '<span class="un-row-meta">' . un_h(implode(' ／ ', $meta)) . ($extra !== '' ? ' ／ ' . $extra : '') . '</span></li>';
}

/** 勧告の段落 1 つ。 */
function un_render_recommendation(array $item, bool $link = true): string
{
    $topics = un_topics();
    $head = array_filter([(string)($item['mandate'] ?? '') !== '' ? (string)$item['mandate'] : un_body_label((string)$item['body']),
        (string)$item['symbol'], un_date_label($item)]);
    $upr = '';
    if (($item['recommending'] ?? []) !== [] || ($item['positions'] ?? []) !== []) {
        $upr = '<p class="un-rec-upr">' . (($item['recommending'] ?? []) !== [] ? '勧告した国: ' . un_h(implode('、', (array)$item['recommending'])) : '')
            . (($item['positions'] ?? []) !== [] ? '　日本の回答: ' . un_h(implode('、', (array)$item['positions'])) : '') . '</p>';
    }
    $chips = '';
    foreach ((array)($item['topics'] ?? []) as $key) {
        if (isset($topics[$key])) {
            $chips .= '<a href="' . un_h(un_query_url(['recs' => '1', 'topic' => $key])) . '">' . un_h($topics[$key]) . '</a>';
        }
    }
    return '<article class="un-rec" id="' . un_h((string)$item['id']) . '">'
        . '<p class="un-rec-head">' . ($link ? '<a href="' . un_h(un_rec_url((string)$item['id'])) . '">' . un_h(implode(' ／ ', $head)) . '</a>' : un_h(implode(' ／ ', $head))) . '</p>'
        . $upr
        . '<p class="un-rec-text" lang="en">' . nl2br(un_h((string)$item['text'])) . '</p>'
        . (($item['themes'] ?? []) !== [] ? '<p class="un-rec-themes" lang="en">' . un_h(implode(' · ', (array)$item['themes'])) . '</p>' : '')
        . ($chips !== '' ? '<p class="un-chips">' . $chips . '</p>' : '')
        . '</article>';
}

/** 検索の箱。 */
function un_render_search_form(string $q = '', string $kind = '', string $body = '', string $topic = '', string $doc = ''): string
{
    $kinds = ['' => '文書と勧告', 'document' => '文書だけ', 'recommendation' => '勧告（UHRI）だけ'];
    $kindOptions = '';
    foreach ($kinds as $key => $label) {
        $kindOptions .= '<option value="' . un_h($key) . '"' . ($key === $kind ? ' selected' : '') . '>' . un_h($label) . '</option>';
    }
    $bodyOptions = '<option value="">委員会など（すべて）</option>';
    foreach (un_bodies() as $key => $label) {
        $bodyOptions .= '<option value="' . un_h($key) . '"' . ($key === $body ? ' selected' : '') . '>' . un_h($label) . '</option>';
    }
    $topicOptions = '<option value="">主題（すべて）</option>';
    foreach (un_topics() as $key => $label) {
        $topicOptions .= '<option value="' . un_h($key) . '"' . ($key === $topic ? ' selected' : '') . '>' . un_h($label) . '</option>';
    }
    $hidden = $doc !== '' ? '<input type="hidden" name="doc_in" value="' . un_h($doc) . '">' : '';
    $filters = $doc !== '' ? '' : <<<HTML
            <div class="un-search-filters">
                <label><span class="visually-hidden">種類</span><select name="kind">{$kindOptions}</select></label>
                <label><span class="visually-hidden">委員会など</span><select name="body">{$bodyOptions}</select></label>
                <label><span class="visually-hidden">主題</span><select name="topic">{$topicOptions}</select></label>
            </div>
HTML;
    $placeholder = $doc !== '' ? 'この文書内を検索' : '例: 部落、hate speech、Ainu';
    $qValue = un_h($q);
    return <<<HTML
        <form class="un-search" action="/un/" method="get" role="search" aria-label="国連の人権文書を検索">
            {$hidden}
            <div class="search-row">
                <label class="visually-hidden" for="un-search-q">検索キーワード</label>
                <input id="un-search-q" name="q" type="search" enterkeyhint="search" autocomplete="off" required value="{$qValue}" placeholder="{$placeholder}">
                <button class="button" type="submit">検索</button>
            </div>
{$filters}
            <p class="un-search-note">本文は英語です（政府の仮訳がある文書は日本語訳も検索します）。部落・ヘイトスピーチ・アイヌ・在日コリアン・技能実習・慰安婦などは、日本語で入力しても対応する英語の語句を検索します。</p>
        </form>
HTML;
}

$documents = un_documents();
$topics = un_topics();
$bodies = un_bodies();
$docId = un_get('doc');
$recId = un_get('rec');
$q = un_get('q');
$topicKey = un_get('topic');
$bodyKey = strtoupper(un_get('body'));
$showRecs = un_get('recs') === '1';
$notFound = false;
$document = null;
$recommendation = null;
$search = null;
$searchError = '';

$lang = 'en';
if ($docId !== '') {
    $document = un_document($docId);
    $notFound = $document === null;
    $translation = $document === null ? null : un_translation($document);
    $lang = un_get('lang') === 'ja' && $translation !== null ? 'ja' : 'en';
} elseif ($recId !== '') {
    $recommendation = un_recommendation($recId);
    $notFound = $recommendation === null;
} elseif ($q !== '') {
    try {
        $search = un_search_execute([
            'q' => $q,
            'kind' => un_get('kind'),
            'body' => $bodyKey,
            'topic' => $topicKey,
            'doc' => un_get('doc_in'),
            'page' => (string)max(1, (int)un_get('p')),
            'per_page' => (string)UN_SEARCH_PER_VIEW,
        ]);
    } catch (UnApiError $error) {
        $searchError = $error->getMessage();
    } catch (Throwable $error) {
        error_log('[un] ' . $error->getMessage());
        $searchError = '検索は現在利用できません。しばらくしてからもう一度お試しください。';
    }
} elseif ($topicKey !== '' && !isset($topics[$topicKey])) {
    $notFound = true;
} elseif ($bodyKey !== '' && !isset($bodies[$bodyKey])) {
    $notFound = true;
}
if ($documents === []) {
    $notFound = true;
}

if ($notFound) {
    http_response_code(404);
    $title = '見つかりません｜国連の人権文書｜自治体マップ';
    $description = 'この文書は掲載していません。';
    $canonical = '/un/';
} elseif ($document !== null && $lang === 'ja') {
    $title = $document['title_ja'] . '（政府の仮訳）｜国連の人権文書｜自治体マップ';
    $description = un_body_label((string)$document['body']) . 'の' . $document['type_ja']
        . ($document['symbol'] !== '' ? '（' . $document['symbol'] . '）' : '') . 'の日本語訳（' . $translation['source_name'] . 'が公開している政府の仮訳）。'
        . (un_date_label($document) !== '' ? un_date_label($document) . '。' : '');
    $canonical = un_translation_url((string)$document['id']);
} elseif ($document !== null) {
    $title = $document['title_ja'] . '｜国連の人権文書｜自治体マップ';
    $description = un_body_label((string)$document['body']) . 'の' . $document['type_ja']
        . ($document['symbol'] !== '' ? '（' . $document['symbol'] . '）' : '') . 'の英語の原文' . ($translation !== null ? '（政府の仮訳つき）' : '') . '。'
        . (un_date_label($document) !== '' ? un_date_label($document) . '。' : '');
    $canonical = un_doc_url((string)$document['id']);
} elseif ($recommendation !== null) {
    $title = ((string)($recommendation['mandate'] ?? '') !== '' ? $recommendation['mandate'] : un_body_label((string)$recommendation['body'])) . 'の勧告（' . $recommendation['symbol'] . '）｜国連の人権文書｜自治体マップ';
    $description = '国連の勧告データベース（UHRI）に収録された、日本に対する勧告の段落。' . mb_substr((string)$recommendation['text'], 0, 80);
    $canonical = un_rec_url((string)$recommendation['id']);
} elseif ($search !== null || $searchError !== '') {
    $title = '「' . $q . '」の検索｜国連の人権文書｜自治体マップ';
    $description = '国連の人権文書（日本）の全文検索。';
    $canonical = '/un/';
} elseif ($showRecs) {
    $title = '国連の勧告（日本）' . ($topicKey !== '' && isset($topics[$topicKey]) ? '：' . $topics[$topicKey] : '') . '｜国連の人権文書｜自治体マップ';
    $description = '国連の勧告データベース（UHRI）から、日本に対する勧告の段落を主題別・委員会別に掲載しています。';
    $canonical = un_query_url(['recs' => '1', 'topic' => $topicKey, 'body' => $bodyKey]);
} elseif ($topicKey !== '') {
    $title = $topics[$topicKey] . 'の国連文書（日本）｜自治体マップ';
    $description = '国連の条約機関・UPR・特別報告者の文書のうち「' . $topics[$topicKey] . '」に言及しているものを、言及の多い順に掲載しています。';
    $canonical = un_query_url(['topic' => $topicKey]);
} elseif ($bodyKey !== '') {
    $title = $bodies[$bodyKey] . 'の日本に関する文書｜国連の人権文書｜自治体マップ';
    $description = $bodies[$bodyKey] . 'が公表した日本に関する文書（' . count(array_filter($documents, static fn($d) => $d['body'] === $bodyKey)) . '本）を年別に掲載しています。';
    $canonical = un_query_url(['body' => $bodyKey]);
} else {
    $title = '国連の人権文書（日本）｜自治体マップ';
    $description = '国連の条約機関・人権理事会・特別報告者が公表した日本に関する文書と勧告を、部落・アイヌ・在日コリアン・ヘイトスピーチなどの主題別に検索できます。';
    $canonical = '/un/';
}
?><!doctype html>
<html lang="ja">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?php echo un_h($title); ?></title>
<?php echo site_render_page_meta($title, $description, $canonical); ?>
<?php if ($search !== null || $searchError !== ''): ?>
    <meta name="robots" content="noindex">
<?php endif; ?>
    <?php echo site_render_favicon_links(); ?>
    <?php echo site_render_stylesheet(); ?>
    <link rel="stylesheet" href="<?php echo un_h(site_asset_url('un/un.css')); ?>">
</head>
<body>
<?php echo site_render_header('un'); ?>

<main id="main" class="un-page">
<?php if ($notFound): ?>
    <nav class="un-trail" aria-label="現在地"><a href="/un/">国連の人権文書</a></nav>
    <h1>見つかりません</h1>
    <p>この文書は掲載していないか、アドレスが変更されました。<a href="/un/">国連の人権文書のトップ</a>から探してください。</p>

<?php elseif ($document !== null): ?>
<?php
    // lang=ja なら政府の仮訳の頁。頁の呼び名・OCR・元の PDF の頁も仮訳のもの。
    $pageSource = $lang === 'ja' ? $translation : $document;
    $docLink = $lang === 'ja' ? un_translation_url((string)$document['id']) : un_doc_url((string)$document['id']);
    $pages = un_document_pages((string)$document['id'], $lang);
    $count = count($pages);
    $word = un_page_word($pageSource);
    $target = max(1, (int)un_get('page'));
    $start = intdiv(min($target, max(1, $count)) - 1, UN_PAGES_PER_VIEW) * UN_PAGES_PER_VIEW + 1;
    $end = min($count, $start + UN_PAGES_PER_VIEW - 1);
    $docTopics = un_document_topics($document);
    $pageUrl = (string)($document['page_url'] ?? '');
    $fileUrl = (string)($document['file_url'] ?? '');
    $ocrPages = un_ocr_pages($pageSource);
    $englishCount = $lang === 'ja' ? (int)($document['pages'] ?? 0) : $count;
?>
    <nav class="un-trail" aria-label="現在地">
        <a href="/un/">国連の人権文書</a>
        <span aria-hidden="true">›</span>
        <a href="<?php echo un_h(un_query_url(['body' => (string)$document['body']])); ?>"><?php echo un_h(un_body_label((string)$document['body'])); ?></a>
    </nav>
    <header class="un-head">
        <p class="un-kind"><?php echo un_h((string)$document['type_ja']); ?></p>
        <h1><?php echo un_h((string)$document['title_ja']); ?></h1>
<?php if ((string)$document['title'] !== ''): ?>
        <p class="un-title-en" lang="en"><?php echo un_h((string)$document['title']); ?></p>
<?php elseif ((string)($document['lead'] ?? '') !== ''): ?>
        <p class="un-title-en" lang="en">書き出し: <?php echo un_h((string)$document['lead']); ?></p>
<?php endif; ?>
        <p class="un-meta"><?php echo un_h(implode(' ／ ', array_filter([(string)$document['symbol'], un_date_label($document),
            $englishCount > 0 ? $englishCount . un_page_word($document) : '']))); ?></p>
        <p class="un-actions">
<?php if ($pageUrl !== ''): ?>
            <a class="button" href="<?php echo un_h($pageUrl); ?>" rel="noopener nofollow">国連のサイトで見る</a>
<?php endif; ?>
<?php if ($fileUrl !== ''): ?>
            <a class="button-quiet" href="<?php echo un_h($fileUrl); ?>" rel="noopener nofollow">元のファイル（<?php echo un_h(strtoupper((string)$document['file_type'])); ?>）</a>
<?php endif; ?>
        </p>
<?php if ($translation !== null): ?>
        <nav class="un-lang" aria-label="原文と日本語訳">
            <a href="<?php echo un_h(un_doc_url((string)$document['id'])); ?>"<?php echo $lang === 'en' ? ' aria-current="page"' : ''; ?>>英語の原文</a>
            <a href="<?php echo un_h(un_translation_url((string)$document['id'])); ?>"<?php echo $lang === 'ja' ? ' aria-current="page"' : ''; ?>>日本語訳（政府の仮訳）</a>
        </nav>
<?php endif; ?>
<?php if ($docTopics !== []): ?>
        <p class="un-chips"><?php foreach ($docTopics as $topic): ?><a href="<?php echo un_h(un_query_url(['topic' => $topic['key']])); ?>"><?php echo un_h($topic['label']); ?><span><?php echo $topic['mentions']; ?></span></a><?php endforeach; ?></p>
<?php endif; ?>
<?php if ($lang === 'ja'): ?>
        <p class="note">この日本語訳は、<?php echo un_h((string)$translation['source_name']); ?>が公開している政府の仮訳です。正文は英語の原文で、訳には誤りや古い表現が含まれる場合があります。<?php echo !empty($translation['paged']) ? 'テキストは PDF から自動で抽出したため、表や段組みが崩れている場合があります。' : '章ごとのページを段落で区切って掲載しています。'; ?></p>
        <p class="note un-credit"><?php echo un_h(un_translation_credit($translation)); ?>（<a href="<?php echo un_h((string)$translation['url']); ?>" rel="noopener nofollow">元の<?php echo !empty($translation['paged']) ? ' PDF' : 'ページ'; ?></a>・<a href="<?php echo un_h((string)$translation['page_url']); ?>" rel="noopener nofollow">掲載ページ</a>）を加工して作成</p>
<?php else: ?>
        <p class="note"><?php echo un_h(UN_LANGUAGE_NOTE); ?><?php echo !empty($document['paged']) ? 'テキストは PDF から自動で抽出したため、表や段組みが崩れている場合があります。' : 'Word などの文書のため、ページの代わりに段落で区切っています。'; ?></p>
<?php endif; ?>
<?php if ($ocrPages !== []): ?>
        <p class="note"><?php echo count($ocrPages) === $count ? 'この文書は画像のみの PDF のため、' : count($ocrPages) . 'ページは画像のみのため、'; ?>テキストは画像から自動で読み取っています（OCR）。誤りを含むため、名前や数字は元のファイルで確認してください。</p>
<?php endif; ?>
<?php if ($count > 0): ?>
<?php echo un_render_search_form('', '', '', '', 'un:' . $document['id']); ?>
<?php endif; ?>
    </header>

<?php if ($count === 0): ?>
    <p class="un-empty"><?php echo $translation !== null && $lang === 'en' ? 'この文書には英語のテキストがありません（画像のみの PDF など）。国連のサイトまたは日本語訳をご覧ください。' : 'この文書にはテキストがありません（画像のみの PDF など）。国連のサイトをご覧ください。'; ?></p>
<?php else: ?>
<?php if ($count > UN_PAGES_PER_VIEW): ?>
    <nav class="un-pager" aria-label="ページの範囲">
        <p><?php echo $start; ?>〜<?php echo $end; ?><?php echo un_h($word); ?>（全<?php echo $count; ?><?php echo un_h($word); ?>）</p>
<?php for ($from = 1; $from <= $count; $from += UN_PAGES_PER_VIEW): ?>
        <a href="<?php echo un_h($docLink . '&page=' . $from); ?>"<?php echo $from === $start ? ' aria-current="page"' : ''; ?>><?php echo $from; ?>〜</a>
<?php endfor; ?>
    </nav>
<?php endif; ?>
    <ol class="un-pages">
<?php for ($number = $start; $number <= $end; $number++): $filePage = un_file_page_url($pageSource, $number); ?>
        <li id="p<?php echo $number; ?>">
            <div class="un-page-head">
                <h2><?php echo $number; ?><?php echo un_h($word); ?><?php if (in_array($number, $ocrPages, true)): ?><span class="un-ocr-mark">OCR</span><?php endif; ?></h2>
<?php if ($filePage !== ''): ?>
                <a href="<?php echo un_h($filePage); ?>" rel="noopener nofollow">元の PDF の該当ページ</a>
<?php endif; ?>
            </div>
<?php if (trim($pages[$number - 1]) === ''): ?>
            <p class="un-empty">テキストがありません（図や画像のみのページ）。</p>
<?php else: ?>
            <div class="un-text" lang="<?php echo $lang; ?>"><?php echo un_h($pages[$number - 1]); ?></div>
<?php endif; ?>
        </li>
<?php endfor; ?>
    </ol>
<?php if ($end < $count): ?>
    <p class="un-more"><a class="button-quiet" href="<?php echo un_h($docLink . '&page=' . ($end + 1)); ?>">続き（<?php echo $end + 1; ?><?php echo un_h($word); ?>から）</a></p>
<?php endif; ?>
<?php endif; ?>

<?php elseif ($recommendation !== null): ?>
<?php
    $source = null;
    foreach ($documents as $candidate) {
        if ($candidate['symbol'] !== '' && $candidate['symbol'] === $recommendation['symbol']) {
            $source = $candidate;
            break;
        }
    }
?>
    <nav class="un-trail" aria-label="現在地">
        <a href="/un/">国連の人権文書</a>
        <span aria-hidden="true">›</span>
        <a href="<?php echo un_h(un_query_url(['recs' => '1'])); ?>">国連の勧告</a>
    </nav>
    <header class="un-head">
        <p class="un-kind">国連の勧告（UHRI）</p>
        <h1><?php echo un_h((string)($recommendation['mandate'] ?? '') !== '' ? (string)$recommendation['mandate'] : un_body_label((string)$recommendation['body'])); ?>の勧告</h1>
        <p class="note">国連の勧告データベース（UHRI）が、文書の段落ごとに主題を付けて収録したものです。英語の原文を掲載しています。</p>
    </header>
<?php echo un_render_recommendation($recommendation, false); ?>
<?php if ($source !== null): ?>
    <p class="un-more">出典の文書: <a href="<?php echo un_h(un_doc_url((string)$source['id'])); ?>"><?php echo un_h((string)$source['title_ja']); ?>（<?php echo un_h((string)$source['symbol']); ?>）</a></p>
<?php endif; ?>
    <p class="un-more"><a href="https://uhri.ohchr.org/" rel="noopener nofollow">UHRI（国連人権高等弁務官事務所）</a></p>

<?php elseif ($search !== null || $searchError !== ''): ?>
    <nav class="un-trail" aria-label="現在地"><a href="/un/">国連の人権文書</a></nav>
    <h1>「<?php echo un_h($q); ?>」の検索</h1>
<?php echo un_render_search_form($q, un_get('kind'), $bodyKey, $topicKey, un_get('doc_in')); ?>
<?php if ($searchError !== ''): ?>
    <p class="un-empty"><?php echo un_h($searchError); ?></p>
<?php else: ?>
<?php
    $page = (int)$search['page'];
    $total = (int)$search['total'];
    $expanded = (string)$search['query_expanded'];
?>
    <p class="un-meta"><?php echo $total; ?>件<?php echo $expanded !== $q ? '（検索した語句: <span lang="en">' . un_h($expanded) . '</span>）' : ''; ?></p>
<?php if ($search['items'] === []): ?>
    <p class="un-empty">該当する文書はありませんでした。本文は英語のため、英語のキーワードもお試しください。</p>
<?php endif; ?>
    <ol class="un-results">
<?php foreach ($search['items'] as $item): ?>
<?php if ($item['kind'] === 'recommendation'): ?>
        <li>
            <p class="un-result-kind">勧告（UHRI）</p>
            <a href="<?php echo un_h($item['url']); ?>"><?php echo un_h($item['body_name'] . ' ／ ' . $item['symbol']); ?></a>
            <span class="un-row-meta"><?php echo un_h(un_date_label($item)); ?></span>
            <p class="un-excerpt" lang="en"><?php echo un_excerpt_html((string)$item['excerpt']); ?></p>
        </li>
<?php else: ?>
        <li>
            <p class="un-result-kind"><?php echo un_h($item['type_ja']); ?></p>
            <a href="<?php echo un_h($item['url']); ?>"><?php echo un_h($item['title_ja']); ?></a>
<?php if (($item['title'] !== '' ? $item['title'] : $item['lead']) !== ''): ?>
            <span class="un-title-en" lang="en"><?php echo un_h($item['title'] !== '' ? $item['title'] : $item['lead']); ?></span>
<?php endif; ?>
            <span class="un-row-meta"><?php echo un_h(implode(' ／ ', array_filter([$item['symbol'], un_date_label($item)]))); ?></span>
<?php foreach ($item['matches'] as $match): ?>
            <p class="un-excerpt"><a href="<?php echo un_h($match['url']); ?>"><?php echo (int)$match['page']; ?><?php echo un_h($match['page_unit']); ?><?php echo ($match['lang'] ?? 'en') === 'ja' ? '（仮訳）' : ''; ?><?php echo !empty($match['ocr']) ? '（OCR）' : ''; ?></a> <span lang="<?php echo ($match['lang'] ?? 'en') === 'ja' ? 'ja' : 'en'; ?>"><?php echo un_excerpt_html((string)$match['excerpt']); ?></span></p>
<?php endforeach; ?>
        </li>
<?php endif; ?>
<?php endforeach; ?>
    </ol>
<?php if ($total > $page * UN_SEARCH_PER_VIEW || $page > 1): ?>
    <nav class="un-pager" aria-label="検索結果のページ">
<?php if ($page > 1): ?>
        <a href="<?php echo un_h(un_query_url(['q' => $q, 'kind' => un_get('kind'), 'body' => $bodyKey, 'topic' => $topicKey, 'doc_in' => un_get('doc_in'), 'p' => (string)($page - 1)])); ?>">前の<?php echo UN_SEARCH_PER_VIEW; ?>件</a>
<?php endif; ?>
<?php if ($total > $page * UN_SEARCH_PER_VIEW && $page * UN_SEARCH_PER_VIEW < MIYABE_SEARCH_MAX_RESULT_WINDOW): ?>
        <a href="<?php echo un_h(un_query_url(['q' => $q, 'kind' => un_get('kind'), 'body' => $bodyKey, 'topic' => $topicKey, 'doc_in' => un_get('doc_in'), 'p' => (string)($page + 1)])); ?>">次の<?php echo UN_SEARCH_PER_VIEW; ?>件</a>
<?php endif; ?>
    </nav>
<?php endif; ?>
<?php endif; ?>

<?php elseif ($showRecs): ?>
<?php
    $all = array_values(array_filter(un_recommendations(), static fn(array $item): bool =>
        ($topicKey === '' || in_array($topicKey, (array)$item['topics'], true)) && ($bodyKey === '' || $item['body'] === $bodyKey)));
    $page = max(1, (int)un_get('p'));
    $shown = array_slice($all, ($page - 1) * UN_RECS_PER_VIEW, UN_RECS_PER_VIEW);
    $recBodies = array_count_values(array_map(static fn(array $item): string => (string)$item['body'], un_recommendations()));
?>
    <nav class="un-trail" aria-label="現在地"><a href="/un/">国連の人権文書</a></nav>
    <h1>国連の勧告（日本）<?php echo $topicKey !== '' && isset($topics[$topicKey]) ? '：' . un_h($topics[$topicKey]) : ''; ?></h1>
    <p class="un-lead">国連の勧告データベース（UHRI）から、日本に対する勧告などの段落 <?php echo number_format(count(un_recommendations())); ?> を、新しい順に掲載しています。UPR の段落には、勧告した国と日本の回答（受け入れ・留意）を付けています。英語の原文です。</p>
    <nav class="un-jump" aria-label="主題">
        <ul>
            <li><a href="<?php echo un_h(un_query_url(['recs' => '1', 'body' => $bodyKey])); ?>"<?php echo $topicKey === '' ? ' aria-current="page"' : ''; ?>>すべての主題</a></li>
<?php foreach (un_api_topic_catalog() as $topic): if ($topic['recommendations'] === 0) { continue; } ?>
            <li><a href="<?php echo un_h(un_query_url(['recs' => '1', 'topic' => $topic['key'], 'body' => $bodyKey])); ?>"<?php echo $topic['key'] === $topicKey ? ' aria-current="page"' : ''; ?>><?php echo un_h($topic['label']); ?><span><?php echo $topic['recommendations']; ?></span></a></li>
<?php endforeach; ?>
        </ul>
    </nav>
    <nav class="un-jump" aria-label="委員会など">
        <ul>
            <li><a href="<?php echo un_h(un_query_url(['recs' => '1', 'topic' => $topicKey])); ?>"<?php echo $bodyKey === '' ? ' aria-current="page"' : ''; ?>>すべての委員会など</a></li>
<?php foreach ($recBodies as $key => $number): ?>
            <li><a href="<?php echo un_h(un_query_url(['recs' => '1', 'topic' => $topicKey, 'body' => $key])); ?>"<?php echo $key === $bodyKey ? ' aria-current="page"' : ''; ?>><?php echo un_h(un_body_label($key)); ?><span><?php echo $number; ?></span></a></li>
<?php endforeach; ?>
        </ul>
    </nav>
    <p class="un-meta"><?php echo count($all); ?>段落<?php echo count($all) > UN_RECS_PER_VIEW ? '（' . (($page - 1) * UN_RECS_PER_VIEW + 1) . '〜' . min(count($all), $page * UN_RECS_PER_VIEW) . '）' : ''; ?></p>
<?php foreach ($shown as $item): ?>
<?php echo un_render_recommendation($item); ?>
<?php endforeach; ?>
<?php if (count($all) > UN_RECS_PER_VIEW): ?>
    <nav class="un-pager" aria-label="段落の範囲">
<?php for ($number = 1; ($number - 1) * UN_RECS_PER_VIEW < count($all); $number++): ?>
        <a href="<?php echo un_h(un_query_url(['recs' => '1', 'topic' => $topicKey, 'body' => $bodyKey, 'p' => (string)$number])); ?>"<?php echo $number === $page ? ' aria-current="page"' : ''; ?>><?php echo ($number - 1) * UN_RECS_PER_VIEW + 1; ?>〜</a>
<?php endfor; ?>
    </nav>
<?php endif; ?>

<?php elseif ($topicKey !== ''): ?>
<?php
    $list = array_values(array_filter($documents, static fn(array $d): bool => isset($d['topics'][$topicKey])));
    usort($list, static fn(array $a, array $b): int => [(int)$b['topics'][$topicKey], (string)$b['date']] <=> [(int)$a['topics'][$topicKey], (string)$a['date']]);
    $recCount = count(array_filter(un_recommendations(), static fn(array $item): bool => in_array($topicKey, (array)$item['topics'], true)));
    $pattern = '';
    foreach ((array)(un_index()['topics'] ?? []) as $topic) {
        if (($topic['key'] ?? '') === $topicKey) {
            $pattern = (string)($topic['pattern'] ?? '');
        }
    }
?>
    <nav class="un-trail" aria-label="現在地"><a href="/un/">国連の人権文書</a></nav>
    <h1><?php echo un_h($topics[$topicKey]); ?></h1>
    <p class="un-lead">「<?php echo un_h($topics[$topicKey]); ?>」に言及している文書 <?php echo count($list); ?> 本を、言及の多い順に掲載しています。<?php if ($recCount > 0): ?><a href="<?php echo un_h(un_query_url(['recs' => '1', 'topic' => $topicKey])); ?>">この主題の勧告の段落（<?php echo $recCount; ?>）</a>もあります。<?php endif; ?></p>
    <p class="note"><?php echo un_h(UN_TOPIC_NOTE); ?>集計対象の語句: <code lang="en"><?php echo un_h($pattern); ?></code></p>
    <ul class="un-list">
<?php foreach ($list as $item): ?>
        <?php echo un_render_document_row($item, '言及 ' . (int)$item['topics'][$topicKey] . ' 回'); ?>

<?php endforeach; ?>
    </ul>

<?php elseif ($bodyKey !== ''): ?>
<?php
    $list = array_values(array_filter($documents, static fn(array $d): bool => $d['body'] === $bodyKey));
    $byYear = [];
    foreach ($list as $item) {
        $byYear[(int)($item['year'] ?? 0)][] = $item;
    }
    krsort($byYear);
    if (isset($byYear[0])) {
        $unknown = $byYear[0];
        unset($byYear[0]);
        $byYear[0] = $unknown;
    }
?>
    <nav class="un-trail" aria-label="現在地"><a href="/un/">国連の人権文書</a></nav>
    <h1><?php echo un_h($bodies[$bodyKey]); ?></h1>
    <p class="un-lead"><?php echo un_h($bodies[$bodyKey]); ?>の文書 <?php echo count($list); ?> 本を、年別に掲載しています。</p>
<?php foreach ($byYear as $year => $items): ?>
    <section class="un-section">
        <h2><?php echo $year > 0 ? $year . '年' : '年不明'; ?></h2>
        <ul class="un-list">
<?php foreach ($items as $item): ?>
            <?php echo un_render_document_row($item); ?>

<?php endforeach; ?>
        </ul>
    </section>
<?php endforeach; ?>

<?php else: ?>
<?php
    $bodyCounts = array_count_values(array_map(static fn(array $d): string => (string)$d['body'], $documents));
    $withText = count(array_filter($documents, static fn(array $d): bool => (int)$d['chars'] > 0));
?>
    <h1>国連の人権文書（日本）</h1>
    <p class="un-lead">国連の条約機関（人種差別撤廃委員会など）・人権理事会の普遍的定期的審査（UPR）・特別報告者による日本に関する文書と、委員会の一般的意見・一般的勧告、合計 <?php echo number_format(count($documents)); ?> 本（テキストあり <?php echo number_format($withText); ?> 本）と、国連の勧告の段落 <?php echo number_format(count(un_recommendations())); ?> を掲載しています。</p>
    <p class="note"><?php echo un_h(UN_LANGUAGE_NOTE); ?></p>
<?php echo un_render_search_form(); ?>

    <section class="un-section">
        <h2>主題別</h2>
        <p class="note"><?php echo un_h(UN_TOPIC_NOTE); ?></p>
        <ul class="un-topic-list">
<?php foreach (un_api_topic_catalog() as $topic): ?>
            <li><a href="<?php echo un_h(un_query_url(['topic' => $topic['key']])); ?>"><?php echo un_h($topic['label']); ?></a><span>文書 <?php echo $topic['documents']; ?><?php if ($topic['recommendations'] > 0): ?>・<a href="<?php echo un_h(un_query_url(['recs' => '1', 'topic' => $topic['key']])); ?>">勧告 <?php echo $topic['recommendations']; ?></a><?php endif; ?></span></li>
<?php endforeach; ?>
        </ul>
    </section>

    <section class="un-section">
        <h2>委員会など</h2>
        <ul class="un-topic-list">
<?php foreach ($bodies as $key => $label): if (!isset($bodyCounts[$key])) { continue; } ?>
            <li><a href="<?php echo un_h(un_query_url(['body' => $key])); ?>"><?php echo un_h($label); ?></a><span><?php echo $bodyCounts[$key]; ?> 本</span></li>
<?php endforeach; ?>
        </ul>
    </section>

    <section class="un-section">
        <h2>国連の勧告（UHRI）</h2>
        <p>国連の勧告データベース（UHRI）に収録されている、日本に対する勧告など <?php echo number_format(count(un_recommendations())); ?> 段落です。UPR の段落には、勧告した国と日本の回答を付けています。</p>
        <p><a class="button-quiet" href="<?php echo un_h(un_query_url(['recs' => '1'])); ?>">勧告の段落を見る</a></p>
    </section>

    <section class="un-section">
        <h2>収集方法と掲載の対象</h2>
        <ul>
            <li>条約機関の文書は国連人権高等弁務官事務所の条約機関データベース、UPR の文書は国連の文書システム（ODS）と UPR のページ、特別報告者の訪日報告は ODS から取得しました。英語版からテキストを抽出しています。</li>
            <li>日本語訳は、内閣府とこども家庭庁が公開している政府の仮訳がある文書に限り掲載しています。外務省の仮訳は掲載していません。</li>
            <li>画像のみの PDF（テキストのないもの）は、タイトルと国連のサイトへのリンクのみを掲載しています。</li>
            <li>特別報告者が政府に送付した書簡（通報）は、検索サイトが自動取得を制限しているため収集していません。</li>
            <li>Claude などの AI からは、MCP のツール search_un_documents・list_un_documents・get_un_document で検索できます。ChatGPT のプラグインは、国連の資料の検索にまだ対応していません（<a href="/api-guide/">AIで調べる</a>）。</li>
        </ul>
    </section>
<?php endif; ?>
</main>

<?php echo site_render_footer(); ?>
</body>
</html>
