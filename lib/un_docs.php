<?php
declare(strict_types=1);

// 国連の人権文書（日本）の公開用の束を読む。束は tools/un_docs/build_public.py が作り、
// deploy/sync_un_docs.py が本番の data/un_docs/ へ送る（nginx は出さない。PHP だけが読む）。
//
//     data/un_docs/index.json            文書の一覧・主題・委員会の決まり
//     data/un_docs/docs/<id>.json        文書 1 つの頁ごとの文字（英語の原文）。政府の仮訳があれば ja_pages
//     data/un_docs/recommendations.json  UHRI（国連の勧告の索引）の日本の段落
//
// 決まりは doc/un-docs.md。

const UN_ID_PATTERN = '/^[a-z0-9][a-z0-9-]*$/';
const UN_REC_PATTERN = '/^rec-[0-9a-f]{12}$/';
// 本文が英語なのを、画面の先頭で断る文。
const UN_LANGUAGE_NOTE = '文書は国連のサイトで公開されている英語の原文です（一部の NGO の文書は日本語）。日本語の見出し（委員会・文書の種類）は当サイトで付けました。';
const UN_TOPIC_NOTE = '主題は、英語の本文に含まれる特定の語句（部落の場合は buraku・dowa・descent-based など）の数を自動で集計して分類しています。言及の多さは、その主題を詳しく扱っていることを必ずしも意味しません。';

function un_data_dir(): string
{
    $configured = trim((string)getenv('MIYABE_UN_DIR'));
    return $configured !== '' ? rtrim($configured, '/\\') : dirname(__DIR__) . DIRECTORY_SEPARATOR . 'data' . DIRECTORY_SEPARATOR . 'un_docs';
}

/** @return array<string,mixed>|null */
function un_read_json(string $path): ?array
{
    if (!is_file($path)) {
        return null;
    }
    $data = json_decode((string)file_get_contents($path), true);
    return is_array($data) ? $data : null;
}

/** index.json（1 回の要求の中では 1 度だけ読む）。無ければ空の形。 */
function un_index(): array
{
    static $cache = [];
    $dir = un_data_dir();
    if (!array_key_exists($dir, $cache)) {
        $data = un_read_json($dir . DIRECTORY_SEPARATOR . 'index.json') ?? [];
        $documents = [];
        foreach ((array)($data['documents'] ?? []) as $item) {
            if (is_array($item) && preg_match(UN_ID_PATTERN, (string)($item['id'] ?? '')) === 1) {
                $documents[(string)$item['id']] = $item;
            }
        }
        $data['documents'] = $documents;
        $cache[$dir] = $data;
    }
    return $cache[$dir];
}

/** @return array<string,array<string,mixed>> id → 文書 */
function un_documents(): array
{
    return un_index()['documents'];
}

function un_document(string $id): ?array
{
    return preg_match(UN_ID_PATTERN, $id) === 1 ? (un_documents()[$id] ?? null) : null;
}

/** 文書の頁ごとの文字。$lang が ja なら政府の仮訳の頁。 @return list<string> */
function un_document_pages(string $id, string $lang = 'en'): array
{
    if (un_document($id) === null) {
        return [];
    }
    $data = un_read_json(un_data_dir() . DIRECTORY_SEPARATOR . 'docs' . DIRECTORY_SEPARATOR . $id . '.json');
    return array_values(array_map('strval', (array)($data[$lang === 'ja' ? 'ja_pages' : 'pages'] ?? [])));
}

/**
 * 政府の仮訳（内閣府・こども家庭庁などのサイトにあるもの。tools/un_docs/collect_ja_translations.py）の見出しと出どころ。
 * 無ければ null。title・source_name・site・terms・url（元の PDF か頁）・page_url（載っていた頁）・pages・paged・ocr_pages。
 */
function un_translation(array $document): ?array
{
    $ja = $document['ja'] ?? null;
    return is_array($ja) && (int)($ja['pages'] ?? 0) > 0 ? $ja : null;
}

function un_translation_url(string $id): string
{
    return un_doc_url($id) . '&lang=ja';
}

/** 仮訳の出典の文（公共データ利用規約の出典の書き方）。 */
function un_translation_credit(array $ja): string
{
    return '出典：' . (string)($ja['site'] ?? $ja['source_name'] ?? '') . '「' . (string)($ja['title'] ?? '') . '」';
}

