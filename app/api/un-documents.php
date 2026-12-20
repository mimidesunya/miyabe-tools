<?php
declare(strict_types=1);

// 国連の人権文書（日本）の一覧。委員会・出どころ・種類・主題・年・題名の言葉で絞る。

require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'lib' . DIRECTORY_SEPARATOR . 'un_docs_api.php';

un_api_handle('un_api_list', 'un-documents');
