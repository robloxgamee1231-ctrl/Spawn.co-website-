/* Spawn website — nav, reveal-on-scroll, and live status for the APK + web build */
(() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  /* ---------- Sticky nav ---------- */
  const nav = $('#nav');
  const onScroll = () => nav.classList.toggle('scrolled', window.scrollY > 12);
  onScroll();
  window.addEventListener('scroll', onScroll, { passive: true });

  /* ---------- Mobile menu ---------- */
  const toggle = $('#navToggle');
  const links = $('.nav-links');
  if (toggle && links) {
    toggle.addEventListener('click', () => {
      const open = links.classList.toggle('open');
      toggle.setAttribute('aria-expanded', String(open));
    });
    $$('a', links).forEach((a) =>
      a.addEventListener('click', () => {
        links.classList.remove('open');
        toggle.setAttribute('aria-expanded', 'false');
      })
    );
  }

  /* ---------- Reveal on scroll ---------- */
  const revealTargets = [
    ...$$('.section-head, .card, .feature, .step, .download-card, .stage-frame, .callout, .qa'),
  ];
  revealTargets.forEach((el) => el.classList.add('reveal'));
  if ('IntersectionObserver' in window) {
    const io = new IntersectionObserver(
      (entries) => {
        entries.forEach((e) => {
          if (e.isIntersecting) {
            e.target.classList.add('in');
            io.unobserve(e.target);
          }
        });
      },
      { rootMargin: '0px 0px -8% 0px', threshold: 0.05 }
    );
    revealTargets.forEach((el) => io.observe(el));
  } else {
    revealTargets.forEach((el) => el.classList.add('in'));
  }

  /* ---------- Year ---------- */
  const yearEl = $('#year');
  if (yearEl) yearEl.textContent = String(new Date().getFullYear());

  /* ---------- Helpers ---------- */
  const fmtBytes = (n) => {
    if (!Number.isFinite(n) || n <= 0) return '—';
    const mb = n / 1024 / 1024;
    if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
    return `${mb.toFixed(mb >= 100 ? 0 : 1)} MB`;
  };

  const setPill = (pill, text, live) => {
    if (!pill) return;
    const span = pill.querySelector('span');
    if (span) span.textContent = text;
    pill.classList.toggle('live', Boolean(live));
  };

  /* ---------- Live status (APK + web build) ---------- */
  const els = {
    pillStatus: $('#pillStatus'),
    pillEngine: $('#pillEngine'),
    pillSize: $('#pillSize'),
    stageBody: $('#stageBody'),
    stageOpen: $('#stageOpen'),
    stageTitle: $('#stageTitle'),
    stageCopy: $('#stageCopy'),
    playSub: $('#playSub'),
    apkName: $('#apkName'),
    apkSub: $('#apkSub'),
    apkMeta: $('#apkMeta'),
    apkSize: $('#apkSize'),
    apkVersion: $('#apkVersion'),
    apkPkg: $('#apkPkg'),
    apkDownload: $('#apkDownload'),
    apkFine: $('#apkFine'),
    apkBrowse: $('#apkBrowse'),
  };

  async function getStatus() {
    // Dev server endpoint first; static fallback (manifest.json) for plain hosting.
    for (const url of ['/api/status', '/apk/manifest.json']) {
      try {
        const res = await fetch(url, { cache: 'no-store' });
        if (res.ok) return await res.json();
      } catch {
        /* keep trying */
      }
    }
    return null;
  }

  function applyApk(list) {
    if (!Array.isArray(list) || list.length === 0) return false;
    const apk = list[0];
    els.apkName.textContent = apk.name;
    els.apkSub.textContent = `${apk.info?.label || 'Android app'} · ready to install`;
    els.apkMeta.hidden = false;
    els.apkSize.textContent = fmtBytes(apk.size);
    els.apkVersion.textContent = apk.info?.versionName || '—';
    els.apkPkg.textContent = apk.info?.package || '—';
    els.apkPkg.title = apk.info?.package || '';
    els.apkDownload.href = `/apk/${encodeURIComponent(apk.name)}`;
    els.apkDownload.removeAttribute('aria-disabled');
    els.apkDownload.classList.remove('is-disabled');
    els.apkDownload.textContent = `Download ${apk.name}`;
    els.apkFine.textContent = `Direct download from this site · ${fmtBytes(apk.size)}`;
    if (els.apkBrowse && list.length > 0) els.apkBrowse.hidden = false;
    return true;
  }

  function applyGame(hasGame) {
    setPill(els.pillStatus, hasGame ? 'Browser build live' : 'Waiting for APK upload', hasGame);
    if (hasGame) {
      els.pillSize.textContent = 'Build: web';
      els.stageOpen.hidden = false;
      els.stageOpen.href = '/game/';
      els.stageBody.innerHTML =
        '<iframe src="/game/" title="Spawn browser port" loading="lazy" allow="autoplay; fullscreen; gamepad; clipboard-write"></iframe>';
      if (els.playSub)
        els.playSub.textContent = 'The browser port is live. If you get audio or input issues, open it fullscreen.';
    }
  }

  (async () => {
    const status = await getStatus();
    if (!status) return;
    const apkList = status.apk || status.apks || [];
    const hasApk = applyApk(apkList);
    const hasGame = Boolean(status.game);
    if (hasApk) {
      const info = apkList[0].info || {};
      if (els.pillEngine) els.pillEngine.textContent = `Engine: ${info.engine || 'unknown'}`;
      if (els.pillSize && !hasGame) els.pillSize.textContent = `APK: ${fmtBytes(apkList[0].size)}`;
      if (els.stageCopy)
        els.stageCopy.textContent =
          `APK received (${apkList[0].name}). The browser build gets wired in at /game/ once it's unpacked — then this frame loads it right here.`;
    }
    applyGame(hasGame);
  })();
})();
