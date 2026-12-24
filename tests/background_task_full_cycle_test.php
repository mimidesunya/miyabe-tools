<?php
declare(strict_types=1);

// 状況の頁の「全体の巡回」を見る。`php tests/background_task_full_cycle_test.php` で走る。
//
// 会議録の全体の周回は 2026-11-03 から 1 か月走らず、誰も気づかなかった
// （TECH-20261204-006）。終わってから 3 日、始めて 7 日終わらなければ遅れとして出す。

require_once dirname(__DIR__) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'background_tasks.php';

$failures = 0;

function check(string $label, bool $ok): void
{
    global $failures;
    if (!$ok) {
        $failures++;
        fwrite(STDERR, "FAIL: {$label}\n");
        return;
    }
    echo "ok: {$label}\n";
}

$now = (new DateTimeImmutable('2026-12-04 13:30:00', new DateTimeZone('Asia/Tokyo')))->getTimestamp();

$none = background_task_full_cycle_state([], $now);
check('記録が無ければ遅れ', $none['overdue'] === true && $none['value'] === '記録なし');

$recent = background_task_full_cycle_state(['finished_at' => '2026-12-03 15:00:00', 'started_at' => '2026-12-03 09:00:00'], $now);
check('1 日前に終わったなら遅れでない', $recent['overdue'] === false && $recent['running'] === false);
check('終わった時刻を分まで出す', $recent['value'] === '2026-12-03 15:00 に終了');

$stalled = background_task_full_cycle_state(['started_at' => '2026-11-01 09:59:19', 'finished_at' => '2026-11-03 14:13:24'], $now);
check('31 日前に終わったきりなら遅れ', $stalled['overdue'] === true);
check('何日前かを出す', $stalled['value'] === '2026-11-03 14:13 に終了（30 日前）');

$running = background_task_full_cycle_state(['started_at' => '2026-12-02 13:00:00', 'finished_at' => '2026-11-03 14:13:24'], $now);
check('走っている間は始めた時刻で見る', $running['running'] === true && $running['overdue'] === false);
check('実行中と出す', $running['value'] === '2026-12-02 13:00 から実行中（2 日前）');

$stuck = background_task_full_cycle_state(['started_at' => '2026-11-26 13:00:00'], $now);
check('始めて 7 日終わらなければ遅れ', $stuck['running'] === true && $stuck['overdue'] === true);

$dispatchedOnly = background_task_full_cycle_state(['dispatched_at' => '2026-12-04 13:29:00'], $now);
check('積んだだけでは回ったことにしない', $dispatchedOnly['overdue'] === true);

check('task 名で外へ出ない', background_task_full_cycle('../../config') === []);
check('長く取れていない自治体の控えが無ければ出さない', background_task_unconfirmed('../../no-such-task') === null);

if ($failures > 0) {
    fwrite(STDERR, "{$failures} failure(s)\n");
    exit(1);
}
echo "all ok\n";
