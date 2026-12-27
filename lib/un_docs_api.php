<?php
declare(strict_types=1);

// 国連の人権文書の API（/api/un-documents.php・/api/un-document.php）と MCP の道具の土台。
// 一覧と 1 件は公開用の束（index.json・docs/<id>.json・recommendations.json）を読むだけで、OpenSearch は使わない。
// 全文検索は lib/un_docs_search.php。

require_once __DIR__ . DIRECTORY_SEPARATOR . 'un_docs.php';

const UN_API_MAX_PER_PAGE = 100;
const UN_API_DEFAULT_CHARS = 20000;
const UN_API_MAX_CHARS = 200000;

final class UnApiError extends RuntimeException
{
    public function __construct(
        public readonly int $httpStatus,
        public readonly string $statusCode,
        string $message
    ) {
        parent::__construct($message);
    }
}

function un_api_param(array $query, string $key): ?string
{
    if (!array_key_exists($key, $query) || $query[$key] === null) {
        return null;
    }
    $value = $query[$key];
    if (!is_string($value) && !is_int($value)) {
        throw new UnApiError(400, 'invalid_request', "{$key} は 1 つの値で指定してください。");
    }
    $value = trim((string)$value);
    return $value === '' ? null : $value;
}

function un_api_int(array $query, string $key, int $default, int $min, int $max): int
{
    $value = un_api_param($query, $key);
    if ($value === null) {
        return $default;
    }
    if (preg_match('/^\d{1,7}$/', $value) !== 1 || (int)$value < $min || (int)$value > $max) {
        throw new UnApiError(400, 'invalid_request', "{$key} は {$min}〜{$max} の整数です。");
    }
    return (int)$value;
}

function un_api_year(array $query, string $key): ?int
{
    $value = un_api_param($query, $key);
    if ($value !== null && preg_match('/^(19|20)\d{2}$/', $value) !== 1) {
        throw new UnApiError(400, 'invalid_request', "{$key} は西暦 4 桁の年です。");
    }
    return $value === null ? null : (int)$value;
}

/** 決まりにある鍵か。無い鍵は断る（黙って 0 件にしない）。 */
function un_api_choice(array $query, string $key, array $allowed, string $what): ?string
{
    $value = un_api_param($query, $key);
    if ($value !== null && !in_array($value, $allowed, true)) {
        throw new UnApiError(400, 'invalid_request', "{$key}（{$what}）は次のいずれかを指定してください: " . implode('・', $allowed) . '。');
    }
    return $value;
}

/** 委員会の鍵。小文字でも受ける。 */
function un_api_body(array $query): ?string
{
    $value = un_api_param($query, 'body');
    if ($value === null) {
        return null;
    }
    return un_api_choice(['body' => strtoupper($value)], 'body', array_keys(un_bodies()), '委員会など');
}

function un_api_respond(array $payload, int $status = 200, bool $cacheable = false): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=UTF-8');
    header('X-Content-Type-Options: nosniff');
    // 束は手で作り直して送るときだけ変わる。
    header($cacheable ? 'Cache-Control: public, max-age=600' : 'Cache-Control: no-store');
    echo json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE) . "\n";
    exit;
}

function un_api_handle(callable $action, string $label): never
{
    try {
        un_api_respond($action($_GET), 200, true);
    } catch (UnApiError $error) {
        un_api_respond(['status' => $error->statusCode, 'error' => $error->getMessage()], $error->httpStatus);
    } catch (Throwable $error) {
        error_log("[api/{$label}] " . $error->getMessage());
        un_api_respond(['status' => 'error', 'error' => '国連の文書を読めませんでした。'], 500);
    }
}