/** 主題の鍵 → 名前（index.json の順）。 @return array<string,string> */
function un_topics(): array
{
    $topics = [];
    foreach ((array)(un_index()['topics'] ?? []) as $topic) {
        if (is_array($topic) && isset($topic['key'], $topic['label'])) {
            $topics[(string)$topic['key']] = (string)$topic['label'];
        }
    }
    return $topics;
}

/** 委員会などの鍵 → 名前（画面の順）。 @return array<string,string> */
function un_bodies(): array
{
    $bodies = [];
    foreach ((array)(un_index()['bodies'] ?? []) as $body) {
        if (is_array($body) && isset($body['key'], $body['label'])) {
            $bodies[(string)$body['key']] = (string)$body['label'];
        }
    }
    return $bodies;
}

/** 文書の出どころの鍵 → 名前。 @return array<string,string> */
function un_sources(): array
{
    $sources = [];
    foreach ((array)(un_index()['sources'] ?? []) as $source) {
        if (is_array($source) && isset($source['key'], $source['label'])) {
            $sources[(string)$source['key']] = (string)$source['label'];
        }
    }
    return $sources;
}

function un_body_label(string $key): string
{
    return un_bodies()[$key] ?? $key;
}

/** UHRI の勧告の段落（日付の新しい順）。 @return list<array<string,mixed>> */
function un_recommendations(): array
{
    static $cache = [];
    $dir = un_data_dir();
    if (!array_key_exists($dir, $cache)) {
        $data = un_read_json($dir . DIRECTORY_SEPARATOR . 'recommendations.json') ?? [];
        $cache[$dir] = array_values(array_filter((array)($data['items'] ?? []),
            static fn($item): bool => is_array($item) && preg_match(UN_REC_PATTERN, (string)($item['id'] ?? '')) === 1));
    }
    return $cache[$dir];
}

function un_recommendation(string $id): ?array
{
    if (preg_match(UN_REC_PATTERN, $id) !== 1) {
        return null;
    }
    foreach (un_recommendations() as $item) {
        if ($item['id'] === $id) {
            return $item;
        }
    }
    return null;
}

function un_doc_url(string $id): string
{
    return '/un/?doc=' . rawurlencode($id);
}

function un_rec_url(string $id): string
{
    return '/un/?rec=' . rawurlencode($id);
}

/** 文書の主題（言及の多い順）。 @return list<array{key:string,label:string,mentions:int}> */
function un_document_topics(array $document): array
{
    $labels = un_topics();
    $out = [];
    foreach ((array)($document['topics'] ?? []) as $key => $count) {
        if (isset($labels[$key])) {
            $out[] = ['key' => (string)$key, 'label' => $labels[$key], 'mentions' => (int)$count];
        }
    }
    usort($out, static fn(array $a, array $b): int => $b['mentions'] <=> $a['mentions']);
    return $out;
}

/** 日付の見出し。YYYY-MM-DD は「2018年8月30日」、年だけは「2017年」、無ければ空。 */
function un_date_label(array $item): string
{
    $date = (string)($item['date'] ?? '');
    if (preg_match('/^(\d{4})-(\d{2})-(\d{2})$/', $date, $m) === 1) {
        return (int)$m[1] . '年' . (int)$m[2] . '月' . (int)$m[3] . '日';
    }
    $year = (int)($item['year'] ?? 0);
    return $year > 0 ? $year . '年' : '';
}

/** 頁の呼び名。PDF は「頁」、頁の無い形（Word・章ごとの HTML など）は段落で区切った「区切り」。仮訳にも使う。 */
function un_page_word(array $document): string
{
    return !empty($document['paged']) ? 'ページ' : '区切り';
}

/** 画像だけの頁を OCR で読んだ文字にした頁の番号（tools/un_docs/ocr_pdfs.py）。 @return list<int> */
function un_ocr_pages(array $document): array
{
    return array_values(array_map('intval', (array)($document['ocr_pages'] ?? [])));
}

/** 元のファイルのその頁（PDF だけ。ブラウザの PDF の表示で #page が効く）。仮訳（un_translation の形）にも使う。 */
function un_file_page_url(array $document, int $page): string
{
    $fileUrl = (string)($document['file_url'] ?? $document['url'] ?? '');
    return $fileUrl !== '' && !empty($document['paged']) ? $fileUrl . '#page=' . $page : '';
}
