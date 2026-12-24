<?php
declare(strict_types=1);

// 予算書・決算書などの文書 1 つの、題名・出どころと頁ごとの文字。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'zaisei_search.php';

zaisei_handle('zaisei_document_api', 'zaisei-document');
