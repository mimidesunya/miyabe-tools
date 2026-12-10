(() => {
    'use strict';

    const boards = [...document.querySelectorAll('[data-gikai-ticker]')];
    if (!boards.length) return;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
    const speed = 38; // px/秒。文の長さに関わらず同じ速さ。
    const key = line => JSON.stringify([line.start, line.at, line.text]);
    const span = (className, text = '') => {
        const node = document.createElement('span');
        node.className = className;
        node.textContent = text;
        return node;
    };
    const time = line => {
        const date = line.at ? new Date(line.at) : null;
        if (date && !Number.isNaN(date.getTime())) {
            return date.toLocaleTimeString('ja-JP', { timeZone: 'Asia/Tokyo', hour12: false });
        }
        return `録音の ${line.start}秒`;
    };

    class Row {
        constructor(link, lines) {
            this.link = link;
            this.track = link.querySelector('.gikai-ticker-track');
            this.window = link.querySelector('.gikai-ticker-window');
            this.still = link.querySelector('.gikai-ticker-still');
            this.readable = link.querySelector('.gikai-ticker-readable');
            this.lines = lines;
            this.seen = new Set(lines.map(key));
            this.offset = 0;
            this.cursor = 0;
            this.hover = false;
            this.track.replaceChildren();
            lines.forEach(line => this.append(line));
            link.classList.add('gikai-ticker-moving');
            link.addEventListener('mouseenter', () => { this.hover = true; });
            link.addEventListener('mouseleave', () => { this.hover = false; });
            this.fill();
        }

        append(line) {
            this.track.append(span('', line.text + ' ◆ '));
        }

        fill() {
            if (reduced.matches || !this.lines.length || !this.window.clientWidth) return;
            // 次の文字を画面の外まで用意し、短文でも空白の周回を作らない。
            while (this.track.getBoundingClientRect().width - this.offset < this.window.clientWidth + 100) {
                this.append(this.lines[this.cursor++ % this.lines.length]);
            }
        }

        update(item, live) {
            this.link.href = item.url;
            this.link.querySelector('.gikai-ticker-label').textContent =
                `${live ? '● 中継中' : '前回 ' + item.day} ${[item.room_label, item.title].filter(Boolean).join(' ')}`;
            // 既存の文字や移動量を変えず、新しい区間（修正文を含む）だけ末尾へ足す。
            for (const line of item.lines) {
                if (!this.seen.has(key(line))) this.append(line);
                this.seen.add(key(line));
            }
            this.lines = item.lines;
            this.still.textContent = item.lines.at(-1)?.text || '';
            this.readable.replaceChildren(span('', item.council),
                ...item.lines.map(line => span('', `${time(line)} ${line.text}`)));
            this.fill();
        }

        tick(seconds, paused) {
            if (reduced.matches || paused || this.hover || this.link.contains(document.activeElement)) return;
            this.offset += speed * seconds;
            let first = this.track.firstElementChild;
            while (first && this.offset >= first.getBoundingClientRect().width) {
                const width = first.getBoundingClientRect().width;
                if (!width) break;
                this.offset -= width;
                first.remove();
                first = this.track.firstElementChild;
            }
            this.fill();
            this.track.style.transform = `translateX(${-this.offset}px)`;
        }
    }

    const states = boards.map(board => {
        const state = { board, rows: new Map(), paused: false };
        for (const link of board.querySelectorAll('.gikai-ticker-row')) {
            state.rows.set(link.dataset.id, new Row(link, JSON.parse(link.dataset.lines)));
            link.removeAttribute('data-lines');
        }
        const button = board.querySelector('.gikai-ticker-toggle');
        button.hidden = !state.rows.size;
        button.addEventListener('click', () => {
            state.paused = !state.paused;
            button.textContent = state.paused ? '再開' : '停止';
        });
        return state;
    });

    const validItem = item => item && typeof item.id === 'string'
        && /^[0-9A-Za-z-]+\/\d{4}-\d{2}-\d{2}\/room\d{2}-\d{6}$/.test(item.id)
        && item.url === `/gikai-live/${item.id}/`
        && ['day', 'council', 'room_label', 'title'].every(field => typeof item[field] === 'string')
        && Array.isArray(item.lines) && item.lines.length > 0 && item.lines.length <= 6
        && item.lines.every(line => line && Number.isFinite(line.start)
            && typeof line.at === 'string' && typeof line.text === 'string');

    async function refresh() {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 10000);
        try {
            const response = await fetch('/gikai-live/latest.php', {
                signal: controller.signal, headers: { Accept: 'application/json' },
            });
            if (!response.ok) return;
            const data = await response.json();
            if (!Array.isArray(data.live) || !data.live.every(validItem)
                || (data.recent !== null && !validItem(data.recent))) return;
            const live = data.live.length > 0;
            const items = live ? data.live : (data.recent ? [data.recent] : []);
            for (const state of states) {
                const container = state.board.querySelector('.gikai-ticker-rows');
                for (const [id, row] of state.rows) {
                    if (!items.some(item => item.id === id)) {
                        row.link.remove();
                        state.rows.delete(id);
                    }
                }
                for (const item of items) {
                    let row = state.rows.get(item.id);
                    if (!row) {
                        const link = document.createElement('a');
                        link.className = 'gikai-ticker-row';
                        link.dataset.id = item.id;
                        const windowNode = span('gikai-ticker-window');
                        windowNode.setAttribute('aria-hidden', 'true');
                        windowNode.append(span('gikai-ticker-track'), span('gikai-ticker-still'));
                        link.append(span('gikai-ticker-label'), windowNode, span('gikai-ticker-readable'));
                        container.append(link);
                        row = new Row(link, item.lines);
                        state.rows.set(item.id, row);
                    }
                    row.update(item, live);
                }
                state.board.querySelector('.gikai-ticker-note').hidden = !items.length;
                state.board.querySelector('.gikai-ticker-toggle').hidden = !items.length;
            }
        } catch (_) {
            // 通信失敗時は、読めている文字を残して次の定期取得を待つ。
        } finally {
            clearTimeout(timeout);
        }
    }

    let last = null;
    function frame(now) {
        const seconds = last === null ? 0 : Math.min((now - last) / 1000, 0.1);
        last = now;
        for (const state of states) {
            for (const row of state.rows.values()) row.tick(seconds, state.paused);
        }
        requestAnimationFrame(frame);
    }
    document.addEventListener('visibilitychange', () => { last = null; });
    window.addEventListener('resize', () => {
        for (const state of states) for (const row of state.rows.values()) row.fill();
    });
    requestAnimationFrame(frame);
    refresh();
    setInterval(refresh, 15000);
})();
