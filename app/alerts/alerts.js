// 議会中継の新着通知（/alerts/）。このブラウザの購読を作る・止める・自治体を変える。
// 購読の宛先（endpoint）は API（/alerts/api.php）へ送る。設計は doc/alerts.md。
(() => {
    'use strict';

    const panel = document.getElementById('alerts');
    const select = document.getElementById('alerts-municipality');
    const subscribeButton = document.getElementById('alerts-subscribe');
    const unsubscribeButton = document.getElementById('alerts-unsubscribe');
    const statusText = document.getElementById('alerts-status');
    if (!panel || !select || !subscribeButton || !unsubscribeButton || !statusText) {
        return;
    }
    const api = panel.dataset.api;
    const vapidKey = panel.dataset.vapidKey;

    const say = (text) => { statusText.textContent = text; };
    const isIos = /iPad|iPhone|iPod/.test(navigator.userAgent)
        || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const isStandalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

    const post = async (body) => {
        const response = await fetch(api, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(body),
            cache: 'no-store',
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(data.error || '処理できませんでした。時間をおいてもう一度お試しください。');
        }
        return data;
    };

    const keyBytes = (base64url) => {
        const base64 = (base64url + '='.repeat((4 - base64url.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/');
        return Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    };

    const showSubscribed = (council) => {
        say(`${council} の通知を受け取っています。`);
        subscribeButton.textContent = '自治体を変更';
        unsubscribeButton.hidden = false;
    };
    const showUnsubscribed = (text) => {
        say(text);
        subscribeButton.textContent = '通知を受け取る';
        unsubscribeButton.hidden = true;
    };

    if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
        if (isIos && !isStandalone) {
            say('iPhone・iPad では、このページをホーム画面に追加してから開いてください（以下の手順を参照）。');
        } else {
            say('このブラウザは通知に対応していません。');
        }
        return;
    }

    let registration = null;
    const run = async (task) => {
        subscribeButton.disabled = true;
        unsubscribeButton.disabled = true;
        try {
            await task();
        } catch (error) {
            say(error.message);
        } finally {
            subscribeButton.disabled = false;
            unsubscribeButton.disabled = false;
        }
    };

    subscribeButton.addEventListener('click', () => run(async () => {
        const permission = await Notification.requestPermission();
        if (permission !== 'granted') {
            say('通知が許可されていません。ブラウザの設定で、このサイトの通知を許可してから、もう一度お試しください。');
            return;
        }
        let subscription = await registration.pushManager.getSubscription();
        if (!subscription) {
            subscription = await registration.pushManager.subscribe({
                userVisibleOnly: true,
                applicationServerKey: keyBytes(vapidKey),
            });
        }
        const data = await post({action: 'subscribe', endpoint: subscription.endpoint, municipality: select.value});
        showSubscribed(data.council);
    }));

    unsubscribeButton.addEventListener('click', () => run(async () => {
        const subscription = await registration.pushManager.getSubscription();
        if (subscription) {
            await post({action: 'unsubscribe', endpoint: subscription.endpoint});
            await subscription.unsubscribe();
        }
        showUnsubscribed('通知を停止しました。');
    }));

    run(async () => {
        registration = await navigator.serviceWorker.register('/alerts/sw.js', {scope: '/alerts/'});
        const subscription = await registration.pushManager.getSubscription();
        if (!subscription) {
            showUnsubscribed('通知は登録されていません。');
            return;
        }
        const data = await post({action: 'status', endpoint: subscription.endpoint});
        if (data.municipality) {
            select.value = data.municipality;
            showSubscribed(data.council || select.options[select.selectedIndex].text);
        } else {
            showUnsubscribed('通知は登録されていません。');
        }
    });
})();
