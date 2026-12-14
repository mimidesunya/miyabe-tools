// 署名マップ（/canvass/）の地図。名簿の家をピンで出し、状態とメモを記録して仲間と共有する。
// 文字は全部 textContent で入れる（名簿の中身を HTML として扱わない）。
(function () {
    'use strict';

    var config = JSON.parse(document.getElementById('canvass-config').textContent);
    var statuses = config.statuses;
    var apiBase = '/canvass/api.php?p=' + encodeURIComponent(config.project);

    var state = {
        households: [],
        byId: {},
        markers: {},
        statusOn: {},
        sourceOn: {},
        sources: [],
        openId: null,
        adding: false,
        addPin: null,
        moving: null,
        me: null,
    };
    Object.keys(statuses).forEach(function (key) { state.statusOn[key] = true; });

    // ---- 小さな道具 ----

    function el(tag, attrs, children) {
        var node = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            if (k === 'text') node.textContent = attrs[k];
            else if (k === 'class') node.className = attrs[k];
            else if (k.indexOf('on') === 0) node.addEventListener(k.slice(2), attrs[k]);
            else node.setAttribute(k, attrs[k]);
        });
        (children || []).forEach(function (c) { if (c) node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
        return node;
    }

    function toast(message) {
        var t = document.getElementById('toast');
        t.textContent = message;
        t.hidden = false;
        clearTimeout(toast.timer);
        toast.timer = setTimeout(function () { t.hidden = true; }, Math.max(3000, message.length * 120));
    }

    function api(params, body) {
        var url = apiBase + (params ? '&' + params : '');
        var options = { credentials: 'same-origin', headers: {} };
        if (body) {
            options.method = 'POST';
            options.headers['Content-Type'] = 'application/json';
            options.headers['X-CSRF-Token'] = config.csrf;
            options.body = JSON.stringify(body);
        }
        return fetch(url, options).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (j) {
                if (!r.ok) throw new Error(j.error || ('つながりませんでした（' + r.status + '）'));
                return j;
            });
        });
    }

    // ひらがなをカタカナにし、空白を除いて、探しやすい形にそろえる。
    function fold(s) {
        return String(s || '')
            .replace(/[ぁ-ゖ]/g, function (c) { return String.fromCharCode(c.charCodeAt(0) + 0x60); })
            .replace(/[Ａ-Ｚａ-ｚ０-９]/g, function (c) { return String.fromCharCode(c.charCodeAt(0) - 0xFEE0); })
            .replace(/[\s　]+/g, '')
            .toLowerCase();
    }

    // DB の時刻（UTC の "YYYY-MM-DD HH:MM:SS"）を端末の時刻で「12/13 15:04」にする。
    function localTime(s) {
        var d = new Date(String(s || '').replace(' ', 'T') + 'Z');
        if (isNaN(d.getTime())) return s || '';
        var pad = function (n) { return (n < 10 ? '0' : '') + n; };
        return (d.getMonth() + 1) + '/' + d.getDate() + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    function age(birth) {
        var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(birth || '');
        if (!m) return null;
        var now = new Date();
        var a = now.getFullYear() - Number(m[1]);
        if (now.getMonth() + 1 < Number(m[2]) || (now.getMonth() + 1 === Number(m[2]) && now.getDate() < Number(m[3]))) a--;
        return a;
    }

    // 上の帯の高さ（狭い画面では 2 段になる）を CSS に渡す。
    function syncBarHeight() {
        document.documentElement.style.setProperty('--bar-h', document.querySelector('.bar').offsetHeight + 'px');
    }
    syncBarHeight();
    window.addEventListener('resize', syncBarHeight);

    // ---- 地図 ----

    var gsiStd = L.tileLayer('https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png', {
        maxNativeZoom: 18, maxZoom: 20,
        attribution: '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener">地理院タイル</a>',
    });
    var gsiPhoto = L.tileLayer('https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/{z}/{x}/{y}.jpg', {
        maxNativeZoom: 18, maxZoom: 20,
        attribution: '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener">地理院タイル</a>',
    });
    var osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxNativeZoom: 19, maxZoom: 20,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
    });
    var map = L.map('map', { zoomControl: true, layers: [gsiStd] }).setView([34.5, 135.6], 13);
    L.control.layers({ '地図（地理院）': gsiStd, '写真': gsiPhoto, 'OpenStreetMap': osm }, null, { position: 'bottomleft' }).addTo(map);
    var markerLayer = L.layerGroup().addTo(map);

    map.on('click', function (e) {
        if (state.moving) state.moving.setLatLng(e.latlng);
    });

    // 同じ位置（町名までしか分からない家など）に重なるピンを、小さな輪に並べる。
    function spreadPositions(list) {
        var groups = {};
        list.forEach(function (h) {
            if (h.lat === null || h.lon === null) return;
            var key = h.lat.toFixed(5) + ',' + h.lon.toFixed(5);
            (groups[key] = groups[key] || []).push(h);
        });
        var pos = {};
        Object.keys(groups).forEach(function (key) {
            var g = groups[key];
            if (g.length === 1) { pos[g[0].id] = [g[0].lat, g[0].lon]; return; }
            var r = 0.00005 * Math.ceil(Math.sqrt(g.length));
            g.forEach(function (h, i) {
                var a = 2 * Math.PI * i / g.length;
                pos[h.id] = [h.lat + r * Math.sin(a), h.lon + r * Math.cos(a) * 1.22];
            });
        });
        return pos;
    }

    function visible(h) {
        if (!state.statusOn[h.s]) return false;
        // 地図から足した家で名前の無いものは、どの署名の人かで絞っても出す。
        if (state.sources.length === 0 || h.p.length === 0) return true;
        return h.p.some(function (p) {
            if (p.src.length === 0) return state.sourceOn[''] !== false;
            return p.src.some(function (s) { return state.sourceOn[s] !== false; });
        });
    }

    function drawMarkers() {
        markerLayer.clearLayers();
        state.markers = {};
        var shown = state.households.filter(visible);
        var pos = spreadPositions(shown);
        shown.forEach(function (h) {
            if (!pos[h.id]) return;
            var color = (statuses[h.s] || statuses.unvisited).color;
            var approx = h.g === 'approx';
            var marker = L.circleMarker(pos[h.id], {
                radius: 9,
                color: approx ? '#ffffff' : '#1f2933',
                weight: approx ? 2 : 1.5,
                dashArray: approx ? '3 3' : null,
                fillColor: color,
                fillOpacity: 0.9,
            });
            marker.bindTooltip(h.p.map(function (p) { return p.n; }).join('・') || h.a, { direction: 'top' });
            marker.on('click', function () { if (!state.moving) openPanel(h.id); });
            marker.addTo(markerLayer);
            state.markers[h.id] = marker;
        });
        updateSummary(shown);
    }

    function updateSummary(shown) {
        var noPos = state.households.filter(function (h) { return h.lat === null; }).length;
        var counts = {};
        state.households.forEach(function (h) { counts[h.s] = (counts[h.s] || 0) + 1; });
        var parts = Object.keys(statuses).map(function (k) { return statuses[k].label + ' ' + (counts[k] || 0); });
        var summary = document.getElementById('summary');
        summary.textContent = '全 ' + state.households.length + ' 軒（表示 ' + shown.length + '）。' + parts.join('・') + '。';
        if (noPos > 0) {
            summary.appendChild(document.createTextNode(' '));
            summary.appendChild(el('button', { type: 'button', class: 'linklike', text: '位置が分からない家 ' + noPos + ' 軒', onclick: function () {
                showResults(state.households.filter(function (h) { return h.lat === null; }), '位置が分からない家');
            } }));
        }
        Object.keys(statuses).forEach(function (k) {
            var label = document.querySelector('[data-status-count="' + k + '"]');
            if (label) label.textContent = String(counts[k] || 0);
        });
    }

    // ---- 絞り込み ----

    function buildFilters() {
        var box = document.getElementById('status-filters');
        box.textContent = '';
        Object.keys(statuses).forEach(function (k) {
            var input = el('input', { type: 'checkbox' });
            input.checked = state.statusOn[k];
            input.addEventListener('change', function () { state.statusOn[k] = input.checked; drawMarkers(); });
            box.appendChild(el('label', { class: 'chip' }, [
                input, el('span', { class: 'dot', style: 'background:' + statuses[k].color }), statuses[k].label + ' ',
                el('small', { 'data-status-count': k, text: '0' }),
            ]));
        });
        var seen = {};
        state.households.forEach(function (h) { h.p.forEach(function (p) { p.src.forEach(function (s) { seen[s] = true; }); }); });
        state.sources = Object.keys(seen).sort();
        var sbox = document.getElementById('source-filters');
        sbox.textContent = '';
        state.sources.forEach(function (s) {
            if (state.sourceOn[s] === undefined) state.sourceOn[s] = true;
            var input = el('input', { type: 'checkbox' });
            input.checked = state.sourceOn[s];
            input.addEventListener('change', function () { state.sourceOn[s] = input.checked; drawMarkers(); });
            sbox.appendChild(el('label', { class: 'chip' }, [input, s]));
        });
        sbox.closest('fieldset').hidden = state.sources.length === 0;
    }

    document.getElementById('filter-toggle').addEventListener('click', function () {
        var f = document.getElementById('filters');
        f.hidden = !f.hidden;
        this.setAttribute('aria-expanded', String(!f.hidden));
    });

    // ---- 探す ----

    function showResults(list, heading) {
        var box = document.getElementById('results');
        box.textContent = '';
        box.hidden = false;
        box.appendChild(el('div', { class: 'results-head' }, [
            el('strong', { text: heading + '（' + list.length + ' 軒）' }),
            el('button', { type: 'button', class: 'linklike', text: '閉じる', onclick: function () { box.hidden = true; } }),
        ]));
        var ul = el('ul');
        list.slice(0, 100).forEach(function (h) {
            var names = h.p.map(function (p) { return p.n; }).join('・');
            ul.appendChild(el('li', {}, [el('button', { type: 'button', onclick: function () {
                box.hidden = true;
                openPanel(h.id, true);
            } }, [
                el('span', { class: 'dot', style: 'background:' + (statuses[h.s] || statuses.unvisited).color }),
                el('span', { class: 'r-name', text: names }),
                el('span', { class: 'r-addr', text: h.a }),
            ])]));
        });
        box.appendChild(ul);
        if (list.length > 100) box.appendChild(el('p', { text: '多いので先頭の 100 軒だけ出しています。言葉を足して絞ってください。' }));
    }

    var searchTimer = null;
    document.getElementById('search').addEventListener('input', function () {
        var q = fold(this.value);
        clearTimeout(searchTimer);
        searchTimer = setTimeout(function () {
            if (q === '') { document.getElementById('results').hidden = true; return; }
            var hits = state.households.filter(function (h) {
                if (fold(h.a).indexOf(q) >= 0) return true;
                return h.p.some(function (p) { return fold(p.n).indexOf(q) >= 0 || fold(p.k).indexOf(q) >= 0; });
            });
            showResults(hits, '「' + document.getElementById('search').value + '」');
        }, 200);
    });

    // ---- 1 軒の画面 ----

    function closePanel() {
        state.adding = false;
        stopMoving();
        clearAddPin();
        state.openId = null;
        document.getElementById('panel').hidden = true;
    }

    function openPanel(id, fly) {
        var h = state.byId[id];
        if (!h) return;
        state.adding = false;
        stopMoving();
        clearAddPin();
        state.openId = id;
        if (fly && h.lat !== null) map.setView(state.markers[id] ? state.markers[id].getLatLng() : [h.lat, h.lon], Math.max(map.getZoom(), 18));
        renderPanel(h, null);
        api('action=detail&id=' + id).then(function (j) {
            if (state.openId === id) renderPanel(h, j.household);
        }).catch(function (e) { toast(e.message); });
    }

    function renderPanel(h, detail) {
        var panel = document.getElementById('panel');
        panel.textContent = '';
        panel.hidden = false;

        var head = el('div', { class: 'panel-head' }, [
            el('div', {}, [
                el('p', { class: 'addr', text: h.a }),
                h.g === 'approx' ? el('p', { class: 'geo-note', text: '位置はおおよそです（番地までは見つかりませんでした）。' }) : null,
                h.lat === null ? el('p', { class: 'geo-note', text: '位置が分かりません。「位置を直す」で地図に置いてください。' }) : null,
                h.ad ? el('p', { class: 'added-note', text: detail && detail.added_by
                    ? detail.added_by + ' さんが地図から足した家（' + localTime(detail.added_at) + '）'
                    : '地図から足した家' }) : null,
            ]),
            el('button', { type: 'button', class: 'close', 'aria-label': '閉じる', text: '×', onclick: closePanel }),
        ]);
        panel.appendChild(head);

        var people = el('ul', { class: 'people-list' });
        h.p.forEach(function (p) {
            var a = age(p.b);
            people.appendChild(el('li', {}, [
                el('span', { class: 'p-name', text: p.n }),
                p.k ? el('span', { class: 'p-kana', text: p.k }) : null,
                el('span', { class: 'p-age', text: a !== null ? a + '歳' : (p.br ? '生年月日: ' + p.br : '') }),
                el('span', { class: 'p-src' }, p.src.map(function (s) { return el('span', { class: 'badge', text: s }); })),
            ]));
        });
        panel.appendChild(people);
        if (h.p.length === 0) panel.appendChild(el('p', { class: 'added-note', text: '住んでいる人の名前はまだありません。分かったら「家を足す」で同じ住所と名前を書くと、この家に足せます。' }));

        var note = el('input', { type: 'text', class: 'note', placeholder: 'ひとこと（任意。例: 夕方なら会える）', maxlength: '200' });
        var buttons = el('div', { class: 'status-buttons' });
        Object.keys(statuses).forEach(function (k) {
            var b = el('button', { type: 'button', class: 'status' + (h.s === k ? ' current' : ''), style: '--c:' + statuses[k].color, 'aria-pressed': String(h.s === k), text: statuses[k].label });
            b.addEventListener('click', function () {
                api('', { action: 'status', id: h.id, status: k, note: note.value }).then(function (j) {
                    applyDetail(j.household);
                    toast('「' + statuses[k].label + '」にしました');
                }).catch(function (e) { toast(e.message); });
            });
            buttons.appendChild(b);
        });
        panel.appendChild(el('div', { class: 'block' }, [el('p', { class: 'label', text: '回った結果' }), buttons, note]));

        var memo = el('textarea', { class: 'memo', rows: '3', maxlength: '2000', placeholder: '家の覚え（例: 犬がいる。インターホンは裏口）' });
        memo.value = detail ? (detail.memo || '') : (h.m || '');
        var saveMemo = el('button', { type: 'button', text: '覚えを保存', onclick: function () {
            api('', { action: 'memo', id: h.id, memo: memo.value }).then(function (j) {
                applyDetail(j.household);
                toast('覚えを保存しました');
            }).catch(function (e) { toast(e.message); });
        } });
        panel.appendChild(el('div', { class: 'block' }, [el('p', { class: 'label', text: '家の覚え' }), memo, saveMemo]));

        var tools = el('div', { class: 'tools' });
        if (h.lat !== null) {
            tools.appendChild(el('a', { href: 'https://www.google.com/maps/dir/?api=1&destination=' + h.lat + ',' + h.lon, target: '_blank', rel: 'noopener', text: '道案内（Google マップ）' }));
        }
        tools.appendChild(el('button', { type: 'button', text: '位置を直す', onclick: function () { startMoving(h); } }));
        if (detail && detail.can_delete) {
            tools.appendChild(el('button', { type: 'button', class: 'danger', text: 'この家を消す', onclick: function () {
                if (!window.confirm('この家を地図から消します。この家の人と記録も消え、元に戻せません。消しますか？')) return;
                api('', { action: 'delete', id: h.id }).then(function () {
                    closePanel();
                    return load(false);
                }).then(function () { toast('家を消しました'); }).catch(function (e) { toast(e.message); });
            } }));
        }
        panel.appendChild(tools);

        if (detail && detail.history && detail.history.length) {
            var ul = el('ul', { class: 'history' });
            detail.history.forEach(function (r) {
                var what = r.kind === 'status' ? (statuses[r.status] ? statuses[r.status].label : r.status)
                    : r.kind === 'memo' ? '覚えを書き換え' : r.kind === 'move' ? '位置を直した'
                    : r.kind === 'add' ? '地図から家を足した' : r.kind === 'person' ? '人を足した' : r.kind;
                ul.appendChild(el('li', {}, [
                    el('span', { class: 'h-when', text: localTime(r.created_at) }),
                    el('span', { class: 'h-who', text: r.user_name || '' }),
                    el('span', { class: 'h-what', text: what }),
                    (r.kind === 'status' || r.kind === 'person') && r.note ? el('span', { class: 'h-note', text: r.note }) : null,
                ]));
            });
            panel.appendChild(el('details', {}, [el('summary', { text: '記録（' + detail.history.length + '）' }), ul]));
        }
    }

    function applyDetail(d) {
        var h = state.byId[d.id];
        if (!h) return;
        h.s = d.status;
        h.m = (d.memo || '').slice(0, 80);
        h.lat = d.lat === null ? null : Number(d.lat);
        h.lon = d.lon === null ? null : Number(d.lon);
        h.g = d.geo_status;
        h.ad = d.added_at !== null && d.added_at !== undefined;
        drawMarkers();
        if (state.openId === d.id) renderPanel(h, d);
    }

    // ---- 位置を直す ----

    // ピンを地図に置いてもらう（位置を直すときと、家を足すとき）。現在地を追っていれば現在地から始める。
    function startPlacing(start, message, okLabel, onOk) {
        stopMoving();
        start = start || (state.me ? state.me.getLatLng() : map.getCenter());
        state.moving = L.marker(start, { draggable: true, autoPan: true }).addTo(map);
        // 置いている間は家の印をタップできなくする。近くの家の印に当たると、置くのをやめてその家が開いていた。
        document.body.classList.add('placing');
        map.setView(start, Math.max(map.getZoom(), 18));
        var bar = el('div', { class: 'move-bar' }, [
            el('span', { text: message }),
            el('button', { type: 'button', text: okLabel, onclick: function () { onOk(state.moving.getLatLng()); } }),
            el('button', { type: 'button', text: 'やめる', onclick: stopMoving }),
        ]);
        bar.id = 'move-bar';
        document.body.appendChild(bar);
        document.getElementById('panel').hidden = true;
    }

    function startMoving(h) {
        startPlacing(h.lat !== null ? [h.lat, h.lon] : null, 'ピンを動かすか、地図をタップして置いてください。', 'ここにする', function (ll) {
            api('', { action: 'move', id: h.id, lat: ll.lat, lon: ll.lng }).then(function (j) {
                stopMoving();
                applyDetail(j.household);
                toast('位置を直しました');
            }).catch(function (e) { toast(e.message); });
        });
    }

    function stopMoving() {
        if (state.moving) { map.removeLayer(state.moving); state.moving = null; }
        document.body.classList.remove('placing');
        if (state.addPin) state.addPin.setOpacity(1);
        var bar = document.getElementById('move-bar');
        if (bar) {
            bar.remove();
            if (state.openId !== null || state.adding) document.getElementById('panel').hidden = false;
        }
    }

    // ---- 家を足す ----

    // 名簿に無い家を、回っている人が地図に足す。まず地図で位置を決め、次に住所（町名までは地図から入れる）と名前を書く。
    var placeMessage = '足す家の位置にピンを置いてください（地図をタップするか、ピンを動かす）。';

    function clearAddPin() {
        if (state.addPin) { map.removeLayer(state.addPin); state.addPin = null; }
    }

    // スマホでは欄が地図の下半分を覆うので、置いたピンが欄の上に見えるよう地図をずらす。
    function showAbovePanel(latlng) {
        var panel = document.getElementById('panel');
        map.setView(latlng, map.getZoom(), { animate: false });
        if (window.innerWidth < 760 && !panel.hidden) map.panBy([0, panel.offsetHeight / 2], { animate: false });
    }

    function startAdding() {
        closePanel();
        document.getElementById('results').hidden = true;
        startPlacing(null, placeMessage, '次へ', function (ll) { openAddForm(ll); });
    }

    function openAddForm(ll) {
        var pos = ll;
        stopMoving();
        state.openId = null;
        state.adding = true;
        clearAddPin();
        state.addPin = L.marker(pos, { interactive: false }).addTo(map);
        var panel = document.getElementById('panel');
        panel.textContent = '';
        panel.hidden = false;

        var address = el('input', { type: 'text', class: 'note', maxlength: '200', autocomplete: 'off', placeholder: '住所を調べています…' });
        var name = el('input', { type: 'text', class: 'note', maxlength: '100', autocomplete: 'off', placeholder: '分からなければ空のまま' });
        var kana = el('input', { type: 'text', class: 'note', maxlength: '100', autocomplete: 'off', placeholder: '任意' });
        var hint = el('p', { class: 'hint', text: '番地と部屋番号を書き足してください。' });
        var addButton = el('button', { type: 'button', class: 'primary', text: 'この家を足す' });
        var again = el('button', { type: 'button', text: '位置を置き直す' });

        function lookUp() {
            api('action=reverse&lat=' + pos.lat + '&lon=' + pos.lng).then(function (j) {
                if (j.address && (address.value === '' || address.dataset.auto === '1')) {
                    address.value = j.address;
                    address.dataset.auto = '1';
                }
            }).catch(function () {}).then(function () {
                address.placeholder = '例: 若葉町1丁目2-3 コーポ若葉101';
            });
        }
        address.addEventListener('input', function () { address.dataset.auto = ''; });

        function submit() {
            if (address.value.trim() === '') {
                toast('住所を書いてください（分からなければ町名だけでも足せます）');
                address.focus();
                return;
            }
            var who = name.value.trim();
            addButton.disabled = true;
            again.disabled = true;
            addButton.textContent = '足しています…';
            api('', { action: 'add', address: address.value, name: name.value, kana: kana.value, lat: pos.lat, lon: pos.lng }).then(function (j) {
                state.adding = false;
                clearAddPin();
                var d = j.household;
                return load(false).then(function () {
                    if (!state.byId[d.id]) return;
                    if (!j.created) {
                        toast(j.person_added ? 'この住所の家はもうあったので、その家に「' + who + '」さんを足しました' : 'この住所の家はもう地図にあります');
                    } else {
                        toast('家を足しました');
                    }
                    openPanel(d.id, true);
                });
            }).catch(function (e) { toast(e.message); }).then(function () {
                addButton.disabled = false;
                again.disabled = false;
                addButton.textContent = 'この家を足す';
            });
        }

        addButton.addEventListener('click', submit);
        again.addEventListener('click', function () {
            startPlacing(pos, placeMessage, '決める', function (ll2) {
                pos = ll2;
                stopMoving();
                if (state.addPin) state.addPin.setLatLng(pos);
                showAbovePanel(pos);
                if (address.dataset.auto === '1') lookUp();
            });
            // 置き直している間は、前のピンを隠す（やめれば stopMoving が戻す）。
            if (state.addPin) state.addPin.setOpacity(0);
        });

        panel.appendChild(el('div', { class: 'panel-head' }, [
            el('p', { class: 'addr', text: '家を足す' }),
            el('button', { type: 'button', class: 'close', 'aria-label': '閉じる', text: '×', onclick: closePanel }),
        ]));
        panel.appendChild(el('p', { class: 'added-note', text: '名簿に無い家を、地図のピンの位置に足します。足した人と日時は記録に残ります。' }));
        panel.appendChild(el('div', { class: 'add-form' }, [
            el('label', {}, ['住所', address]),
            hint,
            el('label', {}, ['名前', name]),
            el('label', {}, ['ふりがな', kana]),
            el('div', { class: 'actions' }, [addButton, again]),
        ]));
        showAbovePanel(pos);
        lookUp();
    }

    document.getElementById('add-house').addEventListener('click', startAdding);

    // ---- 現在地 ----

    var watchId = null;
    document.getElementById('gps').addEventListener('click', function () {
        var button = this;
        if (!navigator.geolocation) { toast('この端末では現在地が使えません'); return; }
        if (watchId !== null) {
            navigator.geolocation.clearWatch(watchId);
            watchId = null;
            if (state.me) { map.removeLayer(state.me); state.me = null; }
            button.classList.remove('active');
            return;
        }
        var first = true;
        button.classList.add('active');
        watchId = navigator.geolocation.watchPosition(function (p) {
            var ll = [p.coords.latitude, p.coords.longitude];
            if (!state.me) state.me = L.circleMarker(ll, { radius: 7, color: '#ffffff', weight: 3, fillColor: '#1a73e8', fillOpacity: 1 }).addTo(map);
            state.me.setLatLng(ll);
            if (first) { map.setView(ll, Math.max(map.getZoom(), 17)); first = false; }
        }, function () {
            toast('現在地が取れませんでした');
            button.classList.remove('active');
            watchId = null;
        }, { enableHighAccuracy: true, maximumAge: 10000 });
    });

    // ---- 読み込み ----

    function load(first) {
        return api('action=list').then(function (j) {
            state.households = j.households.map(function (h) {
                h.lat = h.lat === null ? null : Number(h.lat);
                h.lon = h.lon === null ? null : Number(h.lon);
                return h;
            });
            state.byId = {};
            state.households.forEach(function (h) { state.byId[h.id] = h; });
            if (first) buildFilters();
            drawMarkers();
            if (first) {
                var pts = state.households.filter(function (h) { return h.lat !== null; }).map(function (h) { return [h.lat, h.lon]; });
                if (pts.length) map.fitBounds(pts, { padding: [30, 30], maxZoom: 17 });
                if (state.households.length === 0) toast(config.canManage ? 'まだ名簿がありません。「世話役」から取り込んでください' : 'まだ名簿がありません');
            }
        }).catch(function (e) { toast(e.message); });
    }

    load(true);
    // 仲間が付けた記録を 1 分ごとに取り直す（入力中や位置を直している間は待つ）。
    setInterval(function () {
        var active = document.activeElement;
        if (state.moving || (active && /^(INPUT|TEXTAREA)$/.test(active.tagName) && active.closest('#panel'))) return;
        load(false).then(function () {
            if (state.openId !== null && state.byId[state.openId]) {
                // 開いている家は詳しいことを取り直さず、状態の色だけ合わせる。
                var current = document.querySelector('#panel .status.current');
                var h = state.byId[state.openId];
                if (!current || current.textContent !== statuses[h.s].label) openPanel(state.openId);
            }
        });
    }, 60000);
})();
