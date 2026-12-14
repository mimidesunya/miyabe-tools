// 議会中継の新着通知の、裏で動く台本（範囲は /alerts/ だけ。頁の保存はしない）。
// サーバーは中身の無いプッシュを送るので、受けたらこのブラウザの購読の自治体のまとめを API から取って出す。
// 設計は doc/alerts.md。
'use strict';

const FALLBACK = {title: '議会中継の新着', body: '要約がそろった議会中継があります。', url: '/gikai-live/?from=alert'};

const callApi = (body) => fetch('/alerts/api.php', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
    cache: 'no-store',
}).then((response) => (response.ok ? response.json() : {}));

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

self.addEventListener('push', (event) => {
    event.waitUntil((async () => {
        let digest = FALLBACK;
        try {
            const subscription = await self.registration.pushManager.getSubscription();
            if (subscription) {
                const data = await callApi({action: 'latest', endpoint: subscription.endpoint});
                if (data.digest && data.digest.title) {
                    digest = data.digest;
                }
            }
        } catch (error) {
            // 取れなくても、プッシュを受けたら必ず通知を出す（出さないとブラウザが購読を止めることがある）。
        }
        await self.registration.showNotification(digest.title, {
            body: digest.body,
            icon: '/assets/ken-dog.png',
            tag: 'gikai-live-digest',
            data: {url: digest.url},
        });
    })());
});

self.addEventListener('notificationclick', (event) => {
    event.notification.close();
    const url = new URL((event.notification.data && event.notification.data.url) || '/gikai-live/', self.location.origin);
    if (url.origin !== self.location.origin) {
        return;
    }
    event.waitUntil(self.clients.openWindow(url.href));
});

// 窓口が宛先を替えたとき（まれ）。前の宛先の自治体のまま、新しい宛先で購読し直す。
self.addEventListener('pushsubscriptionchange', (event) => {
    event.waitUntil((async () => {
        const old = event.oldSubscription;
        if (!old) {
            return;
        }
        const status = await callApi({action: 'status', endpoint: old.endpoint});
        if (!status.municipality) {
            return;
        }
        const fresh = event.newSubscription || await self.registration.pushManager.subscribe(old.options);
        await callApi({action: 'subscribe', endpoint: fresh.endpoint, municipality: status.municipality});
        await callApi({action: 'unsubscribe', endpoint: old.endpoint});
    })());
});