/** 一覧・検索・1 件で共通の、文書 1 つの形。 */
function un_api_document_item(array $document): array
{
    $id = (string)$document['id'];
    $body = (string)($document['body'] ?? '');
    return [
        'id' => 'un:' . $id,
        'symbol' => (string)($document['symbol'] ?? ''),
        'source' => (string)($document['source'] ?? ''),
        'body' => $body,
        'body_name' => un_body_label($body),
        'type' => (string)($document['type'] ?? ''),
        'type_ja' => (string)($document['type_ja'] ?? ''),
        'title_ja' => (string)($document['title_ja'] ?? ''),
        'title' => (string)($document['title'] ?? ''),
        // 題名の無い文書（NGO の文書など）の、本文の書き出しの 1 行。
        'lead' => (string)($document['lead'] ?? ''),
        'mandate' => (string)($document['mandate'] ?? ''),
        'date' => (string)($document['date'] ?? '') !== '' ? (string)$document['date'] : null,
        'year' => isset($document['year']) && $document['year'] !== null ? (int)$document['year'] : null,
        'upr_cycle' => (string)($document['cycle'] ?? '') !== '' ? (string)$document['cycle'] : null,
        'pages' => (int)($document['pages'] ?? 0),
        'page_unit' => un_page_word($document),
        'chars' => (int)($document['chars'] ?? 0),
        // 画像だけの頁を OCR で読んだ文字にした頁（誤りを含む）。
        'ocr_pages' => un_ocr_pages($document),
        'topics' => un_document_topics($document),
        // 政府の仮訳（役所のサイトにあるもの）。無ければ null。lang=ja で頁の文字を取れる。
        'translation_ja' => un_api_translation_item($id, un_translation($document)),
        'url' => un_doc_url($id),
        'original_page_url' => (string)($document['page_url'] ?? ''),
        'original_file_url' => (string)($document['file_url'] ?? ''),
        'api_document_url' => '/api/un-document.php?id=' . rawurlencode('un:' . $id),
    ];
}

function un_api_translation_item(string $id, ?array $ja): ?array
{
    if ($ja === null) {
        return null;
    }
    return [
        'title' => (string)($ja['title'] ?? ''),
        'publisher' => (string)($ja['source_name'] ?? ''),
        'pages' => (int)($ja['pages'] ?? 0),
        'page_unit' => un_page_word($ja),
        'ocr_pages' => un_ocr_pages($ja),
        'credit' => un_translation_credit($ja),
        'terms' => (string)($ja['terms'] ?? ''),
        'note' => '政府の仮訳です。正文は英語の原文です。',
        'url' => un_translation_url($id),
        'original_url' => (string)($ja['url'] ?? ''),
        'original_page_url' => (string)($ja['page_url'] ?? ''),
    ];
}

function un_api_recommendation_item(array $item): array
{
    $topics = un_topics();
    return [
        'id' => 'un:' . $item['id'],
        'symbol' => (string)($item['symbol'] ?? ''),
        'body' => (string)($item['body'] ?? ''),
        // 特別報告者・選択議定書は、その細かい名前（mandate）。
        'body_name' => (string)($item['mandate'] ?? '') !== '' ? (string)$item['mandate'] : un_body_label((string)($item['body'] ?? '')),
        'date' => (string)($item['date'] ?? '') !== '' ? (string)$item['date'] : null,
        'year' => isset($item['year']) && $item['year'] !== null ? (int)$item['year'] : null,
        'upr_cycle' => (string)($item['upr_cycle'] ?? '') !== '' ? (string)$item['upr_cycle'] : null,
        'recommending_states' => array_values((array)($item['recommending'] ?? [])),
        'positions' => array_values((array)($item['positions'] ?? [])),
        'themes' => array_values((array)($item['themes'] ?? [])),
        'affected_persons' => array_values((array)($item['persons'] ?? [])),
        'topics' => array_values(array_map(static fn($key): array => ['key' => (string)$key, 'label' => $topics[$key] ?? (string)$key],
            array_filter((array)($item['topics'] ?? []), static fn($key): bool => isset($topics[$key])))),
        'text' => (string)($item['text'] ?? ''),
        'url' => un_rec_url((string)$item['id']),
    ];
}

/** 主題の決まりと、文書と勧告の数。 */
function un_api_topic_catalog(): array
{
    $counts = [];
    foreach (un_documents() as $document) {
        foreach (array_keys((array)($document['topics'] ?? [])) as $key) {
            $counts[$key]['documents'] = ($counts[$key]['documents'] ?? 0) + 1;
        }
    }
    foreach (un_recommendations() as $item) {
        foreach ((array)($item['topics'] ?? []) as $key) {
            $counts[$key]['recommendations'] = ($counts[$key]['recommendations'] ?? 0) + 1;
        }
    }
    $out = [];
    foreach (un_topics() as $key => $label) {
        $out[] = ['key' => $key, 'label' => $label, 'documents' => $counts[$key]['documents'] ?? 0,
            'recommendations' => $counts[$key]['recommendations'] ?? 0];
    }
    return $out;
}

