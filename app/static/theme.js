// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 the Labelwerk authors
// Apply this device's theme before the page paints (no light/dark flash).
// Loaded as a file, not inline, so the page can forbid inline scripts (CSP).
try {
  // Before the rename to Labelwerk this browser kept its settings under ls.*:
  // move them over once, so the device settings and the current design stay.
  ["device", "current", "tab"].forEach(function (k) {
    var old = localStorage.getItem("ls." + k);
    if (old !== null) {
      if (localStorage.getItem("lw." + k) === null) localStorage.setItem("lw." + k, old);
      localStorage.removeItem("ls." + k);
    }
  });
} catch (e) {}
try {
  var d = JSON.parse(localStorage.getItem("lw.device") || "{}");
  if (d.theme === "light" || d.theme === "dark") document.documentElement.dataset.theme = d.theme;
} catch (e) {}
