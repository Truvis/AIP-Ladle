// Checks the interface code for mistakes:  npx eslint app/static
const browser = Object.fromEntries(
  (
    'window document location history navigator localStorage fetch alert confirm print console setTimeout clearTimeout setInterval ' +
    'clearInterval addEventListener removeEventListener matchMedia scrollTo scrollY innerHeight URL URLSearchParams FormData Node File createImageBitmap ' +
    'AudioContext self caches Event getComputedStyle XMLHttpRequest ResizeObserver'
  )
    .split(' ')
    .map((name) => [name, 'readonly']),
)
export default [
  {
    files: ['app/static/**/*.js'],
    languageOptions: { ecmaVersion: 2024, sourceType: 'module', globals: { ...browser, __FILES__: 'readonly' } },
    rules: {
      'no-undef': 'error',
      'no-unused-vars': ['error', { caughtErrors: 'none' }],
      'no-shadow': 'off',
      eqeqeq: 'error',
      'no-var': 'error',
      'prefer-const': 'error',
      'no-use-before-define': ['error', { functions: false, classes: false, variables: false }],
      'no-unreachable': 'error',
      'no-constant-condition': 'error',
      'no-self-assign': 'error',
      'no-dupe-keys': 'error',
      'no-fallthrough': 'error',
      'require-atomic-updates': 'off',
    },
  },
]
