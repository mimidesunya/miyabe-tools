<?php
declare(strict_types=1);

// 自治体の予算書・決算書・住民監査請求・審査会の答申・政務活動費の全文検索。自治体・都道府県・種類・年度で絞る。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'zaisei_search.php';

zaisei_handle('zaisei_search_execute', 'zaisei-search');