/**
 * 文書の一覧（/api/un-documents.php・MCP の list_un_documents）。
 * body（委員会など）・source・type（種類の日本語）・topic・year・year_from・year_to・q（記号・題名・見出しの言葉）で絞る。
 * 並びは sort=date（日付の新しい順、既定）か topic（主題の言及の多い順。topic が要る）。
 */
function un_api_list(array $query): array
{
    $body = un_api_body($query);
    $source = un_api_choice($query, 'source', array_keys(un_sources()), '出典');
    $topic = un_api_choice($query, 'topic', array_keys(un_topics()), '主題');
    $type = un_api_param($query, 'type');
    $year = un_api_year($query, 'year');
    $yearFrom = un_api_year($query, 'year_from');
    $yearTo = un_api_year($query, 'year_to');
    $q = un_api_param($query, 'q');
    if ($q !== null && mb_strlen($q) > 100) {
        throw new UnApiError(400, 'invalid_request', 'q は 100 文字以内で指定してください。');
    }
    $sort = un_api_choice($query, 'sort', ['date', 'topic'], '並び順') ?? ($topic !== null ? 'topic' : 'date');
    if ($sort === 'topic' && $topic === null) {
        throw new UnApiError(400, 'invalid_request', 'sort=topic には topic の指定が必要です。');
    }
    $page = un_api_int($query, 'page', 1, 1, 10000);
    $perPage = un_api_int($query, 'per_page', 30, 1, UN_API_MAX_PER_PAGE);
    $words = $q === null ? [] : (preg_split('/\s+/u', mb_strtolower($q)) ?: []);

    $matched = [];
    foreach (un_documents() as $document) {
        $docYear = (int)($document['year'] ?? 0);
        if (($body !== null && $document['body'] !== $body)
            || ($source !== null && $document['source'] !== $source)
            || ($type !== null && (string)$document['type_ja'] !== $type)
            || ($topic !== null && !isset($document['topics'][$topic]))
            || ($year !== null && $docYear !== $year)
            || ($yearFrom !== null && $docYear < $yearFrom)
            || ($yearTo !== null && ($docYear === 0 || $docYear > $yearTo))) {
            continue;
        }
        if ($words !== []) {
            $haystack = mb_strtolower(implode(' ', [$document['symbol'] ?? '', $document['title'] ?? '', $document['lead'] ?? '', $document['title_ja'] ?? '',
                $document['type_ja'] ?? '', $document['mandate'] ?? '', un_body_label((string)$document['body'])]));
            foreach ($words as $word) {
                if ($word !== '' && !str_contains($haystack, $word)) {
                    continue 2;
                }
            }
        }
        $matched[] = $document;
    }
    usort($matched, $sort === 'topic'
        ? static fn(array $a, array $b): int => [(int)$b['topics'][$topic], (string)$b['date']] <=> [(int)$a['topics'][$topic], (string)$a['date']]
        : static fn(array $a, array $b): int => [(int)($b['year'] ?? 0), (string)$b['date']] <=> [(int)($a['year'] ?? 0), (string)$a['date']]);
    $items = array_map('un_api_document_item', array_slice($matched, ($page - 1) * $perPage, $perPage));
    if ($topic !== null) {
        foreach ($items as &$item) {
            $item['topic_mentions'] = (int)(un_documents()[substr($item['id'], 3)]['topics'][$topic] ?? 0);
        }
        unset($item);
    }
    return [
        'status' => 'ok',
        'total' => count($matched),
        'page' => $page,
        'per_page' => $perPage,
        'sort' => $sort,
        'filters' => (object)array_filter(['body' => $body, 'source' => $source, 'type' => $type, 'topic' => $topic, 'year' => $year,
            'year_from' => $yearFrom, 'year_to' => $yearTo, 'q' => $q], static fn($value) => $value !== null),
        'items' => $items,
        'bodies' => array_map(static fn($key, $label): array => ['key' => $key, 'label' => $label], array_keys(un_bodies()), un_bodies()),
        'topics' => un_api_topic_catalog(),
        'note' => UN_LANGUAGE_NOTE,
    ];
}

