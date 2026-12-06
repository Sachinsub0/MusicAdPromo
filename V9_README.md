# MusicAdPromo V9 — Platform migration
The existing Python renderer and Whisper large-v3-turbo are unchanged. Streamlit remains available as a fallback. The new Next.js frontend sends multipart audio directly to FastAPI, not through Vercel functions. No new accounts or payment features.

## Local
Install Python requirements, FFmpeg and DejaVu fonts. From repository root run `uvicorn backend.main:app --port 8000`. In `web`, copy `.env.example` to `.env.local`, run `npm install` then `npm run dev`. Open http://localhost:3000. Configure PostHog project key if desired.

## Deployment
1. Deploy updated backend on Render with existing build/start settings and dependencies. Set FRONTEND_ORIGINS to exact allowed origins, comma-separated (e.g. https://musicadpromo.com,https://www.musicadpromo.com). Include your actual Vercel preview origin if testing there. Restart and check /health.
2. Import repository into Vercel, choose Next.js and set Root Directory to `web`. Set NEXT_PUBLIC_BACKEND_URL to your actual HTTPS Render API URL and optional PostHog variables from .env.example. Deploy. These public variables are embedded at build time; redeploy after changes.
3. Purchase an available domain and add it in Vercel project domain settings. Follow the DNS records shown by Vercel; configure HTTPS and redirect www as desired. Update FRONTEND_ORIGINS to match. Do not remove Streamlit until smoke tests pass.
4. Test upload, hooks, manual selection, preview, transcription, lyric edits, timing export, all templates, MP4 playback and download on desktop/mobile. Check analytics events and browser CORS errors.

## Limits
Existing renderer is 540×960 at 12 fps. V10 cinematic assets and HD rendering are not included. Backend still decodes uploads into memory and processes synchronously; 200 MB is an application limit, not a guarantee that hosting resources can handle it. Public API has no authentication/rate limiting; add abuse controls and processing queues before a broad paid launch. CORS is not authentication. No domain purchased or deployment performed. Frontend dependencies/build and end-to-end model/render tests require an environment with package/model access.
