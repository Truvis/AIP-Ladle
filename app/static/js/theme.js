/** Runs before the page is painted, so dark mode never flashes white and the pattern is there at once. Kept separate and tiny for that reason. */
{
  const look = document.documentElement.dataset
  look.theme = 'auto'
  look.pattern = 'herbs'
  look.strength = 'medium'
  try {
    for (const name of ['theme', 'pattern', 'strength']) look[name] = localStorage.getItem(name) || look[name]
  } catch {
    /* Storage is switched off. What is above is used. */
  }
}
