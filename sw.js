"use strict";
// くらしにゃっぷ PRO Service Worker
// シェルとアイコンは先読みし、データパックは取得したものをキャッシュする。
// パックのファイル名には内容ハッシュが入っているため、キャッシュファーストでよい。
const VERSION = "kurashinyappu-pro-v1-06724792";
const CORE = ["./", "./index.html", "./manifest.webmanifest",
  "./icons/icon-192.png", "./icons/icon-512.png", "./icons/apple-touch-icon.png",
  "./icons/favicon-32.png", "./icons/header-icon.webp", "./icons/logo-nnyap-header.webp"];
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(CORE)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  // defix-patch (DEF-11): 削除は自前の名前空間（kurashinyappu-）だけに限る
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k.startsWith("kurashinyappu-") && k !== VERSION).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  // secaudit-patch (SEC-05): キャッシュに入れるのは正常な応答（res.ok）のときだけにする。
  // エラー応答（404/5xx等）を保存すると壊れた内容がキャッシュに定着してしまうため。
  // また packs/manifest.json はハッシュ付きファイル名ではないので、
  // キャッシュファーストの対象は .gz のパック本体だけに絞る。
  if (url.pathname.includes("/packs/") && url.pathname.endsWith(".gz")) {
    e.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(VERSION).then((c) => c.put(req, copy));
      }
      return res;
    })));
    return;
  }
  if (req.mode === "navigate" || url.pathname.endsWith("/index.html") || url.pathname.endsWith("/")) {
    e.respondWith(fetch(req).then((res) => {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(VERSION).then((c) => c.put("./index.html", copy));
      }
      return res;
    }).catch(() => caches.match("./index.html").then((h) => h || new Response("", { status: 504, statusText: "offline" }))));
    return;
  }
  e.respondWith(caches.match(req).then((hit) => {
    const net = fetch(req).then((res) => {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(VERSION).then((c) => c.put(req, copy));
      }
      return res;
    }).catch(() => hit || new Response("", { status: 504, statusText: "offline" }));
    return hit || net;
  }));
});
