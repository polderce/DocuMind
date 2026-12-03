# DocuMind web

WEB-001 is the browser client for the [v0.4.0 backend baseline](../docs/roadmap.md).
It uses the [approved API contracts](../docs/api-contracts.md). React Router
defines the signed-in workspaces, TanStack Query fetches and refreshes server
state, and Tailwind CSS provides shared styling. The typed transport in
`src/api.ts` adapts API pagination, uploads, downloads, and conversation
references.

## Local startup

For the production bundle served through NGINX and the complete local stack,
follow the [root startup guide](../README.md#start-locally).

Use Node.js 24 LTS (22.13+ also supported), npm, and an already configured
backend running on `127.0.0.1:8000`. Set up the API, worker, dispatcher, and
local AI using the [backend setup guide](../docs/setup.md).

```sh
cd web
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. Vite forwards same-origin `/api/*` requests
to FastAPI with the prefix removed. Set the server-side
`DOCUMIND_API_TARGET` before starting Vite to use a different backend
address. `npm run build` writes `dist/`. `npm run preview` serves the
bundle locally with the same proxy. A deployed static host needs SPA
fallback for browser routes and a same-origin `/api/*` route to FastAPI.
Serve the app and API over HTTPS outside the loopback development setup.

## Authentication and session lifecycle

- Registration returns the user to the sign-in form. Login verifies the
  account through `GET /auth/me` and restores the requested workspace route
  after that check. Each page instance keeps access and refresh tokens in
  memory. Reloading, reopening, or opening another tab requires signing in
  again. The backend returns refresh tokens in JSON, so persistent
  cross-reload restoration would require a separately approved integration.
- Protected requests include the access bearer token. Requests share a
  single in-flight rotation near access expiry or after
  `invalid_access_token`. A request rejected for invalid access is replayed
  at most once with the current token. Failed or ambiguous rotation ends
  the local session and requires login. An old refresh token is never
  retried.
- Signing out aborts in-flight private requests, clears the query cache and
  drafts, and requests server-side revocation. Explicit sign-out drops the previous
  workspace route from the return flow. A failed revocation is
  reported after local sign-out. The backend's existing access JWT lifetime
  still applies. Session checks prevent old responses from resuming a
  previous account.
- Answers, historical quotes, and current passages render as text.
  Downloads use the authenticated attachment endpoint and a temporary blob
  URL. A question with an uncertain result requires a history check before
  retry. Questions are never automatically retried after transport errors.

## Verification

Run the frontend checks from `web/`.

```sh
npm run typecheck
npm run lint
npm test
npm run build
```

The deterministic Playwright test uses the production bundle, a real FastAPI
process, the document worker and dispatcher, and deterministic embedding and
LLM doubles. Prepare the backend Python environment and isolated test
configuration using the [on-demand testing guide](../docs/setup.md#on-demand-testing).
Use the browser-specific Compose project below. Its synthetic accounts and
history remain in its own volumes. Stop the backend quality gate's stack
before starting the browser stack because the test ports are shared.

Run from the repository root after building the frontend.

```sh
(cd web && npx playwright install chromium)
(
  set -e
  export DOCUMIND_ENV=test
  test_compose() {
    docker compose -p documind-browser-test -f compose.test.yaml --env-file .env.test "$@"
  }
  uv run --locked --env-file .env.test python -m app.core.isolation --config-only
  trap 'test_compose stop' EXIT
  test_compose up -d --wait --wait-timeout 120
  uv run --locked --env-file .env.test -- npm --prefix web run test:integration
)
```

The browser harness checks the test services' identities before applying
existing migrations. It creates synthetic accounts in the test stack and
binds the API and preview server to loopback ports 8011 and 4179. Set
`PW_CHANNEL=chrome` to use an installed Google Chrome and optionally set
`WEB_SCREENSHOTS` to an absolute output directory to save screenshots.

### Native Bionic browser check

Start the full stack from the [root guide](../README.md#start-locally) with a
fresh Compose project, independently generated credentials, and fresh volumes.
Use any free loopback web port. Follow the
[interactive Bionic setup](../docs/setup.md#interactive-bionic-runtime) with
both approved models installed. After installing the frontend dependencies
and a Playwright browser, run
from the repository root with the isolated web port.

```sh
WEB_RELEASE_ORIGIN=http://127.0.0.1:8080 npm --prefix web run test:integration
```

This mode uses the already running Compose stack. It creates a synthetic
account and text document, waits for processing, asks one question, reopens
history, and resolves a citation through NGINX. Afterward stop the verification
stack and the model switcher. Use `lms ps` to confirm that the models are
unloaded and stop the Bionic server if it was started for the check.
