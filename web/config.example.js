// Runtime config for eo-search.
//
// In production this file is NOT used: the GitHub Pages workflow
// (.github/workflows/pages.yml) writes web/config.js from the repository
// variable EO_API_BASE at deploy time. config.js is git-ignored, so the API
// address never lands in the repository.
//
// Local development:
//   cp web/config.example.js web/config.js   # then set apiBase below
//   python3 -m http.server -d web 8080
//
// With apiBase empty (or with ?mock=1 in the URL) the page runs on invented
// sample fixtures from mock.js, so it is fully demoable without a server.
// Note: the CSP in index.html only allows 'self' and localhost for connect-src
// until the deploy step rewrites it, so a local server must run on localhost.
window.EO_CONFIG = {
  apiBase: '',
};
