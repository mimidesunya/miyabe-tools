<?php
require_once dirname(__DIR__, 2) . DIRECTORY_SEPARATOR . 'php' . DIRECTORY_SEPARATOR . 'runtime.php';
poster_boards_end_session();
header('Location: /');
exit;
