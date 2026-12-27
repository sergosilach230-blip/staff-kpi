// Показывает напоминания, даже когда сайт закрыт
self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('push',e=>{let d={};try{d=e.data.json()}catch{}e.waitUntil(self.registration.showNotification(d.title||'Мои задачи',{body:d.body||'',icon:'/icon-192.png',badge:'/icon-192.png',tag:d.tag||'kpi',renotify:true,data:{url:d.url||'/'}}))});
self.addEventListener('notificationclick',e=>{e.notification.close();const u=new URL(e.notification.data.url,self.location.origin).href;e.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(L=>{const c=L.find(x=>x.url.split('#')[0]===u);return c?c.focus():self.clients.openWindow(u)}))});
