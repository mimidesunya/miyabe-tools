<?php
// 走査記録の読み方を、Python と同じ入力・同じ期待値で確かめる。
//
// 同じ規則が Python 2 箇所・PHP 2 箇所・監査 1 箇所に散っている。会議録と
// 例規で形が違う（rule_version 対 version、state 対 complete、
// updated_at 対 observed_at）ので 1 関数には畳めない。畳む代わりに、
// 同じ入力に対して同じ答えを出すことをここで固定する。
//
// Python 側は tools/gijiroku/test_source_coverage.py の SharedRuleFixtureTest。

declare(strict_types=1);

require_once __DIR__ . '/../lib/homepage/runtime.php';

$fixturePath = __DIR__ . '/../tests/fixtures/source_coverage_rules.json';
$rules = json_decode((string)file_get_contents($fixturePath), true);
if (!is_array($rules)) {
    fwrite(STDERR, "NG: フィクスチャを読めません: {$fixturePath}\n");
    exit(1);
}

$failures = [];

foreach ($rules['minutes'] ?? [] as $case) {
    $actual = homepage_minutes_walk_state($case['payload'] ?? []);
    $expected = (string)($case['expect'] ?? '');
    if ($actual !== $expected) {
        $failures[] = sprintf(
            "会議録: %s\n  期待 %s / 実際 %s\n  入力 %s",
            (string)($case['why'] ?? ''),
            $expected,
            $actual,
            json_encode($case['payload'] ?? [], JSON_UNESCAPED_UNICODE)
        );
    }
}

foreach ($rules['reiki'] ?? [] as $case) {
    $actual = homepage_reiki_coverage_complete($case['payload'] ?? []);
    $expected = (bool)($case['expect'] ?? false);
    if ($actual !== $expected) {
        $failures[] = sprintf(
            "例規: %s\n  期待 %s / 実際 %s\n  入力 %s",
            (string)($case['why'] ?? ''),
            $expected ? 'true' : 'false',
            $actual ? 'true' : 'false',
            json_encode($case['payload'] ?? [], JSON_UNESCAPED_UNICODE)
        );
    }
}

// 例規の feature に work_dir があり、Python の work_root と同じ場所を指すこと。
// 引数の数だけを見ても、キーが消えたことは分からない。実際にこのキーが
// 無くて、公開画面の判定が丸ごと空振りしていた。
require_once __DIR__ . '/../lib/municipalities.php';

$sampleSlug = '13101-chiyoda-ku';
$expectedWorkDir = work_path('reiki/' . $sampleSlug);

// 走査記録の読み取りは、本番の work を触らずに一時ディレクトリで確かめる。
// テストが実データに書き込むと、走っているスクレイパと競合する。
$tempWork = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'miyabe_coverage_test_' . getmypid();
@mkdir($tempWork, 0777, true);
$coveragePath = $tempWork . DIRECTORY_SEPARATOR . 'source_coverage.json';
file_put_contents($coveragePath, json_encode([
    'version' => 2, 'complete' => false, 'unresolved' => [['kind' => '条例']],
    'observed_at' => '20260830_120000',
]));

// feature を手で作ると配線を見ていないことになる。実際の生成経路から取る。
$entry = normalize_municipality_entry($sampleSlug, []);
$feature = is_array($entry['reiki'] ?? null) ? $entry['reiki'] : [];
if (trim((string)($feature['work_dir'] ?? '')) === '') {
    $failures[] = '例規: feature に work_dir が無い。走査記録が丸ごと読めない';
} elseif ($feature['work_dir'] !== $expectedWorkDir) {
    $failures[] = sprintf(
        "例規: work_dir が Python の work_root と違う
  期待 %s
  実際 %s",
        $expectedWorkDir,
        (string)$feature['work_dir']
    );
}
// 読み取り自体は一時ディレクトリで確かめる（本番の work は触らない）。
$status = homepage_reiki_acquisition_status(10, 10, ['work_dir' => $tempWork]);
if (($status['state'] ?? '') !== 'coverage_incomplete') {
    $failures[] = sprintf(
        "例規: feature の work_dir から走査記録を読めていない
  期待 coverage_incomplete / 実際 %s
  見た場所 %s",
        (string)($status['state'] ?? '(空)'),
        $coveragePath
    );
}

