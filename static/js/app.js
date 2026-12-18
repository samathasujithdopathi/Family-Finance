"use strict";

document.documentElement.classList.add("js-enabled");

(() => {
  const navToggle = document.getElementById("mobile-nav-toggle");
  const primaryNav = document.getElementById("primary-nav");
  if (navToggle && primaryNav) {
    navToggle.addEventListener("click", () => {
      const isOpen = primaryNav.classList.toggle("is-open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });
  }

  let deferredInstallPrompt = null;
  let swRegistration = null;
  let swErrorMessage = null;

  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) {
      el.textContent = value;
    }
  }

  function setBadge(id, text, className) {
    const el = document.getElementById(id);
    if (!el) {
      return;
    }
    el.textContent = text;
    el.className = className ? `badge ${className}` : "badge";
  }

  function updateConnectionUi(showBackOnline) {
    const banner = document.getElementById("connection-status-banner");
    const online = navigator.onLine;
    setText("pwa-network-status", online ? "Online" : "Offline");

    if (!banner) {
      return;
    }
    if (!online) {
      banner.textContent =
        "You are offline. Private financial records are never cached; reconnect to load or save entries.";
      banner.className = "connection-banner";
      banner.hidden = false;
    } else if (showBackOnline) {
      banner.textContent = "Back online. Connection restored.";
      banner.className = "connection-banner is-online";
      banner.hidden = false;
      window.setTimeout(() => {
        if (navigator.onLine) {
          banner.hidden = true;
        }
      }, 3000);
    } else {
      banner.hidden = true;
    }
  }

  async function refreshPwaStatusCard() {
    if (!document.getElementById("pwa-status-card")) {
      return;
    }

    const isStandalone =
      window.matchMedia("(display-mode: standalone)").matches ||
      window.navigator.standalone === true;
    setText("pwa-display-mode", isStandalone ? "Installed app (standalone)" : "Browser tab");
    setText("pwa-network-status", navigator.onLine ? "Online" : "Offline");

    try {
      const mRes = await fetch("/manifest.webmanifest", { cache: "no-store" });
      if (mRes.ok) {
        const mJson = await mRes.json();
        const iconCount = Array.isArray(mJson.icons) ? mJson.icons.length : 0;
        setText("pwa-manifest-status", `HTTP ${mRes.status} OK (${iconCount} icon entries)`);
      } else {
        setText("pwa-manifest-status", `Unavailable (HTTP ${mRes.status})`);
      }
    } catch {
      setText("pwa-manifest-status", "Offline / unreachable");
    }

    if (!("serviceWorker" in navigator)) {
      setBadge("pwa-sw-badge", "Unsupported", "badge-inactive");
      setText("pwa-sw-status", "Service workers are not supported in this browser.");
      setText("pwa-cache-key", "None");
      setText("pwa-offline-status", "Not available");
      return;
    }

    if (swErrorMessage) {
      setBadge("pwa-sw-badge", "Error", "badge-danger");
      setText("pwa-sw-status", swErrorMessage);
      return;
    }

    try {
      const reg = swRegistration || (await navigator.serviceWorker.getRegistration("/"));
      if (!reg) {
        setBadge("pwa-sw-badge", "Pending", "badge-warning");
        setText("pwa-sw-status", "Registration pending");
      } else if (reg.active) {
        setBadge("pwa-sw-badge", "Active", "");
        setText(
          "pwa-sw-status",
          reg.waiting ? "Active (update ready — reload)" : "Registered & active",
        );
      } else if (reg.installing || reg.waiting) {
        setBadge("pwa-sw-badge", "Installing", "badge-info");
        setText("pwa-sw-status", "Installing shell cache…");
      } else {
        setBadge("pwa-sw-badge", "Registered", "badge-info");
        setText("pwa-sw-status", "Registered");
      }
    } catch {
      setBadge("pwa-sw-badge", "Unavailable", "badge-inactive");
      setText("pwa-sw-status", "Could not query registration state.");
    }

    if ("caches" in window) {
      try {
        const keys = await caches.keys();
        const shellKeys = keys.filter((k) => k.startsWith("ffv-shell-"));
        setText("pwa-cache-key", shellKeys.length ? shellKeys.join(", ") : "None yet");
        let hasOffline = false;
        let privateLeak = false;
        for (const k of shellKeys) {
          const cache = await caches.open(k);
          const reqs = await cache.keys();
          for (const r of reqs) {
            const path = new URL(r.url).pathname;
            if (path === "/offline/") {
              hasOffline = true;
            } else if (!path.startsWith("/static/")) {
              privateLeak = true;
            }
          }
        }
        if (privateLeak) {
          setText("pwa-offline-status", "Unexpected non-shell entry detected");
        } else {
          setText(
            "pwa-offline-status",
            hasOffline ? "Cached (/offline/ only; zero private routes)" : "Not cached yet",
          );
        }
      } catch {
        setText("pwa-cache-key", "Unavailable");
        setText("pwa-offline-status", "Could not inspect cache storage");
      }
    } else {
      setText("pwa-cache-key", "Not supported");
      setText("pwa-offline-status", "Cache API unavailable");
    }

    const installBtn = document.getElementById("pwa-install-btn");
    const installHint = document.getElementById("pwa-install-hint");
    if (installBtn && installHint) {
      if (isStandalone) {
        installBtn.hidden = true;
        installHint.textContent = "App is already running in standalone mode on this device.";
      } else if (deferredInstallPrompt) {
        installBtn.hidden = false;
        installHint.textContent = "Ready to install on this device.";
      } else {
        installBtn.hidden = true;
        installHint.textContent =
          "To install manually: use browser menu → Install app (Android/Windows Chrome or Edge) or Share → Add to Home Screen (iPhone/iPad Safari). Requires HTTPS outside localhost.";
      }
    }
  }

  window.addEventListener("online", () => {
    updateConnectionUi(true);
    refreshPwaStatusCard();
  });
  window.addEventListener("offline", () => {
    updateConnectionUi(false);
    refreshPwaStatusCard();
  });
  updateConnectionUi(false);

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredInstallPrompt = event;
    refreshPwaStatusCard();
  });

  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    refreshPwaStatusCard();
  });

  const installBtn = document.getElementById("pwa-install-btn");
  if (installBtn) {
    installBtn.addEventListener("click", async () => {
      if (!deferredInstallPrompt) {
        return;
      }
      deferredInstallPrompt.prompt();
      try {
        await deferredInstallPrompt.userChoice;
      } catch {
        // Ignore user dismissal
      }
      deferredInstallPrompt = null;
      refreshPwaStatusCard();
    });
  }

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", async () => {
      try {
        swRegistration = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
        swRegistration.addEventListener("updatefound", () => {
          const worker = swRegistration.installing;
          if (worker) {
            worker.addEventListener("statechange", () => refreshPwaStatusCard());
          }
          refreshPwaStatusCard();
        });
        navigator.serviceWorker.addEventListener("controllerchange", () => refreshPwaStatusCard());
      } catch {
        swErrorMessage = "Service worker registration unavailable (requires HTTPS or localhost).";
      }
      refreshPwaStatusCard();
    });
  } else {
    refreshPwaStatusCard();
  }

  document.addEventListener("DOMContentLoaded", () => {
    refreshPwaStatusCard();
  });
})();
