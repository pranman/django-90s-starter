// Apply a locally selected palette before paint. No user identifiers.
try {
  const theme = localStorage.getItem("dialup.theme");
  if (["day", "night", "peach"].includes(theme)) document.documentElement.dataset.theme = theme;
} catch { /* Optional browser storage may be blocked. */ }
