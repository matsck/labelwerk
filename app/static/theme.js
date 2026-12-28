// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 the Stickerbox authors
// Apply this device's theme before the page paints (no light/dark flash).
// Loaded as a file, not inline, so the page can forbid inline scripts (CSP).
try {
  // Under its earlier names this browser kept its settings under lw.*
  // (Labelwerk) or ls.* (Label Studio): move them over once, so the device
  // settings and the current design stay.
  ["lw.", "ls."].forEach(function (from) {
    ["device", "current", "tab"].forEach(function (k) {
      var old = localStorage.getItem(from + k);
      if (old !== null) {
        if (localStorage.getItem("sb." + k) === null) localStorage.setItem("sb." + k, old);
        localStorage.removeItem(from + k);
      }
    });
  });
} catch (e) {}
try {
  var d = JSON.parse(localStorage.getItem("sb.device") || "{}");
  if (d.theme === "light" || d.theme === "dark") document.documentElement.dataset.theme = d.theme;
} catch (e) {}
