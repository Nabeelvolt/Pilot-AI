# Private Volta planning service

Deploy this branch as a separate Railway service with repository root directory /backend. Keep the existing standalone service on its current start command. Override the private service start command to uvicorn volta_api:app --host 0.0.0.0 --port $PORT and use /api/health as its health check.

Set the engine's existing model and policy database settings on the private service. Configure a new random PILOT_AI_API_TOKEN of at least 32 characters. Put the same token and its service HTTPS origin (PILOT_AI_API_URL) in Volta's server-only Preview environment settings. Do not put either token in frontend code. The private service reads the Lincoln policy corpus, and sends the proposal to the configured AI providers, but does not write to Pilot-AI analysis history. Volta stores the assessment in its own database.

Check that /api/health returns 200, that analysis without a token returns 401, and that /api/applications/history and /api/documents/ are absent. Apply Volta migration 012 to the chosen preview database and run the fictional Lincoln example inside Volta before promoting the integration.
