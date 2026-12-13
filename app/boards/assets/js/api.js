// ?r=<記録> があればグループの記録（doc/groups.md 2.8）。API にも同じ記録を渡す。
export const RECORD = new URLSearchParams(window.location.search).get('r') || '';
const recordQuery = RECORD ? `&r=${encodeURIComponent(RECORD)}` : '';

// 断られたとき（ログインが切れた・仲間でなくなった・記録が消えた）はサーバーの文を出す。err.status に HTTP の番号。
async function failure(res, fallback) {
	let err = null;
	try {
		const j = await res.json();
		if (j && j.error) err = new Error(j.error);
	} catch (_) { /* ignore */ }
	err = err || new Error(fallback + ' (HTTP ' + res.status + ')');
	err.status = res.status;
	return err;
}

// 記録を開けなくなった（ログインが切れた・仲間でなくなった・記録が消えた）か。サーバーの一時の失敗は含めない。
export function isRecordDenied(err) {
	return Boolean(RECORD && err && [401, 403, 404].includes(err.status));
}

export async function fetchTaskStatus(slug, code) {
  try {
	const res = await fetch(`/boards/api/tasks.php?slug=${encodeURIComponent(slug)}&code=${encodeURIComponent(code)}${recordQuery}`);
	if (!res.ok) return null;
	return await res.json();
  } catch (_) { return null; }
}

export async function fetchStats(slug) {
	const res = await fetch(`/boards/api/stats.php?slug=${encodeURIComponent(slug)}${recordQuery}`, { cache: 'no-store' });
	if (!res.ok) throw await failure(res, '統計データの取得に失敗しました');
	return await res.json();
}

export async function fetchQuery(slug, params) {
	params.append('slug', slug);
	if (RECORD) params.append('r', RECORD);
	const res = await fetch('/boards/api/query.php?' + params.toString());
	if (!res.ok) throw await failure(res, 'データの取得に失敗しました');
	return await res.json();
}

export async function setStatus(slug, code, status, note) {
	const res = await fetch('/boards/api/tasks.php', {
		method: 'POST', headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ action: 'set_status', slug, record: RECORD, board_code: code, status, note })
	});
	if (res.redirected) { window.location.href = res.url; return null; }
	if (!res.ok) throw await failure(res, 'ステータスの更新に失敗しました');
	return await res.json();
}

export async function postComment(slug, code, note) {
	const res = await fetch('/boards/api/tasks.php', {
		method: 'POST', headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ action: 'comment', slug, record: RECORD, board_code: code, note })
	});
	if (res.redirected) { window.location.href = res.url; return null; }
	if (!res.ok) throw await failure(res, 'コメントの投稿に失敗しました');
	return await res.json();
}

export async function moveMarker(slug, code, lat, lon) {
	const res = await fetch('/boards/api/tasks.php', {
		method: 'POST', headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ action: 'move', slug, board_code: code, lat, lon })
	});
	if (res.redirected) { window.location.href = res.url; return null; }
	if (!res.ok) throw new Error('HTTP ' + res.status);
	return await res.json();
}

export async function checkAuth(slug) {
	const url = slug ? `/line/status.php?slug=${encodeURIComponent(slug)}` : '/line/status.php';
	const r = await fetch(url, { cache: 'no-store' });
	return await r.json();
}

export async function updateBoardInfo(slug, code, desc, addr) {
	const res = await fetch('/boards/api/tasks.php', {
		method: 'POST', headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ action: 'update_info', slug, board_code: code, desc, addr })
	});
	if (res.redirected) { window.location.href = res.url; return null; }
	if (!res.ok) throw new Error('HTTP ' + res.status);
	return await res.json();
}

