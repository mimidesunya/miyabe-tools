<?php
declare(strict_types=1);

// 行政文書の案件 1 件（請求の中身・決定・文書の一覧）と、doc を渡せばその文書の頁の文字。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'gyosei_api.php';

gyosei_api_handle('gyosei_document_api', 'gyosei-document');