// 取得元の取りすぎの制限（HTTP 429）で途中で止めた走査は、失敗ではなく
// 「後で取り直す」と出す（legal_square.py が rate_limit を書く）。
$deferredCoverage = [
    'version' => 2, 'complete' => false, 'unresolved' => [], 'failed' => 0,
    'observed_at' => '20261111_120000',
    'rate_limit' => [
        'deferred' => true,
        'reason' => '5 回待っても取りすぎの制限が解けなかった',
        'retry_at' => 1762840800,
        'retry_at_text' => '2026-11-11 15:00:00+09:00',
    ],
];
file_put_contents($coveragePath, json_encode($deferredCoverage));
$status = homepage_reiki_acquisition_status(10, 10, ['work_dir' => $tempWork]);
$detail = (string)($status['detail'] ?? '');
if (($status['state'] ?? '') !== 'coverage_incomplete'
    || !str_contains($detail, 'アクセス過多として拒否された')
    || !str_contains($detail, '2026-11-11 15:00 以降')) {
    $failures[] = sprintf(
        "例規: 取りすぎの制限で止めた走査を「後で取り直す」と出していない\n  状態 %s / 説明 %s",
        (string)($status['state'] ?? '(空)'),
        $detail
    );
}
// メンテナンスで止めた走査は、断られたとは言わずにそう出す。
$maintenanceCoverage = $deferredCoverage;
$maintenanceCoverage['rate_limit']['cause'] = 'maintenance';
file_put_contents($coveragePath, json_encode($maintenanceCoverage));
$detail = (string)(homepage_reiki_acquisition_status(10, 10, ['work_dir' => $tempWork])['detail'] ?? '');
if (!str_contains($detail, 'メンテナンス中のため') || str_contains($detail, 'アクセス過多として拒否された')
    || !str_contains($detail, '2026-11-11 15:00 以降')) {
    $failures[] = "例規: メンテナンスで止めた走査をそう出していない\n  説明 {$detail}";
}
// 止めたあとに歩き直しを始めたなら、もうその記録には従わない。
file_put_contents($coveragePath, json_encode($deferredCoverage + ['walk_started_at' => '20261111_180000']));
$status = homepage_reiki_acquisition_status(10, 10, ['work_dir' => $tempWork]);
if (str_contains((string)($status['detail'] ?? ''), 'アクセス過多として拒否された')) {
    $failures[] = '例規: 歩き直しの途中なのに、前の走査の取りすぎの制限を出している';
}

@unlink($coveragePath);
@rmdir($tempWork);

// 公開画面とキューが同じ系統一覧を見ていること。片方だけ増えると、
// 公開は「取得範囲未判定」・キューは再投入、という食い違いが出る。
$runtimeSource = (string)file_get_contents(__DIR__ . '/../lib/homepage/runtime.php');
$prioritySource = (string)file_get_contents(__DIR__ . '/tasks/priority.py');
preg_match('/\$recordsWalk = \[(.*?)\];/s', $runtimeSource, $phpMatch);
preg_match('/RECORDS_WALK = \{(.*?)\}/s', $prioritySource, $pyMatch);
$extract = static function (string $body): array {
    preg_match_all("/'([^']+)'|\"([^\"]+)\"/u", $body, $m);
    $out = array_filter(array_merge($m[1], $m[2]));
    sort($out);
    return array_values(array_unique($out));
};
$phpList = $extract($phpMatch[1] ?? '');
$pyList = $extract($pyMatch[1] ?? '');
if ($phpList !== $pyList) {
    $failures[] = sprintf(
        "系統一覧が公開画面とキューで違います
  公開のみ: %s
  キューのみ: %s",
        implode(',', array_diff($phpList, $pyList)) ?: '(無し)',
        implode(',', array_diff($pyList, $phpList)) ?: '(無し)'
    );
}

$total = count($rules['minutes'] ?? []) + count($rules['reiki'] ?? []);
if ($failures !== []) {
    fwrite(STDERR, "NG: Python と答えが違います\n\n" . implode("\n\n", $failures) . "\n");
    exit(1);
}

echo "OK: 走査記録の読み方が Python と一致 ({$total} 件)\n";
