/* Omniverse client-side glue for the Pi-verified login (see pi_auth.py).
 *
 * - After Pi.authenticate, sends the accessToken to /api/auth/pi and keeps the
 *   server-signed token in memory only (not in localStorage).
 * - Adds "Authorization: Bearer <token>" to same-origin /api/v1/ and /api/omni/ calls.
 * - Strips the old forged X-Pi-UID / X-Pi-KYC-Verified headers.
 * - Hides the App-to-User section unless the logged-in user is an admin.
 */
(function () {
  "use strict";

  var _origFetch = window.fetch.bind(window);
  var state = null; // {token, uid, username, is_admin, exp}
  var inflight = null;

  function valid() {
    return !!state && Date.now() < state.exp;
  }

  function applyAdminUi() {
    var btn = document.getElementById("btnRunA2U5");
    if (btn && btn.parentElement) {
      btn.parentElement.style.display = state && state.is_admin ? "" : "none";
    }
  }

  function omniLogin() {
    if (valid()) return Promise.resolve(state);
    if (inflight) return inflight;
    inflight = (async function () {
      if (!window.Pi || typeof window.Pi.authenticate !== "function") return null;
      var auth = await window.Pi.authenticate(["username", "payments"], function (p) {
        if (typeof window.handleIncompletePayment === "function") {
          try { window.handleIncompletePayment(p); } catch (e) {}
        }
      });
      if (!auth || !auth.accessToken) return null;
      var r = await _origFetch("/api/auth/pi", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ accessToken: auth.accessToken })
      });
      if (!r.ok) return null;
      var j = await r.json();
      state = {
        token: j.token,
        uid: j.uid,
        username: j.username,
        is_admin: !!j.is_admin,
        exp: Date.now() + Math.max(60, (j.expires_in || 3600) - 60) * 1000
      };
      applyAdminUi();
      return state;
    })().catch(function () { return null; }).then(function (v) { inflight = null; return v; });
    return inflight;
  }

  window.omniLogin = omniLogin;
  window.omniAuthInfo = function () {
    return state ? { uid: state.uid, username: state.username, is_admin: state.is_admin } : null;
  };

  window.fetch = async function (input, init) {
    try {
      var rawUrl = typeof input === "string" ? input : (input && input.url) || "";
      var u = new URL(rawUrl, window.location.origin);
      if (u.origin === window.location.origin &&
          (u.pathname.indexOf("/api/v1/") === 0 || u.pathname.indexOf("/api/omni/") === 0)) {
        init = init ? Object.assign({}, init) : {};
        var method = String(init.method || (input && input.method) || "GET").toUpperCase();
        var auth = valid() ? state : null;
        if (!auth && method !== "GET") auth = await omniLogin();
        var baseHeaders = init.headers || (typeof Request !== "undefined" && input instanceof Request ? input.headers : undefined);
        var h = new Headers(baseHeaders || {});
        h.delete("X-Pi-UID");
        h.delete("X-Pi-KYC-Verified");
        if (auth) h.set("Authorization", "Bearer " + auth.token);
        init.headers = h;
      }
    } catch (e) { /* never block the original request */ }
    return _origFetch(input, init);
  };

  // Run the real login right after the user presses the connect button.
  if (typeof window.connectPi === "function") {
    var _origConnect = window.connectPi;
    window.connectPi = async function () {
      var result = await _origConnect.apply(this, arguments);
      omniLogin();
      return result;
    };
  }

  // Old window.location download cannot carry a header; use fetch instead.
  window.downloadSovereignCsv = async function () {
    await omniLogin();
    var r = await window.fetch("/api/v1/sovereign/ledger/export-csv");
    if (!r.ok) { alert("Administrator access required."); return; }
    var blob = await r.blob();
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "omniverse_ledger.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
  };

  applyAdminUi();
  document.addEventListener("DOMContentLoaded", applyAdminUi);
})();
