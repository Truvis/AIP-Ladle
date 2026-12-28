/** Runs before the page is painted, so dark mode never flashes white. Kept separate and tiny for that reason. */
try {
  document.documentElement.dataset.theme = localStorage.getItem('theme') || 'auto'
} catch {
  /* Storage is switched off. The device's own setting is used. */
}
