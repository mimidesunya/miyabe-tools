<?php
declare(strict_types=1);

// 行政文書の案件の一覧。地域・機関・分野・年・入手の経路・件名の言葉で絞り、日付の新しい順。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_api.php';

gyosei_api_handle('gyosei_cases_api', 'gyosei-cases');