/** id（un:<文書>・un:rec-…・<文書>）を、文書か勧告の id に分ける。 */
function un_api_parse_id(string $id): array
{
    $plain = str_starts_with($id, 'un:') ? substr($id, 3) : $id;
    if (preg_match(UN_REC_PATTERN, $plain) === 1) {
        return ['recommendation', $plain];
    }
    if (preg_match(UN_ID_PATTERN, $plain) === 1) {
        return ['document', $plain];
    }
    throw new UnApiError(400, 'invalid_request', 'id は search_un_documents・list_un_documents の結果の id（un:<文書> か un:rec-…）です。');
}

/**
 * 文書 1 つ（/api/un-document.php・MCP の get_un_document）。頁の文字を〔N頁〕の印つきで返す
 * （page_from・page_to・max_chars。切ったら next_page）。勧告の id なら段落 1 つを返す。
 * lang=ja なら政府の仮訳の頁（〔N頁・仮訳〕）。仮訳の無い文書は 404。
 */
function un_api_document(array $query): array
{
    $id = un_api_param($query, 'id');
    if ($id === null) {
        throw new UnApiError(400, 'invalid_request', 'id を指定してください。');
    }
    [$kind, $plain] = un_api_parse_id($id);
    if ($kind === 'recommendation') {
        $item = un_recommendation($plain);
        if ($item === null) {
            throw new UnApiError(404, 'not_found', '該当する勧告がありません。');
        }
        return ['status' => 'ok', 'kind' => 'recommendation', 'recommendation' => un_api_recommendation_item($item), 'note' => UN_LANGUAGE_NOTE];
    }
    $document = un_document($plain);
    if ($document === null) {
        throw new UnApiError(404, 'not_found', '該当する文書がありません。');
    }
    $lang = un_api_choice($query, 'lang', ['en', 'ja'], '言語') ?? 'en';
    $translation = un_translation($document);
    if ($lang === 'ja' && $translation === null) {
        throw new UnApiError(404, 'not_found', 'この文書には政府の仮訳がありません（英語の原文のみ）。');
    }
    $pages = un_document_pages($plain, $lang);
    $count = count($pages);
    $from = un_api_int($query, 'page_from', 1, 1, max(1, $count));
    $to = un_api_int($query, 'page_to', $count, $from, max($from, $count));
    $maxChars = un_api_int($query, 'max_chars', UN_API_DEFAULT_CHARS, 0, UN_API_MAX_CHARS);
    // 印は MCP の説明にある〔N頁〕の形。画面の「ページ」とは別に決める。
    $word = !empty(($lang === 'ja' ? $translation : $document)['paged']) ? '頁' : '区切り';
    $ocrPages = un_ocr_pages($lang === 'ja' ? $translation : $document);
    $langMark = $lang === 'ja' ? '・仮訳' : '';
    $parts = [];
    $used = 0;
    $last = $from - 1;
    $truncated = false;
    for ($number = $from; $number <= $to && $number <= $count; $number++) {
        $mark = $langMark . (in_array($number, $ocrPages, true) ? '・OCR' : '');
        $piece = "〔{$number}{$word}{$mark}〕\n" . trim($pages[$number - 1]);
        if ($parts !== [] && $used + mb_strlen($piece) > $maxChars) {
            $truncated = true;
            break;
        }
        $parts[] = $piece;
        $used += mb_strlen($piece);
        $last = $number;
    }
    $item = un_api_document_item($document);
    $item['text'] = [
        'lang' => $lang,
        'page_from' => $from,
        'page_to' => $last,
        'next_page' => $last < min($to, $count) ? $last + 1 : null,
        'truncated' => $truncated,
        'text' => implode("\n\n", $parts),
    ];
    return ['status' => 'ok', 'kind' => 'document', 'document' => $item, 'note' => UN_LANGUAGE_NOTE];
}
