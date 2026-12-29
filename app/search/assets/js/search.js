(() => {
    const bootNode = document.getElementById('search-boot');
    if (!bootNode) {
        return;
    }

    const boot = JSON.parse(bootNode.textContent || '{}');
    const refs = {
        form: document.getElementById('search-form'),
        query: document.getElementById('search-query'),
        slug: document.getElementById('search-slug'),
        municipalityFilter: document.getElementById('search-municipality-filter'),
        municipalityFilterStatus: document.getElementById('search-municipality-filter-status'),
        pref: document.getElementById('search-pref'),
        startYear: document.getElementById('search-start-year'),
        endYear: document.getElementById('search-end-year'),
        startDate: document.getElementById('search-start-date'),
        endDate: document.getElementById('search-end-date'),
        startDateStatus: document.getElementById('search-start-date-status'),
        endDateStatus: document.getElementById('search-end-date-status'),
        dateFields: document.getElementById('search-date-fields'),
        hyokaFields: document.getElementById('search-hyoka-fields'),
        fiscalYear: document.getElementById('search-fiscal-year'),
        kind: document.getElementById('search-hyoka-kind'),
        kindLabel: document.getElementById('search-kind-label'),
        sort: document.getElementById('search-sort'),
        tabs: Array.from(document.querySelectorAll('[data-doc-type]')),
        stats: document.getElementById('search-stats'),
        message: document.getElementById('message-area'),
        results: document.getElementById('results'),
        pager: document.getElementById('pager'),
        facets: document.getElementById('facet-list'),
        queryHelpOpen: document.querySelector('[data-query-help-open]'),
        queryHelpModal: document.querySelector('[data-query-help-modal]'),
        queryHelpPanel: document.querySelector('[data-query-help-modal] .help-modal-panel'),
        queryHelpCloseButtons: Array.from(document.querySelectorAll('[data-query-help-close]')),
        hitMapPanel: document.getElementById('hit-map-panel'),
        hitMapCanvas: document.getElementById('hit-map'),
        hitMapSummary: document.getElementById('hit-map-summary'),
        hitMapNote: document.getElementById('hit-map-note'),
        hitMapToggle: document.getElementById('hit-map-toggle'),
        filters: document.querySelector('[data-filters]'),
        filterToggle: document.querySelector('[data-filter-toggle]'),
        filterCount: document.querySelector('[data-filter-count]'),
        filterReset: document.querySelector('[data-filter-reset]'),
    };

    const prefNames = new Map((Array.isArray(boot.prefectures) ? boot.prefectures : [])
        .map((item) => [String(item.code || ''), String(item.name || '')]));
    function normalizeMunicipalityList(items) {
        return (Array.isArray(items) ? items : []).map((item) => ({
            slug: String(item.slug || '').trim(),
            code: String(item.code || '').trim(),
            name: String(item.name || '').trim(),
            nameKana: String(item.nameKana || '').trim(),
            fullName: String(item.fullName || '').trim(),
            prefCode: normalizePrefCode(item.prefCode),
            prefName: String(item.prefName || '').trim(),
            label: String(item.label || item.name || '').trim(),
        }))
        .filter((item) => item.slug && item.name);
    }

    let municipalities = normalizeMunicipalityList(boot.municipalities);
    let municipalityBySlug = new Map(municipalities.map((item) => [item.slug, item]));
    let municipalitiesLoading = municipalities.length === 0;
    let municipalitiesLoadFailed = false;
    const initialStartDate = normalizeDate(boot.startDate);
    const initialEndDate = normalizeDate(boot.endDate);

    const state = {
        apiUrl: String(boot.apiUrl || '/api/search'),
        docType: normalizeDocType(boot.docType),
        query: String(boot.query || '').trim(),
        slug: String(boot.slug || '').trim(),
        prefCode: normalizePrefCode(boot.prefCode) || normalizePrefCode(municipalityBySlug.get(String(boot.slug || '').trim())?.prefCode),
        startYear: initialStartDate ? initialStartDate.slice(0, 4) : normalizeYear(boot.startYear),
        endYear: initialEndDate ? initialEndDate.slice(0, 4) : normalizeYear(boot.endYear),
        startDate: initialStartDate,
        endDate: initialEndDate,
        fiscalYear: normalizeFiscalYear(boot.fiscalYear),
        kind: normalizeKind(boot.kind, normalizeDocType(boot.docType)),
        sort: normalizeSort(boot.sort),
        municipalityFilter: '',
        page: normalizePage(boot.page),
        perPage: 20,
        loading: false,
        lastPayload: null,
        abortController: null,
    };

    function escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    function normalizeDocType(value) {
        const text = String(value || '').trim();
        return ['reiki', 'hyoka', 'news', 'gyosei', 'zaisei'].includes(text) ? text : 'minutes';
    }

    function normalizeFiscalYear(value) {
        const text = String(value || '').trim();
        return /^[1-9]\d{3}$/.test(text) ? text : '';
    }

    /* 年度と種類で絞る資料（事務事業評価、予算・決算など）の、種類の鍵と名前。ほかの資料は期間で絞る */
    function kindsFor(docType) {
        return (boot.kindsByType && boot.kindsByType[docType]) || null;
    }

    function normalizeKind(value, docType) {
        const kinds = kindsFor(docType);
        return kinds && Object.hasOwn(kinds, String(value || '')) ? String(value) : '';
    }

    function hyokaKindLabel(value) {
        return {
            project_evaluation: '事務事業評価',
            policy_evaluation: '施策・政策評価',
            external_review: '外部評価',
            overview: '概要・一覧',
        }[value] || '';
    }

    function normalizePrefCode(value) {
        let text = String(value || '').replace(/[^0-9]/g, '');
        if (text.length === 1) {
            text = `0${text}`;
        }
        return /^\d{2}$/.test(text) ? text : '';
    }

    function normalizeYear(value) {
        const text = String(value || '').trim();
        if (!/^\d{1,4}$/.test(text)) {
            return '';
        }
        const year = Number(text);
        return Number.isInteger(year) && year > 0 && year <= 9999 ? String(year) : '';
    }

    function normalizeDate(value) {
        const text = String(value || '').trim();
        const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
        if (!match) {
            return '';
        }
        const year = Number(match[1]);
        const month = Number(match[2]);
        const day = Number(match[3]);
        const maxDays = [31, isLeapYear(year) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
        if (
            year < 1
            || year > 9999
            || month < 1
            || month > 12
            || day < 1
            || day > maxDays[month - 1]
        ) {
            return '';
        }
        return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
    }

    function isLeapYear(year) {
        return year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
    }

    function normalizeSort(value) {
        return String(value || '') === 'relevance' ? 'relevance' : 'date';
    }

    /* API は 10,000 件目までしか返さない（20 件ずつで 500 頁） */
    function normalizePage(value) {
        const page = Math.floor(Number(value || 1));
        return Number.isFinite(page) ? Math.min(500, Math.max(1, page)) : 1;
    }

    /* 取り込んだ原典の URL をそのまま href に入れない。http(s) とサイト内だけ通す */
    function safeUrl(value) {
        const text = String(value || '').trim();
        if (/^https?:\/\//i.test(text) || /^\/(?!\/)/.test(text)) {
            return text;
        }
        return '';
    }

    /* 検索語が無くても、自治体を 1 つに絞っていれば新しい順の一覧として引ける */
    function canSearch() {
        return Boolean(state.query || state.slug);
    }

    function normalizeFilterText(value) {
        return String(value || '')
            .normalize('NFKC')
            .toLowerCase()
            .replace(/\s+/g, '')
            .trim();
    }

    function docTypeLabel(value) {
        switch (value) {
            case 'minutes':
                return '会議録';
            case 'reiki':
                return '例規集';
            case 'hyoka':
                return '事務事業評価';
            case 'news':
                return 'お知らせ';
            case 'gyosei':
                return '行政文書';
            case 'zaisei':
                return '予算・決算など';
            default:
                return '会議録';
        }
    }

    function resultKindLabel(value) {
        return { hyoka: '事務事業評価', minutes: '会議録', reiki: '例規集', news: 'お知らせ', gyosei: '行政文書', zaisei: '予算・決算など' }[value] || '文書';
    }

    function filteredMunicipalities() {
        const query = normalizeFilterText(state.municipalityFilter);
        return municipalities.filter((municipality) => {
            if (state.prefCode && municipality.prefCode !== state.prefCode) {
                return false;
            }
            if (!query) {
                return true;
            }
            const haystack = normalizeFilterText([
                municipality.name,
                municipality.nameKana,
                municipality.fullName,
                municipality.prefName,
                municipality.code,
                municipality.label,
                municipality.slug,
            ].filter(Boolean).join(' '));
            return haystack.includes(query);
        });
    }

    function municipalityOptionLabel(municipality) {
        if (state.prefCode) {
            return municipality.name;
        }
        return municipality.label || (municipality.prefName ? `${municipality.name}（${municipality.prefName}）` : municipality.name);
    }

    function renderMunicipalityOptions() {
        const visibleMunicipalities = filteredMunicipalities();
        const selectedMunicipality = state.slug ? municipalityBySlug.get(state.slug) : null;
        const selectedIsInPrefecture = !selectedMunicipality || !state.prefCode || selectedMunicipality.prefCode === state.prefCode;
        if (!municipalitiesLoading && state.slug && !selectedIsInPrefecture) {
            state.slug = '';
        }
        const selectedIsVisible = Boolean(state.slug && visibleMunicipalities.some((municipality) => municipality.slug === state.slug));
        const selectedFallback = state.slug && selectedMunicipality && selectedIsInPrefecture && !selectedIsVisible
            ? [selectedMunicipality]
            : [];

        const allLabel = state.prefCode
            ? `${prefNames.get(state.prefCode) || '選択中の都道府県'}すべて`
            : '全国';
        const fallbackOptions = municipalitiesLoading
            ? ['<option value="">読み込み中</option>']
            : municipalitiesLoadFailed
                ? ['<option value="">自治体一覧を取得できません</option>']
                : [`<option value="">${escapeHtml(allLabel)}</option>`];
        refs.slug.disabled = municipalitiesLoading || municipalitiesLoadFailed;
        const visibleSlugs = new Set(visibleMunicipalities.map((municipality) => municipality.slug));
        refs.slug.innerHTML = [
            ...fallbackOptions,
            ...selectedFallback.map((municipality) => (
                `<option value="${escapeHtml(municipality.slug)}" data-pref-code="${escapeHtml(municipality.prefCode)}">${escapeHtml(`選択中: ${municipalityOptionLabel(municipality)}`)}</option>`
            )),
            ...visibleMunicipalities.map((municipality) => (
                `<option value="${escapeHtml(municipality.slug)}" data-pref-code="${escapeHtml(municipality.prefCode)}">${escapeHtml(municipalityOptionLabel(municipality))}</option>`
            )),
        ].join('');
        refs.slug.value = state.slug;
        if (refs.municipalityFilter) {
            refs.municipalityFilter.value = state.municipalityFilter;
            refs.municipalityFilter.disabled = municipalitiesLoading || municipalitiesLoadFailed;
        }
        if (refs.municipalityFilterStatus) {
            if (municipalitiesLoading) {
                refs.municipalityFilterStatus.textContent = '自治体一覧を読み込み中';
            } else if (municipalitiesLoadFailed) {
                refs.municipalityFilterStatus.textContent = '自治体一覧を取得できません';
            } else if (state.municipalityFilter) {
                refs.municipalityFilterStatus.textContent = `${visibleSlugs.size}件に絞り込み`;
            } else {
                refs.municipalityFilterStatus.textContent = '';
            }
        }
    }

    function setMunicipalities(items) {
        municipalities = normalizeMunicipalityList(items);
        municipalityBySlug = new Map(municipalities.map((item) => [item.slug, item]));
        municipalitiesLoading = false;
        municipalitiesLoadFailed = municipalities.length === 0;
        if (!state.prefCode && state.slug) {
            state.prefCode = normalizePrefCode(municipalityBySlug.get(state.slug)?.prefCode);
        }
        renderAll();
    }

    async function loadMunicipalities() {
        if (!municipalitiesLoading) {
            return;
        }
        const url = String(boot.municipalitiesApiUrl || '/api/municipalities.php');
        try {
            const response = await fetch(url, {
                headers: { Accept: 'application/json' },
                cache: 'force-cache',
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok || payload.status !== 'ok') {
                throw new Error(String(payload.error || `HTTP ${response.status}`));
            }
            setMunicipalities(payload.municipalities);
        } catch (_error) {
            municipalitiesLoading = false;
            municipalitiesLoadFailed = true;
            renderAll();
        }
    }

    /**
     * 入力欄を state に合わせる。values が false のときは欄の値を書き戻さない。
     * 検索の応答や自治体一覧の読み込みのたびに書き戻すと、その間に打った語や選んだ条件が
     * 送ったときの値へ戻ってしまう。書き戻すのは最初と「戻る」で表示を復元するときだけ。
     */
    function syncControls({ values = false } = {}) {
        if (values) {
            refs.query.value = state.query;
            refs.pref.value = state.prefCode;
            refs.startYear.value = state.startYear;
            refs.endYear.value = state.endYear;
            refs.startDate.value = state.startDate;
            refs.endDate.value = state.endDate;
            refs.fiscalYear.value = state.fiscalYear;
            refs.sort.value = state.sort;
        }
        renderMunicipalityOptions();
        const kinds = kindsFor(state.docType);
        refs.dateFields.hidden = Boolean(kinds);
        refs.hyokaFields.hidden = !kinds;
        [refs.startYear, refs.endYear, refs.startDate, refs.endDate].forEach((control) => { control.disabled = Boolean(kinds); });
        [refs.fiscalYear, refs.kind].forEach((control) => { control.disabled = !kinds; });
        renderKindOptions(kinds, values);
        renderDateStatus(refs.startDateStatus, state.startDate, 'start');
        renderDateStatus(refs.endDateStatus, state.endDate, 'end');
        refs.tabs.forEach((button) => {
            const active = button.getAttribute('data-doc-type') === state.docType;
            button.classList.toggle('is-active', active);
            button.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        // 資料の種類の色（assets/css/site.css の [data-doc]）を画面全体に効かせる。
        document.body.dataset.doc = state.docType;
        renderFilterCount();
    }

    /* 種類の選択肢は資料ごとに違う。資料が変わったときだけ入れ替える（選びかけを消さないように） */
    function renderKindOptions(kinds, restore) {
        if (!kinds) {
            return;
        }
        if (refs.kind.dataset.kindsFor !== state.docType) {
            refs.kind.innerHTML = ['<option value="">すべて</option>', ...Object.entries(kinds)
                .map(([key, label]) => `<option value="${escapeHtml(key)}">${escapeHtml(label)}</option>`)].join('');
            refs.kind.dataset.kindsFor = state.docType;
            refs.kind.value = state.kind;
            if (refs.kindLabel) {
                refs.kindLabel.textContent = state.docType === 'zaisei' ? '文書の種類' : '評価の種類';
            }
        } else if (restore) {
            refs.kind.value = state.kind;
        }
    }

    /* 絞り込みはスマホでは畳んである。いくつ効いているかをボタンに出し、畳んだままでも気づけるようにする */
    function activeFilterCount() {
        const byFiscalYear = Boolean(kindsFor(state.docType));
        return [
            state.prefCode,
            state.slug,
            byFiscalYear ? state.fiscalYear : (state.startDate || state.startYear),
            byFiscalYear ? state.kind : (state.endDate || state.endYear),
        ].filter(Boolean).length;
    }

    function renderFilterCount() {
        if (!refs.filterCount) {
            return;
        }
        const count = activeFilterCount();
        refs.filterCount.textContent = count > 0 ? `（${count}）` : '';
        if (refs.filterReset) {
            refs.filterReset.hidden = count === 0;
        }
    }

    function setFiltersOpen(open) {
        if (!refs.filters || !refs.filterToggle) {
            return;
        }
        refs.filters.classList.toggle('is-open', Boolean(open));
        refs.filterToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    function buildUrl() {
        const params = new URLSearchParams();
        if (state.query) params.set('q', state.query);
        if (state.docType !== 'minutes') params.set('doc_type', state.docType);
        if (state.slug) params.set('slug', state.slug);
        if (state.prefCode) params.set('pref_code', state.prefCode);
        addTypeFilters(params);
        if (state.sort !== 'date') params.set('sort', state.sort);
        if (state.page > 1) params.set('page', String(state.page));
        return `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ''}`;
    }

    function addTypeFilters(params) {
        if (kindsFor(state.docType)) {
            if (state.fiscalYear) params.set('fiscal_year', state.fiscalYear);
            if (state.kind) params.set('kind', state.kind);
            return;
        }
        if (state.startDate) {
            params.set('start_date', state.startDate);
        } else if (state.startYear) {
            params.set('start_year', state.startYear);
        }
        if (state.endDate) {
            params.set('end_date', state.endDate);
        } else if (state.endYear) {
            params.set('end_year', state.endYear);
        }
    }

    /* 履歴に残す検索条件。これが変わったときだけ履歴を1つ積む */
    const HISTORY_KEYS = ['query', 'docType', 'slug', 'prefCode', 'startYear', 'endYear', 'startDate', 'endDate', 'fiscalYear', 'kind', 'sort', 'page'];

    /* 今の履歴項目に書いてある表示。地図の円やタブは state を書き換えてから runSearch を
       呼ぶので、「離れる前の表示」は state からではなくここから取る */
    let historyEntry = null;

    /** 今の検索条件の写し */
    function searchSnapshot() {
        const snapshot = {};
        for (const key of HISTORY_KEYS) {
            snapshot[key] = state[key];
        }
        return snapshot;
    }

    /** 地図の今の位置。「戻る」で同じ場所を見せるために履歴へ入れる */
    function mapViewSnapshot() {
        return hitMap
            ? { center: [hitMap.getCenter().lat, hitMap.getCenter().lng], zoom: hitMap.getZoom() }
            : null;
    }

    function sameSearch(a, b) {
        return HISTORY_KEYS.every((key) => String(a[key] ?? '') === String(b[key] ?? ''));
    }

    /** 履歴項目に写しが無いとき（別版で積まれた項目など）は URL から条件を組み立てる */
    function snapshotFromUrl() {
        const params = new URLSearchParams(window.location.search);
        const startDate = normalizeDate(params.get('start_date'));
        const endDate = normalizeDate(params.get('end_date'));
        return {
            query: String(params.get('q') || '').trim(),
            docType: normalizeDocType(params.get('doc_type') || params.get('type')),
            slug: String(params.get('slug') || '').trim(),
            prefCode: normalizePrefCode(params.get('pref_code') || params.get('pref')),
            startYear: startDate ? startDate.slice(0, 4) : normalizeYear(params.get('start_year')),
            endYear: endDate ? endDate.slice(0, 4) : normalizeYear(params.get('end_year')),
            startDate,
            endDate,
            fiscalYear: normalizeFiscalYear(params.get('fiscal_year')),
            kind: normalizeKind(params.get('kind'), normalizeDocType(params.get('doc_type') || params.get('type'))),
            sort: normalizeSort(params.get('sort')),
            page: normalizePage(params.get('page')),
            mapView: null,
            mapCollapsed: hitMapCollapsed,
        };
    }

    /**
     * 履歴を更新する。地図の円を押して絞り込んだあと「戻る」で絞る前の結果と地図の位置へ
     * 帰れるように、条件が変わるときは離れる表示（地図の位置つき）を今の履歴項目へ
     * 書き戻してから新しい表示を積む。同じ条件の引き直しは積まない（戻るを何度も押させない）。
     */
    function commitHistory() {
        const current = { ...searchSnapshot(), mapView: null, mapCollapsed: hitMapCollapsed };
        const url = buildUrl();
        if (historyEntry && !sameSearch(historyEntry, current)) {
            const leaving = { ...historyEntry, mapView: mapViewSnapshot(), mapCollapsed: hitMapCollapsed };
            window.history.replaceState({ search: leaving }, '', window.location.href);
            window.history.pushState({ search: current }, '', url);
        } else {
            window.history.replaceState({ search: current }, '', url);
        }
        historyEntry = current;
    }

    /** 「戻る」「進む」で履歴項目の表示へ戻す。履歴は触らない */
    function restoreSnapshot(snapshot) {
        state.query = String(snapshot.query || '').trim();
        state.docType = normalizeDocType(snapshot.docType);
        state.slug = String(snapshot.slug || '').trim();
        state.prefCode = normalizePrefCode(snapshot.prefCode);
        state.startDate = normalizeDate(snapshot.startDate);
        state.endDate = normalizeDate(snapshot.endDate);
        state.startYear = state.startDate ? state.startDate.slice(0, 4) : normalizeYear(snapshot.startYear);
        state.endYear = state.endDate ? state.endDate.slice(0, 4) : normalizeYear(snapshot.endYear);
        state.fiscalYear = normalizeFiscalYear(snapshot.fiscalYear);
        state.kind = normalizeKind(snapshot.kind, state.docType);
        state.sort = normalizeSort(snapshot.sort);
        state.page = Math.max(1, Number(snapshot.page || 1));
        pendingMapView = snapshot.mapView || null;
        setHitMapCollapsed(Boolean(snapshot.mapCollapsed));
        historyEntry = { ...searchSnapshot(), mapView: null, mapCollapsed: hitMapCollapsed };
        syncControls({ values: true });
        runSearch(state.page, { history: 'none' });
    }

    function apiParams(page = state.page) {
        const params = new URLSearchParams({
            q: state.query,
            doc_type: state.docType,
            page: String(page),
            per_page: String(state.perPage),
            sort: state.sort,
        });
        if (state.slug) params.set('slug', state.slug);
        if (state.prefCode) params.set('pref_code', state.prefCode);
        addTypeFilters(params);
        // 「検索結果の内訳」を出すには集計を明示的に要求する必要がある。
        params.set('include_facets', '1');
        return params;
    }

    /*
     * お知らせは別の API。言葉があれば全文検索（/api/news-search.php）、無ければ自治体のお知らせを
     * 新しい順に並べる一覧（/api/news.php）。期間は年でも日でも、日付（since・until）にして渡す。
     */
    function newsApiUrl(page = state.page) {
        const params = new URLSearchParams({ page: String(page), per_page: String(state.perPage) });
        if (state.query) {
            params.set('q', state.query);
            params.set('sort', state.sort);
            params.set('include_facets', '1');
        }
        if (state.slug) {
            params.set('slug', state.slug);
        } else if (state.prefCode) {
            params.set('pref_code', state.prefCode);
        }
        const since = state.startDate || (state.startYear ? `${state.startYear.padStart(4, '0')}-01-01` : '');
        const until = state.endDate || (state.endYear ? `${state.endYear.padStart(4, '0')}-12-31` : '');
        if (since) params.set('since', since);
        if (until) params.set('until', until);
        const base = state.query ? boot.newsSearchUrl || '/api/news-search.php' : boot.newsListUrl || '/api/news.php';
        return `${base}?${params.toString()}`;
    }

    /* お知らせの API の答えを、ほかの資料の答えと同じように扱える形にそろえる */
    function normalizeNewsPayload(payload, page) {
        const items = (Array.isArray(payload.items) ? payload.items : []).map((item) => ({ ...item, doc_type: 'news' }));
        const total = Number(payload.total || 0);
        const perPage = Number(payload.per_page || state.perPage);
        return {
            ...payload,
            doc_type: 'news',
            items,
            // API は 10,000 件目までしか返さない。
            has_more: page * perPage < total && (page + 1) * perPage <= 10000,
        };
    }

    /*
     * 行政文書（情報公開請求などで手に入れた文書）は /api/gyosei-search.php。自治体の選択は団体コード（slug の頭の
     * 5 桁。都道府県そのものも選べる）、都道府県は地域（area）にする。期間は請求した日（ウェブで保存した物は保存した日）。
     * 言葉が無くても、団体を選んでいればその団体の文書を新しい順に並べる。
     */
    function gyoseiApiUrl(page = state.page) {
        const params = new URLSearchParams({
            page: String(page),
            per_page: String(state.perPage),
            sort: state.query ? state.sort : 'date',
            include_facets: '1',
        });
        if (state.query) {
            params.set('q', state.query);
        }
        const code = /^\d{5}/.exec(state.slug)?.[0] || municipalityBySlug.get(state.slug)?.code || '';
        if (code) {
            params.set('agency_code', code);
        } else if (state.prefCode) {
            params.set('area', state.prefCode);
        }
        const since = state.startDate || (state.startYear ? `${state.startYear.padStart(4, '0')}-01-01` : '');
        const until = state.endDate || (state.endYear ? `${state.endYear.padStart(4, '0')}-12-31` : '');
        if (since) params.set('since', since);
        if (until) params.set('until', until);
        return `${boot.gyoseiSearchUrl || '/api/gyosei-search.php'}?${params.toString()}`;
    }

    /*
     * 行政文書の API の答えを、ほかの資料と同じように扱える形にそろえる。地域の集計は都道府県（2 桁）だけを
     * 「多い都道府県」に、団体コードの集計は自治体一覧の slug に引き当てて地図に出す。
     */
    function normalizeGyoseiPayload(payload, page) {
        const items = (Array.isArray(payload.items) ? payload.items : []).map((item) => ({ ...item, doc_type: 'gyosei' }));
        const total = Number(payload.total || 0);
        const perPage = Number(payload.per_page || state.perPage);
        const aggs = payload.aggregations || {};
        const slugByCode = new Map(municipalities.map((item) => [item.code, item.slug]));
        const prefectures = (Array.isArray(aggs.areas) ? aggs.areas : [])
            .filter((bucket) => /^\d{2}$/.test(String(bucket.key || '')))
            .map((bucket) => ({ key: String(bucket.key), count: Number(bucket.count) || 0 }));
        const municipalitiesBuckets = (Array.isArray(aggs.agency_codes) ? aggs.agency_codes : [])
            .map((bucket) => ({ key: slugByCode.get(String(bucket.key || '')) || '', count: Number(bucket.count) || 0 }))
            .filter((bucket) => bucket.key);
        return {
            ...payload,
            doc_type: 'gyosei',
            items,
            aggregations: { ...aggs, prefectures, municipalities: municipalitiesBuckets },
            has_more: page * perPage < total && (page + 1) * perPage <= 10000,
        };
    }

    /*
     * 予算書・決算書・住民監査請求・審査会の答申・政務活動費は /api/zaisei-search.php。集計は都道府県と自治体の slug で
     * 返ってくるので、そのまま地図に使える。言葉が無くても、自治体を選んでいれば年度の新しい順に並べる。
     */
    function zaiseiApiUrl(page = state.page) {
        const params = new URLSearchParams({
            page: String(page),
            per_page: String(state.perPage),
            sort: state.query ? state.sort : 'date',
            include_facets: '1',
        });
        if (state.query) params.set('q', state.query);
        if (state.slug) {
            params.set('slug', state.slug);
        } else if (state.prefCode) {
            params.set('pref_code', state.prefCode);
        }
        addTypeFilters(params);
        return `${boot.zaiseiSearchUrl || '/api/zaisei-search.php'}?${params.toString()}`;
    }

    function normalizeZaiseiPayload(payload, page) {
        const total = Number(payload.total || 0);
        const perPage = Number(payload.per_page || state.perPage);
        return {
            ...payload,
            doc_type: 'zaisei',
            items: (Array.isArray(payload.items) ? payload.items : []).map((item) => ({ ...item, doc_type: 'zaisei' })),
            has_more: page * perPage < total && (page + 1) * perPage <= 10000,
        };
    }

    function renderDateStatus(element, date, edge) {
        if (!element) {
            return;
        }
        element.innerHTML = date
            ? `<span>日指定: ${escapeHtml(date)}</span><button type="button" data-clear-date="${escapeHtml(edge)}">解除</button>`
            : '';
    }

    function renderMessage(text, tone = '') {
        refs.message.innerHTML = text
            ? `<div class="message ${tone ? `is-${escapeHtml(tone)}` : ''}">${escapeHtml(text)}</div>`
            : '';
    }

    /* 結果の上に出す 1 行。「どこの・何が・何件」を文で言う */
    function scopeLabel() {
        if (state.slug) {
            const municipality = municipalityBySlug.get(state.slug);
            return municipality ? municipality.name : '';
        }
        return state.prefCode ? (prefNames.get(state.prefCode) || '') : '';
    }

    function renderStats(payload = state.lastPayload) {
        if (!payload || payload.status !== 'ok' || !Array.isArray(payload.items) || payload.items.length === 0) {
            refs.stats.innerHTML = '';
            return;
        }
        const scope = scopeLabel();
        const label = docTypeLabel(payload.doc_type || state.docType);
        const page = Number(payload.page || 1);
        refs.stats.innerHTML = `${scope ? `${escapeHtml(scope)}の` : ''}${escapeHtml(label)}が <strong>${escapeHtml(hitCountLabel(payload))}</strong> 件見つかりました`
            // お知らせの一覧（言葉なし）は、いつも新しい順。
            + `<span>${state.sort === 'relevance' && state.query ? '関連度順' : '新しい順'}${page > 1 ? `・${page} ページ目` : ''}</span>`;
    }

    /* 件数は 10,000 で数えるのを止める（total_relation が gte）。そのときは、種類ごとの集計（1 種類だけを
       引いているので総数と同じ・数え切る）があればそれを出し、内訳の数とそろえる */
    function hitCountLabel(payload) {
        const total = Number(payload.total || 0);
        // お知らせの全文検索は、1 万を超えると概数（total_relation が approximate）。
        if (payload.total_relation === 'approximate') {
            return `約${total.toLocaleString('ja-JP')}`;
        }
        if (payload.total_relation !== 'gte') {
            return total.toLocaleString('ja-JP');
        }
        const buckets = Array.isArray(payload.aggregations?.doc_types) ? payload.aggregations.doc_types : [];
        const bucket = buckets.find((item) => String(item.key || '') === String(payload.doc_type || ''));
        return bucket && Number(bucket.count) >= total
            ? Number(bucket.count).toLocaleString('ja-JP')
            : `${total.toLocaleString('ja-JP')}+`;
    }

    /* 見つかった文書の多い都道府県。押すとその都道府県に絞る */
    function renderFacets(payload = state.lastPayload) {
        const panel = refs.facets.closest('.facet-panel');
        const buckets = payload && payload.status === 'ok' && Array.isArray(payload.aggregations?.prefectures)
            ? payload.aggregations.prefectures.slice(0, 8)
            : [];
        if (panel) {
            panel.hidden = buckets.length < 2;
        }
        refs.facets.innerHTML = buckets.map((bucket) => {
            const code = normalizePrefCode(bucket.key);
            const name = prefNames.get(code) || String(bucket.key || '');
            return `<button type="button" class="facet-row" data-facet-pref="${escapeHtml(code)}"><span>${escapeHtml(name)}</span><strong>${escapeHtml(Number(bucket.count || 0).toLocaleString('ja-JP'))}</strong></button>`;
        }).join('');
    }

    /* PDF から取り出した会議録は、紙面の行の終わりごとに改行が入っている。文の途中の改行だけを詰める。
       文末・見出し・箇条書き・発言者（○）の前の改行は残す。短い行は見出しのことが多いので詰めない。
       空行は、抜粋が縦に長くなるだけなので取る */
    function joinWrappedLines(value) {
        const lines = String(value ?? '').split('\n');
        const plainLength = (line) => Array.from(line.replace(/\[\[\[|\]\]\]/g, '').trim()).length;
        return lines.reduce((joined, line, index) => {
            if (index === 0) return line;
            const before = lines[index - 1];
            const wrapped = plainLength(before) >= 15
                && !/[。．！？!?：:；;」』）)】〕…]\s*(?:\]\]\])?$/.test(before)
                && line.trim() !== ''
                && !/^(?:\[\[\[)?(?:[\s\u3000○◯〇◎●◆◇■□△▲▽▼・※＊*（(［【〔「『<＜]|[0-9０-９]+[\s.．、)）]|第[0-9０-９一二三四五六七八九十百]+[条章節款項号])/.test(line);
            return joined + (wrapped ? '' : '\n') + line;
        }, '').replace(/\n(?:[ \t\u3000]*\n)+/g, '\n');
    }

    /* joinLines: 事務事業評価の抜粋は表の升目ごとに改行が入り、1 字ずつの行が縦に続くので詰める */
    function renderExcerpt(value, { joinLines = false } = {}) {
        const text = joinLines ? String(value ?? '').replace(/\s*\n\s*/g, ' ') : joinWrappedLines(value);
        return escapeHtml(text)
            .replace(/\[\[\[/g, '<mark>')
            .replace(/\]\]\]/g, '</mark>')
            .replace(/\n/g, '<br>');
    }

    function shortText(value, chars = 40) {
        const text = String(value || '').replace(/\s+/g, ' ').trim();
        const parts = Array.from(text);
        return parts.length > chars ? `${parts.slice(0, chars).join('')}…` : text;
    }

    /* 詳細画面の事業の行の id（record- と記録の ID の英数字） */
    function recordAnchor(id) {
        return `record-${String(id || '').replace(/[^0-9A-Za-z_-]/g, '-')}`;
    }

    /**
     * 事務事業評価で、事業ごとの欄に分けてある文書なら、その頁の事業を表で出す。
     * API が検索語を含む事業を先に最大 5 件と、事業の数を返す。各行から詳細画面のその事業へ飛べる。
     */
    function renderHyokaRecords(item, detailUrl) {
        const records = Array.isArray(item.records) ? item.records : [];
        if (records.length === 0) {
            return '';
        }
        const total = Math.max(records.length, Number(item.records_total || 0));
        const scope = item.segment === 'sheet' ? 'この事業のシート' : item.page ? 'このページ' : 'この文書';
        const rows = records.map((record) => {
            const href = `${detailUrl}#${recordAnchor(record.id)}`;
            return `
                <tr${record.matched ? ' class="is-match"' : ''}>
                    <th scope="row"><a href="${escapeHtml(href)}">${escapeHtml(record.project_name || '（事業名なし）')}</a></th>
                    <td data-label="担当">${escapeHtml(shortText(record.department, 24) || '—')}</td>
                    <td data-label="評価">${escapeHtml(shortText(record.evaluation_rating, 24) || '—')}</td>
                    <td data-label="今後の方向性">${escapeHtml(shortText(record.future_direction) || '—')}</td>
                </tr>`;
        }).join('');
        const rest = total - records.length;
        const note = rest > 0
            ? `${scope}の事業 ${total.toLocaleString('ja-JP')}件のうち、検索語を含むものから ${records.length}件。残りは「全文を読む」で確認できます。`
            : `${scope}の事業 ${total.toLocaleString('ja-JP')}件。`;
        return `
            <div class="result-records">
                <table>
                    <thead><tr><th scope="col">事業</th><th scope="col">担当</th><th scope="col">評価</th><th scope="col">今後の方向性</th></tr></thead>
                    <tbody>${rows}</tbody>
                </table>
                <p class="result-records-note">${escapeHtml(note)}${records.some((record) => record.method === 'program')
                    ? '原典の表を、この自治体の様式に対応したプログラムで転記し、検算したものです。人による確認は行っていません。'
                    : records.some((record) => record.method === 'ai')
                    ? '原典の表を AI が転記し、原典のテキストと自動照合したものです。人による確認は行っていません。'
                    : '原典の表をプログラムで転記したものです。人による確認は行っていません。'}</p>
            </div>`;
    }

    function displayDate(item) {
        if (item.doc_type === 'hyoka') {
            return item.year_label || (item.fiscal_year ? `${item.fiscal_year}年度` : '年度不明');
        }
        return item.held_on || item.promulgated_on || item.sort_date || item.updated_at || '';
    }

    function buildDetailUrl(item) {
        if (['minutes', 'hyoka'].includes(item.doc_type) && item.id) {
            const params = new URLSearchParams({
                id: String(item.id),
                doc_type: item.doc_type,
            });
            if (state.query) {
                params.set('q', state.query);
            }
            return `/search/detail/?${params.toString()}`;
        }
        return item.detail_url || item.source_url || '#';
    }

    // 事務事業評価の頁の範囲（事業のシートが何頁にもわたれば「21〜22頁」）。
    function hyokaPageLabel(item) {
        if (!item.page) {
            return '';
        }
        return item.page_end && item.page_end > item.page ? `${item.page}〜${item.page_end}ページ` : `${item.page}ページ`;
    }

    // 索引の分類（tools/search/hyoka_source_records.py の SEGMENT_*）。シートと一覧だけ札にする。
    function hyokaSegmentLabel(item) {
        return { sheet: '事業のシート', table: '事業一覧のページ' }[item.segment] || '';
    }

    function resultMeta(item) {
        if (item.doc_type === 'hyoka') {
            return [
                item.pref_name,
                item.municipality_name,
                hyokaKindLabel(item.kind),
                hyokaSegmentLabel(item),
                item.page ? hyokaPageLabel(item) : 'ページ区切りなし（文書全体）',
                item.status === 'gone' ? '公開元から削除された文書' : '',
            ].filter(Boolean);
        }
        const parts = [
            item.pref_name,
            item.municipality_name,
            item.assembly_name,
            item.meeting_name,
            item.category,
            item.year_label,
        ];
        // 会議名と年の表記が同じ会議録（「令和8年」が 2 つ並ぶ）があるので、同じ値は 1 つにする。
        return [...new Set(parts.map((part) => String(part || '').trim()).filter(Boolean))];
    }

    /* お知らせの、当たった文書（ページの本文・添付）の出どころ */
    function newsMatchSource(match) {
        if (match.part !== 'attachment') {
            return 'ページの本文';
        }
        const label = `添付: ${shortText(match.link_text, 60) || '添付ファイル'}`;
        const href = safeUrl(match.attachment_url);
        const pages = Number(match.pages || 0) > 0 ? `<span>${escapeHtml(`全${Number(match.pages).toLocaleString('ja-JP')}ページ`)}</span>` : '';
        return href
            ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>${pages}`
            : `${escapeHtml(label)}${pages}`;
    }

    /*
     * お知らせ 1 件。詳しく読むのは自治体のページなので、題名はそこへ飛ぶ。
     * 全文検索では、当たった文書（最大 3 つ）ごとに抜粋を出す。抜粋に当たった語が入らない文書
     * （題名だけで当たった・長い PDF の後ろのほうで当たった）は、ほかに語の入った抜粋があれば出さない。
     * 1 つも無ければ、最初の文書の冒頭を「冒頭」と断って出す。
     */
    function renderNewsItem(item) {
        const sourceUrl = safeUrl(item.url);
        const place = [...new Set([item.pref_name, item.municipality_name].map((part) => String(part || '').trim()).filter(Boolean))];
        const title = renderExcerpt(item.title_highlight || item.title || '（タイトルなし）');
        const date = String(item.date || item.sort_date || '').trim();
        const categories = (Array.isArray(item.categories) ? item.categories : []).map((value) => String(value || '').trim()).filter(Boolean);
        const meta = [...categories];
        if (item.event_start) {
            meta.push(`開催日 ${item.event_start}${item.event_end && item.event_end !== item.event_start ? `〜${item.event_end}` : ''}`);
        }
        if (Number(item.attachments_count || 0) > 0) {
            meta.push(`添付 ${Number(item.attachments_count).toLocaleString('ja-JP')}件`);
        }
        let excerpts = '';
        if (Array.isArray(item.matches)) {
            const withHit = item.matches.filter((match) => match && match.excerpt_has_hit);
            const shown = withHit.length > 0 ? withHit : item.matches.slice(0, 1);
            excerpts = shown.filter((match) => match && match.excerpt).map((match) => `
                <div class="news-match">
                    <p class="news-match-source">${newsMatchSource(match)}${match.excerpt_has_hit ? '' : '<span>冒頭</span>'}</p>
                    <p class="result-excerpt is-joined">${renderExcerpt(match.excerpt)}</p>
                </div>`).join('');
        } else {
            const text = String(item.summary || item.body?.excerpt || '').trim();
            excerpts = text ? `<p class="result-excerpt is-joined">${escapeHtml(shortText(text, 160))}</p>` : '';
        }
        return `
            <article class="result-item" data-doc="news">
                <div class="result-top">
                    <span class="doc-badge">お知らせ</span>
                    <span class="result-place">${escapeHtml(place.join(' '))}</span>
                    ${date ? `<span class="result-date">${escapeHtml(date)}</span>` : ''}
                </div>
                <h2 class="result-title">${sourceUrl ? `<a href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer">${title}</a>` : title}</h2>
                ${meta.length ? `<div class="result-meta">${meta.map((value) => `<span>${escapeHtml(value)}</span>`).join('')}</div>` : ''}
                ${excerpts}
                ${sourceUrl ? `<div class="result-actions"><a class="result-link is-main" href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer">自治体のサイトで読む</a></div>` : ''}
            </article>
        `;
    }

    /*
     * 行政文書 1 件（案件の中の 1 つの文書）。題名は案件の件名で、文書の頁へ飛ぶ。
     * 当たった頁（最大 3 つ）ごとに頁の番号と抜粋を出し、番号からその頁へ飛べる。抜粋に当たった語が無い頁
     * （件名・文書の名前・機関の名前だけで当たった、言葉なしの一覧）は、最初の 1 つだけを「頁の頭」と断って出す。
     */
    function renderGyoseiItem(item) {
        const url = safeUrl(item.url);
        const pdfUrl = safeUrl(item.pdf_url);
        const caseUrl = safeUrl(item.case_url);
        const place = [...new Set([item.area_name, item.agency].map((part) => String(part || '').trim()).filter(Boolean))];
        const title = renderExcerpt(item.title_highlight || item.title || '（件名なし）');
        const date = String(item.requested_on || '').trim();
        const meta = [
            String(item.document_label || '').trim(),
            Number(item.pages || 0) > 0 ? `${Number(item.pages).toLocaleString('ja-JP')}ページ` : '',
            String(item.route || '').trim(),
            ...(Array.isArray(item.tags) ? item.tags.map((tag) => String(tag?.label || '').trim()) : []),
        ].filter(Boolean);
        const matches = Array.isArray(item.matches) ? item.matches.filter((match) => match && match.excerpt) : [];
        const withHit = matches.filter((match) => match.excerpt_has_hit);
        const shown = withHit.length > 0 ? withHit : matches.slice(0, 1);
        const excerpts = shown.map((match) => {
            const pageUrl = safeUrl(match.url);
            const label = `${Number(match.page || 0).toLocaleString('ja-JP')}ページ`;
            return `
                <div class="news-match">
                    <p class="news-match-source">${pageUrl ? `<a href="${escapeHtml(pageUrl)}">${escapeHtml(label)}</a>` : escapeHtml(label)}${match.excerpt_has_hit ? '' : '<span>ページの冒頭</span>'}</p>
                    <p class="result-excerpt is-joined">${renderExcerpt(match.excerpt)}</p>
                </div>`;
        }).join('');
        return `
            <article class="result-item" data-doc="gyosei">
                <div class="result-top">
                    <span class="doc-badge">行政文書</span>
                    <span class="result-place">${escapeHtml(place.join(' '))}</span>
                    ${date ? `<span class="result-date">${escapeHtml(date)}</span>` : ''}
                </div>
                <h2 class="result-title">${url ? `<a href="${escapeHtml(url)}">${title}</a>` : title}</h2>
                ${meta.length ? `<div class="result-meta">${meta.map((value) => `<span>${escapeHtml(value)}</span>`).join('')}</div>` : ''}
                ${excerpts}
                <div class="result-actions">
                    ${url ? `<a class="result-link is-main" href="${escapeHtml(url)}">文書を読む</a>` : ''}
                    ${caseUrl ? `<a class="result-link" href="${escapeHtml(caseUrl)}">請求と決定</a>` : ''}
                    ${pdfUrl ? `<a class="result-link" href="${escapeHtml(pdfUrl)}" target="_blank" rel="noopener noreferrer">PDF</a>` : ''}
                </div>
            </article>
        `;
    }

    /*
     * 予算・決算などの文書 1 件。札は文書の種類（予算書・決算書など）。当たった頁（最大 3 つ）の番号と抜粋を出し、
     * 番号からその頁の文字へ、「原本」から自治体のサイトのその頁へ飛べる。文字の無い文書は、理由を書いて原本へ送る。
     */
    function renderZaiseiItem(item) {
        const url = safeUrl(item.url);
        const sourceUrl = safeUrl(item.source_url);
        const place = [...new Set([item.pref_name, item.municipality_name].map((part) => String(part || '').trim()).filter(Boolean))];
        const title = renderExcerpt(item.title_highlight || item.title || '（タイトルなし）');
        const heading = String(item.heading || '').trim();
        const meta = [
            heading !== String(item.title || '').trim() ? shortText(heading, 60) : '',
            item.file_type === 'pdf' && Number(item.pages || 0) > 0 ? `${Number(item.pages).toLocaleString('ja-JP')}ページ` : String(item.file_type || '').toUpperCase(),
            item.ocr ? '画像からの読み取り（OCR）' : '',
            item.missing_since ? '自治体のサイトでは掲載終了' : '',
        ].filter(Boolean);
        const matches = Array.isArray(item.matches) ? item.matches.filter((match) => match && match.excerpt) : [];
        const withHit = matches.filter((match) => match.excerpt_has_hit);
        const excerpts = (withHit.length > 0 ? withHit : matches.slice(0, 1)).map((match) => {
            const pageUrl = safeUrl(match.url);
            const sourcePage = safeUrl(match.source_page_url);
            const label = escapeHtml(match.page_label || '');
            return `
                <div class="news-match">
                    <p class="news-match-source">${pageUrl ? `<a href="${escapeHtml(pageUrl)}">${label}</a>` : label}${match.excerpt_has_hit ? '' : '<span>ページの冒頭</span>'}${sourcePage ? ` <a href="${escapeHtml(sourcePage)}" target="_blank" rel="noopener noreferrer">原本の該当ページ</a>` : ''}</p>
                    <p class="result-excerpt is-joined">${renderExcerpt(match.excerpt)}</p>
                </div>`;
        }).join('');
        return `
            <article class="result-item" data-doc="zaisei">
                <div class="result-top">
                    <span class="doc-badge">${escapeHtml(item.kind_label || '予算・決算など')}</span>
                    <span class="result-place">${escapeHtml(place.join(' '))}</span>
                    ${item.year_label ? `<span class="result-date">${escapeHtml(item.year_label)}</span>` : ''}
                </div>
                <h2 class="result-title">${url ? `<a href="${escapeHtml(url)}">${title}</a>` : title}</h2>
                ${meta.length ? `<div class="result-meta">${meta.map((value) => `<span>${escapeHtml(value)}</span>`).join('')}</div>` : ''}
                ${item.text_note ? `<p class="result-excerpt is-joined">${escapeHtml(item.text_note)}</p>` : excerpts}
                <div class="result-actions">
                    ${url && item.has_text ? `<a class="result-link is-main" href="${escapeHtml(url)}">本文を読む</a>` : ''}
                    ${sourceUrl ? `<a class="result-link${item.has_text ? '' : ' is-main'}" href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer">原本を見る（自治体のサイト）</a>` : ''}
                </div>
            </article>
        `;
    }

    function renderResults(payload = state.lastPayload) {
        if (state.loading) {
            refs.results.innerHTML = '';
            refs.pager.innerHTML = '';
            renderMessage('検索中です。');
            return;
        }
        if (!canSearch()) {
            refs.results.innerHTML = '';
            refs.pager.innerHTML = '';
            renderMessage('キーワードを入力して検索してください。自治体を選択すると、キーワードなしでも新しい順に一覧表示します。');
            return;
        }
        if (!payload || payload.status !== 'ok') {
            refs.results.innerHTML = '';
            refs.pager.innerHTML = '';
            renderMessage(String(payload?.error || '検索結果はまだありません。'), payload?.status === 'ok' ? '' : 'error');
            return;
        }
        const items = Array.isArray(payload.items) ? payload.items : [];
        if (items.length === 0) {
            refs.results.innerHTML = '';
            refs.pager.innerHTML = '';
            // お知らせは、まだ集めていない自治体がある（新着情報のフィードが見つからないなど）。
            renderMessage(payload.municipality && payload.municipality.collecting === false
                ? 'この自治体のお知らせは未収集です（新着情報の配信を確認できていない場合など）。'
                : '条件に一致する文書は見つかりませんでした。キーワードを短くするか、絞り込みを解除してお試しください。');
            return;
        }

        renderMessage('');
        refs.results.innerHTML = items.map((item) => {
            if (item.doc_type === 'news') {
                return renderNewsItem(item);
            }
            if (item.doc_type === 'gyosei') {
                return renderGyoseiItem(item);
            }
            if (item.doc_type === 'zaisei') {
                return renderZaiseiItem(item);
            }
            const detailUrl = safeUrl(buildDetailUrl(item));
            const sourceUrl = safeUrl((item.doc_type === 'hyoka' ? item.source_page_link : '') || item.source_url || '');
            const isHyoka = item.doc_type === 'hyoka';
            const sourceLabel = isHyoka && item.page ? `自治体のサイトで見る（${hyokaPageLabel(item)}）` : '自治体のサイトで見る';
            // 自治体は一番上に出すので、下の細かい情報からは外す。
            const place = [item.pref_name, item.municipality_name]
                .map((part) => String(part || '').trim()).filter(Boolean);
            // 題名と同じ値（会議の名前がそのまま題名の会議録）も、繰り返さない。
            const plainTitle = String(item.title || '').trim();
            const meta = resultMeta(item).filter((value) => !place.includes(value) && value !== plainTitle);
            const title = renderExcerpt(item.title_highlight || item.title || '（タイトルなし）');
            const date = displayDate(item);
            return `
                <article class="result-item" data-doc="${escapeHtml(normalizeDocType(item.doc_type))}">
                    <div class="result-top">
                        <span class="doc-badge">${escapeHtml(resultKindLabel(item.doc_type))}</span>
                        <span class="result-place">${escapeHtml([...new Set(place)].join(' '))}</span>
                        ${date ? `<span class="result-date">${escapeHtml(date)}</span>` : ''}
                    </div>
                    <h2 class="result-title">${detailUrl ? `<a href="${escapeHtml(detailUrl)}">${title}</a>` : title}</h2>
                    ${meta.length ? `<div class="result-meta">${meta.map((value) => `<span>${escapeHtml(value)}</span>`).join('')}</div>` : ''}
                    ${isHyoka ? renderHyokaRecords(item, detailUrl) : ''}
                    ${item.excerpt ? `<p class="result-excerpt${isHyoka ? ' is-joined' : ''}">${renderExcerpt(item.excerpt, { joinLines: isHyoka })}</p>` : ''}
                    <div class="result-actions">
                        ${detailUrl ? `<a class="result-link is-main" href="${escapeHtml(detailUrl)}">全文を読む</a>` : ''}
                        ${sourceUrl ? `<a class="result-link" href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(sourceLabel)}</a>` : ''}
                    </div>
                </article>
            `;
        }).join('');

        const currentPage = Number(payload.page || 1);
        refs.pager.innerHTML = `
            <button type="button" class="button-quiet" data-page="${currentPage - 1}" ${currentPage <= 1 ? 'disabled' : ''}>前の 20 件</button>
            <span>${escapeHtml(String(currentPage))} ページ目</span>
            <button type="button" class="button-quiet" data-page="${currentPage + 1}" ${payload.has_more ? '' : 'disabled'}>次の 20 件</button>
        `;
    }

    /*
     * ---- 該当した自治体を地図に出す ----
     *
     * 一覧を読んでも「どこの話なのか」は掴めない。全国で何百件と当たったとき、
     * 北海道の話なのか西日本に偏っているのかは、並んだ見出しからは見えない。
     *
     * 出すのは検索の集計（aggregations.municipalities）で、表示中の頁の結果ではない。
     * **1頁目に出ている20件ではなく、当たった全体から数えた上位50自治体。**
     *
     * 50 はサーバ側の集計の上限。増やすと点が散るだけで、どこに集中しているかが
     * かえって見えなくなる（1〜2件しか当たっていない自治体まで全部打つことになる）。
     * そのかわり**上限に達したときは画面にそう書く**——「これで全部」に見せない。
     *
     * 座標はトップと同じ municipality-coordinates.js（自治体コードで引く）。
     * 地図とタイルもトップに合わせて Leaflet と地理院タイル。
     */
    const HIT_MAP_CENTER = [37.5, 137.0];
    const HIT_MAP_ZOOM = 4;
    /* サーバ側の自治体集計の上限（opensearch_search.php の terms size）と合わせる */
    const HIT_MAP_BUCKET_LIMIT = 50;
    /* 円の色は資料の種類の色（assets/css/site.css の --minutes・--reiki・--hyoka・--news と同じ値） */
    const HIT_MAP_COLORS = { minutes: '#1c4f9c', reiki: '#1a6e45', hyoka: '#a34d0c', news: '#6b3f8f', gyosei: '#0d6672', zaisei: '#97304e' };
    const coordinatesByCode = (
        window.MIYABE_MUNICIPALITY_COORDINATES
        && typeof window.MIYABE_MUNICIPALITY_COORDINATES === 'object'
    ) ? window.MIYABE_MUNICIPALITY_COORDINATES : {};

    let hitMap = null;
    let hitMarkerLayer = null;
    /* スマホでは最初は畳んでおく。地図が先に来ると、結果が 1 画面ぶん下へ押し出される */
    let hitMapCollapsed = window.matchMedia('(max-width: 859px)').matches;
    /* 「戻る」で来たとき、離れたときの地図の位置に戻すための控え。次の描画で使い切る */
    let pendingMapView = null;

    function hitMapAvailable() {
        return Boolean(refs.hitMapPanel && refs.hitMapCanvas && window.L);
    }

    function ensureHitMap() {
        if (hitMap || !hitMapAvailable()) {
            return hitMap;
        }
        hitMap = L.map(refs.hitMapCanvas, {
            zoomControl: true,
            scrollWheelZoom: false, // 頁を繰っているときに地図が拡大するのを防ぐ
        }).setView(HIT_MAP_CENTER, HIT_MAP_ZOOM);
        L.tileLayer('https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png', {
            attribution: '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener">地理院タイル</a>',
            maxZoom: 16,
        }).addTo(hitMap);
        hitMarkerLayer = L.layerGroup().addTo(hitMap);
        return hitMap;
    }

    /** 件数から円の半径。件数は桁が開くので平方根で潰す */
    function hitRadius(count, max) {
        if (max <= 0) {
            return 5;
        }
        const ratio = Math.sqrt(count) / Math.sqrt(max);
        return 4 + ratio * 14;
    }

    function hitMapBuckets(payload) {
        const aggs = payload && payload.status === 'ok' ? (payload.aggregations || {}) : {};
        const buckets = Array.isArray(aggs.municipalities) ? aggs.municipalities : [];
        return buckets
            .map((bucket) => ({
                slug: String(bucket.key || '').trim(),
                count: Number(bucket.count) || 0,
            }))
            .filter((bucket) => bucket.slug && bucket.count > 0);
    }

    function renderHitMap(payload = state.lastPayload) {
        if (!refs.hitMapPanel) {
            return;
        }
        const buckets = hitMapBuckets(payload);
        if (!state.query || buckets.length === 0 || !hitMapAvailable()) {
            refs.hitMapPanel.hidden = true;
            return;
        }
        refs.hitMapPanel.hidden = false;
        ensureHitMap();
        hitMarkerLayer.clearLayers();

        const max = buckets.reduce((top, bucket) => Math.max(top, bucket.count), 0);
        const points = [];
        let missing = 0;

        for (const bucket of buckets) {
            const municipality = municipalityBySlug.get(bucket.slug);
            const coordinate = municipality ? coordinatesByCode[municipality.code] : null;
            if (!coordinate) {
                /* 座標が無いものは黙って落とさず、あとで件数を出す */
                missing += 1;
                continue;
            }
            points.push(coordinate);
            const marker = L.circleMarker(coordinate, {
                radius: hitRadius(bucket.count, max),
                color: '#ffffff',
                weight: 1.5,
                opacity: 1,
                fillColor: HIT_MAP_COLORS[state.docType] || HIT_MAP_COLORS.minutes,
                fillOpacity: 0.7,
            });
            const label = municipality.label || municipality.name;
            marker.bindTooltip(`${label}　${bucket.count.toLocaleString('ja-JP')}件`, {
                direction: 'top',
                sticky: true,
            });
            /* 押したらその自治体だけに絞って引き直す。地図から掘り下げられるように */
            /* 都道府県や絞り込み語で選択肢から隠れている自治体でも絞れるよう、都道府県を合わせて
               選択肢を作り直してから引く（runSearch はフォームの値を読む） */
            marker.on('click', () => {
                state.slug = bucket.slug;
                state.prefCode = normalizePrefCode(municipality.prefCode);
                refs.pref.value = state.prefCode;
                renderMunicipalityOptions();
                runSearch(1);
            });
            marker.addTo(hitMarkerLayer);
        }

        const total = buckets.reduce((sum, bucket) => sum + bucket.count, 0);
        const capped = buckets.length >= HIT_MAP_BUCKET_LIMIT;
        if (refs.hitMapSummary) {
            refs.hitMapSummary.textContent = capped
                ? `上位${buckets.length.toLocaleString('ja-JP')}自治体 / ${total.toLocaleString('ja-JP')}件`
                : `${buckets.length.toLocaleString('ja-JP')}自治体 / ${total.toLocaleString('ja-JP')}件`;
        }
        if (refs.hitMapNote) {
            const notes = ['円の大きさは件数を表します。選択すると、その自治体で絞り込みます。'];
            if (capped) {
                /* 上限に達したときだけ言う。12自治体しか当たっていないのに
                   「上位」と書くと、それはそれで誤解を招く */
                notes.push('件数の多い順に50自治体まで表示しています。');
            }
            if (missing > 0) {
                /* 黙って減らさない。地図の点の数と自治体の数が合わない理由を書く */
                notes.push(`${missing}自治体は位置情報がないため表示していません。`);
            }
            refs.hitMapNote.textContent = notes.join(' ');
        }

        const restoreView = pendingMapView;
        pendingMapView = null;
        /* 描画直後は入れ物の大きさが確定していないことがある */
        window.setTimeout(() => {
            hitMap.invalidateSize();
            if (restoreView && Array.isArray(restoreView.center) && Number.isFinite(restoreView.zoom)) {
                /* 「戻る」で来たときは、全体に合わせ直さず離れたときの位置へ */
                hitMap.setView(restoreView.center, restoreView.zoom);
            } else if (points.length > 0) {
                hitMap.fitBounds(L.latLngBounds(points), { padding: [24, 24], maxZoom: 10 });
            }
        }, 0);
    }

    function setHitMapCollapsed(collapsed) {
        hitMapCollapsed = Boolean(collapsed);
        if (!refs.hitMapPanel) {
            return;
        }
        refs.hitMapPanel.classList.toggle('is-collapsed', hitMapCollapsed);
        if (refs.hitMapToggle) {
            refs.hitMapToggle.textContent = hitMapCollapsed ? '地図を開く' : '地図を閉じる';
            refs.hitMapToggle.setAttribute('aria-expanded', hitMapCollapsed ? 'false' : 'true');
        }
        if (!hitMapCollapsed && hitMap) {
            /* 畳んだまま作った地図は大きさが 0 なので、開いたときに測り直して範囲を合わせ直す */
            window.setTimeout(() => {
                hitMap.invalidateSize();
                renderHitMap();
            }, 0);
        }
    }

    function toggleHitMap() {
        setHitMapCollapsed(!hitMapCollapsed);
    }

    function renderAll() {
        syncControls();
        renderStats();
        renderFacets();
        renderHitMap();
        renderResults();
    }

    function openQueryHelp() {
        if (!refs.queryHelpModal) {
            return;
        }
        refs.queryHelpModal.hidden = false;
        document.body.classList.add('has-help-modal');
        refs.queryHelpPanel?.focus();
    }

    function closeQueryHelp() {
        if (!refs.queryHelpModal || refs.queryHelpModal.hidden) {
            return;
        }
        refs.queryHelpModal.hidden = true;
        document.body.classList.remove('has-help-modal');
        refs.queryHelpOpen?.focus();
    }

    /**
     * @param {number} page
     * @param {{history?: 'auto'|'none'}} options history が 'none' なら履歴を触らない（「戻る」からの復元用）
     */
    async function runSearch(page = 1, { history = 'auto' } = {}) {
        state.query = refs.query.value.trim();
        state.prefCode = normalizePrefCode(refs.pref.value);
        // 自治体一覧の読み込み前は select にまだ選択肢が無い。ここでフォーム値を
        // 読むと、URL で渡された slug が初回検索で消えてしまう。
        if (!municipalitiesLoading) {
            state.slug = refs.slug.value.trim();
        }
        state.startYear = normalizeYear(refs.startYear.value);
        state.endYear = normalizeYear(refs.endYear.value);
        state.startDate = normalizeDate(refs.startDate.value);
        state.endDate = normalizeDate(refs.endDate.value);
        state.fiscalYear = normalizeFiscalYear(refs.fiscalYear.value);
        // 種類は資料ごとに別のもの。前の資料で選んだ種類は、ここで落ちる。
        state.kind = normalizeKind(refs.kind.value, state.docType);
        if (state.startDate && state.endDate && state.startDate > state.endDate) {
            [state.startDate, state.endDate] = [state.endDate, state.startDate];
        }
        if (state.startDate) {
            state.startYear = state.startDate.slice(0, 4);
        }
        if (state.endDate) {
            state.endYear = state.endDate.slice(0, 4);
        }
        if (!state.startDate && !state.endDate && state.startYear && state.endYear && Number(state.startYear) > Number(state.endYear)) {
            [state.startYear, state.endYear] = [state.endYear, state.startYear];
        }
        state.sort = normalizeSort(refs.sort.value);
        state.page = Math.max(1, Number(page || 1));
        if (history !== 'none') {
            pendingMapView = null;
            commitHistory();
        }

        if (state.abortController) {
            state.abortController.abort();
        }
        if (!canSearch()) {
            state.lastPayload = null;
            state.loading = false;
            renderAll();
            return;
        }

        state.loading = true;
        state.lastPayload = null;
        renderAll();

        const controller = new AbortController();
        state.abortController = controller;
        const isNews = state.docType === 'news';
        const isGyosei = state.docType === 'gyosei';
        const isZaisei = state.docType === 'zaisei';
        const requestUrl = isNews
            ? newsApiUrl(state.page)
            : isGyosei ? gyoseiApiUrl(state.page)
            : isZaisei ? zaiseiApiUrl(state.page) : `${state.apiUrl}?${apiParams(state.page).toString()}`;
        try {
            const response = await fetch(requestUrl, {
                headers: { Accept: 'application/json' },
                cache: 'no-store',
                signal: controller.signal,
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                throw new Error(String(payload.error || `HTTP ${response.status}`));
            }
            state.lastPayload = isNews
                ? normalizeNewsPayload(payload, state.page)
                : isGyosei ? normalizeGyoseiPayload(payload, state.page)
                : isZaisei ? normalizeZaiseiPayload(payload, state.page) : payload;
        } catch (error) {
            if (controller.signal.aborted) {
                return;
            }
            state.lastPayload = {
                status: 'error',
                error: error instanceof Error ? error.message : '検索できませんでした。',
                items: [],
                total: 0,
            };
        } finally {
            if (state.abortController === controller) {
                state.abortController = null;
            }
            if (!controller.signal.aborted) {
                state.loading = false;
                renderAll();
            }
        }
    }

    refs.tabs.forEach((button) => {
        button.addEventListener('click', () => {
            state.docType = normalizeDocType(button.getAttribute('data-doc-type'));
            runSearch(1);
        });
    });

    refs.form.addEventListener('submit', (event) => {
        event.preventDefault();
        setFiltersOpen(false);
        runSearch(1);
    });

    refs.pref.addEventListener('change', () => {
        state.prefCode = normalizePrefCode(refs.pref.value);
        renderMunicipalityOptions();
    });

    refs.hitMapToggle?.addEventListener('click', toggleHitMap);

    refs.municipalityFilter?.addEventListener('input', () => {
        state.municipalityFilter = refs.municipalityFilter.value.trim();
        renderMunicipalityOptions();
    });

    refs.slug.addEventListener('change', () => {
        state.slug = refs.slug.value.trim();
    });

    refs.startYear.addEventListener('change', () => {
        refs.startDate.value = '';
        state.startYear = normalizeYear(refs.startYear.value);
        state.startDate = '';
        renderDateStatus(refs.startDateStatus, '', 'start');
    });

    refs.endYear.addEventListener('change', () => {
        refs.endDate.value = '';
        state.endYear = normalizeYear(refs.endYear.value);
        state.endDate = '';
        renderDateStatus(refs.endDateStatus, '', 'end');
    });

    refs.startDate.addEventListener('change', () => {
        state.startDate = normalizeDate(refs.startDate.value);
        if (state.startDate) {
            state.startYear = state.startDate.slice(0, 4);
            refs.startYear.value = state.startYear;
        }
        renderDateStatus(refs.startDateStatus, state.startDate, 'start');
    });

    refs.endDate.addEventListener('change', () => {
        state.endDate = normalizeDate(refs.endDate.value);
        if (state.endDate) {
            state.endYear = state.endDate.slice(0, 4);
            refs.endYear.value = state.endYear;
        }
        renderDateStatus(refs.endDateStatus, state.endDate, 'end');
    });

    (refs.filters || refs.form).addEventListener('click', (event) => {
        const button = event.target.closest('[data-clear-date]');
        if (!button) {
            return;
        }
        const edge = button.getAttribute('data-clear-date');
        if (edge === 'start') {
            refs.startDate.value = '';
            state.startDate = '';
            renderDateStatus(refs.startDateStatus, '', 'start');
        } else if (edge === 'end') {
            refs.endDate.value = '';
            state.endDate = '';
            renderDateStatus(refs.endDateStatus, '', 'end');
        }
    });

    refs.pager.addEventListener('click', (event) => {
        const button = event.target.closest('[data-page]');
        if (!button || button.disabled) {
            return;
        }
        const page = Number(button.getAttribute('data-page') || '1');
        if (Number.isFinite(page) && page >= 1) {
            runSearch(page);
        }
    });

    refs.filterToggle?.addEventListener('click', () => {
        setFiltersOpen(!refs.filters.classList.contains('is-open'));
    });

    refs.filterReset?.addEventListener('click', () => {
        refs.pref.value = '';
        state.prefCode = '';
        state.municipalityFilter = '';
        if (refs.municipalityFilter) {
            refs.municipalityFilter.value = '';
        }
        renderMunicipalityOptions();
        refs.slug.value = '';
        state.slug = '';
        [refs.startYear, refs.endYear, refs.startDate, refs.endDate, refs.fiscalYear, refs.kind].forEach((control) => {
            control.value = '';
        });
        runSearch(1);
    });

    refs.facets.addEventListener('click', (event) => {
        const button = event.target.closest('[data-facet-pref]');
        if (!button) {
            return;
        }
        refs.pref.value = button.getAttribute('data-facet-pref') || '';
        state.prefCode = normalizePrefCode(refs.pref.value);
        renderMunicipalityOptions();
        refs.slug.value = '';
        state.slug = '';
        runSearch(1);
    });

    refs.queryHelpOpen?.addEventListener('click', openQueryHelp);
    refs.queryHelpCloseButtons.forEach((button) => {
        button.addEventListener('click', closeQueryHelp);
    });
    document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
            closeQueryHelp();
        }
    });

    window.addEventListener('popstate', (event) => {
        const snapshot = event.state && event.state.search ? event.state.search : snapshotFromUrl();
        restoreSnapshot(snapshot);
    });

    setHitMapCollapsed(hitMapCollapsed);
    syncControls({ values: true });
    renderAll();
    loadMunicipalities();
    if (canSearch()) {
        runSearch(state.page);
    } else {
        /* 検索前でも最初の項目に写しを持たせ、戻ってきたときに URL を読み直さずに済ませる */
        historyEntry = { ...searchSnapshot(), mapView: null, mapCollapsed: hitMapCollapsed };
        window.history.replaceState({ search: historyEntry }, '', window.location.href);
    }
})();
