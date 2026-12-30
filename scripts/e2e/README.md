# Local browser acceptance helpers

`acceptance-runner` and `manual-writer` use these helpers with the product pack's
local environment. Run `npm ci` in `scripts/manual` to install Playwright.
Google Chrome is the default. On Linux or WSL2, set `FACTORY_CHROME_PATH`
to a local browser executable such as `/usr/bin/chromium` to use Chromium.

## Login adapter

Run `scripts/e2e/login-link.sh <backend-branch> <test-account> <frontend-url> <output-file>`.
The script runs inside the local Django application via `wt.sh shell`. It refuses
databases outside `sample_dev_*` and `tr_dev_*` and frontend URLs outside localhost/loopback.
Set `SAMPLE_E2E_PRODUCT=sample-secondary` for the secondary worktree.
The token URL is written to a mode-0600 file, never printed.

Application authentication is supplied by explicit environment configuration:

- `FACTORY_E2E_LOGIN_PROVIDER=your_test_support:issue_link`: a callable accepting
  `account`, `frontend_url`, `create_test_account`, `expires_seconds`,
  `revoke_previous`; returns a login URL on the same frontend origin. It must
  enforce the requested lifetime/revocation and refuse unsupported login methods.
  Test account creation is restricted to names starting `E2E-` and must not alter
  existing real accounts. Keep the provider implementation in the application's
  repository; no company's account schema is bundled here.
- `FACTORY_E2E_METHOD_PROVIDER=your_test_support:set_login_method`: accepts
  `account`, `method` (`password` or `login_link`) and returns the previous method.
  Only run an authorized account-setting change and restore it after the test.

Use `SAMPLE_E2E_CL` and `SAMPLE_E2E_LOGIN_METHOD` when invoking
`scripts/e2e/login_method.py` through `wt.sh shell`. The existing adapter environment
names are retained for compatibility. Unconfigured providers fail explicitly.

## Browser evidence

`lib.mjs` exports `openSession`, `dialog`, `visibleErrors`, and `evidence`.
`openSession({loginUrlFile})` returns the browser/page and collects requests and
console errors. `dialog` targets a Material dialog; replace that selector for other
UI libraries. `evidence` saves screenshots by acceptance-viewpoint ID. Analytics
and support-widget traffic is blocked to keep test login URLs local.

Check the local backend log when a UI action fails. Background workers and mock
services must be configured by the consuming application; do not infer production
behavior from a local mock. Keep human-review data separate from destructive tests.

Use `runCases(session, dir, cases)` for acceptance runs and
`shootPairs({ before, after, dir, views })` to collect matching PR screenshots.
Review both images for sensitive data before attaching them to a PR.
See [the screenshot guide](../../rules/pr-screenshots.md).
