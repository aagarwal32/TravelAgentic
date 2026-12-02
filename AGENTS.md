# Agent instructions

> [!CAUTION]
> **⚠️ READ [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) BEFORE CHANGING ANY CODE.**
> It lists open problems (including a **live Duffel key** in the shared `.env`: test
> with driving trips or the mock backend) and fixes that look odd but exist for a reason.
> Skipping it will cost you real API searches or reintroduce fixed bugs.

## Where things are

- `backend/`: FastAPI app. The trip agent is a LangGraph graph in
  `backend/services/agent/` ([docs/agent.md](docs/agent.md)); HTTP routes in
  `backend/routes/trips.py`. Tests: `cd backend && python -m unittest discover -s tests`.
- `frontend/`: Vite + React app ([frontend/README.md](frontend/README.md)). Checks:
  `npm run build && npm run lint && npm test`, and `npm run test:e2e` for the Playwright
  browser tests (`PLAYWRIGHT_CHANNEL=chrome` uses an installed Chrome).
- `docs/`: how flights, hotels, data and the agent work.

## When you find a new problem

Add it to [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) under **Open**, with what you
saw and where in the code it comes from. Move it to **Fixed** with the reason when it's
resolved.
