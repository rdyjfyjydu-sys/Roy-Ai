# ROY Core v3 — Vercel deployment

FastAPI backend + Arabic web UI. This package is configured for Vercel's Python ASGI runtime.

## Deploy
1. Create a GitHub repository and upload the contents of this folder (not the ZIP itself).
2. Open https://vercel.com/new and sign in with GitHub.
3. Import the repository `roy-core` (or its actual name).
4. Keep the detected Python framework settings and click Deploy.
5. Open the deployment URL. `/` redirects to `/web/index.html`.

## Endpoints
- `GET /api/health`
- `POST /api/search`
- `POST /api/chat`
- UI: `/web/index.html`

## Important limits
- The Vercel Hobby plan has monthly function quotas and a 300-second maximum function duration.
- Ollama is not hosted by this deployment. Unless `OLLAMA_URL` points to a separately hosted, reachable Ollama-compatible service, chat generation reports that the engine is unavailable. Search can work independently, subject to the search provider's availability.
- Do not put private API keys in frontend files or commit secrets to GitHub.
- Use this as a personal test deployment, not a production service.
